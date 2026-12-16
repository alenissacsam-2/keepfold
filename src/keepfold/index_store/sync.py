"""Bringing the store level with the vault's files: read, derive and write what changed."""

from __future__ import annotations

import hashlib
import json
import logging
import multiprocessing
import os
import sqlite3
import time
from collections.abc import Iterable, Mapping
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import NamedTuple

from ruamel.yaml.comments import CommentedMap

from keepfold import callgate, index_cols, index_parse, seams
from keepfold import vault as vault_mod
from keepfold.index_cols import Derived
from keepfold.vault import Note, is_private

from . import consts
from .consts import HIDDEN, HIDING_KINDS, OPEN, PRIVATE
from .dbutil import _busy, _corrupt, _unlink
from .writes import _Clash

log = logging.getLogger(__name__)


class _Prep(NamedTuple):
    """A page read and derived, outside any transaction, ready for `_put_page`."""

    rel: str
    kind: str
    mtime_ns: int
    size: int
    note: Note
    derived: Derived
    confirmed: int
    hash: bytes | None


def _make_pool(workers: int):
    """Spawn, not fork: the parent holds sqlite connections and threads."""
    return ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn"))


def _now_ns() -> int:
    return time.time_ns()


def _hash(data: bytes) -> bytes:
    return hashlib.blake2b(data, digest_size=16).digest()


class _SyncMixin:
    """Read, derive and write the pages that changed on disk."""

    # ---- bringing the store level with the vault --------------------------------------

    def mark_dirty(self, path: Path) -> None:
        """The `Vault._track` callback: `sync` reads this file next time (a page file only)."""
        if self._rel_kind(path) is not None:
            with self.lock:
                self._dirty.add(Path(path))

    def pending(self) -> bool:
        """Has this process written a page file `sync` has not read yet?"""
        return bool(self._dirty)

    def _read(self, path: Path, kind: str, data: bytes | None) -> Note:
        """The page at `path`: from `data` when given (the bytes its hash covers), else through
        the vault's parse cache (the planner and levels then reuse the parse)."""
        if data is None:
            return self.vault._parse(self.vault._contained(path), kind)
        from keepfold import vault as vault_mod

        self.vault._contained(path)
        text = data.decode("utf-8")
        parts = vault_mod._split(text)
        return Note(
            path,
            kind,
            path.stem,
            CommentedMap() if parts is None else vault_mod._load_fm(parts[1]),
            text if parts is None else parts[3],
        )

    def _prepare(
        self,
        rel: str,
        kind: str,
        path: Path,
        mt: int,
        sz: int,
        start: int,
        force: bool,
        snap: Mapping | None,
        errors: list[str],
    ) -> _Prep | None:
        """Read and derive one page outside any transaction; None when it does not parse (its
        error type goes to `errors`)."""
        racy = mt > start - consts.RACY_NS
        note = h = None
        try:
            if snap is not None and not racy and not force:
                from keepfold.index import _snap_note

                note = _snap_note(snap.get(f"{path.parent.name}/{path.name}"), path, kind, (mt, sz))
            if note is None:
                data = path.read_bytes() if racy or force else None
                note = self._read(path, kind, data)
                h = _hash(data) if racy and data is not None else None
            return _Prep(rel, kind, mt, sz, note, index_cols.derive(note), 0 if racy else 1, h)
        except Exception as e:  # noqa: BLE001  (YAML, encoding, containment: skip the page)
            errors.append(type(e).__name__)
            # the page and the error's class and line: never the page's text
            log.warning("not indexing %s: %s", rel, vault_mod.parse_error(e))
            self._bad[rel] = (mt, sz)
            return None

    def _state_of(self, prep: _Prep, hidden: set[str]) -> int:
        return PRIVATE if is_private(prep.note) else HIDDEN if prep.note.id in hidden else OPEN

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
            dirty, self._dirty = self._dirty, set()
            wanted = None if paths is None else {Path(p) for p in paths} | dirty
            if self._bad_check:  # the background quick_check failed
                self.quarantine("quick_check")
                wanted, outside = None, None
            for attempt in (0, 1):
                try:
                    self._levels()
                    return self._sync(catalog, wanted, dirty, outside)
                except sqlite3.DatabaseError as e:
                    if _busy(e):
                        log.warning("index store busy, will retry")
                        self._dirty |= wanted if wanted is not None else dirty
                        return set()
                    if not _corrupt(e) or attempt:
                        raise
                    self.quarantine(type(e).__name__)
                    wanted, outside = None, None
            return set()

    def _sync(
        self, catalog, wanted: set[Path] | None, dirty: set[Path], outside: tuple | None = None
    ) -> set[str]:
        start, errors, changed = _now_ns(), [], set()
        db, full = self.db, wanted is None
        snap = self._load_snapshot() if full and self._import_pending else None
        force = {r[0] for p in dirty if (r := self._rel_kind(p))}
        todo: list[tuple[str, str, Path, int, int, bool]] = []
        drops: list[str] = []
        if full:
            if outside is None:
                with callgate.no_rest():  # the lock is held: a rest would stall a tool call
                    seen = self._scan()
                stored = {
                    r[0]: r for r in db.execute("SELECT rel, mtime_ns, size, confirmed FROM pages")
                }
                self._bad = {r: st for r, st in self._bad.items() if r in seen}
            else:  # only the files the scan found different, against the stat kept per path
                seen, gone, unconf = outside
                have, root = self.files()[1], self.vault.root
                stored = {
                    rel: (rel, *st, 0 if rel in unconf else 1)
                    for rel in (*seen, *gone)
                    if (st := have.get(root / rel)) is not None
                }
                for rel in gone:
                    self._bad.pop(rel, None)
            drops = [rel for rel in stored if rel not in seen]
            for rel, (kind, mt, sz, p) in seen.items():
                row = stored.get(rel)
                same = row is not None and row[1] == mt and row[2] == sz
                if same and rel not in force and row[3]:
                    continue
                if not same and self._bad.get(rel) == (mt, sz) and rel not in force:
                    continue
                todo.append((rel, kind, Path(p), mt, sz, rel in force))
            # by name within each folder, folders in listing order: NTFS lists names sorted,
            # ext4 and APFS do not, and the rowids (FTS5's tie order) must not depend on the OS
            order = dict.fromkeys(t[0].rpartition("/")[0] for t in todo)
            dirs = {d: i for i, d in enumerate(order)}
            todo.sort(key=lambda t: (dirs[t[0].rpartition("/")[0]], t[0]))
        else:
            for path in sorted(wanted):
                if (rk := self._rel_kind(path)) is None:
                    continue
                try:
                    st = os.stat(path)
                except OSError:
                    drops.append(rk[0])
                    continue
                todo.append((rk[0], rk[1], path, st.st_mtime_ns, st.st_size, True))
        if len(todo) > 32:  # a build, not a refresh: open the files side by side first (the first
            from keepfold.vault import warm  # open of a new file waits for the antivirus scan)
            # kept for the parallel path too: 16 overlapping scans beat the 4 workers' own, and
            # their opens then hit scanned files (shortcut: one extra read per page; drop it if
            # a quiet-box 50k run is faster without it)

            warm(
                [
                    t[2]
                    for t in todo
                    if snap is None or f"{t[2].parent.name}/{t[2].name}" not in snap
                ]
            )
        gone_hiding = False
        if drops:
            with self._tx():
                for rel in drops:
                    row = db.execute("SELECT kind FROM pages WHERE rel = ?", (rel,)).fetchone()
                    gone_hiding |= row is not None and row[0] in HIDING_KINDS
                    if (i := self._drop_page(rel)) is not None:
                        changed.add(i)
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
            self._write(
                self._prepare_items(rest[i : i + consts.BATCH], start, snap, errors),
                hidden,
                changed,
            )
        if full or first or gone_hiding:
            changed |= self._settle_hidden(catalog)
        if full and self._meta("complete") != "1":
            with self._tx():
                self._set_meta("complete", "1")
            if snap is not None and self.mode == "disk":  # a memory store needs it next time
                from keepfold.index import SNAPSHOT

                _unlink(self.vault.root / SNAPSHOT)
        if full:
            self._import_pending = False
        if self._lost_text:  # a page turned private: its old text must not stay
            self.scrub()
        # a page changed: the WAL must not keep the frames of its old text. A store with a scan
        # thread leaves that to its idle step (F4: no wait on a big store's write path); one
        # without (a small store) truncates here, through the no-wait `_checkpoint`: busy
        # leaves `_rewrote` set for the next sync, a release or the exit flush
        if self._rewrote and not self.scanning() and self._checkpoint("TRUNCATE"):
            self._rewrote = False
        return changed

    def _prepare_items(
        self, items, start: int, snap, errors: list[str]
    ) -> list[tuple[_Prep | None, tuple]]:
        """The pages among `items` that need writing, read and derived outside any
        transaction. A row whose stat still matches but was taken inside the racy window is
        re-read and its hash compared: only a different hash re-parses. A page that does not
        parse comes back as None (its stored row must go)."""
        return [
            (
                self._prepare(
                    item[0], item[1], item[2], item[3], item[4], start, forced, snap, errors
                ),
                item,
            )
            for item, forced in self._need_parse(items, start)
        ]

    def _need_parse(self, items, start: int) -> list[tuple[tuple, bool]]:
        """(item, forced) of the `items` that must be parsed: the racy-row hash check lives
        here, so the serial and the parallel build skip exactly the same pages."""
        out = []
        for item in items:
            rel, kind, path, mt, sz, forced = item
            row = self.db.execute(
                "SELECT rowid, mtime_ns, size, confirmed, hash FROM pages WHERE rel = ?", (rel,)
            ).fetchone()
            if row and (row[1], row[2]) == (mt, sz) and not forced and not row[3]:
                try:
                    h = _hash(path.read_bytes())
                except OSError:
                    continue
                if h == row[4]:
                    if mt <= start - consts.RACY_NS:
                        self.db.execute(
                            "UPDATE pages SET confirmed = 1, hash = NULL WHERE rowid = ?", (row[0],)
                        )
                    continue
                forced = True
            out.append((item, forced))
        return out

    def _build_parallel(
        self, items, start: int, errors: list[str], hidden: set[str], changed: set[str]
    ) -> list:
        """Parse `items` in worker processes (`index_parse.parse_one`, one batch ahead of the
        writes); this process does every write, one transaction per batch of pages as the
        serial path does. Returns the items left for the serial path: all of them when no pool
        starts, those from the failed batch on when a worker dies."""
        n = min(4, (os.cpu_count() or 1) - 1)
        if n < 2:
            return items
        pool = None
        try:
            need = self._need_parse(items, start)
            pool = _make_pool(n)
            root = str(self.vault.root)  # each worker checks containment, as vault._contained
            jobs = [
                (rel, kind, str(path), mt > start - consts.RACY_NS, root)
                for (rel, kind, path, mt, _sz, _f), _forced in need
            ]
            ahead = pool.map(index_parse.parse_one, jobs[: consts.BATCH], chunksize=16)
            for i in range(0, len(need), consts.BATCH):
                cur = ahead
                ahead = (
                    pool.map(
                        index_parse.parse_one,
                        jobs[i + consts.BATCH : i + 2 * consts.BATCH],
                        chunksize=16,
                    )
                    if i + consts.BATCH < len(need)
                    else None
                )
                try:
                    results = list(cur)
                except Exception as e:  # noqa: BLE001  (a dead worker, a pool that is gone)
                    log.warning(
                        "parallel index build failed (%s) after %d of %d pages; finishing serially",
                        type(e).__name__,
                        i,
                        len(need),
                    )
                    return [it for it, _ in need[i:]]
                preps = []
                for res, (item, _forced) in zip(results, need[i : i + consts.BATCH], strict=True):
                    rel, kind, _p, mt, sz, _f = item
                    if res[0] == "ok":
                        racy = mt > start - consts.RACY_NS
                        preps.append(
                            (
                                _Prep(rel, kind, mt, sz, res[1], res[2], 0 if racy else 1, res[3]),
                                item,
                            )
                        )
                        continue
                    errors.append(res[1])
                    log.warning("not indexing %s: %s", rel, res[2])  # class and line only
                    self._bad[rel] = (mt, sz)
                    preps.append((None, item))
                self._write(preps, hidden, changed)
            return []
        except Exception as e:  # noqa: BLE001  (no pool: processes, pickling, spawn)
            if isinstance(e, sqlite3.Error):
                raise
            log.warning(
                "parallel index build unavailable (%s); building serially", type(e).__name__
            )
            return items
        finally:
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)

    def _write(self, preps, hidden: set[str], changed: set[str]) -> None:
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
                        self._state_of(prep, hidden),
                        prep.confirmed,
                        prep.hash,
                        prep.derived,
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
            data = json.loads((self.vault.root / SNAPSHOT).read_bytes())
            files = data["files"] if data.get("schema") == SNAPSHOT_SCHEMA else None
        except OSError, ValueError, AttributeError, KeyError:
            return None
        return files if isinstance(files, dict) else None

    def _hidden_with(self, catalog, preps, replaced: set[str]) -> set[str]:
        """planner.hidden over the stored pages (but those at `replaced` rels) and the `preps`
        about to be written: private domains, areas and concepts, what hangs under them, and
        mistakes about them."""
        from keepfold import planner  # lazy: planner imports catalog, which imports index

        db = self.db
        flagged = {
            i
            for i, rel in db.execute(  # `flags <> 0` is what the partial index serves
                "SELECT id, rel FROM pages WHERE flags <> 0 AND flags & 1"
            )
            if rel not in replaced
        }
        mistakes = [
            Note(
                Path(rel),
                "mistake",
                id,
                {
                    "concepts": json.loads(mc or "[]"),
                    **({"private": True} if st == PRIVATE else {}),
                },
                "",
            )
            for rel, id, mc, st in db.execute(
                "SELECT rel, id, mconcepts, state FROM pages WHERE kind = 'mistake'"
            )
            if rel not in replaced
        ]
        for prep, _ in preps:
            if prep is None:
                continue
            n = prep.note
            if is_private(n) and n.kind in ("domain", "area", "concept"):
                flagged.add(n.id)
            if n.kind == "mistake":
                mistakes.append(n)
        return planner.hidden(self.vault, catalog, flagged, mistakes)

    def _settle_hidden(self, catalog) -> set[str]:
        """Make the markers agree with planner.hidden: an open page that became hidden turns into
        a marker from its stored row; a marker that was lifted is read from its file again."""
        db = self.db
        hidden = self._hidden_with(catalog, [], set())
        state = dict(db.execute("SELECT id, state FROM pages WHERE state <> 0"))
        hide = [i for i in hidden if i not in state]  # open now, hidden by planner.hidden
        lift = [i for i, s in state.items() if s == HIDDEN and i not in hidden]
        changed: set[str] = set()
        start = _now_ns()
        for i in range(0, len(hide), consts.BATCH):
            ids = hide[i : i + consts.BATCH]
            with self._tx():
                for r in db.execute(
                    "SELECT rel, kind, mtime_ns, size, confirmed, hash, id, fields, body "
                    f"FROM pages WHERE state = 0 AND id IN ({','.join('?' * len(ids))})",
                    ids,
                ).fetchall():
                    note = Note(Path(r[0]), r[1], r[6], json.loads(r[7]), r[8])
                    self._put_page(r[0], r[1], r[2], r[3], note, HIDDEN, r[4], r[5])
                    changed.add(r[6])
        for i in range(0, len(lift), consts.BATCH):
            ids = lift[i : i + consts.BATCH]
            rows = db.execute(
                "SELECT rel, kind, mtime_ns, size FROM pages WHERE id IN "
                f"({','.join('?' * len(ids))})",
                ids,
            ).fetchall()
            errors: list[str] = []
            preps = [
                (
                    self._prepare(
                        rel, kind, self.vault.root / rel, mt, sz, start, True, None, errors
                    ),
                    (rel,),
                )
                for rel, kind, mt, sz in rows
            ]
            with self._tx():
                for prep, (rel,) in preps:
                    if prep is None:
                        if (id := self._drop_page(rel)) is not None:
                            changed.add(id)
                        continue
                    self._put_page(
                        rel,
                        prep.kind,
                        prep.mtime_ns,
                        prep.size,
                        prep.note,
                        PRIVATE if is_private(prep.note) else OPEN,
                        prep.confirmed,
                        prep.hash,
                        prep.derived,
                    )
                    changed.add(prep.note.id)
        return changed


__all__ = (
    "_Prep",
    "_make_pool",
    "_now_ns",
    "_hash",
)
