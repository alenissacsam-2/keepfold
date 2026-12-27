"""Keeping the file clean: scrub, integrity check and WAL checkpoints."""

from __future__ import annotations

import contextlib
import logging
import sqlite3

from . import consts
from .consts import DB_FILE
from .schema import NEW

log = logging.getLogger(__name__)


class _MaintenanceMixin:
    """Scrub text out of the file, check it, truncate its WAL."""

    def scrub(self) -> None:
        """Leave no text of a page that turned private or was dropped in the file: the
        contentless tables (phon, phw) keep a deleted row's words in their segments until a
        merge, so rewrite them without it (`optimize`; secure_delete zeroes what that frees),
        then truncate the WAL, whose old frames hold the page images. Forget calls it after
        its `_drop_page`s. Costs a rewrite of those two tables."""
        with self.lock:
            self._lost_text = self._rewrote = False
            with self._tx():
                for sfx in ("", NEW) if self._fold_last is not None else ("",):
                    self.db.execute(f"INSERT INTO phon{sfx}(phon{sfx}) VALUES('optimize')")
                    self.db.execute(f"INSERT INTO phw{sfx}(phw{sfx}) VALUES('optimize')")
                self.hot.purge_gone()  # no count of a dropped or private page survives in an entry
                # the dropped ids too (a forgotten site's name is text): a view that was behind
                # reads everything again, which is what a floor at the current gen asks for
                self.db.execute("DELETE FROM gone")
                self._set_meta("gone_floor", self._meta("gen") or "0")
            with contextlib.suppress(sqlite3.Error):  # busy: a reader pins a frame; forget retries
                self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
            if self.variants is not None:  # no word of a dropped page stays in the spelling map
                self.variants.refresh()

    def integrity(self) -> bool:
        """SQLite's quick_check, FTS5's integrity-check against the view, and a count of the
        open pages in every search table."""
        with self.lock:
            try:
                db = self.db
                if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    return False
                db.execute("INSERT INTO fts(fts, rank) VALUES('integrity-check', 1)")
                db.execute("INSERT INTO phon(phon) VALUES('integrity-check')")
                db.execute("INSERT INTO phw(phw) VALUES('integrity-check')")
                n = db.execute("SELECT count(*) FROM pages WHERE state = 0").fetchone()[0]
                return (
                    n
                    == db.execute("SELECT count(*) FROM fts_docsize").fetchone()[0]
                    == db.execute("SELECT count(*) FROM phon_docsize").fetchone()[0]
                    == db.execute("SELECT count(*) FROM nodes").fetchone()[0]
                )
            except sqlite3.DatabaseError as e:
                log.warning("index store integrity check failed (%s)", type(e).__name__)
                return False

    def _checkpoint(self, mode: str) -> bool:
        """`PRAGMA wal_checkpoint(mode)` on a connection of its own with no busy wait, so it
        never holds the store's connection or a writer behind a reader. True when it finished;
        False when a reader pinned a frame or a writer was in (try again later). Never creates
        the file."""
        if self.path is None:
            return True
        from keepfold.index_ro import _uri

        con = None
        try:
            con = sqlite3.connect(
                _uri(self.path).replace("mode=ro", "mode=rw"),
                uri=True,
                timeout=0,
                check_same_thread=False,
            )
            return con.execute(f"PRAGMA wal_checkpoint({mode})").fetchone()[0] == 0
        except sqlite3.Error:
            return False
        finally:
            if con is not None:
                with contextlib.suppress(sqlite3.Error):
                    con.close()

    def _idle_checkpoint(self) -> None:
        """The scan thread's idle step: TRUNCATE when a page was rewritten (its old text must
        not stay in the WAL) or the WAL passed WAL_CAP, else PASSIVE (a try that copies what no
        reader pins and never waits). A busy TRUNCATE leaves `_rewrote` set: the next step
        tries again."""
        if self.path is None or not self.lock.acquire(blocking=False):
            return  # a busy store is tried at the next step; a release, which holds the lock
        try:  # through its close, is never met by a connection of this step on the file
            if self._db is None:
                return
            try:
                big = self.path.with_name(DB_FILE + "-wal").stat().st_size > consts.WAL_CAP
            except OSError:
                big = False
            if self._rewrote or big:
                was, self._rewrote = self._rewrote, False
                if not self._checkpoint("TRUNCATE"):
                    self._rewrote = was
            else:
                self._checkpoint("PASSIVE")
        finally:
            self.lock.release()
