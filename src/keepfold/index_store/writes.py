"""Writing the store: one transaction at a time, one page at a time.

Every change to the tables goes through `_put_page` and `_drop_page` (forget's seam), inside a
transaction that also takes the page's stat, so a crash leaves each page either old or new.
The process-wide maps (rows, rowids, files) change only when the outermost transaction commits.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from typing import TYPE_CHECKING

from keepfold import index_cols
from keepfold.index_cols import Derived, plain
from keepfold.vault import Note, is_private

from . import consts
from .consts import DROPPED, FLAGGING_KINDS, OPEN
from .host import ConnectionHost
from .schema import _VIEW_COLS, NEW

_PAGE_COLS = (
    "id, rel, kind, mtime_ns, size, hash, confirmed, state, title, aliases, "
    "headings, summary, body, fields, parent, domain, pscope, mconcepts, "
    "flags, gen"
)
_INSERT_PAGE = f"INSERT INTO pages({_PAGE_COLS}) VALUES ({', '.join('?' * 20)})"
_UPDATE_PAGE = (
    "UPDATE pages SET "
    + ", ".join(f"{c.strip()} = ?" for c in _PAGE_COLS.split(","))
    + " WHERE rowid = ?"
)


class _Clash(Exception):
    """Another file already holds this id (a hand-made clash `keepfold doctor` lists)."""


def _page_marks(note: Note) -> tuple[str | None, str | None, int]:
    """(pscope, mconcepts, flags) of a page: what `pages` keeps for marker rows too, so the
    privacy rules and the playbook scopes read it without the text."""
    f = note.fields
    tags = f.get("tags")
    is_playbook = note.kind == "note" and "playbook" in (tags if isinstance(tags, list) else [tags])
    pscope = json.dumps(plain(f.get("scope"))) if is_playbook else None
    mconcepts = json.dumps(plain(f.get("concepts") or [])) if note.kind == "mistake" else None
    flags = 1 if is_private(note) and note.kind in FLAGGING_KINDS else 0
    return pscope, mconcepts, flags


def _text_columns(note: Note, d: Derived | None, fields: dict | None) -> tuple:
    """The eight text columns of a `pages` row; all None for a marker (`d` is None)."""
    if d is None:
        return (None,) * 8
    f = note.fields
    return (
        d.raw[0],
        d.raw[1],
        d.raw[2],
        d.raw[3],
        note.body,
        json.dumps(fields, ensure_ascii=False),
        (index_cols.edge_targets(f["parent"]) or [""])[0] if f.get("parent") else None,
        str(f.get("domain") or ""),
    )


class _WritesMixin(ConnectionHost):
    """The write transaction and the two page writers, `_put_page` and `_drop_page`."""

    if TYPE_CHECKING:  # the peer mixins' methods this one calls (host.py: calls the other way)

        def _fold_pos(self) -> int | None: ...
        def _row(self, id: str, kind: str, title, fields: dict | str | None, body: str) -> dict: ...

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
            self._begin()
            gen0 = self.gen
            try:
                yield
                if self.gen != gen0:  # one write of it per transaction, not per page
                    self._set_meta("gen", str(self.gen))
                self.db.execute("COMMIT")
            except BaseException:
                with contextlib.suppress(sqlite3.Error):
                    self.db.execute("ROLLBACK")
                self._pending, self._pending_files, self._pending_rowids = {}, {}, {}
                self.gen = gen0
                raise
            finally:
                self._depth = 0
            self._apply(self._pending, self._pending_files)
            self._pending, self._pending_files, self._pending_rowids = {}, {}, {}

    def _begin(self) -> None:
        """Open the outermost transaction and read the state a write depends on, under the write
        lock: the generation, the folds rebuild's position and whether the hot postings log."""
        self.db.execute("BEGIN IMMEDIATE")
        self._depth = 1
        self.gen = int(self._meta("gen") or 0)
        self._fold_last = self._fold_pos() if self._fold_on else None
        self._hot_armed = self._meta("hot_on") == "1"  # this transaction logs its page writes

    def _apply(self, pending: dict, files: dict) -> None:
        """Take a committed transaction's changes into the process-wide maps (those loaded)."""
        if self._rows is not None:
            self._apply_rows(pending)
        if self._id_of_rowid is not None:
            self._apply_rowids()
        if self._id_of_path is not None:
            self._apply_files(files)

    def _apply_rows(self, pending: dict) -> None:
        assert self._rows is not None  # `_apply` calls this only with the rows loaded
        for id, ch in pending.items():
            state = DROPPED if ch is None else ch[0]
            if state == DROPPED:
                self._rows.pop(id, None)
                self._marks.pop(id, None)
            elif state == OPEN:
                self._rows[id] = ch[1]
                self._marks.pop(id, None)
            else:
                self._rows.pop(id, None)
                self._marks[id] = state

    def _apply_rowids(self) -> None:
        assert self._id_of_rowid is not None  # `_apply` calls this only with the map loaded
        for rowid, id in self._pending_rowids.items():
            if id is None:
                self._id_of_rowid.pop(rowid, None)
            else:
                self._id_of_rowid[rowid] = id

    def _apply_files(self, files: dict) -> None:
        for rel, ch in files.items():
            if ch is None:
                self._unset_file(rel)
            else:
                self._set_file(rel, *ch)

    def _set_file(self, rel: str, id: str, mtime_ns: int, size: int) -> None:
        assert self._id_of_path is not None
        path = self.vault.root / rel
        if (old := self._path_of_id.get(id)) is not None and old != path:  # the id moved
            self._id_of_path.pop(old, None)
            self._stat_of_path.pop(old, None)
        self._id_of_path[path], self._stat_of_path[path], self._path_of_id[id] = (
            id,
            (mtime_ns, size),
            path,
        )

    def _unset_file(self, rel: str) -> None:
        assert self._id_of_path is not None
        path = self.vault.root / rel
        if (id := self._id_of_path.pop(path, None)) is not None:
            self._stat_of_path.pop(path, None)
            if self._path_of_id.get(id) == path:  # not already given to the id's new file
                self._path_of_id.pop(id)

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
                self._unindex_fts(sfx, rowid)
            self.db.execute(f"DELETE FROM phon{sfx} WHERE rowid = ?", (rowid,))
            self.db.execute(f"DELETE FROM phw{sfx} WHERE rowid = ?", (rowid,))
        if self._hot_armed:  # the page's current text leaves `recent` with its row (privacy)
            self.db.execute("DELETE FROM recent WHERE rowid = ?", (rowid,))
        self._delete_graph_rows(id, nodes=True)

    def _unindex_fts(self, sfx: str, rowid: int) -> None:
        """FTS5's own 'delete' of a row, which needs the values the view served for it."""
        old = self.db.execute(
            f"SELECT {', '.join(_VIEW_COLS)} FROM fts_v{sfx} WHERE rowid = ?", (rowid,)
        ).fetchone()
        if old is not None:
            self.db.execute(
                f"INSERT INTO fts{sfx}(fts{sfx}, {', '.join(_VIEW_COLS)}) VALUES "
                f"('delete', {', '.join('?' * len(_VIEW_COLS))})",
                old,
            )

    def _delete_graph_rows(self, id: str, *, nodes: bool) -> None:
        """The edges and name keys out of `id`, and with `nodes` its node row."""
        if nodes:
            self.db.execute("DELETE FROM nodes WHERE id = ?", (id,))
        self.db.execute("DELETE FROM edges WHERE src = ?", (id,))
        self.db.execute("DELETE FROM ment WHERE src = ?", (id,))

    def _del_derived(self, rowid: int) -> None:
        self.db.execute("DELETE FROM derived WHERE rowid = ?", (rowid,))
        if self._folding(rowid):
            self.db.execute("DELETE FROM derived_new WHERE rowid = ?", (rowid,))

    def _index_row(self, sfx: str, rowid: int, note: Note, kind: str, d: Derived) -> None:
        """An open page's `derived`, `fts`, `phon` and `phw` rows in the tables under `sfx`."""
        c, id = self.db, note.id
        same = (d.raw[0], d.raw[1], d.raw[2], note.body, d.raw[3])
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
        *,
        state: int,
        confirmed: int = 1,
        hash: bytes | None = None,
        derived: Derived | None = None,
        reindex: bool = False,
    ) -> int:
        """Write one page: the row with its stat, and for an open page its search columns,
        phonetic rows, node and edges, in one transaction. A marker (`state` 1 or 2) keeps
        the id, stat and flags and no text. `reindex`: the search tables are new, so nothing
        is taken out first. Returns the rowid. Forget rewrites a page that held a redacted
        phrase through this and `_drop_page`, then calls `scrub`."""
        with self._tx():
            old = self._row_to_replace(rel, note)
            if old is not None:
                self._retire_row(old, note, state, reindex)
            gen = self._bump()
            d = (derived or index_cols.derive(note)) if state == OPEN else None
            fields = plain(note.fields) if d is not None else None
            head = (note.id, rel, kind, mtime_ns, size, hash, confirmed, state)
            vals = (*head, *_text_columns(note, d, fields), *_page_marks(note), gen)
            rowid = self._write_row(old, vals)
            if old is not None:
                self._del_derived(rowid)
            if self._hot_armed:
                self.db.execute("INSERT INTO hot_chg VALUES (?, ?)", (rowid, gen))
            self._pending_files[rel] = (note.id, mtime_ns, size)
            self._pending_rowids[rowid] = note.id
            if d is None:
                self._pending[note.id] = (state, None)
            else:
                self._index_open_page(rowid, note, kind, d, fields)
            return rowid

    def _row_to_replace(self, rel: str, note: Note) -> tuple | None:
        """(rowid, id, state) of the row already at `rel`, if any; `_Clash` when another file
        holds the id."""
        rows = self.db.execute(
            "SELECT rowid, id, state, rel FROM pages WHERE rel = ? OR id = ?", (rel, note.id)
        ).fetchall()
        old = next((r[:3] for r in rows if r[3] == rel), None)
        if len(rows) > (old is not None):
            raise _Clash(note.id)  # another file holds this id
        return old

    def _retire_row(self, old: tuple, note: Note, state: int, reindex: bool) -> None:
        """Take the old row's search rows out before the new ones go in. `reindex`: the search
        tables are new, so only the graph rows go."""
        self._lost_text |= old[2] == OPEN and state != OPEN
        self._rewrote = True
        if reindex:
            self._delete_graph_rows(note.id, nodes=False)
        else:
            self._unindex(*old)

    def _write_row(self, old: tuple | None, vals: tuple) -> int:
        """Insert the `pages` row, or update the old one in place; returns its rowid."""
        if old is None:
            rowid = self.db.execute(_INSERT_PAGE, vals).lastrowid
            assert rowid is not None  # an INSERT always sets it
            return rowid
        self.db.execute(_UPDATE_PAGE, (*vals, old[0]))
        return old[0]

    def _index_open_page(
        self, rowid: int, note: Note, kind: str, d: Derived, fields: dict | None
    ) -> None:
        """An open page's search rows (in the rebuild's new tables too), node, edges and row-map
        entry."""
        self._index_row("", rowid, note, kind, d)
        if self._folding(rowid):
            self._index_row(NEW, rowid, note, kind, d)
        self.db.execute("INSERT OR REPLACE INTO nodes VALUES (?, ?, ?)", (note.id, kind, d.raw[0]))
        if d.edges:
            self.db.executemany(
                "INSERT INTO edges VALUES (?, ?, ?)", [(note.id, t, key) for t, key in d.edges]
            )
        self._pending[note.id] = (OPEN, self._row(note.id, kind, d.raw[0], fields, note.body))

    def _drop_page(self, rel: str) -> str | None:
        """Remove the page held at `rel` from every table, with FTS5 secure-delete (forget
        calls this); a tombstone tells other processes. Returns its id, or None."""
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
            self._pending_files[rel] = None
            self._pending_rowids[old[0]] = None
            return old[1]


__all__ = ("_Clash",)
