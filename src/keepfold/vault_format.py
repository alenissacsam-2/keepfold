"""The vault format stamp, `<vault>/.keepfold/format.json`, and the write
gate every vault lock passes (`Vault._take`). Stdlib only at import: `vault` imports this, and
the hook loads every `Vault`.

States: `current` (a stamp this code may write), `needs_upgrade` (no stamp yet: still
writable, the stamp comes from `keepfold init`, the app or `keepfold.migrations`), `upgrading`
(another thread or process runs `migrations.ensure` on it now: read-only until it ends),
`too_new` (a newer Keepfold's format: read-only here) and `unreadable` (a stamp that will not
parse: read-only, run doctor). `pending` lists the `migrations.STEPS` the stamp's `applied`
does not hold yet; a vault with pending steps stays writable (only the three states above
refuse), and `migrations.ensure` runs them."""

from __future__ import annotations

import json
import os
import re
import socket
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

CODE_FORMAT = 2  # the highest vault format this code may write
LEGACY_FORMAT = 1  # what a vault in the kind-folder layout is stamped; the default
# format 2 is the room folders (keepfold.rooms): an older Keepfold sees it as too_new, read-only
ROOMS_LAYOUT, ROOMS_FORMAT = "rooms-1", 2
STAMP = ".keepfold/format.json"
# init and the app stamp a vault that has none (tests turn it off: conftest)
AUTO_STAMP = True
READ_TRIES, READ_GAP_S = 3, 0.25  # an unparseable stamp is read 3 times over 0.5 s (sync, AV)
DIR_RE = re.compile(r"[a-z0-9_][a-z0-9_.-]*(/[a-z0-9_][a-z0-9_.-]*)*")


@dataclass(frozen=True)
class State:
    status: str  # current, needs_upgrade, upgrading, too_new or unreadable
    vault_format: int | None
    detail: str  # one plain line for Status, doctor and MCP
    stamp: dict = field(default_factory=dict, compare=False)
    pending: tuple[str, ...] = ()  # migrations.STEPS ids not applied yet, in order


_CACHE: dict[str, tuple[tuple | None, State]] = {}
_CACHE_LOCK = threading.Lock()
# vault root (normcased) -> the thread running migrations.ensure on it in this process
_MIGRATING: dict[str, int] = {}
# `keepfold app --safe` sets this for the process: every vault lock refuses (read_only)
SAFE = False
SAFE_TEXT = "Safe mode: Keepfold is not changing your notes. Restart without --safe to edit."
UPGRADING = (
    "Keepfold is upgrading these notes after an update, once; it usually takes under a minute."
)


def _version() -> str:
    from importlib.metadata import version

    return version("keepfold")


def _key(path: Path) -> tuple | None:
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)  # the file id: a same-size replace in a tick


def _parse(path: Path) -> dict | None:
    """The stamp as a dict with an int `format` >= 1; None when it will not parse as one."""
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
    except OSError, ValueError:
        return None
    f = data.get("format") if isinstance(data, dict) else None
    return data if isinstance(f, int) and not isinstance(f, bool) and f >= 1 else None


def _step_ids() -> tuple[str, ...]:
    from keepfold.migrations import STEPS  # here: migrations imports vault, which imports this

    return tuple(s.id for s in STEPS)


def applied_ids(stamp: dict) -> list[str]:
    """The step ids in a stamp's `applied` ({id, by, at} entries; a bare id string reads too)."""
    got = stamp.get("applied")
    ids = [a.get("id") if isinstance(a, dict) else a for a in got] if isinstance(got, list) else []
    return [i for i in ids if isinstance(i, str)]


def _read_state(path: Path, key: tuple | None) -> State:
    if key is None:
        return State(
            "needs_upgrade",
            None,
            "This vault has no format stamp yet; Keepfold adds "
            "one the next time the app or `keepfold init` opens it.",
            pending=_step_ids(),
        )
    for attempt in range(READ_TRIES):
        if (data := _parse(path)) is not None:
            break
        if attempt < READ_TRIES - 1:
            time.sleep(READ_GAP_S)
    else:
        return State(
            "unreadable",
            None,
            f"The vault's format file ({STAMP}) cannot be read, "
            "so Keepfold will not change these notes.",
        )
    n = data["format"]
    if n > CODE_FORMAT:
        return State(
            "too_new",
            n,
            f"These notes were changed by a newer Keepfold (vault format "
            f"{n}). This Keepfold ({_version()}) can read them but will not change them.",
            data,
        )
    done = set(applied_ids(data))
    pending = tuple(i for i in _step_ids() if i not in done)
    return State(
        "current",
        n,
        f"Vault format {n}"
        + (f"; upgrade steps to run: {', '.join(pending)}." if pending else "."),
        data,
        pending,
    )


def _norm(root) -> str:
    return os.path.normcase(os.path.abspath(root))


def _upgrading(root, m) -> bool:
    """A live `migrations.ensure` run holds `root`: the stamp's `migrating` marker names a
    process on this PC that is alive (with the same start time) and the vault lock is taken.
    This thread's own run is not `upgrading` to itself. A failed run's marker names no pid; a
    dead holder's or another PC's (a synced folder) is a leftover the next run takes over."""
    pid = m.get("pid") if isinstance(m, dict) else None
    if not isinstance(pid, int) or isinstance(pid, bool) or m.get("host") != socket.gethostname():
        return False
    if pid == os.getpid():
        return _MIGRATING.get(_norm(root), threading.get_ident()) != threading.get_ident()
    if not (Path(root) / ".keepfold" / "lock").exists():
        return False
    from keepfold import pids

    if not pids.alive(pid):
        return False
    from keepfold.vault import _BORN_TOL_S, _pid_started  # here: vault imports this module

    born = m.get("born")
    started = _pid_started(pid) if isinstance(born, int | float) and born else None
    return started is None or abs(started - born) <= _BORN_TOL_S  # else a reused pid


def state(root) -> State:
    """`_state`, but `safe` (read-only) while SAFE is set."""
    st = _state(root)
    return State("safe", st.vault_format, SAFE_TEXT, st.stamp, st.pending) if SAFE else st


def _state(root) -> State:
    """The vault's format state, cached by the stamp's (mtime_ns, size, file id): one stat per
    call, plus a liveness check while a migration's marker is in the stamp."""
    path = Path(root) / STAMP
    key = _key(path)
    hit = _CACHE.get(str(path))
    if hit is not None and hit[0] == key:
        st = hit[1]
    else:
        st = _read_state(path, key)
        with _CACHE_LOCK:
            _CACHE[str(path)] = (key, st)
    if "migrating" in st.stamp and _upgrading(root, st.stamp["migrating"]):
        return State("upgrading", st.vault_format, UPGRADING, st.stamp, st.pending)
    return st


def writable(root) -> bool:
    """May this code write `root`? A read path's cache write asks first and skips quietly."""
    return state(root).status in ("current", "needs_upgrade")


def check_writable(root) -> None:
    """VaultError `vault_too_new`, `vault_upgrading` or `format_unreadable` when this code must
    not write `root`."""
    st = state(root)
    if st.status in ("current", "needs_upgrade"):
        return
    from keepfold.vault import VaultError  # here: vault imports this module

    raise VaultError(
        {"too_new": "vault_too_new", "upgrading": "vault_upgrading", "safe": "read_only"}.get(
            st.status, "format_unreadable"
        ),
        st.detail,
    )


@contextmanager
def migrating(vault):
    """`migrations.ensure`'s run on `vault` in this thread: its lock takes skip the format gate
    (`Vault._migrating`), and state() shows `upgrading` to every other thread, never this one."""
    me, k = threading.get_ident(), _norm(vault.root)
    vault._migrating = _MIGRATING[k] = me
    try:
        yield
    finally:
        vault._migrating = None
        _MIGRATING.pop(k, None)


def save(vault, stamp: dict) -> None:
    """Write the stamp (atomic, tracked for the vault's commit); the caller holds the lock."""
    from keepfold import atomic

    path = vault.root / STAMP
    atomic.replace(path, json.dumps(stamp, indent=2) + "\n")
    vault._track(path)


def layout(root) -> str | None:
    """The stamp's `layout` id (`rooms-1`); None for a legacy vault, or one with no stamp."""
    got = state(root).stamp.get("layout")
    return got if isinstance(got, str) else None


def with_layout(stamp: dict, name: str | None) -> dict:
    """A copy of `stamp` set to layout `name`: `rooms-1` gets format 2 and the `dirs` map of every
    kind's folders in it; None is the legacy layout again (format 1, no `layout`, the chat folder
    alone in `dirs`), which an undo writes. Other keys, and the `dirs` of kinds this code does
    not know, are kept."""
    from keepfold.vault import Vault  # here: vault imports this module
    from keepfold.vault.schema import CHAT_ARCHIVE

    out = {k: v for k, v in stamp.items() if k != "layout"}
    kept = {k: v for k, v in (out.get("dirs") or {}).items() if k not in Vault.KIND_DIRS}
    if name is None:
        return {**out, "format": LEGACY_FORMAT, "dirs": {**kept, "resource": [CHAT_ARCHIVE]}}
    if name != ROOMS_LAYOUT:
        raise ValueError(f"unknown vault layout {name!r}")
    dirs = {k: [Vault.ROOM_DIRS.get(k, d)] for k, d in Vault.KIND_DIRS.items()}
    dirs["resource"].append(Vault.ROOM_CHATS)
    return {**out, "layout": name, "format": ROOMS_FORMAT, "dirs": {**kept, **dirs}}


def declared_dirs(root) -> list[str]:
    """Every page folder the stamp declares (`dirs`, any kind, even one this code does not
    know), vault-relative; folders that are not plain relative names are dropped."""
    dirs = state(root).stamp.get("dirs")
    if not isinstance(dirs, dict):
        return []
    return [
        d
        for ds in dirs.values()
        if isinstance(ds, list)
        for d in ds
        if isinstance(d, str) and DIR_RE.fullmatch(d) and ".." not in d.split("/")
    ]


def write_stamp(vault, *, created: bool = False, layout: str | None = None) -> bool:
    """Stamp a vault that has no format.json: a `change` event with payload note "format" in the
    log first, then the file. When the file is gone but such an event exists, the file
    is rebuilt from the newest one (same vault_id, no new event). `created`: `keepfold init`
    made this vault, so it records this version; else "pre-1.0". False when a stamp exists.
    `layout` (ROOMS_LAYOUT): the new stamp names it, with format 2 (a vault in the room folders).
    The vault lock runs check_writable, so a too_new or unreadable vault raises VaultError."""
    from ulid import ULID

    from keepfold.events import EventLog

    path = vault.root / STAMP
    with vault.lock():
        if path.exists():
            return False
        log = EventLog(vault)
        old = next(
            (
                e["payload"]
                for e in reversed(list(log.iter_events("cli")))
                if e.get("kind") == "change"
                and isinstance(e.get("payload"), dict)
                and e["payload"].get("note") == "format"
            ),
            None,
        )
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        by = _version()
        stamp = {
            "format": LEGACY_FORMAT,
            "vault_id": (old or {}).get("vault_id") or str(ULID()),
            "created_by": by if created else "pre-1.0",
            "created_at": now if created else None,
            "last_migrated_by": None,
            "last_migrated_at": None,
            "applied": list(old.get("applied") or []) if old else [],
            "dirs": {"resource": ["archive/chats"]},
            "restored_from": None,
        }
        if layout:
            stamp = with_layout(stamp, layout)
        if old is None:
            log.append(
                session="cli",
                kind="change",
                source="tutor",
                fields={
                    "payload": {
                        "note": "format",
                        "format": stamp["format"],
                        "vault_id": stamp["vault_id"],
                        "applied": stamp["applied"],
                        "by": by,
                    }
                },
            )
        save(vault, stamp)
    return True
