"""Writing the store: one transaction at a time, one page at a time."""

from __future__ import annotations

import contextlib
import json
import logging
import sqlite3

from keepfold import index_cols
from keepfold.index_cols import Derived, plain
from keepfold.vault import Note, is_private

from . import consts
from .consts import DROPPED, OPEN
from .schema import _VIEW_COLS, NEW

log = logging.getLogger(__name__)


class _Clash(Exception):
    """Another file already holds this id (a hand-made clash `keepfold doctor` lists)."""


class _WritesMixin:
    """The write transaction and the two page writers, `_put_page` and `_drop_page`."""

    # ---- transactions and the two writers ---------------------------------------------

    @contextlib.contextmanager
    def _tx(self):
        """One write transaction; nested calls join the outer one. The row map changes only
        when the outermost commits."""
        with self.lock:
            if self._depth:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            self.db.execute("BEGIN IMMEDIATE")
            self._depth = 1
            gen0 = self.gen = int(self._meta("gen") or 0)  # read under the write lock
            self._fold_last = self._fold_pos() if self._fold_on else None
            self._hot_armed = self._meta("hot_on") == "1"  # this transaction logs its page writes
            try:
                yield
                if self.gen != gen0:  # one write of it per transaction, not per page
                    self._set_meta("gen", str(self.gen))
                self.db.execute("COMMIT")
            except BaseException:
                with contextlib.suppress(sqlite3.Error):
                    self.db.execute("ROLLBACK")
                self._pending, self._pend_files, self._pend_rid = {}, {}, {}
                self.gen = gen0
                raise
            finally:
                self._depth = 0
            self._apply(self._pending, self._pend_files)
            self._pending, self._pend_files, self._pend_rid = {}, {}, {}

    def _apply(self, pending: dict, files: dict) -> None:
        """Take a committed transaction's changes into the process-wide maps (those loaded)."""
        if self._rows is not None:
            for id, ch in pending.items():
                if ch is None or ch[0] == DROPPED:
                    self._rows.pop(id, None)
                    self._marks.pop(id, None)
                elif ch[0] == OPEN:
                    self._rows[id] = ch[1]
                    self._marks.pop(id, None)
                else:
                    self._rows.pop(id, None)
                    self._marks[id] = ch[0]
        if self._rid is not None:
            for rowid, id in self._pend_rid.items():
                if id is None:
                    self._rid.pop(rowid, None)
                else:
                    self._rid[rowid] = id
        if self._p_id is not None:
            for rel, ch in files.items():
                if ch is None:
                    self._unset_file(rel)
                else:
                    self._set_file(rel, *ch)

    def _set_file(self, rel: str, id: str, mtime_ns: int, size: int) -> None:
        assert self._p_id is not None
        path = self.vault.root / rel
        if (old := self._id_p.get(id)) is not None and old != path:  # the id moved
            self._p_id.pop(old, None)
            self._p_stat.pop(old, None)
        self._p_id[path], self._p_stat[path], self._id_p[id] = id, (mtime_ns, size), path

    def _unset_file(self, rel: str) -> None:
        assert self._p_id is not None
        path = self.vault.root / rel
        if (id := self._p_id.pop(path, None)) is not None:
            self._p_stat.pop(path, None)
            if self._id_p.get(id) == path:  # not already given to the id's new file
                self._id_p.pop(id)

    def _bump(self) -> int:
        self.gen += 1
        return self.gen

    def _folding(self, rowid: int) -> bool:
        """Does the rebuild in batches already hold this row in its new tables? Then every write
        of the row goes to both sets (rows after `_fold_last` are read from `pages` later)."""
        return self._fold_last is not None and rowid <= self._fold_last

    def _unindex(self, rowid: int, id: str, state: int) -> None:
        """Take a page out of the search tables and the graph; `pages` still holds its old row."""
        for sfx in ("", NEW) if self._folding(rowid) else ("",):
            if state == OPEN:
                old = self.db.execute(
                    f"SELECT {', '.join(_VIEW_COLS)} FROM fts_v{sfx} WHERE rowid = ?", (rowid,)
                ).fetchone()
                if old is not None:
                    self.db.execute(
                        f"INSERT INTO fts{sfx}(fts{sfx}, {', '.join(_VIEW_COLS)}) VALUES "
                        f"('delete', {', '.join('?' * len(_VIEW_COLS))})",
                        old,
                    )
            self.db.execute(f"DELETE FROM phon{sfx} WHERE rowid = ?", (rowid,))
            self.db.execute(f"DELETE FROM phw{sfx} WHERE rowid = ?", (rowid,))
        if self._hot_armed:  # the page's current text leaves `recent` with its row (privacy)
            self.db.execute("DELETE FROM recent WHERE rowid = ?", (rowid,))
        self.db.execute("DELETE FROM nodes WHERE id = ?", (id,))
        self.db.execute("DELETE FROM edges WHERE src = ?", (id,))
        self.db.execute("DELETE FROM ment WHERE src = ?", (id,))

    def _del_derived(self, rowid: int) -> None:
        self.db.execute("DELETE FROM derived WHERE rowid = ?", (rowid,))
        if self._folding(rowid):
            self.db.execute("DELETE FROM derived_new WHERE rowid = ?", (rowid,))

    def _index_row(self, sfx: str, rowid: int, id: str, kind: str, body: str, d: Derived) -> None:
        """An open page's `derived`, `fts`, `phon` and `phw` rows in the tables under `sfx`."""
        c = self.db
        same = (d.raw[0], d.raw[1], d.raw[2], body, d.raw[3])
        dc = d.cols
        row = [
            None if a == b else a
            for a, b in zip((dc[0], dc[1], dc[2], dc[3], dc[6]), same, strict=True)
        ]
        row += [dc[4] or None, dc[5] or None]
        if any(x is not None for x in row):
            c.execute(f"INSERT INTO derived{sfx} VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (rowid, *row))
        # what the view will serve for this row: `_unindex` deletes it back by those values
        c.execute(
            f"INSERT INTO fts{sfx}({', '.join(_VIEW_COLS)}) VALUES "
            f"({', '.join('?' * len(_VIEW_COLS))})",
            (rowid, id, kind, *dc[:4], dc[4] or None, dc[5] or None, dc[6]),
        )
        if sfx == "" and self._hot_armed:  # the same row, for the hot postings' overlay
            c.execute(
                "INSERT INTO recent(rowid, title, aliases, headings, body, hnames, hbody, "
                "summary) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (rowid, *dc[:4], dc[4] or None, dc[5] or None, dc[6]),
            )
        c.execute(
            f"INSERT INTO phon{sfx}(rowid, id, names, body, latin) VALUES (?, ?, ?, ?, ?)",
            (rowid, id, *d.phon),
        )
        if d.words:
            c.execute(
                f"INSERT INTO phw{sfx}(rowid, id, words) VALUES (?, ?, ?)", (rowid, id, d.words)
            )

    def _put_page(
        self,
        rel: str,
        kind: str,
        mtime_ns: int,
        size: int,
        note: Note,
        state: int,
        confirmed: int = 1,
        hash: bytes | None = None,
        derived: Derived | None = None,
        reindex: bool = False,
    ) -> int:
        """Write one page: the row with its stat, and for an open page its search columns,
        phonetic rows, node and edges, in one transaction. A marker (`state` 1 or 2) keeps
        the id, stat and flags and no text. `reindex`: the search tables are new, so nothing
        is taken out first. Returns the rowid. Forget (F2) rewrites a page that held a redacted
        phrase through this and `_drop_page`, then calls `scrub`."""
        with self._tx():
            c = self.db
            rows = c.execute(
                "SELECT rowid, id, state, rel FROM pages WHERE rel = ? OR id = ?", (rel, note.id)
            ).fetchall()
            old = next((r[:3] for r in rows if r[3] == rel), None)
            if len(rows) > (old is not None):
                raise _Clash(note.id)  # another file holds this id
            if old is not None:
                self._lost_text |= old[2] == OPEN and state != OPEN
                self._rewrote = True
                if reindex:
                    c.execute("DELETE FROM edges WHERE src = ?", (note.id,))
                    c.execute("DELETE FROM ment WHERE src = ?", (note.id,))
                else:
                    self._unindex(*old)
            f = note.fields
            flags = 1 if is_private(note) and note.kind in ("domain", "area", "concept") else 0
            tags = f.get("tags")  # prime.PLAYBOOK_TAG; kept for marker pages too
            pscope = (
                json.dumps(plain(f.get("scope")))
                if note.kind == "note"
                and "playbook" in (tags if isinstance(tags, list) else [tags])
                else None
            )
            mconcepts = (
                json.dumps(plain(f.get("concepts") or [])) if note.kind == "mistake" else None
            )
            gen = self._bump()
            d = None
            if state == OPEN:
                d = derived or index_cols.derive(note)
                fields = plain(f)
                text = (
                    d.raw[0],
                    d.raw[1],
                    d.raw[2],
                    d.raw[3],
                    note.body,
                    json.dumps(fields, ensure_ascii=False),
                    (index_cols.edge_targets(f["parent"]) or [""])[0] if f.get("parent") else None,
                    str(f.get("domain") or ""),
                )
            else:
                text = (None,) * 8
            vals = (
                note.id,
                rel,
                kind,
                mtime_ns,
                size,
                hash,
                confirmed,
                state,
                *text,
                pscope,
                mconcepts,
                flags,
                gen,
            )
            cols = (
                "id, rel, kind, mtime_ns, size, hash, confirmed, state, title, aliases, "
                "headings, summary, body, fields, parent, domain, pscope, mconcepts, "
                "flags, gen"
            )
            if old is None:
                rowid = c.execute(
                    f"INSERT INTO pages({cols}) VALUES ({', '.join('?' * 20)})", vals
                ).lastrowid
            else:
                rowid = old[0]
                sets = ", ".join(f"{x.strip()} = ?" for x in cols.split(","))
                c.execute(f"UPDATE pages SET {sets} WHERE rowid = ?", (*vals, rowid))
            if old is not None:
                self._del_derived(rowid)
            if self._hot_armed:
                c.execute("INSERT INTO hot_chg VALUES (?, ?)", (rowid, gen))
            self._pend_files[rel] = (note.id, mtime_ns, size)
            self._pend_rid[rowid] = note.id
            if d is None:
                self._pending[note.id] = (state, None)
                return rowid
            self._index_row("", rowid, note.id, kind, note.body, d)
            if self._folding(rowid):
                self._index_row(NEW, rowid, note.id, kind, note.body, d)
            c.execute("INSERT OR REPLACE INTO nodes VALUES (?, ?, ?)", (note.id, kind, d.raw[0]))
            if d.edges:
                c.executemany(
                    "INSERT INTO edges VALUES (?, ?, ?)", [(note.id, t, key) for t, key in d.edges]
                )
            self._pending[note.id] = (OPEN, self._row(note.id, kind, d.raw[0], fields, note.body))
            return rowid

    def _drop_page(self, rel: str) -> str | None:
        """Remove the page held at `rel` from every table, with FTS5 secure-delete (forget
        calls this, F2); a tombstone tells other processes. Returns its id, or None."""
        with self._tx():
            old = self.db.execute(
                "SELECT rowid, id, state FROM pages WHERE rel = ?", (rel,)
            ).fetchone()
            if old is None:
                return None
            self._rewrote = True
            self._unindex(*old)
            self._del_derived(old[0])
            self.db.execute("DELETE FROM pages WHERE rowid = ?", (old[0],))
            gen = self._bump()
            if self._hot_armed:
                self.db.execute("INSERT INTO hot_chg VALUES (?, ?)", (old[0], gen))
            self.db.execute("INSERT INTO gone VALUES (?, ?)", (old[1], gen))
            if gen % 1000 == 0:
                self.db.execute("DELETE FROM gone WHERE gen <= ?", (gen - consts.GONE_KEEP,))
                self._set_meta("gone_floor", str(max(0, gen - consts.GONE_KEEP)))
            self._pending[old[1]] = (DROPPED, None)
            self._pend_files[rel] = None
            self._pend_rid[old[0]] = None
            return old[1]


__all__ = ("_Clash",)
