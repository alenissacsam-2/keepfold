"""Bringing the store level with the vault's files: read, derive and write what changed."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from collections.abc import Iterable, Mapping
from pathlib import Path

from keepfold import cachedir, callgate, seams
from keepfold.vault import page_key, warm

from . import consts, dbutil
from .consts import HIDING_KINDS
from .dbutil import _busy, _corrupt, _unlink
from .host import SyncHost
from .writes import _Clash

log = logging.getLogger(__name__)


class _SyncMixin(SyncHost):
    """Read, derive and write the pages that changed on disk."""

    # ---- bringing the store level with the vault --------------------------------------

    def mark_dirty(self, path: Path) -> None:
        """The `Vault._track` callback: `sync` reads this file next time (a page file only)."""
        if self._rel_kind(path) is not None:
            # not `lock`: a long sync holds that, and a click's write would wait for it
            with self._dirty_lock:
                self._dirty.add(Path(path))

    def pending(self) -> bool:
        """Has this process written a page file `sync` has not read yet?"""
        return bool(self._dirty)

    def sync(
        self, catalog, paths: Iterable[Path] | None = None, outside: tuple | None = None
    ) -> set[str]:
        """Bring the store level with the vault's files; returns the ids that changed. `paths`:
        only these files (plus any `mark_dirty` ones), each read afresh: the caller says they
        changed. None: a stat scan of every page file, which re-reads the files whose
        (mtime_ns, size) differ, the files this process marked dirty, and the unconfirmed rows
        whose content hash changed (racy stat). A busy store leaves the paths for next time;
        a damaged file is quarantined and rebuilt. `outside` (`scan_outside`'s): with `paths`
        None, the scan was done already, for the files it found different: (rel -> (kind,
        mtime_ns, size, path), the rels it found gone, the unconfirmed rels)."""
        if not seams.allowed(self.vault.root, "read"):  # an empty listing would drop every page
            return set()
        with self.lock:
            with self._dirty_lock:
                if outside is None:
                    dirty, self._dirty = self._dirty, set()
                else:  # its listing is older than any mark made since: they wait for the next sync
                    dirty = set()
            wanted = None if paths is None else {Path(p) for p in paths} | dirty
            if self._bad_check:  # the background quick_check failed
                self.quarantine("quick_check")
                wanted, outside = None, None
            for attempt in (0, 1):
                try:
                    self._levels()
                    return self._sync(catalog, wanted, dirty, outside)
                except sqlite3.DatabaseError as e:
                    if self._defer_if_busy(e, wanted, dirty):
                        return set()
                    if not _corrupt(e) or attempt:
                        raise
                    self.quarantine(type(e).__name__)
                    wanted, outside = None, None
            return set()

    def _defer_if_busy(
        self, e: sqlite3.DatabaseError, wanted: set[Path] | None, dirty: set[Path]
    ) -> bool:
        """A busy store leaves the paths for the next sync; True when `e` was that."""
        if not _busy(e):
            return False
        log.warning("index store busy, will retry")
        with self._dirty_lock:
            self._dirty |= wanted if wanted is not None else dirty
        return True

    def _sync(
        self, catalog, wanted: set[Path] | None, dirty: set[Path], outside: tuple | None = None
    ) -> set[str]:
        start, errors, changed = dbutil._now_ns(), [], set()
        full = wanted is None
        snap = self._load_snapshot() if full and self._import_pending else None
        force = {r[0] for p in dirty if (r := self._rel_kind(p))}
        todo, drops = self._list_full(outside, force) if full else self._list_wanted(wanted)
        if len(todo) > 32:  # a build, not a refresh
            self._warm_files(todo, snap)
        gone_hiding = self._drop_gone(drops, changed)
        # The pages that decide what is hidden go first, so no hidden page is ever written with
        # its text (it would linger in the WAL): flagged domains, areas and concepts, mistakes.
        first = [t for t in todo if t[1] in HIDING_KINDS]
        preps = self._prepare_items(first, start, snap, errors)
        # no other kind is ever hidden (planner.hidden names domains, areas, concepts, mistakes)
        hidden = (
            self._hidden_with(catalog, preps, {t[0] for t in first} | set(drops))
            if first
            else set()
        )
        self._write(preps, hidden, changed)
        rest = [t for t in todo if t[1] not in HIDING_KINDS]
        if snap is None and len(rest) >= consts.PARALLEL_MIN:
            rest = self._build_parallel(rest, start, errors, hidden, changed)
        for i in range(0, len(rest), consts.BATCH):
            batch = self._prepare_items(rest[i : i + consts.BATCH], start, snap, errors)
            self._write(batch, hidden, changed)
        if full or first or gone_hiding:
            changed |= self._settle_hidden(catalog)
        self._finish_sync(full=full, snap=snap)
        return changed

    def _list_full(self, outside: tuple | None, force: set[str]) -> tuple[list, list[str]]:
        """(todo, drops) of a full sync: the files whose stat differs from the store's row (or
        that this process wrote, `force`), and the stored rels no file is left for. `todo` items:
        (rel, kind, path, mtime_ns, size, forced)."""
        if outside is None:
            with callgate.no_rest():  # the lock is held: a rest would stall a tool call
                seen = self._scan()
            stored = {
                r[0]: r for r in self.db.execute("SELECT rel, mtime_ns, size, confirmed FROM pages")
            }
            self._bad = {r: st for r, st in self._bad.items() if r in seen}
        else:
            seen, stored = self._outside_picture(outside)
        todo = []
        for rel, (kind, mt, sz, p) in seen.items():
            row, forced = stored.get(rel), rel in force
            if row is not None and row[1] == mt and row[2] == sz:
                if row[3] and not forced:
                    continue  # the stat matches and was taken outside the racy window
            elif self._bad.get(rel) == (mt, sz) and not forced:
                continue  # a file that did not parse, unchanged since
            todo.append((rel, kind, Path(p), mt, sz, forced))
        # by name within each folder, folders in listing order: NTFS lists names sorted,
        # ext4 and APFS do not, and the rowids (FTS5's tie order) must not depend on the OS
        order = dict.fromkeys(t[0].rpartition("/")[0] for t in todo)
        dirs = {d: i for i, d in enumerate(order)}
        todo.sort(key=lambda t: (dirs[t[0].rpartition("/")[0]], t[0]))
        return todo, [rel for rel in stored if rel not in seen]

    def _outside_picture(self, outside: tuple) -> tuple[dict, dict]:
        """(seen, stored) for a sync of the files `scan_outside` found different, against the
        stat kept per path."""
        seen, gone, unconf = outside
        have, root = self.files()[1], self.vault.root
        stored = {
            rel: (rel, *st, 0 if rel in unconf else 1)
            for rel in (*seen, *gone)
            if (st := have.get(root / rel)) is not None
        }
        for rel in gone:
            self._bad.pop(rel, None)
        return seen, stored

    def _list_wanted(self, wanted: set[Path]) -> tuple[list, list[str]]:
        """(todo, drops) of a sync of named files: each is read afresh, or dropped when gone."""
        todo, drops = [], []
        for path in sorted(wanted):
            if (rk := self._rel_kind(path)) is None:
                continue
            try:
                st = os.stat(path)
            except OSError:
                drops.append(rk[0])
                continue
            todo.append((rk[0], rk[1], path, st.st_mtime_ns, st.st_size, True))
        return todo, drops

    @staticmethod
    def _warm_files(todo: list, snap: Mapping | None) -> None:
        """Open the files side by side first (the first open of a new file waits for the
        antivirus scan). Kept for the parallel path too: 16 overlapping scans beat the 4
        workers' own, and their opens then hit scanned files. shortcut: one extra read per page;
        drop it if a quiet-box 50k run is faster without it."""
        warm([t[2] for t in todo if snap is None or page_key(t[2]) not in snap])

    def _drop_gone(self, drops: list[str], changed: set[str]) -> bool:
        """Drop the pages whose files are gone; True when one of them could hide other pages."""
        gone_hiding = False
        if drops:
            with self._tx():
                for rel in drops:
                    row = self.db.execute("SELECT kind FROM pages WHERE rel = ?", (rel,)).fetchone()
                    gone_hiding |= row is not None and row[0] in HIDING_KINDS
                    if (i := self._drop_page(rel)) is not None:
                        changed.add(i)
        return gone_hiding

    def _finish_sync(self, *, full: bool, snap: Mapping | None) -> None:
        """What a sync ends with: the `complete` stamp of a first full build, the scrub of text
        that turned private, and the WAL."""
        if full and self._meta("complete") != "1":
            with self._tx():
                self._set_meta("complete", "1")
            if snap is not None and self.mode == "disk":  # a memory store needs it next time
                from keepfold.index import SNAPSHOT

                _unlink(cachedir.at(self.vault.root, SNAPSHOT))
        if full:
            self._import_pending = False
        if self._lost_text:  # a page turned private: its old text must not stay
            self.scrub()
        # a page changed: the WAL must not keep the frames of its old text. A store with a scan
        # thread leaves that to its idle step (no wait on a big store's write path); one
        # without (a small store) truncates here, through the no-wait `_checkpoint`: busy
        # leaves `_rewrote` set for the next sync, a release or the exit flush
        if self._rewrote and not self.scanning() and self._checkpoint("TRUNCATE"):
            self._rewrote = False

    def _write(self, preps, hidden: set[str], changed: set[str]) -> None:
        """Write one batch of prepared pages in one transaction; a page that stopped parsing leaves
        the index, two files with one id keep the first."""
        if not preps:
            return
        with self._tx():
            for prep, item in preps:
                rel = item[0]
                if prep is None:  # a page that stopped parsing leaves the index, as today
                    if (id := self._drop_page(rel)) is not None:
                        changed.add(id)
                    continue
                try:
                    self._put_page(
                        rel,
                        prep.kind,
                        prep.mtime_ns,
                        prep.size,
                        prep.note,
                        state=self._state_of(prep, hidden),
                        confirmed=prep.confirmed,
                        hash=prep.hash,
                        derived=prep.derived,
                    )
                except _Clash:
                    log.warning("two files share an id; the second is not indexed")
                    self._bad[rel] = (prep.mtime_ns, prep.size)
                    continue
                self._bad.pop(rel, None)
                changed.add(prep.note.id)

    def _load_snapshot(self) -> dict | None:
        """`.keepfold/index-snapshot.json`'s files (schema 1) for the one-time import; None
        when there is none or it cannot be read."""
        from keepfold.index import SNAPSHOT, SNAPSHOT_SCHEMA

        try:
            data = json.loads((cachedir.at(self.vault.root, SNAPSHOT)).read_bytes())
            files = data["files"] if data.get("schema") == SNAPSHOT_SCHEMA else None
        except OSError, ValueError, AttributeError, KeyError:
            return None
        return files if isinstance(files, dict) else None
