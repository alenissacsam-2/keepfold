"""File and text helpers every connector shares: the PATH-aware command runner, the
backed-up atomic write, the JSON config editor and the marked Keepfold block in a text file.
Every write goes through `write`, which backs the file up first."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from keepfold import atomic
from keepfold._proc import NO_WINDOW

__all__ = (
    "NAME",
    "_env",
    "_path_key",
    "_which",
    "_run",
    "backup",
    "write",
    "_read",
    "load_json",
    "json_text",
    "_servers",
    "edit_json",
    "_has",
    "_row",
    "START",
    "END",
    "_BLOCK",
    "block_text",
)


NAME = "keepfold"


def _env() -> dict:
    """This process's environment with `session.extra_path()` appended (on Windows PATH as the
    registry holds it now; on macOS and Linux the folders a Dock- or menu-launched app misses):
    an app installed after Keepfold started, such as Claude Code or Git, is found by Keepfold
    and by the commands it runs, without restarting Keepfold."""
    from keepfold import session

    env = dict(os.environ)
    path = env.get("PATH", "")
    # only the entries not on PATH yet: appending all of them would roughly double it
    seen = {_path_key(p) for p in path.split(os.pathsep)}
    for p in session.extra_path().split(os.pathsep):
        if p.strip() and _path_key(p) not in seen:
            seen.add(_path_key(p))
            path = os.pathsep.join(x for x in (path, p) if x)
    env["PATH"] = path
    return env


def _path_key(p: str) -> str:
    """One PATH entry as compared: case-insensitive on Windows, without trailing backslashes."""
    p = p.strip().rstrip("\\/")
    return p.lower() if sys.platform == "win32" else p


WHICH_TTL_S = 30.0  # how long a PATH answer stands; an app installed meanwhile shows up after it
_which_seen: dict[tuple[str, str], tuple[float, str | None]] = {}  # (cmd, PATH) -> (when, path)


def _which(cmd: str) -> str | None:  # tests replace this: never the real `claude`
    """Where `cmd` is on PATH. One walk of PATH x PATHEXT costs ~25 ms on Windows and the setup
    and connect pages ask for a dozen commands, so an answer is kept for WHICH_TTL_S; a command
    run through `_run` (an install may add one) clears them."""
    path = _env().get("PATH") or ""
    now = time.monotonic()
    seen = _which_seen.get((cmd, path))
    if seen is not None and now - seen[0] < WHICH_TTL_S:
        return seen[1]
    found = shutil.which(cmd, path=path)
    _which_seen[cmd, path] = (now, found)
    return found


def _run(args: list[str], timeout: float = 300) -> tuple[bool, str]:
    """Run a command (tests replace this); (ok, its output, trimmed)."""
    try:
        r = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            creationflags=NO_WINDOW,
            env=_env(),
        )
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    finally:
        _which_seen.clear()
    return r.returncode == 0, (r.stdout + r.stderr).strip()[-2000:]


# ---- file helpers -------------------------------------------------------------------------


def backup(path: Path) -> Path | None:
    """Copy `path` to a timestamped backup beside it; None when there is no file yet."""
    if not path.is_file():
        return None
    dest = _marker(path, "bak")
    shutil.copy2(path, dest)
    return dest


def _marker(path: Path, ext: str) -> Path:
    """A free `<path>.keepfold-<stamp>[-n].<ext>` beside `path`."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest, n = path.with_name(f"{path.name}.keepfold-{stamp}.{ext}"), 1
    while dest.exists():  # two writes in one second
        dest, n = path.with_name(f"{path.name}.keepfold-{stamp}-{n}.{ext}"), n + 1
    return dest


def write(path: Path, text: str) -> Path | None:
    """Back up, then replace `path` atomically (atomic.replace: a temp file beside it, then
    os.replace; a PermissionError is retried, the last one raised). Returns the backup (None:
    there was no file: an empty `.keepfold-<stamp>.new` marker beside it tells Undo to delete
    the file Keepfold created)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    bak = backup(path)
    atomic.replace(path, text)
    if bak is None:
        _marker(path, "new").write_bytes(b"")
    return bak


def _read(path: Path) -> str | None:
    # utf-8-sig: Notepad and PowerShell 5.1 save with a BOM
    return path.read_text(encoding="utf-8-sig") if path.is_file() else None


def load_json(path: Path) -> dict:
    """The file as a dict ({} when missing or empty); ValueError when it is not a JSON object
    (comments included: Keepfold never rewrites what it cannot read whole)."""
    old = _read(path)
    if not old or not old.strip():
        return {}
    try:
        data = json.loads(old)
    except ValueError as e:
        raise ValueError(
            f"{path} is not plain JSON ({e.args[0][:80]}); Keepfold left it "
            "untouched. Fix it, or add the entry by hand."
        ) from None
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object; Keepfold left it untouched.")
    return data


def json_text(data: dict) -> str:
    """`data` as a JSON config file's text: two-space indent, non-ASCII kept, a final newline."""
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def _servers(data: dict, key: str, path: Path) -> dict:
    """The servers object at `key`, a dotted path ("mcp.servers" is data["mcp"]["servers"]);
    {} when it is missing."""
    for part in key.split("."):
        data = data.get(part, {})
        if not isinstance(data, dict):
            raise ValueError(f'{path}: "{key}" is not an object; Keepfold left it untouched.')
    return data


def _put(data: dict, key: str, servers: dict) -> None:
    """Set the object at the dotted `key`, making the levels above it."""
    *parents, last = key.split(".")
    for part in parents:
        data = data.setdefault(part, {})
    data[last] = servers


def edit_json(path: Path, key: str, entry: dict | None, dry_run: bool = False) -> str:
    """Set (entry) or drop (None) `<key>.keepfold` in `path`, keeping every other key. Returns
    "add", "update", "remove" or "none" (nothing to do)."""
    data = load_json(path)
    servers = _servers(data, key, path)
    if entry is None:
        if NAME not in servers:
            return "none"
        change = "remove"
        if not dry_run:
            del servers[NAME]
    else:
        if servers.get(NAME) == entry:
            return "none"
        change = "update" if NAME in servers else "add"
        if not dry_run:
            servers[NAME] = entry
    if not dry_run:
        _put(data, key, servers)
        write(path, json_text(data))
    return change


def _has(path: Path, key: str) -> bool:
    try:
        return NAME in _servers(load_json(path), key, path)
    except OSError, ValueError:
        return False


def _row(path: Path, change: str, detail: str = "") -> dict:
    return {"file": str(path), "change": change, "detail": detail}


START = "<!-- keepfold:start (added by the Keepfold app; it removes this block) -->"
END = "<!-- keepfold:end -->"
_BLOCK = re.compile(r"\n*" + re.escape(START) + r".*?" + re.escape(END) + r"\n?", re.DOTALL)


def block_text(path: Path, block: str | None, head: str = "") -> str | None:
    """`path`'s text with the marked Keepfold block set to `block` (None: taken out), or None
    when it would not change. A file with no other text gets `head` (front matter) above the
    block, and is "" again once only that head is left. ValueError, the file untouched, when
    it is not UTF-8 or its markers do not pair up."""
    try:
        old = _read(path) or ""
    except UnicodeDecodeError:
        raise ValueError(f"{path} is not UTF-8 text; Keepfold left it untouched.") from None
    if old.count(START) != old.count(END):
        raise ValueError(
            f"{path}: the Keepfold block's markers do not pair up; Keepfold left it "
            "untouched. Fix or remove the block by hand."
        )
    rest = _BLOCK.sub("\n", old).strip("\n")
    if head and rest == head.strip("\n"):
        rest = ""
    if block is not None and not rest:
        rest = head.strip("\n")
    rest = rest + "\n" if rest else ""
    new = rest + ("\n" if rest else "") + f"{START}\n{block}{END}\n" if block is not None else rest
    if new == old:
        return None
    crlf = path.is_file() and b"\r\n" in path.read_bytes()
    return new.replace("\n", "\r\n") if crlf else new  # a Windows file keeps its line ends
