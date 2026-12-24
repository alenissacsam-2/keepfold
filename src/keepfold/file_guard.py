"""`keepfold file-guard`: the plugin's opt-in PreToolUse hook for Claude Code's file tools.

The vault is plain files, so an agent with Read, Grep or Bash could open a private page, the
private browsing pages or `.keepfold/` without asking the MCP gate. With `guard.file_reads: true`
in ~/.keepfold/config.yaml (and the marker file `marker()`, which the plugin's shell tests first)
this hook denies those paths; everything else passes silently. It runs
only for the agent (Claude Code calls it), never for the user's own shell or editor.

Its first checks read no index and import no vault code, so they stay fast. A page is private
when its front matter says so, as `vault.is_private` does: `private` set to a truthy word, or a
`people/` page that does not say `private: false`.

A page under a private subject (`planner.hidden`: a concept in a private area, a mistake about
one) is denied too. That is the one check that loads the catalog, and only for a vault page the
cheap checks let through.

shortcut: a Grep on a vault folder is denied whole (it would read private pages below it), a Bash
command is judged by its text (paths it builds at run time, a wildcard or a copy by another tool
get through), and a Glob only lists names. Fails open: a config that cannot be read means no
guard, with a line in the crash log (the privacy rules that fail closed are the MCP gate's, not
this hook's).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from keepfold import taint

REASON = (
    "Keepfold guard: this path is private (a private page or subject, browse/private, .keepfold, "
    "a secret in ~/.keepfold or the app's token). "
    "Use the keepfold_* tools, which apply the privacy rules."
)
_TOOLS = {"Read", "Edit", "MultiEdit", "Write", "NotebookEdit", "Grep", "Glob"}
_SHELLS = {"Bash", "PowerShell"}
_PATH_KEYS = ("file_path", "notebook_path", "path")
_TRUTHY = {"true", "yes", "y", "on", "1"}  # vault.note.TRUTHY (a test keeps them equal)
_FRONT = re.compile(r"\A---\r?\n(.*?)\r?\n---", re.DOTALL)
_SECRET_HOME = re.compile(  # the same files named through a home shorthand
    r"(?<![\w.-])(~|\$home|\$env:userprofile|%userprofile%)/\.keepfold/(app\.json|keys|sync|team\.json)\b",
    re.IGNORECASE,
)
_MD_WORD = re.compile(r"""[^\s'"<>|;&()]+\.md\b""", re.IGNORECASE)
_TOKEN_HEADER = (
    "x-keepfold-token"  # the local app's API key: a command that sends it acts as the app
)
_HIDDEN: dict[str, set[str]] = {}  # vault root -> planner.hidden ids, for the one decision running


def marker() -> Path:
    """The hook's fast gate: the plugin's shell tests for this file before it starts Python, so a
    guard that is off costs no process. `keepfold guard on|off` keeps it and the config equal."""
    return Path.home() / ".keepfold" / "file-guard.on"


def set_marker(on: bool) -> None:
    m = marker()
    if on:
        m.parent.mkdir(parents=True, exist_ok=True)
        m.write_text("on\n", encoding="utf-8")
    else:
        m.unlink(missing_ok=True)


def enabled(cfg: dict) -> bool:
    g = cfg.get("guard")
    return isinstance(g, dict) and g.get("file_reads") is True


def _norm(p) -> str:
    return os.path.normcase(str(Path(p).expanduser().resolve()))


def _under(p: str, d: str) -> bool:
    return p == d or p.startswith(d + os.sep)


def _fields(p: Path) -> dict[str, str] | None:
    """The front matter of the page at `p` as plain strings; None when `p` is no readable page."""
    if p.suffix.lower() != ".md" or not p.is_file():
        return None
    try:
        with p.open("rb") as f:
            head = f.read(8192).decode("utf-8", "replace")
    except OSError:
        return None
    fields = {}
    if m := _FRONT.match(head):
        for line in m.group(1).splitlines():
            k, _, v = line.partition(":")
            fields.setdefault(k.strip(), v.split(" #")[0].strip().strip("'\""))
    return fields


def _hidden_subject(p: Path, root: str) -> bool:
    """The page at `p` is under a private subject: its id (front matter, else its file name) is
    one of `planner.hidden`'s, which is worked out once per decision."""
    if (fields := _fields(p)) is None:
        return False
    if root not in _HIDDEN:
        from keepfold import planner
        from keepfold.catalog import Catalog
        from keepfold.vault import Vault

        vault = Vault(Path(root))
        _HIDDEN[root] = planner.hidden(vault, Catalog.load(vault))
    return (fields.get("id") or p.stem).strip() in _HIDDEN[root]


def _private_page(p: Path, root: str) -> bool:
    """The page at `p` (inside the vault) says it is private in its front matter."""
    if (fields := _fields(p)) is None:
        return False
    flag = fields.get("private", "").casefold()
    person = "people" in Path(_norm(p)[len(root) :]).parts or fields.get("kind") == "person"
    return flag in _TRUTHY or (person and flag != "false")


def _secret_paths() -> tuple[str, ...]:
    """Files and folders of ~/.keepfold that hold a secret, so an agent must not read them: the
    app's per-launch token (app.json: whoever has it can call the local app's API), the OS-store
    fallback and recovery keys (keys/), the sync device state (sync/) and the team credentials
    (team.json). config.yaml holds settings only, so it stays readable."""
    home = Path.home() / ".keepfold"
    return tuple(_norm(home / n) for n in ("app.json", "keys", "sync", "team.json"))


def _secret(path, cwd: str, search: bool = False) -> bool:
    """`path` is one of those; a Grep (`search`) rooted at ~/.keepfold would read them all."""
    p = _norm(Path(cwd) / str(path))
    return any(_under(p, s) for s in _secret_paths()) or (
        search and p == _norm(Path.home() / ".keepfold")
    )


def protected(path, root: str, cwd: str) -> bool:
    """`path` (relative ones from `cwd`) is inside the vault `root` and is `.keepfold/`,
    `browse/private/` or a private page."""
    p = _norm(Path(cwd) / str(path))
    if not _under(p, root):
        return False
    return (
        _under(p, os.path.join(root, ".keepfold"))
        or _under(p, os.path.join(root, "browse", "private"))
        or _private_page(Path(p), root)
        or _hidden_subject(Path(p), root)
    )


def _search_covers(path, root: str, cwd: str) -> bool:
    """A Grep rooted at a vault folder would read the protected files below it."""
    p = _norm(Path(cwd) / str(path))
    return _under(p, root) and Path(p).is_dir()


def _shell_hits(command: str, root: str, cwd: str) -> bool:
    flat = os.path.normcase(command.replace("\\", "/"))
    if (
        _TOKEN_HEADER in flat
        or any(s.replace("\\", "/") in flat for s in _secret_paths())
        or _SECRET_HOME.search(flat)
    ):
        return True
    base = root.replace("\\", "/")
    for tail in ("/.keepfold", "/browse/private"):
        if base + tail in flat:
            return True
    # relative names from inside the vault
    if _under(_norm(cwd), root) and re.search(r"(?<![\w.-])(\.keepfold|browse/private)\b", flat):
        return True
    return any(protected(w, root, cwd) for w in _MD_WORD.findall(command.replace("\\", "/")))


def _guarded_root() -> str | None:
    """The vault root while the guard is on, else None (also when the settings cannot be read:
    fails open, with a line in the crash log)."""
    try:
        if "file_reads" not in taint._read_text(taint._config_path()):
            return None  # the common case (guard never set): no YAML parse
    except OSError, ValueError:  # no settings file
        return None
    cfg, err = taint._read()
    if err:
        from keepfold import crashlog

        crashlog.record("file_guard", ValueError(f"guard off, settings unreadable: {err}"))
        return None
    vault = taint._vault_root()
    return _norm(vault) if enabled(cfg) and vault is not None else None


def _hits(tool: str, args: dict, root: str, cwd: str) -> bool:
    if tool in _SHELLS:
        return _shell_hits(str(args.get("command", "")), root, cwd)
    paths = [args[k] for k in _PATH_KEYS if isinstance(args.get(k), str)]
    if any(_secret(p, cwd, tool == "Grep") for p in paths):
        return True
    if tool == "Grep":
        paths = paths or [cwd]
        if any(_search_covers(p, root, cwd) for p in paths):
            return True
    return any(protected(p, root, cwd) for p in paths)


def decide(raw: str) -> str | None:
    """The deny reason for one hook payload, or None to allow. Never raises (fails open)."""
    try:
        hook = json.loads(raw)
        tool, args = hook.get("tool_name"), hook.get("tool_input") or {}
        if tool not in _TOOLS | _SHELLS or not isinstance(args, dict):
            return None
        if (root := _guarded_root()) is None:
            return None
        _HIDDEN.clear()
        return REASON if _hits(tool, args, root, str(hook.get("cwd") or os.getcwd())) else None
    except Exception as e:  # noqa: BLE001  (garbage stdin, a bad path)
        from keepfold import crashlog

        crashlog.record("file_guard", e)
        return None


def run(raw: str) -> str:
    """The hook's stdout for `raw`: Claude Code's deny decision, or nothing."""
    if (why := decide(raw)) is None:
        return ""
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": why,
            }
        }
    )
