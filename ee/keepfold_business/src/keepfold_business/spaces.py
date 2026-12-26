"""Spaces on disk and their indexes.

A space is a whole Keepfold vault, marked as a team vault: `users/<user-id>/` is one person's
personal space, `spaces/<space-id>/` one shared space (no me/ pages). This module makes and removes
those folders, parses `@space/page-id` refs, and keeps one core `Index` per space (`Indexes`).

Every space has a persistent search store (`keepfold.index_store`, `.keepfold/index.db`). A request
path never writes it and never scans: `Indexes.get` hands out a `_View` over it, which can only
read. One SYSTEM thread, the `_Refresher`, is the store's writer: it applies the pages this
process wrote (`vault.on_track`), reads the catalog again when `catalog.yaml` changes, and runs a
stat scan every SCAN_S for edits made outside Keepfold. A request that wrote waits in `get` (at
most SETTLE_S) until the refresher has applied it. The vectors, when a model is installed, are
written by one SYSTEM job, `save_snapshots`, which `team_parts` offers to the server (add
"spaces" to `server.PARTS`): it refreshes each store, then embeds. SYSTEM is used only in the
functions `SYSTEM_ALLOWED` in ee/keepfold_business/tests/test_threats_isolation.py names: create,
ensure_personal, delete, delete_personal, Indexes, save_snapshots, refresh and the _Refresher."""

from __future__ import annotations

import logging
import os
import re
import shutil
import threading
import time
import weakref
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from keepfold import index_store, seams, taint
from keepfold.catalog import CATALOG, Catalog
from keepfold.index import Index
from keepfold.vault import ID_RE, Vault, VaultError

log = logging.getLogger(__name__)
REF_RE = re.compile(r"@([a-z0-9][a-z0-9.-]{0,80})/([a-z0-9][a-z0-9.-]{0,80})")
RESERVED = ("users", "server")
SNAPSHOT_EVERY_S = 300.0
VECTOR_SECONDS = 20.0  # what the snapshot job may spend embedding one space per run
# shortcut: one refresher thread serves every space in turn, so a first build of a big space
# delays the others' writes; give each space its own thread when a team has several large ones.
SCAN_S = 5.0  # the refresher's stat scan: edits made outside Keepfold show within this long
TICK_S = 0.2  # how often the refresher looks for pages this process wrote
SETTLE_S = 2.0  # a request that wrote waits at most this long for its pages to be applied
BUILD_S = 60.0  # the first request for a space waits at most this long for its first build
RETRY_S = 5.0  # a space whose refresh failed is tried again after this long
PERSONAL = None  # `Indexes.get(view, PERSONAL)`: the View's own personal space


def _root(root) -> Path:
    """The resolved team root."""
    return Path(root).resolve()  # View.personal is resolved, and the filter compares paths


def personal_root(root, user_id: str) -> Path:
    """`<team>/users/<user-id>`; a ValueError for anything that is not a user id."""
    if not (isinstance(user_id, str) and user_id.startswith("u-") and ID_RE.fullmatch(user_id)):
        raise ValueError("not a user id")
    return _root(root) / "users" / user_id


def _check_sid(sid) -> str:
    """`sid` when it is a lowercase slug that is not reserved, else a ValueError."""
    if (
        not (isinstance(sid, str) and ID_RE.fullmatch(sid))
        or sid in RESERVED
        or sid.startswith("u-")
    ):
        raise ValueError("a space id is a lowercase slug, not users, server or u-…")
    return sid


def space_root(root, sid: str) -> Path:
    """`<team>/spaces/<space-id>`; a ValueError for a reserved or malformed id."""
    return _root(root) / "spaces" / _check_sid(sid)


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
            for folder in Vault.dirs("me"):  # the room folder and the legacy one
                with suppress(OSError):
                    (path / folder).rmdir()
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
    `read_path` (the root contains them all). `init` calls it once; a marked root is left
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
    _REFRESHER.forget(path)  # first: no refresh opens the store of a folder that is going
    index_store.release_root(path)  # an open search index file keeps a Windows folder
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


CLIENT_PREFIX = "client-"


def _import_client(
    root, store, slug: str, src, tier, *, actor: str, dry_run: bool, via: str
) -> dict:
    """One client's Source into that client's own space, made when missing (`import_clients`)."""
    import tempfile

    from keepfold import sources
    from keepfold_business import audit, teamimport

    sid, path = CLIENT_PREFIX + slug, space_root(root, CLIENT_PREFIX + slug)
    row = store.spaces_get(sid)
    if row is not None and row["deleted_at"] is not None:
        raise ValueError("that client's space was deleted (ids are never reused)")
    if row is not None and not (path / seams.MARKER).is_file():
        raise ValueError("that client's space has no vault")
    if row is None and dry_run:  # nothing to compare with: an empty scratch vault
        with tempfile.TemporaryDirectory() as scratch:
            return sources.run(Vault(Path(scratch)), src, tier, True)
    if row is None:
        create(root, store, sid, slug, actor)
        audit.record(root, "space.create", actor=actor, via=via, space=sid)
    with teamimport._system(root):
        r = sources.run(Vault(path), src, tier, dry_run)
    if not dry_run:
        audit.record(
            root,
            "import.run",
            actor=actor,
            via=via,
            space=sid,
            meta={
                "tool": src.id,
                "read": r["read"],
                "imported": r["imported"],
                "updated": r["updated"],
                "duplicate": r["duplicate"],
            },
        )
    return r


def import_clients(
    root,
    store,
    srcs: dict,
    actor: str,
    *,
    dry_run: bool = False,
    via: str = "cli",
    tier: str = "normal",
) -> dict[str, dict]:
    """Each client's Source (`keepfold.importers.tally_sources` / `gst_sources`: slug ->
    Source) runs into that client's own space `client-<slug>`, made when missing. A client's
    pages go nowhere else: not into another client's space, not into a personal space. Who may
    read them is the space's grants (none until an admin adds some); `tier` "normal" because
    the grants, not the page flag, are the wall (a private page is a marker to every reader).
    A dry run writes nothing, not even the space. Audit: one `import.run` per client, counts
    only."""
    from keepfold import sources

    t = sources.tier(tier)
    return {
        slug: _import_client(root, store, slug, src, t, actor=actor, dry_run=dry_run, via=via)
        for slug, src in srcs.items()
    }


# ---- one store per space, one view per request path ---------------------------------------------


class _Watch:
    """A space's search store as this process keeps it level with the files. Everything that
    writes (`step`) runs as SYSTEM, on the refresher's thread or in `refresh` and the job; a
    request thread only reads `built`, `cat` and `withheld` and calls `settle`."""

    def __init__(self, path: Path):
        self.path = path
        self.vault = Vault(path)
        self.store = index_store.IndexStore.open(self.vault)
        self.cat: Catalog | None = None
        self.stamp: tuple[int, int] | None = None  # (mtime_ns, size) of catalog.yaml as loaded
        self.built = False  # the first full sync is done
        self.gone = False  # the vault was removed: nothing opens its store again
        self.scanned = 0.0  # when the last stat scan finished (time.monotonic)
        self.retry_at = 0.0
        self.want_withhold = False  # a personal space: its private me/ pages stay out of its views
        self.withheld: frozenset[str] = frozenset()
        self.users: weakref.WeakSet = weakref.WeakSet()  # the Indexes (and the job) using it
        self.owner: _View | None = None  # the view the vectors job reads, built once

    def _stamp(self) -> tuple[int, int] | None:
        try:
            st = os.stat(self.vault.root / CATALOG)
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size

    def stale(self) -> bool:
        """Is something waiting for the refresher: pages this process wrote, or a new catalog?
        A stat of one file and a set test: no scan. Call with the store's lock held."""
        return self.store.pending() or self._stamp() != self.stamp

    def _reload_catalog(self, stamp: tuple[int, int] | None) -> None:
        """Read catalog.yaml again; a catalog that does not parse keeps the last good one, and is
        not parsed again until the file moves."""
        try:
            self.cat = Catalog.load(self.vault)
        except VaultError as e:
            log.warning("catalog not read in a space: %s", e.code)
            self.cat = self.cat or Catalog(self.vault)
        self.stamp = stamp

    def _refresh_withheld(self) -> None:
        """The ids of the personal pages that stay out of this space's views."""
        from keepfold import profiles

        self.withheld = frozenset(profiles.withheld(self.vault, None))

    def step(self, now: float, scan: bool = False) -> int:
        """Bring the store level with the files (SYSTEM only: the caller sets it). A scan when
        `scan`, on the first build, after a catalog change or SCAN_S after the last one; else
        only the pages this process wrote. How many pages changed."""
        st = self.store
        with st.lock:  # a waiter in `settle` gets this lock only when the step is whole
            if self.gone or (now < self.retry_at and not scan):
                return 0
            stamp = self._stamp()
            moved = stamp != self.stamp or self.cat is None
            scan = scan or moved or not self.built or now - self.scanned >= SCAN_S
            if not scan and not st.pending():
                return 0
            if moved:
                self._reload_catalog(stamp)
            st.catalog = self.cat
            n = len(st.sync(self.cat, None if scan else ()))
            st.poll()
            if scan:
                self.scanned = time.monotonic()
            if self.want_withhold and (n or not self.built):
                self._refresh_withheld()
            # shortcut: a store another process holds busy for 5 s makes `sync` return empty and
            # this mark the first build done; the next scan finds the pages. Check when it bites.
            self.built = True
            return n

    def settle(self) -> None:
        """Wait until the refresher has applied what is waiting (a page this process wrote, a
        new catalog): SETTLE_S at most, so a request that wrote reads its own write. The first
        request for a space waits for its first build (BUILD_S at most; VaultError busy after)."""
        deadline = time.monotonic() + (SETTLE_S if self.built else BUILD_S)
        while True:
            if self.store.lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
                try:  # a step that is running holds the lock, so this sees it whole
                    if self.built and not self.stale():
                        return
                finally:
                    self.store.lock.release()
            if time.monotonic() >= deadline:
                break
            _REFRESHER.poke()
            time.sleep(0.005)
        if not self.built:
            raise VaultError("busy", "This space is still being indexed; try again shortly.")

    def make_owner(self) -> _View:
        """The view with nothing withheld, for the vectors job; built on first use."""
        if self.owner is None:
            self.owner = _View(self, None)
        return self.owner


class _View(Index):
    """A core `Index` over a space's shared store that can only read: it never syncs, scans or
    writes (the `_Refresher` is the writer), takes the catalog and the withheld ids from its
    `_Watch`, and sees other processes' commits by `PRAGMA data_version`. `save` is False, so the
    compatibility `save_snapshot` and `dirty` do nothing."""

    def __init__(self, watch: _Watch, withhold):
        self._w = watch
        # save=True opens the vault's shared store (False would make a private in-memory copy);
        # `save` is False after, so the view never saves the compatibility snapshot
        super().__init__(watch.vault, None, withhold=withhold, save=True)
        self.save = False

    catalog = property(lambda self: self._w.cat, lambda self, value: None)

    def refresh(self, scan: bool = True) -> int:
        self._fresh()
        return 0

    def _fresh(self) -> None:
        self._store.poll()
        self._settle_withhold()


class _Refresher:
    """The one writer of the spaces' stores (SYSTEM): a daemon thread that, every TICK_S, steps
    each watched space. Requests and the vectors job only wait for it."""

    def __init__(self):
        self._watches: dict[Path, _Watch] = {}
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._wake = threading.Event()

    def watch(self, path: Path, user, personal: bool = False) -> _Watch:
        with self._lock:
            w = self._watches.get(path)
            if w is None:
                w = self._watches[path] = _Watch(path)
            w.users.add(user)
            w.want_withhold = w.want_withhold or personal
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name="keepfold-spaces", daemon=True
                )
                self._thread.start()
        return w

    def poke(self) -> None:
        self._wake.set()

    def under(self, root: Path) -> list[_Watch]:
        with self._lock:
            return [w for p, w in self._watches.items() if p.is_relative_to(root)]

    def forget(self, path: Path) -> None:
        """Stop serving the vault at `path` and everything under it (it is being removed): a
        step that is running finishes first, and none opens its store again."""
        with self._lock:
            gone = [
                self._watches.pop(p) for p in [p for p in self._watches if p.is_relative_to(path)]
            ]
        for w in gone:
            with w.store.lock:
                w.gone = True

    def _tick(self, w: _Watch, now: float) -> None:
        """Step one watch; a failure is logged by type only (a page's text can be in the message)
        and retried later. A watch nobody uses, or whose folder is gone, is dropped."""
        try:
            w.step(now)
        except Exception as e:  # noqa: BLE001
            log.error("space refresh failed: %s", type(e).__name__)
            w.retry_at = now + RETRY_S
        if not w.users or not w.path.is_dir():
            with self._lock:
                if self._watches.get(w.path) is w:
                    del self._watches[w.path]

    def _run(self) -> None:
        from keepfold_business import access

        with seams.acting_as(access.SYSTEM):
            while True:
                self._wake.wait(TICK_S)
                self._wake.clear()
                with self._lock:
                    watches = list(self._watches.values())
                now = time.monotonic()
                for w in watches:
                    self._tick(w, now)


_REFRESHER = _Refresher()


class _Job:
    """The user the vectors job registers its watches under, so they stay as long as the process."""


_JOB = _Job()


@dataclass
class _Slot:
    lock: threading.Lock = field(default_factory=threading.Lock)
    index: Index | None = None


_LIVE: weakref.WeakSet[Indexes] = weakref.WeakSet()


class Indexes:
    """One `_View` per vault under a team root, over that vault's store, and a lock per vault.
    `get` is the only way in: it checks the View, waits for what the refresher has yet to apply,
    and every use of the index is gated again by the core. It never scans and never writes."""

    def __init__(self, root):
        self.root = _root(root)
        self._spaces = self.root / "spaces"
        self._slots: dict[Path, _Slot] = {}
        _LIVE.add(self)

    def get(self, view, sid: str | None) -> tuple[Index, threading.Lock]:
        """The index of shared space `sid` (it must be in `view.read`) or, for `PERSONAL`, of the
        View's own space. VaultError unknown_id for a space the View lacks, a missing folder, or
        one without the team marker (a folder the gate does not guard is never served); busy
        when the space's first build is not done in BUILD_S. Call the index inside `with lock:`."""
        if sid is PERSONAL:
            path = view.personal
        elif sid in view.read:
            path = self._spaces / _check_sid(sid)  # `self.root` is resolved once, not per call
        else:
            raise VaultError("unknown_id", "No such space.")
        if not (path.is_dir() and seams.business_mode(path)):  # a mark is cached for a few seconds
            raise VaultError("unknown_id", "No such space.")
        w = _REFRESHER.watch(path, self, sid is PERSONAL)
        w.settle()
        slot = self._slots.setdefault(path, _Slot())
        with slot.lock:
            if slot.index is None:
                slot.index = _View(w, (lambda _idx, w=w: w.withheld) if sid is PERSONAL else None)
        return slot.index, slot.lock

    def drop(self, path: Path) -> None:
        """Forget the index of a vault that was removed (frees its in-memory copy of the pages)."""
        slot = self._slots.pop(Path(path), None)
        if slot is not None:
            with slot.lock:
                if slot.index is not None:
                    slot.index.close()
                    slot.index = None


# ---- the SYSTEM job ------------------------------------------------------------------------------


def refresh(root) -> None:
    """Bring the store of every space of this team that a request has opened level with its
    files now, by a stat scan, as SYSTEM (the refresher does it every SCAN_S; this is for a caller
    that just edited files outside Keepfold). It returns nothing: a count of changed pages would
    tell any caller whether another space changed."""
    from keepfold_business import access

    with seams.acting_as(access.SYSTEM):
        for w in _REFRESHER.under(_root(root)):
            w.step(time.monotonic(), scan=True)


def _save_one(path: Path) -> bool:
    """One space: its store brought level with its files, then its vectors when a model is
    installed (never downloaded). True when a page was applied or the vectors changed. Builds
    no `Index`: the watch's own view, made once, serves the vectors."""
    from keepfold import semantic

    w = _REFRESHER.watch(path, _JOB)
    changed = w.step(time.monotonic(), scan=True) > 0
    if (embed := semantic.embedder_at(path)) is not None:
        dim = len(embed(["keepfold"])[0])
        model = semantic.model_of(embed, dim)
        before = semantic.stamp(path, model)
        semantic.vectors(
            w.make_owner(), embed, dim, VECTOR_SECONDS, heads=VECTOR_SECONDS, save_every=5.0
        )
        changed |= semantic.stamp(path, model) != before
    return changed


def save_snapshots(root) -> int:
    """Bring the store (and the vectors) of every shared space level with its pages, as SYSTEM:
    the vectors' one writer, and a second hand to the refresher for the stores. A space that
    fails is logged by type only and the rest go on. Returns how many spaces changed."""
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
    """No routes; the job that keeps each space's store and vectors current."""
    from keepfold_business.server import Job

    return [], [
        Job(
            "spaces.snapshots", lambda: save_snapshots(root), every=SNAPSHOT_EVERY_S, on_start=False
        )
    ]
