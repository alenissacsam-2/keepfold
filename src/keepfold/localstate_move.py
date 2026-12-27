"""The mover of this computer's own state, the other half of `keepfold.localstate`: it takes a
vault's five device stores out of `<vault>/.keepfold/` into
~/.keepfold/local-state/<vault_id>-<hash>/ and flips the pointer, so a synced vault no longer
uploads them. `ensure` is the one entry; `recover` finishes or rolls back a move that crashed.

The move is a state machine; every step leaves a consistent state. A crash after a step leaves:

    M0 preconditions        nothing changed
    M1 older-process check  nothing changed (a refusal says why in the pointer)
    M2 job locks            nothing changed (lock files with the usual stale rules)
    M3 pointer `migrating`  `recover` rolls back: the originals were never touched
    M4 brain `compact`      as M3
    M5 no file held         as M3
    M6a `moved.json`        as M3 (`recover` deletes the destination files it lists)
    M6b SQLite copies       as M3 (the backup API into a temp name, checked, then os.replace)
    M6c JSONL copies        as M3 (copied under the vault lock, fingerprints of the originals)
    M7 pointer `local`      `recover` deletes the originals whose fingerprint still matches
    M8 deletes              as M7: what a sync client or scanner holds stays in `moved.json`

Until M7 the originals are untouched, so a crash rolls back; after it the copies are the stores.
Nothing is ever put at an old path: a dummy there would be healed into a second, empty database
(`quarantine.heal`). `_STEP` is the test seam that crashes the process at a step.

"Older process" is a capability test (`ls`), never a version comparison: app.json, the brain's
`compact` answer and the announce registry (~/.keepfold/local-state/live/<pid>.json) say who
reads the pointer. What no source names but writes the old path later is merged at the next
start (`_merge_old`). Every wait here is bounded, and a refusal leaves the stores in the vault,
which is always safe. Nothing is killed."""

from __future__ import annotations

import atexit
import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import closing, suppress
from dataclasses import dataclass, field
from pathlib import Path

from keepfold import atomic, localstate, pids

__all__ = [
    "announce",
    "auto",
    "ensure",
    "holders",
    "needed",
    "recover",
]

log = logging.getLogger(__name__)

COMPACT_S = 5.0  # the brain's answer to `compact`
WAIT_HOLDERS_S = 3.0  # how long files may stay open elsewhere; the gap of the two process scans
JOB_LOCK_S = 3.0  # each job lock (browse, chat import)
VAULT_LOCK_S = 5.0  # the vault lock the JSONL copies and the flip run under
RETRY_S = 3600.0  # a refused move is not tried again within this, except by `keepfold migrate`
POLL_S = 0.2
BORN_TOL_S = 2.0  # a registry entry's `born` against the live process's start time

DBS = ("browse/store.db", "chat-import.sqlite", "night.sqlite")  # below `.keepfold/`
RECALL = "recall-log.jsonl"
CHATS = "browse/chat"
MOVED = "moved.json"
# programs that open files only to sync or scan them: reported, never a reason to stay
READ_ONLY = frozenset(
    {"onedrive", "dropbox", "googledrivefs", "msmpeng", "searchprotocolhost", "searchindexer"}
)
_KEEPFOLD = re.compile(r"(^|[\s/\\])keepfold(\.exe)?(\s|$)|-m\s+keepfold\b", re.IGNORECASE)
_SAYS = {
    "adopted": "This vault's data on this computer now has a folder of its own.",
    "fresh": "This copy of a vault starts with a folder of its own for this computer's data.",
    "renamed": "This computer's data for the vault followed it to its new place.",
}
_announced = False


def _STEP(name: str) -> None:  # noqa: N802  (a test seam)
    """Called at each step boundary; a test makes the process die there (os._exit), so the OS
    drops its locks as a crash does."""
    if os.environ.get("KEEPFOLD_TEST_CRASH_AT") == name:
        os._exit(9)


class _Wait(Exception):
    """The move or merge must wait for a later start: why, and the pids in the way."""

    def __init__(self, why: str, found=()):
        super().__init__(why)
        self.why, self.pids = why, sorted(found)


def _res(state: str, message: str = "", pids_: list[int] | None = None) -> dict:
    return {"state": state, "message": message, "pids": list(pids_ or [])}


# ---- places -------------------------------------------------------------------------------------


def _old(root) -> Path:
    return Path(root) / ".keepfold"


def _lock_path(root) -> Path:
    p = localstate.ptr_path(root)
    return p.with_name(f"{p.stem}.move.lock")


def _live_dir() -> Path:
    return localstate.base() / "live"


def _family(base: Path, rel: str) -> list[Path]:
    """The files of one store below `base`: a SQLite database with its sidecars, else the file."""
    return (
        [base / rel, *(base / f"{rel}{x}" for x in ("-wal", "-shm"))]
        if rel in DBS
        else [base / rel]
    )


def _rels(base: Path) -> list[str]:
    """The stores that exist below `base` (a `.keepfold` or a local-state folder), by the path
    of their main file: the databases, the recall log, then the local chats."""
    out = [r for r in (*DBS, RECALL) if (base / r).is_file()]
    if (chats := base / CHATS).is_dir():
        out += sorted(f"{CHATS}/{p.name}" for p in chats.glob("*.jsonl") if p.is_file())
    return out


def _files(base: Path, rels: list[str]) -> list[Path]:
    return [p for r in rels for p in _family(base, r) if p.exists()]


def _unlink(p: Path) -> bool:
    """Delete `p`; False when it stays (a sync client or scanner holds it). These are this
    device's own stores, not vault pages: no vault lock or journal, as `cachedir._move` does."""
    try:
        p.unlink(missing_ok=True)
    except OSError:
        return False
    return True


def _print(p: Path) -> list[int]:
    st = p.stat()
    return [st.st_size, st.st_mtime_ns]


def _read_moved(dirp: Path) -> dict:
    with suppress(OSError, ValueError):
        parsed = json.loads((dirp / MOVED).read_text(encoding="utf-8"))
        if isinstance(parsed, dict):
            return parsed
    return {}


def _write_moved(dirp: Path, gen, rels: list[str], files: dict) -> None:
    atomic.replace(dirp / MOVED, json.dumps({"gen": gen, "rels": rels, "files": files}))


def _owner(dirp: Path, root, vid: str) -> None:
    dirp.mkdir(parents=True, exist_ok=True)
    body = {"v": 1, "root": os.path.realpath(root), "vault_id": vid}
    atomic.replace(dirp / "owner.json", json.dumps(body, indent=1))


def _vid(root) -> str | None:
    from keepfold import vault_format

    return vault_format.state(Path(root)).stamp.get("vault_id") or None


def _valid_dir(root, vid: str, ptr: dict | None) -> str | None:
    """The pointer's folder name when it says `local` and that folder's owner.json is this
    vault (its id and its path)."""
    if not ptr or ptr.get("loc") != "local" or not (name := localstate._dir_name(ptr)):
        return None
    o = localstate._owner(localstate.base() / name)
    ok = o.get("vault_id") == vid and isinstance(o.get("root"), str)
    return name if ok and localstate._norm(o["root"]) == localstate._norm(root) else None


# ---- who else is running ------------------------------------------------------------------------


def _version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("keepfold")
    except PackageNotFoundError:
        return "unknown"


def _live_entries() -> dict[int, Path]:
    """pid -> registry file of every announced process that is alive and is the one that wrote it
    (the same pid with another start time is a reused one)."""
    from keepfold.vault import lockfile

    out = {}
    for f in _live_dir().glob("*.json"):
        try:
            e = json.loads(f.read_text(encoding="utf-8"))
            pid, born = int(e["pid"]), float(e.get("born") or 0)
        except OSError, ValueError, KeyError, TypeError:
            continue
        now = lockfile._born(pid)
        if pids.alive(pid) and (not born or not now or abs(now - born) < BORN_TOL_S):
            out[pid] = f
    return out


def _prune() -> None:
    """Delete the registry files of processes that are gone or were reused."""
    live = set(_live_entries().values())
    for f in _live_dir().glob("*.json"):
        if f not in live and f.stem != str(os.getpid()):
            _unlink(f)


def announce(*, background: bool = False) -> None:
    """Write ~/.keepfold/local-state/live/<pid>.json ({pid, born, v, ls}) so a mover knows this
    process reads the pointer; remove it at exit and prune dead ones. Once per process. Never
    raises. `background`: on a thread (the start of an MCP proxy or brain does not wait for the
    vault import `born` needs); the folder is chosen here, on the caller's thread."""
    global _announced
    if _announced:
        return
    _announced = True
    live = _live_dir()
    if background:
        threading.Thread(target=_write_entry, args=(live,), daemon=True, name="announce").start()
    else:
        _write_entry(live)


def _write_entry(live: Path) -> None:
    try:
        from keepfold.vault import lockfile

        pid = os.getpid()
        me = live / f"{pid}.json"
        live.mkdir(parents=True, exist_ok=True)
        entry = {
            "pid": pid,
            "born": lockfile._born(pid),
            "v": _version(),
            "ls": localstate.PROTOCOL,
        }
        atomic.replace(me, json.dumps(entry), fsync=False)
        atexit.register(_unlink, me)
        _prune()
    except Exception:  # noqa: BLE001  (a start-up convenience: it must never stop a process)
        log.debug("announce failed", exc_info=True)


def _older_app() -> int | None:
    """The pid of a running Keepfold app that does not read the pointer (app.json holds a live
    pid and no `ls`, and the app answers with its token: a reused pid or a stale file is not
    an app), else None."""
    try:
        a = json.loads((Path.home() / ".keepfold" / "app.json").read_text(encoding="utf-8"))
        pid = a["pid"]
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        return None
    if isinstance(pid, int) and pid != os.getpid() and "ls" not in a and pids.alive(pid):
        from keepfold.app.server import lifecycle

        return pid if lifecycle.running_url() else None
    return None


def _brain_blocks(root) -> tuple[int, str] | None:
    """(pid, version) of this vault's brain when it is another process that does not answer
    `compact` with `ls` (an older Keepfold, or one that does not answer at all), else None. The
    request is also what makes a new brain let go of the files it holds."""
    from keepfold import brain_client
    from keepfold import brain_proto as proto

    with suppress(OSError, ValueError, TypeError, AttributeError):
        found = json.loads(proto.paths(proto.vault_key(root)).json.read_text(encoding="utf-8"))
        if found.get("pid") == os.getpid():  # this process is the brain: it is new code
            return None
    if (c := brain_client.connect(Path(root))) is None:
        return None
    with c:
        ping = c.request({"op": "ping"}) or {}
        pid = ping.get("pid")
        if pid == os.getpid():
            return None
        answer = c.request({"op": "compact"}, COMPACT_S)
    if answer and answer.get("ok") and answer.get("ls") is not None:
        return None
    return (pid if isinstance(pid, int) else 0), str(ping.get("app") or "unknown")


def _name(text: str) -> str:
    """The program of a process-list entry: an image name as it is, else a command line's first
    word's file name."""
    return (
        text
        if sys.platform == "win32"
        else Path(text.split(None, 1)[0] if text.strip() else "").name
    )


def _readonly(name: str) -> bool:
    return Path(name.casefold()).stem in READ_ONLY


def _chain(by_pid: dict, pid: int, limit: int = 10) -> list[int]:
    """`pid`'s ancestors, nearest first (the list is a snapshot: a loop or a gap ends it)."""
    out = []
    while (up := by_pid.get(pid, (0, ""))[0]) and up not in out and len(out) < limit:
        out.append(up)
        pid = up
    return out


def _looks_like_keepfold(by_pid: dict, pid: int) -> bool:
    """Windows: an image name starting with `keepfold` (the uv tool shim, the app, the receiver),
    or a python that one of those started within three levels (the shim's child, the proxy's
    in-process child). Elsewhere: a command line holding `keepfold` as a word or `-m keepfold`."""
    text = by_pid[pid][1]
    if sys.platform != "win32":
        return bool(_KEEPFOLD.search(text))
    low = _name(text).casefold()
    if low.startswith("keepfold"):
        return True
    return low.startswith("python") and any(
        _name(by_pid[a][1]).casefold().startswith("keepfold")
        for a in _chain(by_pid, pid, 3)
        if a in by_pid
    )


def _keepfold_pids(rows: list[tuple[int, int, str]]) -> dict[int, str]:
    """pid -> program of the Keepfold-looking processes in `rows` that are not this process, an
    ancestor of it, announced, or the shell of an announced one (the `keepfold.exe` that runs a
    Python child)."""
    by_pid = {p: (pp, t) for p, pp, t in rows}
    me = os.getpid()
    covered = {me, *_chain(by_pid, me)}
    for pid in _live_entries():
        covered |= {pid, *_chain(by_pid, pid, 3)}
    return {
        pid: _name(by_pid[pid][1])
        for pid in by_pid
        if pid not in covered and _looks_like_keepfold(by_pid, pid)
    }


def _unannounced() -> dict[int, str]:
    """Keepfold processes that are not announced and were there in two scans WAIT_HOLDERS_S
    apart (a hook comes and goes within seconds). Raises OSError when the list cannot be read."""
    first = _keepfold_pids(pids.snapshot())
    if not first:
        return {}
    time.sleep(WAIT_HOLDERS_S)
    return {p: n for p, n in _keepfold_pids(pids.snapshot()).items() if p in first}


def _older_process(root) -> None:
    """Raise _Wait while an older Keepfold (one that does not read the pointer) is running:
    app.json, the brain's `compact` answer, then the process scan."""
    if (pid := _older_app()) is not None:
        raise _Wait(f"an older Keepfold app is running (pid {pid})", [pid])
    if (b := _brain_blocks(root)) is not None:
        raise _Wait(f"an older Keepfold is running (pid {b[0]}, version {b[1]})", [b[0]])
    try:
        loose = _unannounced()
    except OSError, subprocess.SubprocessError:
        raise _Wait(
            "Keepfold could not list the running programs to see whether an older one is open"
        ) from None
    if loose:
        who = ", ".join(f"{n} (pid {p})" for p, n in sorted(loose.items()))
        raise _Wait(f"a Keepfold that does not announce itself is running: {who}", loose)


# ---- holders: which programs have a file open ---------------------------------------------------


def holders(paths) -> list[tuple[int, str]]:
    """(pid, program) of every process that has one of `paths` open. Windows: Restart Manager;
    Linux: /proc/<pid>/fd; macOS: lsof. Raises OSError when it cannot be read (the caller
    then stays in the vault). Read-only holders are returned too; `_readonly` tells them."""
    files = [os.path.realpath(p) for p in paths]
    if not files:
        return []
    if sys.platform == "win32":
        got = _holders_rm(files)
    elif sys.platform.startswith("linux"):
        got = _holders_proc(files)
    else:
        got = _holders_lsof(files)
    names = {}
    with suppress(OSError, subprocess.SubprocessError):  # an image name beats a window title
        names = {p: _name(t) for p, _, t in pids.snapshot()}
    return [(pid, names.get(pid) or name) for pid, name in got]


def _holders_rm(files: list[str]) -> list[tuple[int, str]]:
    """The Restart Manager (rstrtmgr.dll): RmStartSession, RmRegisterResources, RmGetList (called
    once for the size, then for the list), RmEndSession. Prototypes as Microsoft documents them."""
    import ctypes
    from ctypes import wintypes as w

    more_data = 234  # ERROR_MORE_DATA

    class Unique(ctypes.Structure):  # RM_UNIQUE_PROCESS
        _fields_ = [("dwProcessId", w.DWORD), ("ProcessStartTime", w.FILETIME)]

    class Info(ctypes.Structure):  # RM_PROCESS_INFO
        _fields_ = [
            ("Process", Unique),
            ("strAppName", w.WCHAR * 256),  # CCH_RM_MAX_APP_NAME + 1
            ("strServiceShortName", w.WCHAR * 64),  # CCH_RM_MAX_SVC_NAME + 1
            ("ApplicationType", ctypes.c_int),  # RM_APP_TYPE
            ("AppStatus", w.ULONG),
            ("TSSessionId", w.DWORD),
            ("bRestartable", w.BOOL),
        ]

    rm = ctypes.WinDLL("rstrtmgr", use_last_error=True)
    rm.RmStartSession.argtypes = (ctypes.POINTER(w.DWORD), w.DWORD, w.LPWSTR)
    rm.RmRegisterResources.argtypes = (
        w.DWORD,
        w.UINT,
        ctypes.POINTER(w.LPCWSTR),
        w.UINT,
        ctypes.c_void_p,
        w.UINT,
        ctypes.c_void_p,
    )
    rm.RmGetList.argtypes = (
        w.DWORD,
        ctypes.POINTER(w.UINT),
        ctypes.POINTER(w.UINT),
        ctypes.POINTER(Info),
        ctypes.POINTER(w.DWORD),
    )
    rm.RmEndSession.argtypes = (w.DWORD,)
    for fn in (rm.RmStartSession, rm.RmRegisterResources, rm.RmGetList, rm.RmEndSession):
        fn.restype = w.DWORD
    session, key = w.DWORD(), ctypes.create_unicode_buffer(33)  # CCH_RM_SESSION_KEY + 1
    if rm.RmStartSession(ctypes.byref(session), 0, key):
        raise OSError("Restart Manager did not start")
    try:
        names = (w.LPCWSTR * len(files))(*files)
        if rm.RmRegisterResources(session, len(files), names, 0, None, 0, None):
            raise OSError("Restart Manager did not take the file list")
        need, have, reasons = w.UINT(0), w.UINT(0), w.DWORD(0)
        err = rm.RmGetList(
            session, ctypes.byref(need), ctypes.byref(have), None, ctypes.byref(reasons)
        )
        for _ in range(4):  # the list can grow between the two calls
            if err == 0 and not need.value:
                return []
            if err not in (0, more_data):
                raise OSError("Restart Manager could not list the holders")
            procs = (Info * (need.value + 1))()
            have = w.UINT(len(procs))
            err = rm.RmGetList(
                session, ctypes.byref(need), ctypes.byref(have), procs, ctypes.byref(reasons)
            )
            if err == 0:
                return [(p.Process.dwProcessId, p.strAppName) for p in procs[: have.value]]
        raise OSError("Restart Manager could not list the holders")
    finally:
        rm.RmEndSession(session)


def _holders_proc(files: list[str]) -> list[tuple[int, str]]:
    """Linux: every /proc/<pid>/fd link that points at one of `files` (other users' processes
    cannot be read, and are skipped)."""
    want, out = set(files), []
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if any(os.readlink(fd) in want for fd in proc.glob("fd/*")):
                out.append((int(proc.name), (proc / "comm").read_text().strip()))
        except OSError:
            continue
    return out


def _holders_lsof(files: list[str]) -> list[tuple[int, str]]:
    """macOS: `lsof -Fpc -- files` (exit 1: none)."""
    from keepfold._proc import NO_WINDOW

    r = subprocess.run(
        ["lsof", "-Fpc", "--", *files],
        capture_output=True,
        text=True,
        timeout=10,
        creationflags=NO_WINDOW,
    )
    if r.returncode not in (0, 1):
        raise OSError("lsof failed")
    out, pid = [], None
    for line in r.stdout.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("c") and pid is not None:
            out.append((pid, line[1:]))
    return out


def _wait_free(root, rels: list[str]) -> None:
    """Return once no program but a read-only one has the old files open (waiting up to
    WAIT_HOLDERS_S); else raise _Wait naming the file and the program."""
    old = _old(root)
    files = _files(old, rels)
    end = time.monotonic() + WAIT_HOLDERS_S
    while True:
        try:
            busy = [(p, n) for p, n in holders(files) if not _readonly(n)]
        except OSError:
            raise _Wait(
                "Keepfold could not check which programs have this computer's data open, so it "
                "stays in the vault for now"
            ) from None
        if not busy:
            return
        if time.monotonic() >= end:
            raise _open_elsewhere(old, files, busy)
        time.sleep(POLL_S)


def _open_elsewhere(old: Path, files: list[Path], busy: list[tuple[int, str]]) -> _Wait:
    """The refusal naming the first open file (holders cannot say which file, so each file is
    asked) and the program."""
    for f in files:
        with suppress(OSError):
            if one := [(p, n) for p, n in holders([f]) if not _readonly(n)]:
                busy, where = one, f.relative_to(old).as_posix()
                break
    else:
        where = "a data file"
    pid, name = busy[0]
    return _Wait(
        f"Keepfold left this computer's data in the vault: {where} is open in {name} "
        f"(pid {pid}). Close it and Keepfold tries again at the next start",
        {p for p, _ in busy},
    )


def _offline(files: list[Path]) -> list[str]:
    """Names of the files that are cloud placeholders not on this PC (reading one downloads it
    or fails offline, and would stall the vault lock); [] where that cannot be told."""
    from keepfold import sync_copies

    if not sync_copies.can_check_attributes():
        return []
    return [f.name for f in files if sync_copies.attributes(f) & sync_copies.OFFLINE_ATTRS]


def _preflight(root, rels: list[str]) -> None:
    """M1: raise _Wait while an older Keepfold runs or a store is an online-only placeholder."""
    _older_process(root)
    if off := _offline(_files(_old(root), rels)):
        raise _Wait(f"online-only files (download them first): {', '.join(off)}")


def _hold_jobs(stack: contextlib.ExitStack, root):
    """M2: the browse and chat-import job locks, held until `stack` closes; the vault they
    belong to. Raises _Wait when a job holds one."""
    from keepfold.browse.sites import browse_lock
    from keepfold.chat_import import transcripts
    from keepfold.vault import Vault, VaultError

    vault = Vault(root)
    try:
        stack.enter_context(vault.job_lock(browse_lock.LOCK, JOB_LOCK_S, browse_lock.BUSY))
        stack.enter_context(vault.job_lock(transcripts.LOCK, JOB_LOCK_S, "a chat import runs"))
    except VaultError:
        raise _Wait("browsing or a chat import is being processed") from None
    return vault


# ---- the copies ----------------------------------------------------------------------------------


def _tmp(dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    return dest.with_name(f".{dest.name}.{secrets.token_hex(4)}.tmp")


def _counts(con: sqlite3.Connection) -> dict[str, int]:
    names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    return {
        n: con.execute(f'SELECT count(*) FROM "{n}"').fetchone()[0]
        for n in names
        if not n.startswith("sqlite_")
    }


def _harden(con: sqlite3.Connection) -> sqlite3.Connection:
    """A store that may have come with a synced vault is data: no view, trigger or default of
    its schema runs a function that is not innocuous, and (where the module has it) no write to
    the schema's own tables."""
    con.execute("PRAGMA trusted_schema=OFF")
    if hasattr(con, "setconfig"):
        with suppress(sqlite3.Error):
            con.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
    return con


def _copy_db(src: Path, dest: Path) -> None:
    """One SQLite store: checkpointed, copied with the backup API to a temp name (the WAL is
    in it), the copy checked (quick_check, every table's row count equal), then os.replace."""
    tmp = _tmp(dest)
    try:
        with (
            closing(_harden(sqlite3.connect(src, timeout=5))) as a,
            closing(sqlite3.connect(tmp)) as b,
        ):
            with suppress(sqlite3.OperationalError):
                a.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            a.backup(b)
            if b.execute("PRAGMA quick_check").fetchone()[0] != "ok" or _counts(a) != _counts(b):
                raise sqlite3.DatabaseError("the copy does not match the original")
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _copy_file(src: Path, dest: Path) -> None:
    """One JSONL file: copied to a temp name, compared by sha256, then os.replace."""
    tmp = _tmp(dest)
    try:
        shutil.copyfile(src, tmp)
        if _sha(tmp) != _sha(src):
            raise OSError("the copy does not match the original")
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def _copy_store(src: Path, dest: Path, rel: str) -> None:
    (_copy_db if rel in DBS else _copy_file)(src / rel, dest / rel)


def _wal_pending(base: Path, rel: str) -> bool:
    """Whether a database has commits in its `-wal` that the main file (and so its fingerprint)
    does not show: a late writer's, or a dead process's. Raises OSError when it cannot tell."""
    wal = base / f"{rel}-wal"
    return rel in DBS and wal.is_file() and wal.stat().st_size > 0


def _delete_listed(old: Path, files: dict) -> dict:
    """Delete the originals `files` (rel -> [size, mtime_ns]) whose fingerprint still matches
    (one that changed after its copy is kept for the next merge), a database's sidecars with it.
    Returns what could not be deleted (a sync client or scanner holds it): finished later."""
    left = {}
    for rel, fp in files.items():
        main = old / rel
        if main.exists():
            try:
                same = _print(main) == fp and not _wal_pending(old, rel)
            except OSError:
                left[rel] = fp
                continue
            if not same:
                log.warning("local-state: %s changed after it was copied; left for the merge", rel)
                continue
            if not _unlink(main):
                left[rel] = fp
                continue
        if not all(_unlink(p) for p in _family(old, rel)[1:]):  # the sidecars
            left[rel] = fp
        _STEP(f"M8:{rel}")
    with suppress(OSError):
        (old / CHATS).rmdir()  # only when empty
    return left


def _finish(root, dirp: Path) -> None:
    """M8: delete what `moved.json` lists, then `moved.json` once nothing is left."""
    moved = _read_moved(dirp)
    left = _delete_listed(_old(root), moved.get("files") or {})
    if left:
        _write_moved(dirp, moved.get("gen"), moved.get("rels") or [], left)
    else:
        _unlink(dirp / MOVED)


def _tidy(dirp: Path) -> None:
    """Remove a folder that holds nothing but its owner.json (a rolled-back move's)."""
    names = {p.name for p in dirp.iterdir()} if dirp.is_dir() else set()
    if names <= {"owner.json", "browse"}:
        for p in (dirp / "browse" / "chat", dirp / "browse", dirp / "owner.json", dirp):
            with suppress(OSError):  # one at a time: a missing folder must not stop the rest
                p.unlink() if p.name == "owner.json" else p.rmdir()


def _rollback(root, dirp: Path | None, why: str | None, *, tried: bool = True) -> None:
    """The move never happened: delete the temp files and every destination file `moved.json`
    lists, `moved.json`, then point back at the vault. The originals were never changed."""
    if dirp is not None and dirp.is_dir():
        for rel in _read_moved(dirp).get("rels") or []:
            for p in _family(dirp, rel):
                _unlink(p)
        for tmp in [
            *dirp.glob(".*.tmp"),
            *dirp.glob("browse/.*.tmp"),
            *dirp.glob("browse/chat/.*.tmp"),
        ]:
            _unlink(tmp)
        _unlink(dirp / MOVED)
        _tidy(dirp)
    localstate.write_ptr(root, loc="vault", why=why, tried=time.time() if tried else None)


def _recover_locked(root) -> None:
    ptr = localstate.read_ptr(root)
    loc = ptr.get("loc") if ptr else None
    name = localstate._dir_name(ptr)
    dirp = localstate.base() / name if name else None
    if loc == "migrating":
        why = "a move of this computer's data stopped half-way; the vault's copy is intact"
        _rollback(root, dirp, why, tried=False)
    elif loc == "local" and dirp is not None and (dirp / MOVED).is_file():
        _finish(root, dirp)


def recover(root) -> None:
    """Finish or roll back a move that crashed (the pointer says `migrating` with a dead mover,
    or `local` with deletes left in moved.json). Does nothing while another process holds the
    move lock: that one is alive. Every step is idempotent."""
    from keepfold import brain_host

    fd = brain_host._lock(_lock_path(root))
    if fd is None:
        return
    try:
        _recover_locked(root)
    finally:
        os.close(fd)


# ---- the move (M0-M8) ---------------------------------------------------------------------------


def _refuse(root, why: str, found=()) -> dict:
    """A refused move: the stores stay in the vault and the pointer says why, and when (a
    refusal is not retried within RETRY_S, except by `keepfold migrate`)."""
    localstate.write_ptr(root, loc="vault", why=why, tried=time.time())
    return _res("refused", why, list(found))


@dataclass
class _Move:
    """One move in progress: the vault, its folder here and the stores to copy."""

    root: Path
    vault: object
    vid: str
    dirp: Path
    rels: list[str]
    say: Callable[[str], None]
    ptr: dict = field(default_factory=dict)


def _move(root, vid: str, name: str, say) -> dict:
    """M0-M8 for a vault with stores at the old path and no valid pointer. Holds the move lock."""
    dirp, rels = localstate.base() / name, _rels(_old(root))
    if _rels(dirp) or (dirp / MOVED).exists():  # M0
        return _res("refused", "device data found in both places; run `keepfold doctor`")
    say("Checking for older Keepfold programs")
    try:
        _preflight(root, rels)  # M1
        with contextlib.ExitStack() as stack:
            return _run(_Move(root, _hold_jobs(stack, root), vid, dirp, rels, say))  # M2
    except _Wait as w:
        return _refuse(root, w.why, w.pids)


def _run(m: _Move) -> dict:
    """M3 to M8 with the job locks held: any failure before the flip rolls back."""
    from keepfold.vault import VaultError

    m.ptr = localstate.write_ptr(m.root, loc="migrating", dir=m.dirp.name, mover_pid=os.getpid())
    _STEP("M3")
    try:
        _copy_out(m)
    except _Wait as w:
        why, found = w.why, w.pids
    except VaultError as e:
        why, found = ("the vault is busy" if e.code == "vault_locked" else str(e)), []
    except Exception as e:  # noqa: BLE001  (any other: a pointer left `migrating` stalls every connect)
        log.warning("local-state: the move failed (%s); rolled back", type(e).__name__)
        why, found = f"a store could not be copied ({type(e).__name__})", []
    else:
        _finish(m.root, m.dirp)  # M8
        return _res("migrated", "Keepfold moved this computer's own data out of the vault folder.")
    _rollback(m.root, m.dirp, why)
    return _res("refused", why, found)


def _copy_out(m: _Move) -> None:
    """M4 to M7: the copies and the flip."""
    old = _old(m.root)
    if b := _brain_blocks(m.root):  # M4 (the brain lets go of what it holds)
        raise _Wait(f"an older Keepfold is running (pid {b[0]}, version {b[1]})", [b[0]])
    _STEP("M4")
    _wait_free(m.root, m.rels)  # M5
    _STEP("M5")
    m.say("Copying this computer's data")
    _owner(m.dirp, m.root, m.vid)  # M6a
    _write_moved(m.dirp, m.ptr["gen"], m.rels, {})
    _STEP("M6a")
    for rel in (r for r in m.rels if r in DBS):  # M6b
        _copy_store(old, m.dirp, rel)
        _STEP(f"M6b:{rel}")
    with m.vault.lock(VAULT_LOCK_S):  # M6c, M7
        for rel in (r for r in m.rels if r not in DBS):
            _copy_store(old, m.dirp, rel)
        _write_moved(m.dirp, m.ptr["gen"], m.rels, {r: _print(old / r) for r in m.rels})
        _STEP("M6c")
        localstate.write_ptr(m.root, loc="local", dir=m.dirp.name)
    _STEP("M7")


# ---- merge: what an older Keepfold wrote into the old path after the move -----------------------


def _lines(p: Path) -> list[str]:
    return atomic.read_text(p).splitlines() if p.is_file() else []


def _ts(line: str) -> str:
    with suppress(ValueError, AttributeError):
        return str(json.loads(line).get("ts") or "")
    return ""


def _merge_recall(vault, src: Path, dest: Path) -> None:
    """Old and local lines by `ts` (stable, a line both have once), the newest `recall_log.CAP`
    kept: merging the same file again changes nothing."""
    from keepfold import recall_log

    with vault.lock():
        lines = sorted(dict.fromkeys([*_lines(src), *_lines(dest)]), key=_ts)
        atomic.replace(dest, "".join(f"{line}\n" for line in recall_log._cap(lines)))


def _merge_chat(vault, src: Path, dest: Path) -> None:
    """The longer of the two copies stays (each save rewrites the whole chat); a tie: the newer."""
    with vault.lock():
        a, b = len(_lines(src)), len(_lines(dest))
        if a > b or (a == b and src.stat().st_mtime_ns > dest.stat().st_mtime_ns):
            _copy_file(src, dest)


def _forgotten(data) -> bool:
    try:
        d = json.loads(data)
    except TypeError, ValueError:
        return False
    return isinstance(d, dict) and d.get("adopted") == "forgotten"


def _merge_chat_import(vault, src: Path) -> None:
    """Per transcript key: a forgotten mark always wins, else the later read (larger mtime_ns)."""
    from keepfold.chat_import.transcripts import State

    with closing(_harden(sqlite3.connect(src, timeout=10))) as old:
        rows = old.execute("SELECT key, mtime_ns, size, data FROM files").fetchall()
    with closing(State(vault)) as st, st.db:
        for key, mtime, size, data in rows:
            cur = st.db.execute("SELECT mtime_ns, data FROM files WHERE key = ?", (key,)).fetchone()
            if cur is None or (
                not _forgotten(cur[1]) and (_forgotten(data) or (mtime or 0) > (cur[0] or 0))
            ):
                st.db.execute(
                    "INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?)", (key, mtime, size, data)
                )


def _attached(con: sqlite3.Connection, src: Path, plan: list[tuple[str, str]]) -> None:
    """ATTACH `src` as `old` and run each statement of `plan` ((table, SQL with `{cols}`)) for the
    tables the old file has, over the columns both have, in one transaction; DETACH after."""
    _harden(con)
    con.execute("ATTACH DATABASE ? AS old", (str(src),))
    try:
        with con:
            have = {
                r[0] for r in con.execute("SELECT name FROM old.sqlite_master WHERE type = 'table'")
            }
            for table, sql in plan:
                if table not in have:
                    continue
                mine = [r[1] for r in con.execute(f"PRAGMA main.table_info({table})")]
                theirs = {r[1] for r in con.execute(f"PRAGMA old.table_info({table})")}
                cols = ", ".join(c for c in mine if c in theirs and c != "id")
                con.execute(sql.format(cols=cols))
    finally:
        con.execute("DETACH DATABASE old")


def _merge_night(vault, src: Path) -> None:
    from keepfold.night import ledger

    plan = [
        ("items", "INSERT OR IGNORE INTO main.items({cols}) SELECT {cols} FROM old.items"),
        (  # a run has no unique key: one this device already has, field for field, is not added
            "runs",
            "INSERT INTO main.runs({cols}) SELECT {cols} FROM old.runs o WHERE NOT EXISTS "
            "(SELECT 1 FROM main.runs m WHERE m.pass IS o.pass AND m.day IS o.day "
            "AND m.started IS o.started AND m.ended IS o.ended AND m.counts IS o.counts) "
            "ORDER BY o.id",
        ),
        ("meta", "INSERT OR IGNORE INTO main.meta({cols}) SELECT {cols} FROM old.meta"),
    ]
    with closing(ledger.Ledger(vault)) as led:
        _attached(led.db, src, plan)
        with led.db:
            led.db.execute(
                "DELETE FROM runs WHERE id <= (SELECT max(id) FROM runs) - ?", (ledger.RUNS_MAX,)
            )


def _merge_browse(vault, src: Path) -> None:
    """Old visits, verdicts and judgements added (never over local ones); each old visit's day
    marked dirty so the next build remakes it and its derived rows. The local cursors stay."""
    from keepfold.browse.store import database

    plan = [
        ("visits", "INSERT OR IGNORE INTO main.visits({cols}) SELECT {cols} FROM old.visits"),
        ("verdicts", "INSERT OR IGNORE INTO main.verdicts({cols}) SELECT {cols} FROM old.verdicts"),
        ("judged", "INSERT OR IGNORE INTO main.judged({cols}) SELECT {cols} FROM old.judged"),
        ("visits", "INSERT OR IGNORE INTO main.dirty(day) SELECT DISTINCT day FROM old.visits"),
    ]
    with closing(database.connect(vault)) as con:
        _attached(con, src, plan)


_MERGE = {
    "browse/store.db": _merge_browse,
    "chat-import.sqlite": _merge_chat_import,
    "night.sqlite": _merge_night,
}


def _merge_one(vault, dirp: Path, rel: str) -> None:
    """One old-path store into this device's: copied over when there is none here (verified),
    else merged by the store's rule."""
    old = _old(vault.root)
    if rel in DBS:
        if (dirp / rel).exists():
            _MERGE[rel](vault, old / rel)
        else:
            _copy_store(old, dirp, rel)
    elif not (dirp / rel).exists():
        with vault.lock():  # the writers of these files resolve their path under it
            _copy_store(old, dirp, rel)
    elif rel == RECALL:
        _merge_recall(vault, old / rel, dirp / rel)
    else:
        _merge_chat(vault, old / rel, dirp / rel)


def _merge_old(root, vid: str, name: str, force: bool, say) -> dict | None:
    """Merge-on-start: the old path holds stores although the pointer says `local` (an older
    Keepfold recreated them, a restore unpacked into the vault, another computer's older
    Keepfold synced them in). The preconditions of a move apply; if one fails the merge waits
    for the next start. None when there is nothing to merge."""
    dirp = localstate.base() / name
    rels = _rels(_old(root))
    if not rels or (dirp / MOVED).is_file():  # (pending deletes: those files are copies already)
        return None
    ptr = localstate.read_ptr(root) or {}
    if not force and _recent(ptr):
        return _res("refused", str(ptr.get("why") or ""))
    say("Merging data an older Keepfold wrote into the vault folder")
    try:
        _merge_stores(root, dirp, rels)
    except _Wait as w:
        why = f"{w.why}; data in the vault folder is merged at a later start"
        localstate.write_ptr(root, loc="local", dir=name, why=why, tried=time.time())
        return _res("refused", why, w.pids)
    if ptr.get("why") or ptr.get("tried"):
        localstate.write_ptr(root, loc="local", dir=name)
    return _res(
        "merged",
        f"Keepfold merged data an older Keepfold wrote into the vault folder ({', '.join(rels)}); "
        "it may have been written on this or another computer.",
    )


def _merge_stores(root, dirp: Path, rels: list[str]) -> None:
    """Each old-path store into this device's (own transaction), then deleted; then the forget
    ledger applied again. _Wait for a precondition, or a store that cannot be merged."""
    from keepfold.vault import VaultError

    old = _old(root)
    _preflight(root, rels)
    with contextlib.ExitStack() as stack:
        vault = _hold_jobs(stack, root)
        _wait_free(root, rels)
        left = {}
        for rel in rels:
            try:
                _merge_one(vault, dirp, rel)
            except (OSError, sqlite3.Error, VaultError) as e:
                raise _Wait(f"{rel} could not be merged ({type(e).__name__})") from e
            left |= _delete_listed(old, {rel: _print(old / rel)})  # after: reading may checkpoint
        if left:  # held by a sync client or scanner: the next start deletes them
            _write_moved(dirp, (localstate.read_ptr(root) or {}).get("gen"), [], left)
    _reapply(vault)


def _reapply(vault) -> None:
    """A merged leftover may hold text a forget took: the forget ledger is applied again."""
    from keepfold import forget

    try:
        forget.reapply(vault)
    except Exception:  # noqa: BLE001  (the merge is done; doctor and the next forget catch up)
        log.warning(
            "local-state: the forget ledger could not be applied after a merge", exc_info=True
        )


# ---- ensure -------------------------------------------------------------------------------------


_unsure: set[str] = set()  # owner roots already logged as neither a copy's original nor gone


def _origin(root: str, vid: str) -> str:
    """What became of the vault an owner.json names: `copy` (the folder still holds a vault
    stamped with `vid`, so the vault was copied), `moved` (its parent is there and it is not: it
    went elsewhere), else `unsure` (an unmounted drive or share, or a folder that is not that
    vault: its state is not ours to take)."""
    p = Path(root)
    if p.is_dir() and _vid(root) == vid:
        return "copy"
    return "moved" if not p.exists() and p.parent.is_dir() else "unsure"


def _find_dir(root, vid: str) -> tuple[Path | None, Path | None, bool]:
    """(this vault's own folder, the folder of a vault that moved here, whether the folder of a
    copy's original was passed over) among local-state/<vid>-*."""
    mine = moved = None
    copied = False
    for d in sorted(localstate.base().glob(f"{vid}-*")):
        o = localstate._owner(d)
        if o.get("vault_id") != vid or not isinstance(o.get("root"), str):
            continue
        if localstate._norm(o["root"]) == localstate._norm(root):
            mine = d
        elif (what := _origin(o["root"], vid)) == "copy":
            copied = True
        elif what == "moved":
            moved = d
        elif o["root"] not in _unsure:
            _unsure.add(o["root"])
            log.warning(
                "local-state: %s is neither there nor gone; its folder is left alone", d.name
            )
    return mine, moved, copied


def _rename(root, vid: str, d: Path) -> str:
    """The vault moved: its folder takes the new path's hash, owner.json the new root, and the
    old path's pointer goes. Returns the folder's new name."""
    old_root = localstate._owner(d).get("root")
    new = localstate.base() / f"{vid}-{localstate.root_hash(root)}"
    os.replace(d, new)
    _owner(new, root, vid)
    localstate.write_ptr(root, loc="local", dir=new.name)
    if isinstance(old_root, str):
        gone = localstate.ptr_path(old_root)
        if (localstate._dir_name(localstate.read_ptr(old_root)) or "") == d.name:
            _unlink(gone)
    return new.name


def _recent(ptr: dict | None) -> bool:
    """Whether a move or merge was refused within RETRY_S."""
    return bool(ptr and ptr.get("tried") and time.time() - float(ptr["tried"]) < RETRY_S)


def ensure(root, *, force: bool = False, say=None) -> dict:
    """Make this device's state for the vault at `root` local: adopt a new vault's, find the
    folder of a vault that moved, merge what an older Keepfold wrote into the old path, or move
    the stores out (M0-M8). `force` (keepfold migrate) ignores the hourly retry limit. Returns
    {state, message, pids}; state: skipped (no vault_id yet: it stays in the vault), local
    (nothing to do), adopted, renamed, fresh (a copy's own folder), migrated, merged, refused
    (stays in the vault; message says why), busy (another process is moving now)."""
    from keepfold import brain_host

    root, say = Path(root), say or (lambda _s: None)
    if not (vid := _vid(root)):
        return _res("skipped", "The vault has no id yet; its data stays in the vault folder.")
    fd = brain_host._lock(_lock_path(root))
    if fd is None:
        return _res("busy", "Another Keepfold program is moving this computer's data right now.")
    try:
        _recover_locked(root)
        return _ensure_locked(root, vid, force, say)
    finally:
        os.close(fd)


def _ensure_locked(root, vid: str, force: bool, say) -> dict:
    ptr = localstate.read_ptr(root)
    state = "local"
    if (name := _valid_dir(root, vid, ptr)) is None:
        try:
            got = _own_dir(root, vid, force, ptr, say)
        except OSError as e:
            return _res(
                "refused",
                f"the folder of this computer's data could not be set up ({type(e).__name__})",
            )
        if isinstance(got, dict):  # finished: a new vault's adoption, a refusal, the move itself
            return got
        name, state = got
    merged = _merge_old(root, vid, name, force, say)
    return merged if merged is not None else _res(state, _SAYS.get(state, ""))


def _own_dir(root, vid: str, force: bool, ptr: dict | None, say) -> tuple[str, str] | dict:
    """(folder name, state) of this vault's folder when it is found again (the pointer was lost)
    or comes from a vault that moved here; else an answer: a new vault's folder made (it has
    nothing to move), a refusal within the hour, or the move of the stores out of the vault."""
    mine, moved, copied = _find_dir(root, vid)
    if mine is not None:
        localstate.write_ptr(root, loc="local", dir=mine.name)
        return mine.name, "adopted"
    if moved is not None:
        return _rename(root, vid, moved), "renamed"
    name = f"{vid}-{localstate.root_hash(root)}"
    if not _rels(_old(root)):  # a new vault, or a copy of a migrated one
        _owner(localstate.base() / name, root, vid)
        localstate.write_ptr(root, loc="local", dir=name)
        state = "fresh" if copied else "adopted"
        return _res(state, _SAYS[state])
    if not force and _recent(ptr):
        return _res("refused", str((ptr or {}).get("why") or ""))
    return _move(root, vid, name, say)


# ---- triggers -----------------------------------------------------------------------------------


def needed(root) -> bool:
    """Cheap: whether `ensure` has work for the vault at `root` (and this is not a source checkout,
    where nothing moves by itself). What the app asks before it starts a job."""
    from keepfold import migrate

    if root is None or migrate.source_checkout() or not (vid := _vid(root)):
        return False
    ptr = localstate.read_ptr(root)
    if _valid_dir(root, vid, ptr) is None:
        return not _recent(ptr)
    return bool(_rels(_old(root))) and not _recent(ptr)


def auto(root, *, say=None) -> dict:
    """`ensure` for the automatic triggers (the app's start, the brain's start, `keepfold init`):
    never from a source checkout, and never raising."""
    from keepfold import migrate

    if migrate.source_checkout():
        return _res("skipped", "A source checkout leaves the data where it is.")
    try:
        return ensure(root, say=say)
    except Exception as e:  # noqa: BLE001  (a start-up convenience: the stores stay where they are)
        log.warning("local-state: %s", type(e).__name__, exc_info=True)
        return _res("refused", f"moving this computer's data failed ({type(e).__name__})")
