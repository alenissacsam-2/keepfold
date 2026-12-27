"""Where this computer's own state lives. Every path to one goes through `at` or `connect`.

Five stores hold data that belongs to one device, not to the vault: the browsing store, the
chat import's state, the night ledger, the app's local Chat history and the recall log. In a
vault synced between computers they must not travel (a live SQLite file copied apart from its
`-wal` breaks, and they hold raw chat and browsing text). Once the mover (`localstate_move`)
has taken a vault's copies out, ~/.keepfold/state-ptr/<hash of the vault's path>.json says
`local` and the stores live in ~/.keepfold/local-state/<vault_id>-<hash>/, in the same layout
as `<vault>/.keepfold/`. With no pointer (every vault until it is moved, and any unstamped one)
`at` returns the old in-vault path, so nothing changes.

`at` never creates a pointer or moves a file: it is on the hot path (one stat of the pointer
file) and must have no side effects. Stdlib plus `keepfold.atomic` at import: the vault module
imports this one, as it does `cachedir`."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import suppress
from pathlib import Path

from keepfold import atomic, pids

__all__ = [
    "PROTOCOL",
    "WAIT_S",
    "all_at",
    "at",
    "base",
    "connect",
    "dirs",
    "is_state",
    "ptr_path",
    "read_ptr",
    "root_hash",
    "state_dir",
    "vault_of",
    "where",
    "write_ptr",
]

PREFIX = ".keepfold/"
PROTOCOL = 1  # the "ls" capability value in app.json, the announce registry and the compact answer
WAIT_S = 20.0  # how long an opener waits while another process moves the stores (estimate)
RECOVER_AFTER_S = 1.0  # after this long `migrating`, `recover` is tried whatever the pid says
# what in `.keepfold/` is this device's own state, as paths below it: the three SQLite stores
# (and their sidecars and moved-aside copies), the recall log, the local Chat history
_RE = re.compile(
    r"(browse/store\.db|chat-import\.sqlite|night\.sqlite)(-wal|-shm|\.damaged-.*)?"
    r"|recall-log\.jsonl|browse/chat(/.*)?"
)
_PTR_V = 1
_cache: dict[str, tuple[tuple[int, int, int], dict | None]] = {}  # pointer file -> (stat, parsed)
_hashes: dict[str, str] = {}  # str(root) -> root_hash (realpath is slow on Windows)


def is_state(rel: str) -> bool:
    """Whether `rel`, a path below `.keepfold/` (`/`-separated), is this device's own state."""
    return _RE.fullmatch(rel) is not None


def base() -> Path:
    """~/.keepfold/local-state: the folder of the per-vault folders (and the announce registry)."""
    return Path.home() / ".keepfold" / "local-state"


def root_hash(root) -> str:
    """12 hex of sha256 of the vault's resolved, case-folded path (cachedir's expression)."""
    key = str(root)
    if (h := _hashes.get(key)) is None:
        resolved = os.path.normcase(os.path.realpath(root))
        h = _hashes[key] = hashlib.sha256(resolved.encode()).hexdigest()[:12]
    return h


def ptr_path(root) -> Path:
    """The pointer file of the vault at `root`: ~/.keepfold/state-ptr/<root_hash>.json."""
    return Path.home() / ".keepfold" / "state-ptr" / f"{root_hash(root)}.json"


def read_ptr(root) -> dict | None:
    """The pointer of `root` as a dict, None when there is none (or it is unreadable). Cached by
    the file's (mtime_ns, size, inode): one stat a call, a parse only after a rewrite."""
    p = ptr_path(root)
    key = str(p)
    try:
        st = os.stat(key)
    except OSError:
        _cache.pop(key, None)
        return None
    sig = (st.st_mtime_ns, st.st_size, st.st_ino)
    hit = _cache.get(key)
    if hit is None or hit[0] != sig:
        data = None
        with suppress(OSError, ValueError):
            parsed = json.loads(p.read_text(encoding="utf-8"))
            data = parsed if isinstance(parsed, dict) else None
        hit = _cache[key] = (sig, data)
    return dict(hit[1]) if hit[1] is not None else None


def write_ptr(root, **fields) -> dict:
    """Write the pointer of `root` (atomic) and return it. It is built from scratch: `v`, `loc`
    ("vault"), `gen` (the old pointer's plus one; 1 for the first), `dir`, `root` (the resolved
    path), `mover_pid`, `why`, `tried` (all None), each overridden by `fields` except `gen`."""
    old = read_ptr(root) or {}
    ptr = {
        "v": _PTR_V,
        "loc": "vault",
        "gen": int(old.get("gen") or 0) + 1,
        "dir": None,
        "root": os.path.realpath(root),
        "mover_pid": None,
        "why": None,
        "tried": None,
    }
    ptr.update({k: v for k, v in fields.items() if k != "gen"})
    p = ptr_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(p, json.dumps(ptr, ensure_ascii=False, indent=1))
    return ptr


def _dir_name(ptr: dict | None) -> str | None:
    """The pointer's `dir` when it is one plain folder name (the file is data, not trusted)."""
    d = ptr.get("dir") if ptr else None
    ok = isinstance(d, str) and d not in ("", ".", "..") and d == Path(d).name and "\\" not in d
    return d if ok else None


def state_dir(root) -> Path | None:
    """This device's folder for the vault's state when the pointer says `local`, else None."""
    ptr = read_ptr(root)
    if ptr and ptr.get("loc") == "local" and (d := _dir_name(ptr)):
        return base() / d
    return None


def at(root, rel: str) -> Path:
    """`root / rel` (a vault-relative `/` path such as `.keepfold/night.sqlite`), moved into this
    device's state folder when `rel` is state and the pointer says `local`. While the stores are
    `migrating` the originals are untouched, so the old path stays right."""
    if rel.startswith(PREFIX) and is_state(rel[len(PREFIX) :]) and (d := state_dir(root)):
        return d / rel[len(PREFIX) :]
    return Path(root) / rel


def _gen(ptr: dict | None):
    return ptr.get("gen") if ptr else None


def _settle(root, deadline: float, recovered: bool) -> bool:
    """Wait (bounded) while another process moves the stores; True once `recover` was tried for
    a dead mover. `recover` rolls a crashed move back (lazy import: only a crash needs the
    mover); it takes the move lock without waiting, so it does nothing while the mover lives.
    A pid can be reused, so it is also tried every RECOVER_AFTER_S whatever the pid says."""
    from keepfold.vault.errors import VaultError

    again = time.monotonic() + RECOVER_AFTER_S
    while (ptr := read_ptr(root)) and ptr.get("loc") == "migrating":
        pid = ptr.get("mover_pid")
        dead = not (isinstance(pid, int) and pids.alive(pid))
        if (dead and not recovered) or time.monotonic() >= again:
            from keepfold import localstate_move

            recovered = True
            again = time.monotonic() + RECOVER_AFTER_S
            localstate_move.recover(root)
            continue
        if time.monotonic() >= deadline:
            raise VaultError(
                "busy",
                "Keepfold is moving this computer's data out of the vault; try again in a moment.",
            )
        time.sleep(0.05)
    return recovered


def connect(root, rel: str, **kw) -> sqlite3.Connection:
    """The one SQLite opener for the state stores: `sqlite3.connect(at(root, rel), **kw)`, made
    real at once (sqlite opens lazily, and a mover looks for open handles). It waits while the
    stores are being moved, and opens again when the pointer changed under it: the mover flips to
    `migrating` before it looks for holders, so an opener either holds the file by then (seen)
    or rereads the pointer after its open and closes itself."""
    from keepfold.vault.errors import VaultError

    deadline = time.monotonic() + WAIT_S
    recovered = False
    while True:
        recovered = _settle(root, deadline, recovered)
        ptr = read_ptr(root)
        p = at(root, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(p, **kw)
        try:
            con.execute("PRAGMA schema_version")
        except BaseException:
            con.close()
            raise
        if _gen(read_ptr(root)) == _gen(ptr):
            return con
        con.close()
        if time.monotonic() >= deadline:
            raise VaultError("busy", "This computer's data is being moved; try again in a moment.")


# ---- every copy, for forget, quarantine and doctor ---------------------------------------------


def _owner(d: Path) -> dict:
    with suppress(OSError, ValueError):
        parsed = json.loads((d / "owner.json").read_text(encoding="utf-8"))
        if isinstance(parsed, dict):
            return parsed
    return {}


def _norm(path) -> str:
    return os.path.normcase(os.path.realpath(path))


def dirs(root) -> list[Path]:
    """Every folder that may hold state of the vault: the current one, then the others in
    ~/.keepfold/local-state whose `owner.json` names this vault's path or vault_id (a copy
    from before a restore or a moved vault). What a forget sweeps."""
    from keepfold import vault_format

    mine = state_dir(root)
    out = [mine] if mine else []
    vid = vault_format.state(root).stamp.get("vault_id")
    here = _norm(root)
    for d in sorted(base().glob("*")) if base().is_dir() else []:
        o = _owner(d)
        if d != mine and (
            (isinstance(o.get("root"), str) and _norm(o["root"]) == here)
            or (vid and o.get("vault_id") == vid)
        ):
            out.append(d)
    return out


def all_at(root, rel: str) -> list[Path]:
    """The copies of `rel` that exist: where it is now, the old path in the vault, and the same
    path in every other folder of `dirs`. What a forget scrubs, so it misses none."""
    found = [at(root, rel), Path(root) / rel]
    if rel.startswith(PREFIX) and is_state(rel[len(PREFIX) :]):
        found += [d / rel[len(PREFIX) :] for d in dirs(root)]
    return [p for p in dict.fromkeys(found) if p.exists()]


def vault_of(path) -> Path | None:
    """The vault whose state kept in a local-state folder holds `path`, else None."""
    b = base()
    for p in Path(path).parents:
        if p.parent == b:
            root = _owner(p).get("root")
            return Path(root) if isinstance(root, str) and root else None
    return None


def where(root) -> tuple[str, Path]:
    """(`local`, `migrating` or `vault`, the folder the state is in) for `keepfold doctor`."""
    if d := state_dir(root):
        return "local", d
    ptr = read_ptr(root)
    loc = "migrating" if ptr and ptr.get("loc") == "migrating" else "vault"
    return loc, Path(root) / ".keepfold"
