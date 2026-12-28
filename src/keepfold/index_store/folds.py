"""The folds rebuild: every search table again from the stored text, in one go or in batches."""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from keepfold import callgate, index_cols
from keepfold.vault import Note

from . import consts, schema
from .consts import OPEN
from .host import WritesHost
from .schema import DROP_FTS, FTS_TABLES, NEW, _fts_tables

log = logging.getLogger(__name__)


class _FoldsMixin(WritesHost):
    """Rebuild the derived rows and search tables when the derivation code changes."""

    def _rebuild_folds(self) -> None:
        """Every search table again from the stored raw text, in the caller's transaction (the
        tables, `derived` and its view are recreated, so a change of a tokenizer or a column
        lands too)."""
        self.db.execute("DROP VIEW IF EXISTS fts_v")
        self.db.execute("DROP TABLE IF EXISTS derived")
        schema.run_statements(self.db, schema._derived_sql())
        for s in DROP_FTS.split("; "):
            self.db.execute(s.rstrip(";"))
        schema.run_statements(self.db, FTS_TABLES)
        self.hot.clear()  # every count changes with the tables: none is kept, none is logged
        last = 0
        while rows := self.db.execute(
            "SELECT rowid, rel, kind, mtime_ns, size, confirmed, hash, id, fields, body"
            " FROM pages WHERE state = 0 AND rowid > ? ORDER BY rowid LIMIT ?",
            (last, consts.BATCH),
        ).fetchall():
            for r in rows:
                note = Note(Path(r[1]), r[2], r[7], json.loads(r[8]), r[9])
                self._put_page(
                    r[1],
                    r[2],
                    r[3],
                    r[4],
                    note,
                    state=OPEN,
                    confirmed=r[5],
                    hash=r[6],
                    reindex=True,
                )
            last = rows[-1][0]
        self._set_meta("folds", self._folds_key())
        self._set_meta("folds_blocking", index_cols.FOLDS_BLOCKING)

    # ---- the folds rebuild in batches ----------------------------------------
    # Above `lazy_above()` pages a changed FOLDS stamp does not re-derive in one transaction (it
    # blocked the first read for minutes at 1M and made a WAL the size of the search tables).
    # `_fold_begin` makes the new tables (`*_new`) and `meta.folds_next` / `folds_last_rowid`;
    # the scan thread's `_fold_step` fills them from `pages` BATCH rows per transaction, from the
    # stamped rowid on (a kill resumes there); tool calls read the old tables meanwhile. A row at
    # or before `folds_last_rowid` is written to both sets (`_folding`), a later one is taken
    # when the walk reaches it. The walk's last batch finds no row and swaps the sets in, in the
    # same transaction. shortcut: a store with no scan thread (a CLI call) keeps the old tables
    # until a long-lived process finishes the walk.

    def _fold_pos(self) -> int | None:
        """The last rowid the new tables hold, None when no rebuild is under way."""
        r = self.db.execute("SELECT v FROM meta WHERE k = 'folds_last_rowid'").fetchone()
        if r is None:
            self._fold_on = False
            return None
        return int(r[0])

    def _fold_begin(self, want: str) -> None:
        with self._tx():
            if self._meta("folds_next") != want or "fts_new" not in {
                r[0] for r in self.db.execute("SELECT name FROM sqlite_master")
            }:
                self._fold_abort()  # none, or another code's: start from rowid 0
                stmts = schema._derived_sql(NEW) + _fts_tables(NEW)
                schema.run_statements(self.db, stmts)
                self._set_meta("folds_next", want)
                self._set_meta("folds_last_rowid", "0")
        self._fold_on = True

    def _fold_abort(self) -> None:
        """Drop the new tables and the rebuild's stamps (inside a transaction)."""
        for t in ("fts", "phon", "phw", "derived"):
            self.db.execute(f"DROP TABLE IF EXISTS {t}{NEW}")
        self.db.execute(f"DROP VIEW IF EXISTS fts_v{NEW}")
        self.db.execute("DELETE FROM meta WHERE k IN ('folds_next', 'folds_last_rowid')")
        self._fold_on, self._fold_last = False, None

    def _fold_batch(self) -> bool:
        """BATCH rows of the walk in one transaction; True while rows may remain. The batch that
        finds none swaps the new tables in. Another process may have done either: the position
        is read under the write lock."""
        with self.lock, self._tx():
            last, c = self._fold_last, self.db
            if last is None:
                return False
            rows = c.execute(
                "SELECT rowid, rel, kind, id, fields, body FROM pages WHERE state = 0 AND rowid > ?"
                " ORDER BY rowid LIMIT ?",
                (last, consts.BATCH),
            ).fetchall()
            if not rows:
                self._fold_swap()
                return False
            for rowid, rel, kind, id, fields, body in rows:
                note = Note(Path(rel), kind, id, json.loads(fields), body)
                d = index_cols.derive(note)
                self._index_row(NEW, rowid, note, kind, d)
                self._delete_graph_rows(id, nodes=False)  # the graph fills them again
                c.execute("INSERT OR REPLACE INTO nodes VALUES (?, ?, ?)", (id, kind, d.raw[0]))
                if d.edges:
                    c.executemany(
                        "INSERT INTO edges VALUES (?, ?, ?)", [(id, t, key) for t, key in d.edges]
                    )
            self._set_meta("folds_last_rowid", str(rows[-1][0]))
            self._fold_last = rows[-1][0]
            return True

    def _fold_swap(self) -> None:
        """Replace the served tables with the new ones (inside the last batch's transaction). A
        new set that does not hold every open page (a process of another version wrote beside
        it) is not trusted: the one-transaction rebuild makes the tables instead."""
        c, want = self.db, self._meta("folds_next")
        if want is None:  # a tampered file: stamps with no `_fold_begin` behind them; start over
            self._fold_abort()
            return
        n = c.execute("SELECT count(*) FROM pages WHERE state = 0").fetchone()[0]
        if any(
            c.execute(f"SELECT count(*) FROM {t}{NEW}_docsize").fetchone()[0] != n
            for t in ("fts", "phon")
        ):
            log.warning("index store: the new search tables are short of pages, rebuilding")
            self._fold_abort()
            self._rebuild_folds()
            return
        # secure_delete off for the drops only: with it SQLite zeroes every page of the old tables
        # through the WAL (the size of the search tables at 1M). They hold no text of a page that
        # left the index meanwhile (each such row was deleted with secure_delete on), and the open
        # pages' text is in `pages` anyway.
        c.execute("PRAGMA secure_delete=OFF")
        try:
            c.execute("DROP VIEW fts_v")
            c.execute(f"DROP VIEW fts_v{NEW}")
            for t in ("fts", "phon", "phw", "derived"):
                c.execute(f"DROP TABLE {t}")
                c.execute(f"ALTER TABLE {t}{NEW} RENAME TO {t}")
            c.execute(
                schema._derived_sql().split(";\n")[1]
            )  # the view again, over the renamed table
        finally:
            c.execute("PRAGMA secure_delete=ON")
        self._set_meta("folds", want)
        self._set_meta("folds_blocking", index_cols.FOLDS_BLOCKING)
        c.execute("DELETE FROM meta WHERE k IN ('folds_next', 'folds_last_rowid')")
        self._fold_on, self._fold_last = False, None
        self.hot.clear()  # the served tables changed: every stored count is stale (same tx)

    def _fold_step(self, stop: threading.Event, budget: float) -> bool:
        """The scan thread's share: batches until `budget` seconds pass or `stop` is set. The
        lock is free between batches, so a tool call waits for one batch at most. True while
        rows may remain."""
        end = time.monotonic() + budget
        while self._fold_on:
            with self.lock:
                if stop.is_set() or self._db is None or not self._fold_batch():
                    return False
            if time.monotonic() >= end:
                return True
            callgate.yield_now()  # the lock is free: a call that runs gets the GIL
        return False
