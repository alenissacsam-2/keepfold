"""Reading the store: the row map, bodies, folds, and the poll for other processes' commits."""

from __future__ import annotations

import contextlib
import json
import logging
import sqlite3
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from . import consts, lazy
from .consts import OPEN
from .host import WritesHost
from .lazy import LazyRow

if TYPE_CHECKING:
    from . import IndexStore

log = logging.getLogger(__name__)


class _ReadsMixin(WritesHost):
    """Process-wide row maps and the read-time folds over them."""

    # ---- reading the store ------------------------------------------------------------

    def rows(self) -> Mapping[str, dict]:
        """id -> {kind, title, fields, body} of the open pages, one copy per process."""
        with self.lock:
            if self._rows is None:
                self._load_rows()
            assert self._rows is not None
            return self._rows

    def _row(self, id: str, kind: str, title, fields: dict | str | None, body: str) -> dict:
        """One open page's row for `rows()`: with its body, or a LazyRow without it (`fields`:
        the stored JSON text, which a LazyRow decodes on first use, or the decoded dict)."""
        if self._lazy:
            return LazyRow(
                cast("IndexStore", self), id, kind, title, fields
            )  # the mixin is part of one
        return {"kind": kind, "title": title, "fields": fields, "body": body}

    def _load_rows(self) -> None:
        """Read every row of `pages` into the process-wide maps."""
        db = self.db
        rows, marks, rid = {}, {}, {}
        # above the threshold the load leaves the body column unread (it is most of the file)
        self._lazy = db.execute("SELECT count(*) FROM pages").fetchone()[0] > lazy.lazy_above()
        body_col = "''" if self._lazy else "body"
        for r in db.execute(f"SELECT id, state, kind, title, fields, {body_col}, rowid FROM pages"):
            rid[r[6]] = r[0]
            if r[1] == OPEN:
                rows[r[0]] = self._row(
                    r[0], r[2], r[3], r[4] if self._lazy else json.loads(r[4]), r[5]
                )
            else:
                marks[r[0]] = r[1]
        self._rows, self._marks, self._memos = rows, marks, {}
        self._bodies = (-1, {})
        self._id_of_path, self._stat_of_path, self._path_of_id = (
            None,
            {},
            {},
        )  # built again by `files`
        self._seen = (
            int(self._meta("gen") or 0),
            self._meta("epoch") or "",
            db.execute("PRAGMA data_version").fetchone()[0],
        )
        self.gen = self._seen[0]
        self._id_of_rowid = rid  # the load walked every row already

    def rowid_ids(self, fresh: bool = False) -> Mapping[int, str]:
        """rowid -> id of every page row (the rowid the search tables carry), one per process,
        updated in place by a write (`fresh`: read again, for a rowid the map lacks); read it,
        never change it."""
        with self.lock:
            self.rows()
            if fresh or self._id_of_rowid is None:
                self._id_of_rowid = dict(self.db.execute("SELECT rowid, id FROM pages"))
            return self._id_of_rowid

    def is_lazy(self) -> bool:
        """Do the rows of `rows()` hold no body (more pages than `lazy_above`)?"""
        self.rows()
        return self._lazy

    def remember_bodies(self, rowids: list[int]) -> None:
        """Hold the text of these pages (a find's winners, at most BODY_MEMO_MAX and
        BODY_MEMO_BYTES) for `body`, until a write moves the generation. Only a lazy store reads
        bodies one by one; not inside a write transaction, whose rows may yet roll back."""
        with self.lock:
            if not self.is_lazy() or self._depth or not rowids:
                return
            marks = ",".join("?" * len(rowids[: consts.BODY_MEMO_MAX]))
            got, size = {}, 0
            for id, body in self.db.execute(
                f"SELECT id, body FROM pages WHERE rowid IN ({marks}) AND state = 0",
                tuple(rowids[: consts.BODY_MEMO_MAX]),
            ):
                size += len(body)
                if size > consts.BODY_MEMO_BYTES:
                    break
                got[id] = body
            self._bodies = (self.gen, got)

    def body(self, id: str) -> str:
        """The stored text of the open page `id` ("" when it is gone): what a LazyRow reads."""
        # a hit takes no lock: the scan thread holds it in steps of milliseconds, and a find's
        # origin tags would queue behind it (probed: 5-9 ms a hit). `_bodies` is replaced whole
        # and its dict never changes; a write transaction sets `_depth` and moves `gen`.
        gen, held = self._bodies
        if gen == self.gen and not self._depth and id in held:
            return held[id]
        with self.lock:
            r = self.db.execute(
                "SELECT body FROM pages WHERE id = ? AND state = 0", (id,)
            ).fetchone()
        return r[0] if r else ""

    def iter_bodies(self, kinds: Iterable[str] | None = None, titles: bool = False):
        """(id, body) of the open pages (of `kinds`; None: all) in rowid order, BATCH at a time,
        so a pass over every page holds one batch of text, never all of it. The lock is taken per
        batch, not across the pass: a page changed meanwhile is read as of its batch. `titles`:
        (id, title, body)."""
        kinds = tuple(kinds) if kinds is not None else None
        where = f" AND kind IN ({','.join('?' * len(kinds))})" if kinds else ""
        last = 0
        while kinds != () and (rows := self._body_batch(last, where, kinds or ())):
            yield from ((r[1], r[3], r[2]) if titles else (r[1], r[2]) for r in rows)
            last = rows[-1][0]

    def _body_batch(self, last: int, where: str, kinds: tuple) -> list:
        """One batch of (rowid, id, body, title) after rowid `last`, under the lock."""
        with self.lock:
            return self.db.execute(
                f"SELECT rowid, id, body, title FROM pages WHERE state = 0 AND rowid > ?{where} "
                "ORDER BY rowid LIMIT ?",
                (last, *kinds, consts.BATCH),
            ).fetchall()

    def markers(self) -> dict[str, int]:
        """id -> state of the private (1) and hidden-by-parent (2) pages (a copy)."""
        return dict(self.marked())

    def marked(self) -> Mapping[str, int]:
        """`markers`, the process-wide map itself: read it, never change it."""
        self.rows()
        return self._marks

    def files(self) -> tuple[Mapping[Path, str], Mapping[Path, tuple[int, int]]]:
        """(path -> id, path -> (mtime_ns, size)) of every page file, markers too: the maps
        `Index._ids` and `Index._stats` show, kept level with the store. Read, never change."""
        with self.lock:
            self.rows()
            if self._id_of_path is None:
                root = self.vault.root
                self._id_of_path, self._stat_of_path, self._path_of_id = {}, {}, {}
                for rel, id, mt, sz in self.db.execute("SELECT rel, id, mtime_ns, size FROM pages"):
                    path = root / rel
                    self._id_of_path[path], self._stat_of_path[path], self._path_of_id[id] = (
                        id,
                        (mt, sz),
                        path,
                    )
            return self._id_of_path, self._stat_of_path

    def _read_free(self, sql: str, fold):
        """`fold(rows)` of `sql` on a read-only connection of its own (never creating the file,
        which a release, forget or rebuild may have just removed), so the store's lock is free
        meanwhile. None when that cannot be done (no file, busy, gone): the caller then reads
        through the store's own connection, under the lock."""
        if self.path is None:
            return None
        from keepfold.index_ro import _uri

        con = None
        try:
            con = sqlite3.connect(_uri(self.path), uri=True, timeout=5.0)
            return fold(con.execute(sql))
        except sqlite3.Error:
            return None
        finally:
            if con is not None:
                with contextlib.suppress(sqlite3.Error):
                    con.close()

    def stat_by_rel(self, rels=None) -> dict[str, tuple[int, int]]:
        """rel -> (mtime_ns, size) of the page rows (markers too), read from the table: of `rels`
        only (the rows it lacks are left out), or of every row. What `scan_outside` and
        `_outside_picture` compare, without the Path maps `files` builds (600,000 entries and an
        8 s hold of the lock at 200,000 pages, on a store's first scan). The full read runs
        lock-free (`_read_free`): it is 4 s of lock at 1,000,000 rows, a stale picture is safe
        (see `scan_outside`), and `rels` reads, which are short and need the live rows, take
        the lock."""
        sql = "SELECT rel, mtime_ns, size FROM pages"
        if rels is None:
            got = self._read_free(sql, lambda rows: {rel: (mt, sz) for rel, mt, sz in rows})
            if got is not None:
                return got
        with self.lock:
            if rels is None:
                return {rel: (mt, sz) for rel, mt, sz in self.db.execute(sql)}
            rels, out = list(rels), {}
            for i in range(0, len(rels), consts.BATCH):
                part = rels[i : i + consts.BATCH]
                marks = ",".join("?" * len(part))
                out.update(
                    (rel, (mt, sz))
                    for rel, mt, sz in self.db.execute(f"{sql} WHERE rel IN ({marks})", part)
                )
            return out

    def count(self, open_only: bool = True) -> int:
        """How many pages the file holds: the open ones, or every row (markers too)."""
        with self.lock:
            return self.db.execute(
                "SELECT count(*) FROM pages" + (" WHERE state = 0" if open_only else "")
            ).fetchone()[0]

    def _memo(self, name: str, make):
        """`make()` once per store generation (the gen of the last commit or poll)."""
        with self.lock:
            hit = self._memos.get(name)
            if hit is None or hit[0] != self.gen:
                hit = self._memos[name] = (self.gen, make())
            return hit[1]

    def folded(self, name: str, kind: str, parse) -> dict[str, Any]:
        """id -> `parse(title, body)` for the open pages of `kind` where it is not None: the
        read-time fold of one kind of page, kept per page. The first call reads every body of
        the kind (BATCH at a time, the lock free between batches); later ones read only the pages
        and drops since the generation the last call saw (`pages.gen`, `gone`), so a write costs
        one page's parse, not a walk over every body. A store rebuilt, or a view too far behind
        (`gone_floor`), reads everything again. `parse` must depend on the title and body only.
        The dict is shared: read it, never change it. Withheld pages are the caller's to drop."""
        with self.lock:
            self.rows()
            gen, epoch = self.gen, self._meta("epoch") or ""
            floor = int(self._meta("gone_floor") or 0)
            hit = self._folds.get(name)
            if hit is not None and hit[0] == gen and hit[1] == epoch:
                return hit[2]
            fresh = hit is None or hit[1] != epoch or hit[0] < floor
            seen, got = (0, {}) if fresh else (hit[0], dict(hit[2]))
            if not fresh:  # drops first: a page dropped and made again comes back below
                for (id,) in self.db.execute("SELECT id FROM gone WHERE gen > ?", (seen,)):
                    got.pop(id, None)
        if fresh:  # every open page of the kind, in rowid order, as of `gen` or later
            self._fold_all(got, kind, parse)
        elif not self._fold_since(got, seen, kind, parse):
            return got  # released while it ran: nothing to keep
        with self.lock:  # as of `gen`: a write after it has a higher gen, read at the next call
            self._folds[name] = (gen, epoch, got)
        return got

    def _fold_all(self, got: dict, kind: str, parse) -> None:
        for id, title, body in self.iter_bodies((kind,), titles=True):
            if (v := parse(title, body)) is not None:
                got[id] = v

    def _fold_since(self, got: dict, seen: int, kind: str, parse) -> bool:
        """Parse the pages written since generation `seen` into `got`: a page that is gone,
        private or of another kind drops. False when the store was released meanwhile."""
        last = seen
        while True:  # one batch a lock hold; gens are unique, so `gen > last` loses none
            with self.lock:
                if self._db is None:
                    return False
                rows = self.db.execute(
                    "SELECT gen, id, state, kind, title, CASE WHEN state = 0 AND kind = ?1 "
                    "THEN body END FROM pages WHERE gen > ?2 ORDER BY gen LIMIT ?3",
                    (kind, last, consts.BATCH),
                ).fetchall()
            for _, id, state, k, title, body in rows:
                if state == OPEN and k == kind and (v := parse(title, body)) is not None:
                    got[id] = v
                else:
                    got.pop(id, None)
            if len(rows) < consts.BATCH:
                return True
            last = rows[-1][0]

    def flagged(self) -> frozenset[str]:
        """Ids of the domains, areas and concepts with their own `private: true`."""
        self.rows()
        return self._memo(
            "flagged",
            lambda: frozenset(
                i for (i,) in self.db.execute("SELECT id FROM pages WHERE flags <> 0 AND flags & 1")
            ),
        )

    def playbook_scopes(self) -> dict[str, object]:
        """id -> its own `scope:` (None: all) for every playbook page, marker or not."""
        self.rows()
        return dict(
            self._memo(
                "pscopes",
                lambda: {
                    i: json.loads(s)
                    for i, s in self.db.execute(
                        "SELECT id, pscope FROM pages WHERE pscope IS NOT NULL"
                    )
                },
            )
        )

    def space_marks(self) -> dict[str, tuple[str, str | None]]:
        """id -> (vault-relative path, own `space:` field) of every page the store holds. The
        field is None when absent and "" when it is not a plain string (keepfold.spaces reads
        "" as a space no app has, so a malformed field hides the page, never shows it)."""
        self.rows()

        def read() -> dict[str, tuple[str, str | None]]:
            sql = (
                "SELECT id, rel, json_type(fields, '$.space'), json_extract(fields, '$.space') "
                "FROM pages"
            )
            return {
                i: (rel, None if kind in (None, "null") else v if kind == "text" else "")
                for i, rel, kind, v in self.db.execute(sql)
            }

        return self._memo("space_marks", read)

    def poll(self) -> set[str]:
        """Take in what other processes committed since the last call or load (changed ids),
        found by `PRAGMA data_version`, which moves only for another connection's commits."""
        with self.lock:
            if self._rows is None:
                return set()
            dv = self.db.execute("PRAGMA data_version").fetchone()[0]
            if dv == self._seen[2]:
                return set()
            gen, epoch = int(self._meta("gen") or 0), self._meta("epoch") or ""
            seen = self._seen[0]
            if epoch != self._seen[1] or seen < int(self._meta("gone_floor") or 0):
                return self._reload_rows()  # rebuilt elsewhere, or too far behind
            changed = self._poll_gone(seen)
            changed |= self._poll_written(seen)
            self._seen, self.gen = (gen, epoch, dv), gen
            return changed

    def _reload_rows(self) -> set[str]:
        """Read every row again; the ids of the old and the new maps."""
        assert self._rows is not None  # callers hold the rows loaded
        old = set(self._rows) | set(self._marks)
        self._rows = None
        self._load_rows()
        assert self._rows is not None
        return old | set(self._rows) | set(self._marks)

    def _poll_gone(self, seen: int) -> set[str]:
        """Drop the pages other processes dropped since generation `seen`."""
        assert self._rows is not None  # callers hold the rows loaded
        changed: set[str] = set()
        for (id,) in self.db.execute("SELECT id FROM gone WHERE gen > ?", (seen,)):
            changed.add(id)
            self._rows.pop(id, None)
            self._marks.pop(id, None)
            self._id_of_rowid = None  # a tombstone does not carry the rowid
            if (
                self._id_of_path is not None
                and (path := self._path_of_id.pop(id, None)) is not None
            ):
                self._id_of_path.pop(path, None)
                self._stat_of_path.pop(path, None)
        return changed

    def _poll_written(self, seen: int) -> set[str]:
        """Take in the pages other processes wrote since generation `seen`."""
        assert self._rows is not None  # callers hold the rows loaded
        changed: set[str] = set()
        body_col = "''" if self._lazy else "body"
        for r in self.db.execute(
            f"SELECT id, state, kind, title, fields, {body_col}, rel, "
            "mtime_ns, size, rowid FROM pages WHERE gen > ?",
            (seen,),
        ):
            changed.add(r[0])
            if self._id_of_rowid is not None:
                self._id_of_rowid[r[9]] = r[0]
            if r[1] == OPEN:
                self._rows[r[0]] = self._row(
                    r[0], r[2], r[3], r[4] if self._lazy else json.loads(r[4]), r[5]
                )
                self._marks.pop(r[0], None)
            else:
                self._rows.pop(r[0], None)
                self._marks[r[0]] = r[1]
            if self._id_of_path is not None:
                self._set_file(r[6], r[0], r[7], r[8])
        return changed
