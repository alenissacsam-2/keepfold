"""`keepfold taint`: the plugin's PostToolUse hook records that Claude read outside text with a
tool that is not Keepfold (web, browser, mail, other MCP servers). The MCP server treats a fresh
marker as exposure (session.SessionManager._check_taint), so claim tiers see it. Codex
CLI's PostToolUse and Gemini CLI's AfterTool hooks (keepfold.ai_apps) run it the same way.

This module is also the `keepfold` console entry: `keepfold taint` runs here without importing
keepfold.cli (typer and every core module), since the hook fires on each matched tool call.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from collections.abc import Callable
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

from keepfold import kfhome

MARKER = ".keepfold/taint"  # vault-wide: written when the hook payload names no chat and folder
# One marker per Claude Code chat (the hook's session id), holding its folder. The MCP server
# cannot learn that id (stdio gives it none), so it matches a chat's marker by folder: its own
# working directory is the one Claude Code started it in.
MARKER_DIR = ".keepfold/taint.d"
SID_OK = re.compile(r"[A-Za-z0-9_-]{1,100}")  # a safe file name, as prime_hook.SID_RE
PRUNE_S = 86400  # a chat's marker this old is deleted by the next write
# Keepfold's own servers, the Claude desktop app's one-word `ccd_*` servers (not ccd_session_mgmt:
# it returns other chats' text), widgets, schedules and the savvy-progress bar, whose tools
# return no outside text.
# Desktop Commander, Windows-MCP, browsers and connectors still count. plugin/hooks/hooks.json's
# matcher skips the same names (tests/test_taint.py checks they agree); this is the backstop.
EXCLUDED = re.compile(
    r"^mcp__(keepfold|plugin_keepfold_keepfold|ccd_[^_]*|visualize|scheduled-tasks|"
    r"savvy-progress)__"
)
# Keepfold's own tools as Gemini CLI names them (`mcp_<server>_<tool>`); its AfterTool hook's
# matcher skips them too. Codex CLI names MCP tools as Claude Code does (EXCLUDED covers it).
GEMINI_OWN = re.compile(r"^mcp_keepfold_")


def _config_path() -> Path:
    return kfhome.home() / "config.yaml"


# a config pinned for one thread's work (keepfold.chat_eval): config() returns it there instead of
# the file, and write_config refuses, so a made-up run never reads or changes the owner's settings
_PINNED: ContextVar[dict | None] = ContextVar("keepfold_pinned_config", default=None)


@contextmanager
def pinned(data: dict):
    """Within the block, in this thread (and context) only, config() is a copy of `data`."""
    token = _PINNED.set(data)
    try:
        yield
    finally:
        _PINNED.reset(token)


def is_pinned() -> bool:
    """Whether a `pinned` block is open: such a run never writes under ~/.keepfold."""
    return _PINNED.get() is not None


CONFIG_FIX = (
    "Fix that line (the file is YAML: `key: value` lines), or delete the file to start "
    "from the defaults. Deleting forgets every setting in it: the vault folder, the "
    "excluded folders, the browsing choices and the chat import switch; then set "
    "Keepfold up again (the app's Setup, or `keepfold setup`), pick the same vault "
    "folder and add your exclusions back. Until then every folder counts as excluded "
    "and the chat and browsing imports are off."
)


def _unreadable(path: Path, e: Exception) -> str:
    """Why `path` cannot be read: the error's type and line only, since its text quotes the
    line, which could hold anything."""
    mark = getattr(e, "problem_mark", None) or getattr(e, "context_mark", None)
    at = f" at line {mark.line + 1}" if mark is not None else ""
    return f"{path} cannot be read: {type(e).__name__}{at}"


def _read_text(path: Path) -> str:
    """The file's text. A PermissionError (Windows, while write_config's os.replace holds the
    file) is retried twice before it counts as unreadable."""
    import time

    for wait in (0.05, 0.2):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            time.sleep(wait)
    return path.read_text(encoding="utf-8")


def _read() -> tuple[dict, str | None]:
    """(config, None); ({}, why) when the file is there but cannot be read; ({}, None) when it
    is missing. `pinned`'s dict within that block."""
    if (p := _PINNED.get()) is not None:
        import copy

        return copy.deepcopy(p), None
    path = _config_path()
    # a prime reads it ~9 times: the small file is read each time and parsed again only when its
    # text changed (a stat key missed a same-size rewrite within one mtime tick)
    try:
        text = _read_text(path)
    except OSError, ValueError:  # missing, unreadable or not UTF-8
        return _load(path)  # _load says why; not kept
    global _LOADED
    key = (str(path), text)
    if _LOADED[0] != key:
        data, err = _load(path, text)
        if err is not None:
            return data, err  # a broken file is not kept: the next call reads it again
        _LOADED = (key, data)
    import copy

    return copy.deepcopy(_LOADED[1]), None  # callers may change what they get


_LOADED: tuple[tuple | None, dict] = (None, {})


def _load(path: Path, text: str | None = None) -> tuple[dict, str | None]:
    """`_read`'s answer for the file at `path` (the config, or its .bak); `text`: already read."""
    from ruamel.yaml import YAML, YAMLError  # keepfold.vault loads it anyway

    try:
        if text is None:
            text = _read_text(path)  # before the parser is built: a missing file costs nothing more
        data = YAML(typ="safe").load(text) or {}
    except FileNotFoundError:
        return {}, None
    except (OSError, ValueError, YAMLError) as e:
        return {}, _unreadable(path, e)
    if not isinstance(data, dict):
        return {}, f"{path} cannot be read: it is not `key: value` lines"
    return data, None


def config() -> dict:
    """~/.keepfold/config.yaml as a dict ({} when missing or broken: `config_error` tells them
    apart); `pinned`'s dict within it."""
    return _read()[0]


def config_error() -> str | None:
    """Why ~/.keepfold/config.yaml is there but cannot be read (path, error type, line), else
    None. While it is set, privacy choices fail closed: `excluded` is every folder, and the
    chat and browsing imports refuse (`check_config`)."""
    return _read()[1]


def local_model_only(cfg: dict | None = None) -> bool:
    """`privacy.local_model_only`: only a local model gets context, no cloud model runs and only
    loopback calls leave the app. On only for the literal `true`, from the config file (the app
    or the user's own edit), never from MCP input. `cfg`: a config already in hand."""
    if cfg is not None or _PINNED.get() is not None:
        return _local_only(config() if cfg is None else cfg)
    global _LOCAL_ONLY
    try:  # runs on every MCP call: parse the file again only when it changed
        st = _config_path().stat()
    except OSError:
        return False  # no file, no setting
    key = (str(_config_path()), st.st_mtime_ns, st.st_size)
    if _LOCAL_ONLY[0] != key:
        _LOCAL_ONLY = (key, _local_only(config()))
    return _LOCAL_ONLY[1]


_LOCAL_ONLY: tuple[tuple | None, bool] = (None, False)


def _local_only(cfg: dict) -> bool:
    section = cfg.get("privacy")
    return isinstance(section, dict) and section.get("local_model_only") is True


def check_config(what: str) -> None:
    """Refuse `what` while the config cannot be read: on the defaults it would take in what the
    user excluded."""
    if err := config_error():
        from keepfold.vault import VaultError

        raise VaultError(
            "invalid_argument",
            f"{err}, so {what} is off until it is fixed; the "
            "app's Status page and `keepfold doctor` say how.",
        )


CONFIG_VERSION = 1  # the `version:` this Keepfold writes; a higher one is a newer Keepfold's


def _backup_path() -> Path:
    return _config_path().with_name("config.yaml.bak")


@contextmanager
def _config_lock():
    """~/.keepfold/config.lock, held by one writer at a time (a dead writer's is taken over)."""
    from keepfold.vault import LOCK_STALE_S, VaultError

    lock = _config_path().with_name("config.lock")
    deadline = time.monotonic() + 5
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except (FileExistsError, PermissionError) as e:
            try:
                if time.time() - lock.stat().st_mtime > LOCK_STALE_S:  # its writer died
                    lock.unlink()
                    continue
            except OSError:
                pass  # gone, or never creatable: wait out the deadline, never spin
            if time.monotonic() >= deadline:
                why = (
                    "is held by another Keepfold process"
                    if lock.exists()
                    else f"cannot be created ({e.strerror or e})"
                )
                raise VaultError("vault_locked", f"{lock} {why}; try again in a moment.") from None
            time.sleep(0.05)
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def write_config(data: dict | Callable[[dict], dict]) -> Path:
    """Set `data`'s keys in ~/.keepfold/config.yaml, keeping its other keys. `data` may be a
    function: it gets the config as read under the lock and returns the keys to set, so a
    read-merge-write of a sub-dict (`browse:`, `app:`) cannot lose a concurrent writer's change.
    Refuses to overwrite a config that exists, is not empty and does not parse to a dict (a merge
    with {} would wipe `vault:` and `exclude:`), and a result whose `version` is above
    CONFIG_VERSION (a newer Keepfold's file). Under ~/.keepfold/config.lock: the old text is
    kept as config.yaml.bak (the last copy that parsed; `restore_config` brings it back), then
    temp file and os.replace with retry (atomic.replace); an unchanged config is not rewritten."""
    import copy
    import io

    from ruamel.yaml import YAML, YAMLError

    from keepfold import atomic
    from keepfold.vault import VaultError

    if _PINNED.get() is not None:
        raise VaultError("invalid_argument", "Settings cannot change during a pinned run.")
    path = _config_path()
    fresh = not path.parent.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    if fresh and sys.platform != "win32":  # only a new folder; an old one stays as it is
        os.chmod(path.parent, 0o700)
    with _config_lock():
        try:
            text = path.read_text(encoding="utf-8")
            old = YAML(typ="safe").load(text) or {}
        except FileNotFoundError:
            text, old = "", {}
        except (OSError, ValueError, YAMLError) as e:
            raise VaultError(
                "invalid_argument",
                f"{_unreadable(path, e)}; fix it (UTF-8 YAML "
                "with key: value lines) or delete it, then try again.",
            ) from e
        if not isinstance(old, dict):
            raise VaultError(
                "invalid_argument",
                f"{path} is not a key: value mapping; fix it or delete it, then try again.",
            )
        # a copy: a function that edits a sub-dict in place must not make `new == old`
        new = {**old, **(data(copy.deepcopy(old)) if callable(data) else data)}
        if new == old:
            return path
        v = new.get("version")
        if isinstance(v, int) and not isinstance(v, bool) and v > CONFIG_VERSION:
            raise VaultError(
                "invalid_argument",
                f"{path} says version {v}, newer than this "
                f"Keepfold understands ({CONFIG_VERSION}); update Keepfold. The "
                "file was left as it is.",
            )
        if text.strip():  # it parsed: keep it as the last good copy before it is replaced
            # shortcut: no .bak this time (a settings change must not fail on it)
            with suppress(OSError):
                atomic.replace(_backup_path(), text, newline=None)
        buf = io.StringIO()
        YAML(typ="safe").dump(new, buf)
        atomic.replace(path, buf.getvalue(), newline=None)  # newline=None: as the text-mode open
    return path


def restorable() -> bool:
    """True while the config cannot be read and config.yaml.bak can: a restore is on offer."""
    bak = _backup_path()
    return (
        _PINNED.get() is None
        and config_error() is not None
        and bak.is_file()
        and _load(bak)[1] is None
    )


def restore_config() -> Path:
    """Copy config.yaml.bak back over config.yaml, only while the config cannot be read and the
    .bak parses (the user's click, never automatic). Nothing of either file goes into a message."""
    from keepfold import atomic
    from keepfold.vault import VaultError

    if _PINNED.get() is not None:
        raise VaultError("invalid_argument", "Settings cannot change during a pinned run.")
    path, bak = _config_path(), _backup_path()
    with _config_lock():
        if config_error() is None:
            raise VaultError(
                "invalid_argument", f"{path} can be read, so there is nothing to restore."
            )
        try:
            text = bak.read_text(encoding="utf-8")
        except OSError:
            text = ""
        if not text.strip() or _load(bak)[1] is not None:
            raise VaultError(
                "invalid_argument",
                f"There is no readable last good copy "
                f"({bak.name}) to restore; fix {path.name} by hand, or delete it.",
            )
        atomic.replace(path, text, newline=None)
    return path


def unknown_keys() -> list[str]:
    """Top-level keys of config.yaml that no code of Keepfold reads or writes, from the list
    `scripts/known_config_keys.py` makes (a test keeps it current). [] when the list is not
    there or the config cannot be read."""
    known = _known_keys()
    if not known:
        return []
    return sorted(str(k)[:40] for k in config() if k not in known)


@lru_cache(maxsize=1)
def _known_keys() -> frozenset[str]:
    """The keys in `assets/known_config_keys.json`: found once at build time, because parsing
    the package's source here took 2.8 s the first time Status's Copy details asked."""
    try:
        raw = (Path(__file__).parent / "assets" / "known_config_keys.json").read_text("utf-8")
        return frozenset(k for k in json.loads(raw) if isinstance(k, str))
    except OSError, ValueError:
        return frozenset()


def _same_dir(a, b) -> bool:
    def norm(p):
        return os.path.normcase(str(Path(p).expanduser().resolve()))

    return norm(a) == norm(b)


def _vault_root() -> Path | None:
    """The vault the hooks write to: the configured one. KEEPFOLD_VAULT counts only when it names
    that vault or none is configured, so a project's env cannot point the hooks at its own
    folder."""
    v = config().get("vault")
    env = os.environ.get("KEEPFOLD_VAULT")
    if env and (not v or _same_dir(env, v)):
        return Path(env)
    return Path(v) if v else None


def exclude_list(cfg: dict | None = None) -> list[str]:
    ex = (config() if cfg is None else cfg).get("exclude") or []
    return [str(e) for e in ([ex] if isinstance(ex, str) else ex) if e]


def excluded(*dirs) -> str | None:
    """The `exclude:` folder of ~/.keepfold/config.yaml that holds one of `dirs` (resolved, by
    whole path components; case-insensitive on Windows), or None. While the config cannot be
    read, every folder is excluded: the first of `dirs`, with the reason."""
    cfg, err = _read()
    if err:  # fail closed: the unreadable file may list exclusions
        d = next((d for d in dirs if d), None)
        return f"{Path(d).resolve()} (every folder is, while {err})" if d else None
    folders = [Path(e).expanduser().resolve() for e in exclude_list(cfg)]
    for d in dirs:
        if d:
            p = Path(d).resolve()
            for f in folders:
                if p == f or f in p.parents:
                    return str(f)
    return None


def session_dirs(cwd=None) -> tuple:
    """The folders a Claude Code session runs in: `cwd` (the hook payload's, else the process's)
    and CLAUDE_PROJECT_DIR when Claude Code sets it."""
    return cwd or os.getcwd(), os.environ.get("CLAUDE_PROJECT_DIR")


# A Bash command that can reach the network, judged from its text alone.
# shortcut: a word list, not a shell parser. It misses a script or program that fetches by itself
# (`uv run x.py`, `make`), aliases, functions and commands built from variables; it flags the
# encodings and indirections that could hide one (`iex`, `eval`, base64, -EncodedCommand), and it
# also fires on these words inside quoted text (a commit message). Widened only: a form added
# here marks more sessions, never fewer. Upgrade to a parser if either side bites.
_FETCH_VERB = r"(install|add|i|ci|get|update|upgrade|download|exec|dlx|publish|fetch|view)"
NETWORK = re.compile(
    r"(?<![\w-])(curl|wget|aria2c?|axel|lynx|w3m|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|"
    r"Start-BitsTransfer|bitsadmin|certutil|mshta|msiexec|ssh|mosh|scp|sftp|lftp|tftp|ftp|rcp|rsh|"
    r"rsync|rclone|telnet|nc|ncat|netcat|socat|gh|aws|gcloud|gsutil|kubectl|nslookup|"
    r"Resolve-DnsName|Test-NetConnection|Enter-PSSession|New-PSSession|yt-dlp|youtube-dl|"
    r"uvx|npx|pnpx|bunx|winget|choco|scoop|brew|apt|apt-get|dnf|yum|pacman|docker|podman|"
    r"git(\s+-\S+(\s+[^\s-]\S*)?)*\s+(push|pull|fetch|clone|ls-remote|submodule|remote\s+update)|"
    rf"(pip3?|pipx|npm|pnpm|yarn|bun|gem|cargo|go|conda|mamba|poetry|composer)\s+{_FETCH_VERB}|"
    r"pipx\s+run|dotnet\s+(restore|add|tool\s+install)|"
    r"uv\s+(add|sync|lock|pip|tool\s+(install|run)|python\s+install|publish)|"
    r"urllib|urlopen|httpx|aiohttp|http\.client|smtplib|ftplib|socket|XMLHttpRequest|"
    r"requests\.(get|post|put|head)|Net\.WebClient|Net\.Sockets|System\.Net|HttpClient|"
    r"Invoke-Expression|iex|eval|FromBase64String|base64\s+(-d|--decode)|"
    r"openssl\s+s_client)(?![\w-])|-enc(odedcommand)?\s+\S{6,}|"
    r"(https?|ftps?|sftp|wss?|smb|ssh|git)://|/dev/(tcp|udp)/|"
    r"(?<![\w\\])\\\\[\w.$-]+\\",
    re.IGNORECASE,
)


def _inside(path: str, dirs: tuple) -> bool:
    """`path` (relative to the first of `dirs`) lies in one of `dirs`, by whole components and
    case-insensitively on Windows; symlinks resolved."""

    def norm(p) -> Path:
        return Path(os.path.normcase(str(Path(p).expanduser().resolve())))

    p = norm(Path(dirs[0]) / path)  # an absolute `path` ignores the base
    return any(d and (p == (n := norm(d)) or n in p.parents) for d in dirs)


def _exposes(tool: str, hook: dict) -> bool:
    """Whether this tool call brought outside text in. A `Read` outside the session's
    project and a `Bash` command that can reach the network do; so does anything else the
    matcher let through (`Task`, web tools, other MCP servers). Unreadable input counts."""
    args = hook.get("tool_input") if isinstance(hook.get("tool_input"), dict) else {}
    if tool == "Read":
        path, cwd = args.get("file_path"), hook.get("cwd")
        return not (
            isinstance(path, str)
            and path.strip()
            and _inside(path, session_dirs(cwd if isinstance(cwd, str) and cwd else None))
        )
    if tool in ("Bash", "PowerShell"):
        cmd = args.get("command")
        return not isinstance(cmd, str) or NETWORK.search(cmd) is not None
    return True


def _exposing(raw: str) -> tuple[str, dict] | None:
    """(tool name, payload) when this hook payload brought outside text in and the vault does
    not already hold this session's fresh marker, else None. Raises on a payload that is not
    JSON."""
    hook = json.loads(raw)
    tool = hook.get("tool_name") if isinstance(hook, dict) else None
    if (
        not isinstance(tool, str)
        or not tool
        or EXCLUDED.match(tool)
        or GEMINI_OWN.match(tool)
        or not _exposes(tool, hook)
        or _already_sent(hook)
    ):
        return None
    return tool, hook


def _already_sent(hook: dict) -> bool:
    """Whether this chat's exposure is already on record and fresh. On a computer that joined a
    server (`keepfold remote`) the record is the client's own stamp of the server's last ok
    (keepfold.remote.hooks); otherwise the vault's marker. Either way it is a cheap read."""
    from keepfold import remote

    if remote.joined():
        from keepfold.remote import hooks

        return hooks.recently_forwarded(hook)
    return _marked(hook)


REFRESH_S = 300  # an exposed session rewrites its marker at most this often
# config.yaml's top-level `vault:` value, block (`vault: X:/V`) or flow (`{exclude: [], vault:
# X:/V}`, which write_config's dump gives a config of scalars and lists), plain or quoted
VAULT_LINE = re.compile(
    r"(?:^|[{,]\s*)vault:[ \t]*(['\"]?)([^'\"\n,{}]+?)\1[ \t]*(?:[,}]|$)", re.MULTILINE
)


def marker_path(root, hook: dict) -> Path:
    """Where this hook payload's marker lives: the chat's own file when it carries a safe
    session id and a folder, else the vault-wide MARKER."""
    sid, cwd = hook.get("session_id"), hook.get("cwd")
    if isinstance(sid, str) and SID_OK.fullmatch(sid) and isinstance(cwd, str) and cwd:
        return Path(root) / MARKER_DIR / sid
    return Path(root) / MARKER


def _related(a, b) -> bool:
    """Whether folder `a` is `b` or lies inside it, or the other way round (a chat that
    `cd`ed into a subfolder still counts as the project's)."""

    def norm(p) -> Path:
        return Path(os.path.normcase(str(Path(p).expanduser().resolve())))

    x, y = norm(a), norm(b)
    return x == y or x in y.parents or y in x.parents


def marker_times(root, cwd, label=None) -> list[float]:
    """The mtimes of the markers that expose a server running in folder `cwd`: the vault-wide
    one, and every chat marker whose folder is `cwd`, inside it or holding it. A remote client's
    session (`keepfold remote`) also counts every chat marker carrying its `label` key: its hooks
    forward that key, never a folder. The two rules are a union, so a label only ever adds
    markers: a wrong or forged one exposes more sessions, never fewer, and nothing here deletes or
    back-dates a marker. Unreadable or half-written files are skipped."""
    root, found = Path(root), []
    with suppress(OSError):
        found.append((root / MARKER).stat().st_mtime)
    with suppress(OSError):
        for p in (root / MARKER_DIR).iterdir():
            try:
                marker = json.loads(p.read_text(encoding="utf-8"))
                folder = marker.get("cwd")
                if (isinstance(folder, str) and _related(folder, cwd)) or (
                    label is not None and marker.get("label") == label
                ):
                    found.append(p.stat().st_mtime)
            except OSError, ValueError, AttributeError:
                continue
    return found


def _marked(hook: dict) -> bool:
    """True when the vault's marker for this payload's chat is under REFRESH_S old, so the call has
    nothing to add. Read-only and cheap (no YAML, no keepfold.vault, both ~0.3 s cold): the
    vault is config.yaml's `vault:` line found by a regex, else KEEPFOLD_VAULT, as in
    `_vault_root`; a misread only means the full path runs. shortcut: a Keepfold server that
    starts within REFRESH_S after the last write misses this session's exposure until the next
    rewrite; key the marker by server start if that bites."""
    sid = hook.get("session_id")
    if not isinstance(sid, str) or not sid:
        return False
    try:
        m = VAULT_LINE.search(_config_path().read_text(encoding="utf-8"))
    except OSError, ValueError:
        m = None
    root = m[2] if m else os.environ.get("KEEPFOLD_VAULT")
    if not root:
        return False
    p = marker_path(root, hook)
    try:
        return (
            time.time() - p.stat().st_mtime < REFRESH_S
            and json.loads(p.read_text(encoding="utf-8")).get("session_id") == sid[:200]
        )
    except OSError, ValueError, AttributeError:  # missing, half-written or not a dict
        return False


def run(raw: str) -> bool:
    """Write the marker for one hook payload; True if written. Never raises: a hook must not
    fail the tool call it follows."""
    try:
        if (got := _exposing(raw)) is None:
            return False
        tool, hook = got
        root = _vault_root()
        if root is None or not root.is_dir():
            return False
        from keepfold.vault import Vault

        sid, cwd = hook.get("session_id"), hook.get("cwd")
        vault = Vault(root)
        path = marker_path(root, hook)
        vault.write_text(
            path,
            json.dumps(
                {
                    "ts": time.time(),
                    "tool_name": tool[:200],
                    "session_id": sid[:200] if isinstance(sid, str) else None,
                    **({"cwd": cwd[:500]} if path.parent.name == Path(MARKER_DIR).name else {}),
                }
            )
            + "\n",
        )
        _prune(vault)
        return True
    except Exception as e:  # noqa: BLE001  (garbage stdin, a busy lock, a secret-scan refusal)
        from keepfold import crashlog  # a hook's stderr is unseen

        crashlog.record("taint", e)
        return False


def run_remote(sid, tool: str, label_key: str | None) -> bool:
    """Write the marker a remote client's forwarded taint hook asks for (`keepfold remote-hook
    taint`); True if written. The marker is the chat's own file when `sid` is a safe session id
    and a `label_key` came with it, else the vault-wide MARKER, which exposes every session
    (the safe side). It carries the key and no `cwd`: a remote folder is not a path here, and
    marker_times matches it by key. A marker only ever adds exposure. Never raises."""
    try:
        root = _vault_root()
        if root is None or not root.is_dir():
            return False
        from keepfold.vault import Vault

        chat = isinstance(sid, str) and SID_OK.fullmatch(sid) is not None
        vault = Vault(root)
        scoped = chat and bool(label_key)
        path = Path(root) / MARKER_DIR / sid if scoped else Path(root) / MARKER
        vault.write_text(
            path,
            json.dumps(
                {
                    "ts": time.time(),
                    "tool_name": tool[:200],
                    "session_id": sid if chat else None,
                    **({"label": label_key} if scoped else {}),
                }
            )
            + "\n",
        )
        _prune(vault)
        return True
    except Exception as e:  # noqa: BLE001  (a busy lock, a secret-scan refusal, a full disk)
        from keepfold import crashlog  # a hook's stderr is unseen

        crashlog.record("taint", e)
        return False


def _prune(vault) -> None:
    """Delete the chat markers untouched for PRUNE_S, so the folder never grows."""
    with suppress(OSError):
        for p in (vault.root / MARKER_DIR).iterdir():
            if time.time() - p.stat().st_mtime > PRUNE_S:
                vault.remove(p)


def read_stdin() -> str:
    try:
        return sys.stdin.buffer.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001  (no stdin, or a text-only stream)
        return ""


BLAS_THREADS = "4"  # numpy's OpenBLAS commits ~32 MB per thread (docs/benchmarks/memory.md)


def cap_blas() -> None:
    """Every Keepfold process's entry point, before numpy loads: OpenBLAS's threads capped at
    BLAS_THREADS, unless the user set OPENBLAS_NUM_THREADS or OMP_NUM_THREADS (OpenBLAS reads
    either). Processes Keepfold starts inherit it."""
    if not (os.environ.get("OPENBLAS_NUM_THREADS") or os.environ.get("OMP_NUM_THREADS")):
        os.environ["OPENBLAS_NUM_THREADS"] = BLAS_THREADS


def main() -> None:
    """Forwards to `keepfold.entry.main`: old wheels, installers and launchers still name
    `keepfold.taint:main` (the one place the core reaches an interface)."""
    from keepfold.entry import main as _main

    _main()


def joined_team() -> bool:
    """This computer joined a team (`keepfold business join` wrote ~/.keepfold/team.json): the
    core commands the Claude Code plugin runs hand over to the team (`prime-hook` runs `business
    hook`, `mcp` without a vault serves `business bridge`), so its AI apps see one Keepfold."""
    return (kfhome.home() / "team.json").is_file()


def to_team(args: list[str]) -> int | None:
    """Run `keepfold business <args>` in this process through the `keepfold.cli` seam (the core
    never imports the business package): its exit code, or None when the package is not
    installed. In-process, not a child: Windows has no exec, so a child would sit behind this
    process's stdio for the app's whole session and pay the start-up a second time."""
    from keepfold import seams

    sub = dict(seams.plugins("keepfold.cli")).get("business")
    if sub is None:
        return None
    try:
        sub(args, prog_name="keepfold business")
    except SystemExit as e:  # typer ends every command with one
        return e.code if isinstance(e.code, int) else int(e.code is not None)
    return 0


def utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        with suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8")  # state glyphs on a cp1252 console
