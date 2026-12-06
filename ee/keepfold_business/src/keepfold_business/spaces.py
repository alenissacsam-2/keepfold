"""Spaces on disk and their indexes (design §1.2, §2.4, §8 B6).

A space is a whole Keepfold vault, marked as a team vault: `users/<user-id>/` is one person's
personal space, `spaces/<space-id>/` one shared space (no me/ pages). This module makes and removes
those folders, parses `@space/page-id` refs, and keeps one core `Index` per space (`Indexes`).

Request paths never write: their indexes are built with `save=False`. The snapshots (and the
vectors, when a model is installed) are written by one SYSTEM job, `save_snapshots`, which
`team_parts` offers to the server (add "spaces" to `server.PARTS`). SYSTEM is used only in the
functions kbt/test_threats.py::SYSTEM_ALLOWED names: create, ensure_personal, delete,
delete_personal, Indexes and save_snapshots."""

from __future__ import annotations

import contextlib
import logging
import re
import shutil
import threading
import time
import weakref
from dataclasses import dataclass, field
from pathlib import Path

from keepfold import seams, taint
from keepfold.catalog import Catalog
from keepfold.index import SNAPSHOT, Index
from keepfold.vault import ID_RE, Vault, VaultError

log = logging.getLogger(__name__)
REF_RE = re.compile(r"@([a-z0-9][a-z0-9.-]{0,80})/([a-z0-9][a-z0-9.-]{0,80})")
RESERVED = ("users", "server")
SNAPSHOT_EVERY_S = 300.0
VECTOR_SECONDS = 20.0  # what the snapshot job may spend embedding one space per run
PERSONAL = None  # `Indexes.get(view, PERSONAL)`: the View's own personal space


def _root(root) -> Path:
    return Path(root).resolve()  # View.personal is resolved, and the filter compares paths


def personal_root(root, user_id: str) -> Path:
    """`<team>/users/<user-id>`; a ValueError for anything that is not a user id."""
    if not (isinstance(user_id, str) and user_id.startswith("u-") and ID_RE.fullmatch(user_id)):
        raise ValueError("not a user id")
    return _root(root) / "users" / user_id


def space_root(root, sid: str) -> Path:
    """`<team>/spaces/<space-id>`; a ValueError for a reserved or malformed id."""
    if not (isinstance(sid, str) and ID_RE.fullmatch(sid)) or sid in RESERVED \
            or sid.startswith("u-"):
        raise ValueError("a space id is a lowercase slug, not users, server or u-…")
    return _root(root) / "spaces" / sid


def parse_ref(ref) -> tuple[str, str] | None:
    """`@space/page-id` as (space, page id); None for any other string, so a bare id (a personal
    page) and a malformed ref are told apart by the caller, never guessed at."""
    m = REF_RE.fullmatch(ref) if isinstance(ref, str) else None
    return (m[1], m[2]) if m else None


def _team_id(root: Path) -> str:
    from keepfold_business import root as rootmod
    return rootmod.setting(root, "team_id") or ""


def _pinned(root: Path) -> dict:
    """The config every vault of the team runs under (server.pinned_config): git off, a `vault:`
    key naming the team root, so `cli._init` never moves the service account's pointer."""
    from keepfold_business import config as cfgmod
    from keepfold_business import server
    return server.pinned_config(root, cfgmod.load(root))


def _make(path: Path, root: Path, kind: str) -> Path:
    """`cli._init` on `path` under the pinned config, then the marker. The caller runs it as
    SYSTEM. A shared space gets no me/ pages."""
    from keepfold import cli
    with taint.pinned(_pinned(root)):
        cli._init(path)
        if kind == "space":
            v = Vault(path)
            for p in v.note_paths("me"):
                v.remove(p)
            try:
                (path / "me").rmdir()
            except OSError:
                pass
        seams.mark(path, {"team": _team_id(root), "kind": kind})
    return path


def ensure_personal(root, user_id: str) -> Path:
    """The user's personal space, made on first use; a marked one is left as it is."""
    from keepfold_business import access
    path = personal_root(root, user_id)
    if not (path / seams.MARKER).is_file():
        with seams.acting_as(access.SYSTEM):
            _make(path, _root(root), "personal")
    return path


def create(root, store, sid: str, name: str, by: str) -> Path:
    """A new shared space: its row in `store`, then its vault (marked). Refuses a reserved or
    taken id and a folder that is already there (an orphan's pages are never adopted). An id is
    never reused, so a failed make leaves the row marked deleted. `by` is for the caller's audit
    record (space.create): this function writes none."""
    from keepfold_business import access
    path = space_root(root, sid)
    if path.exists():
        raise ValueError("that space id is taken (ids are never reused)")
    store.spaces_add(sid, name)
    try:
        with seams.acting_as(access.SYSTEM):
            return _make(path, _root(root), "space")
    except BaseException:
        store.spaces_delete(sid)
        raise


def mark_team_root(root) -> None:
    """Mark the team root itself, so a `Vault(team_root)` cannot read a member's vault through
    `read_path` (the root contains them all). B1's `init` calls it once; a marked root is left
    alone, and no SYSTEM is needed because an unmarked root is open."""
    root = _root(root)
    if not seams.business_mode(root):
        seams.mark(root, {"team": _team_id(root), "kind": "team"})


def _remove_vault(path: Path) -> None:
    """Compact every SQLite store of the vault (so no freed page or WAL frame outlives the
    folder), then remove it. A Windows sharing error is retried."""
    from keepfold import forget
    if not path.is_dir():
        return
    for p in sorted((path / ".keepfold").rglob("*")):
        if p.suffix in (".db", ".sqlite") and p.is_file():
            forget._compact(p)
    for attempt in range(5):
        try:
            shutil.rmtree(path)
            break
        except FileNotFoundError:
            break
        except OSError:
            if attempt == 4:
                raise
            time.sleep(0.2 * (attempt + 1))
    for ix in list(_LIVE):
        ix.drop(path)


def delete(root, store, sid: str, by: str) -> None:
    """Remove a shared space: its row is marked deleted first (its grants stop counting at
    once), then the vault is compacted and removed. Backups and exports are not touched."""
    from keepfold_business import access
    path = space_root(root, sid)
    store.spaces_delete(sid)
    with seams.acting_as(access.SYSTEM):
        _remove_vault(path)


def delete_personal(root, user_id: str) -> None:
    """Remove a user's personal space (offboarding): compacted, then removed."""
    from keepfold_business import access
    with seams.acting_as(access.SYSTEM):
        _remove_vault(personal_root(root, user_id))


# ---- one index per space -------------------------------------------------------------------------

@dataclass
class _Slot:
    lock: threading.Lock = field(default_factory=threading.Lock)
    index: Index | None = None


_LIVE: weakref.WeakSet[Indexes] = weakref.WeakSet()


class Indexes:
    """One core `Index` per vault under a team root, with `save=False` (a request writes
    nothing) and a lock per vault. `get` is the only way in: it checks the View, then refreshes
    the index from disk, and every use of the index is gated again by the core."""

    def __init__(self, root):
        self.root = _root(root)
        self._slots: dict[Path, _Slot] = {}
        _LIVE.add(self)

    def get(self, view, sid: str | None) -> tuple[Index, threading.Lock]:
        """The index of shared space `sid` (it must be in `view.read`) or, for `PERSONAL`, of the
        View's own space, refreshed. VaultError unknown_id for a space the View lacks, a missing
        folder, or one without the team marker (a folder the gate does not guard is never served).
        Call the index inside `with lock:`."""
        if sid is PERSONAL:
            path = view.personal
        elif sid in view.read:
            path = space_root(self.root, sid)
        else:
            raise VaultError("unknown_id", "No such space.")
        if not (path.is_dir() and seams.business_mode(path)):  # a mark is cached for a few seconds
            raise VaultError("unknown_id", "No such space.")
        slot = self._slots.setdefault(path, _Slot())
        with slot.lock:
            if slot.index is None:
                v = Vault(path)
                withhold = None
                if sid is PERSONAL:  # what the core's in-process owner withholds: private me/ pages
                    from keepfold import profiles
                    withhold = lambda _idx, v=v: profiles.withheld(v, None)  # noqa: E731
                slot.index = Index(v, Catalog.load(v), withhold=withhold, save=False)
            else:  # shortcut: a stat scan per call; throttle past ~10k pages
                slot.index.catalog = Catalog.load(slot.index.vault)
                slot.index.refresh()
        return slot.index, slot.lock

    def drop(self, path: Path) -> None:
        """Forget the index of a vault that was removed (frees its in-memory copy of the pages)."""
        slot = self._slots.pop(Path(path), None)
        if slot is not None:
            with slot.lock:
                if slot.index is not None:
                    slot.index.db.close()
                    slot.index = None


# ---- the SYSTEM job ------------------------------------------------------------------------------

def _stamp(path: Path):
    try:
        st = (path / SNAPSHOT).stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _save_one(path: Path) -> bool:
    """One space's index snapshot, and its vectors when a model is installed (never downloaded).
    True when the snapshot file changed."""
    from keepfold import semantic
    before = _stamp(path)
    slot = next((s for ix in list(_LIVE)
                 if (s := ix._slots.get(path)) and s.index is not None), None)
    # M5: a live index (a request path made it, save=False) is refreshed and saved in place; a
    # fresh build of the whole space every 300 s was the cost. Under the slot lock, so no request
    # reads it half refreshed. shortcut: the vectors also run under that lock (up to ~2 x
    # VECTOR_SECONDS), upgrade when a request is seen to wait on it.
    with slot.lock if slot else contextlib.nullcontext():
        idx = slot.index if slot else None
        if idx is not None:
            idx.catalog = Catalog.load(idx.vault)
            idx.refresh()
            if idx.dirty:
                idx.save_snapshot(force=True)
        else:  # no live index (dropped meanwhile, or none yet): build one, as before
            v = Vault(path)
            idx = Index(v, Catalog.load(v))  # a build of 50+ pages saves itself
            if idx.dirty:
                idx.save_snapshot()
        if (embed := semantic.embedder_at(path)) is not None:
            dim = len(embed(["keepfold"])[0])
            semantic.vectors(idx, embed, dim, VECTOR_SECONDS, heads=VECTOR_SECONDS,
                             save_every=5.0)
    return _stamp(path) != before


def save_snapshots(root) -> int:
    """Write the snapshot (and vectors) of every shared space whose pages changed, as SYSTEM.
    This is the one writer of those caches: request paths use `save=False`. A space that fails
    is logged by type only and the rest go on. Returns how many snapshots were written."""
    from keepfold_business import access
    spaces = _root(root) / "spaces"
    n = 0
    with seams.acting_as(access.SYSTEM):
        for p in sorted(spaces.iterdir()) if spaces.is_dir() else ():
            if p.is_dir() and (p / seams.MARKER).is_file():
                try:
                    n += _save_one(p)
                except Exception as e:  # noqa: BLE001  (a page's text can be in the message)
                    log.error("space snapshot failed: %s", type(e).__name__)
    return n


def team_parts(root, cfg) -> tuple[list, list]:
    """No routes; the job that keeps each space's snapshot current."""
    from keepfold_business.server import Job
    return [], [Job("spaces.snapshots", lambda: save_snapshots(root), every=SNAPSHOT_EVERY_S,
                    on_start=False)]
