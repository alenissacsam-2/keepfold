"""The store's file: open, memory fallback, background check, quarantine, rebuild levels."""

from __future__ import annotations

import contextlib
import logging
import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from keepfold import hot, index_cols

from . import consts, lazy
from .consts import DB_FILE, FORMAT
from .dbutil import _busy, _corrupt, _retry, _unlink
from .schema import FTS_TABLES, GRAPH_TABLES, TABLES, _code_shape, _shape, run_statements

if TYPE_CHECKING:
    import weakref

    from keepfold.hot import Hot
    from keepfold.vault.handle import Vault

log = logging.getLogger(__name__)


class _ConnectionMixin:
    """Open, close and rebuild the store's file."""

    if TYPE_CHECKING:  # set by IndexStore.__init__ and its _init_* helpers; every mixin reads them
        vault: Vault
        lock: threading.RLock
        gen: int
        catalog: Any
        mode: Literal["disk", "memory"]
        why_memory: str | None
        path: Path | None
        hot: Hot
        scanned: tuple[float, tuple] | None
        scan_gen: int
        _db: sqlite3.Connection | None
        _fold_on: bool
        _fold_last: int | None
        _hot_armed: bool
        _dirs: list[tuple[str, str]]
        _rows: dict[str, dict] | None
        _lazy: bool
        _bodies: tuple[int, dict[str, str]]
        _marks: dict[str, int]
        _pending: dict[str, tuple[int, dict | None] | None]
        _id_of_path: dict[Path, str] | None
        _stat_of_path: dict[Path, tuple[int, int]]
        _path_of_id: dict[str, Path]
        _pending_files: dict[str, tuple[str, int, int] | None]
        _id_of_rowid: dict[int, str] | None
        _pending_rowids: dict[int, str | None]
        _memos: dict[str, tuple[int, Any]]
        _folds: dict[str, tuple[int, str, dict[str, Any]]]
        _depth: int
        _dirty: set[Path]
        _dirty_lock: threading.Lock
        _scanner: tuple[threading.Thread, threading.Event] | None
        _helpers: weakref.WeakSet
        _was_big: bool
        _bad: dict[str, tuple[int, int]]
        _import_pending: bool
        _seen: tuple[int, str, Any]
        _lost_text: bool
        _rewrote: bool
        _checked: bool
        _bad_check: bool
        _check_thread: threading.Thread | None
        _check_con: sqlite3.Connection | None
        _check_stop: threading.Event

        # the peer mixins' methods that run back into this one (host.py: calls the other way)
        def _tx(self) -> contextlib.AbstractContextManager[None]: ...
        def _fold_begin(self, want: str) -> None: ...
        def _fold_abort(self) -> None: ...
        def _rebuild_folds(self) -> None: ...
        def count(self, open_only: bool = True) -> int: ...
        def stop_scanner(self, join: bool = False) -> None: ...
        def _checkpoint(self, mode: str) -> bool: ...

    @property
    def db(self) -> sqlite3.Connection:
        with self.lock:
            if self._db is None:
                self._connect()
            assert self._db is not None
            return self._db

    def _to_memory(self, why: str) -> None:
        """The file cannot be had (a read-only or full folder): serve from memory, as for a
        network folder. The next `sync` fills it from the pages."""
        log.warning("index store: using memory (%s)", why)
        self.mode, self.path = "memory", None
        self.why_memory = f"the folder cannot be written ({why})"

    def _connect(self) -> None:
        """Open the file, with the fallbacks: a damaged file is set aside and built again, one that
        cannot be opened or written is served from memory."""
        if self.path is not None:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                for old in self.path.parent.glob(f"{DB_FILE}.bad-*"):  # copies hold text
                    _unlink(old)
            except OSError as e:
                self._to_memory(type(e).__name__)
        for attempt in (0, 1, 2):
            try:
                self._open_file()
                return
            except sqlite3.DatabaseError as e:
                if _corrupt(e) and attempt == 0:
                    log.warning("index store damaged (%s), rebuilding it", type(e).__name__)
                    self._quarantine_files()
                elif (
                    self.path is not None
                    and attempt < 2
                    and not _busy(e)
                    and isinstance(e, sqlite3.OperationalError)
                ):  # unwritable, unopenable
                    self._to_memory(type(e).__name__)
                else:
                    raise

    def _open_file(self) -> None:
        db = sqlite3.connect(
            str(self.path) if self.path else ":memory:",
            check_same_thread=False,
            isolation_level=None,
            timeout=5.0,
        )
        try:
            db.execute("PRAGMA busy_timeout=5000")
            if self.path is not None:
                db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.execute("PRAGMA secure_delete=ON")
            if self.path is not None:
                db.execute(f"PRAGMA mmap_size={consts.MMAP_BYTES}")
            db.execute("PRAGMA foreign_keys=OFF")
            have = db.execute("SELECT 1 FROM sqlite_master WHERE name = 'meta'").fetchone()
            if have:
                meta = dict(db.execute("SELECT k, v FROM meta"))
                if meta.get("format") != str(FORMAT):
                    raise sqlite3.DatabaseError("database disk image is malformed (format)")
                if meta.get("graph") != "1":
                    self._add_graph(db)
                if meta.get("hot") != "1":
                    self._add_hot(db)
            else:
                self._import_pending = self._create(db)
        except BaseException:
            db.close()
            raise
        self._db = db
        self._reset_maps()
        self._seen = (0, "", None)
        self._levels()
        if self.path is not None and not self._checked:
            self._start_check()

    def _start_check(self) -> None:
        """quick_check reads every page (4 s at 50k pages), so it runs on a connection of its own,
        after CHECK_DELAY_S and when the `checked` stamp is a day old, never inside a first call.
        It holds a read transaction only: a writer never waits for it, and the checkpoints
        that would (TRUNCATE) never wait either (`_checkpoint`). A bad result makes the next
        `sync` quarantine the file. shortcut: a process that ends first (a short CLI command)
        never learns the result; the next long-lived one checks."""
        stop = threading.Event()
        self._check_stop = stop
        self._check_thread = threading.Thread(
            target=self._check_main,
            args=(self.path, stop),
            name="keepfold-index-check",
            daemon=True,
        )
        self._check_thread.start()

    def _check_main(self, path: Path, stop: threading.Event) -> None:
        """The check thread: wait out the delay, check unless a stamp says it ran lately, then
        stamp the file."""
        con, bad = None, False
        if stop.wait(consts.CHECK_DELAY_S):  # a release first: the next open starts it again
            return
        self._checked = True  # the check runs (or is not due) once per process
        try:
            con = sqlite3.connect(str(path), timeout=5.0, check_same_thread=False)
            self._check_con = con
            if self._check_is_recent(con):
                return
            bad = self._run_check(con)
            if not bad:
                self._stamp_checked(stop)
        except (sqlite3.Error, ValueError) as e:  # busy or interrupted: no verdict
            bad = isinstance(e, sqlite3.Error) and _corrupt(e)
        finally:
            if con is not None:
                with contextlib.suppress(sqlite3.Error):
                    con.close()
        self._bad_check = self._bad_check or bad

    @staticmethod
    def _check_is_recent(con: sqlite3.Connection) -> bool:
        """Did a check run within CHECK_EVERY_S, by the file's `checked` stamp?"""
        row = con.execute("SELECT v FROM meta WHERE k = 'checked'").fetchone()
        return bool(row) and time.time() - float(row[0]) < consts.CHECK_EVERY_S

    def _stamp_checked(self, stop: threading.Event) -> None:
        """Write the `checked` stamp. It waits for the lock (the opener may still hold it: a slow
        box ran the check twice a day), in short waits, so a release holding the lock ends us at
        once."""
        while not stop.is_set():
            if not self.lock.acquire(timeout=0.1):
                continue
            try:
                if self._db is not None and not stop.is_set():
                    with self._tx():
                        self._set_meta("checked", str(int(time.time())))
            except sqlite3.Error:
                pass
            finally:
                self.lock.release()
            break

    @staticmethod
    def _run_check(con: sqlite3.Connection) -> bool:
        """True when quick_check found damage (a seam: tests make it slow)."""
        return con.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok"

    def _stop_check(self) -> None:
        """End the check, so its connection does not hold the file (release, quarantine)."""
        th, con = self._check_thread, self._check_con
        self._check_stop.set()
        if th is not None and th.is_alive():
            if con is not None:
                with contextlib.suppress(sqlite3.Error):
                    con.interrupt()
            th.join(2)
        self._check_thread = self._check_con = None

    def _reset_maps(self) -> None:
        """Forget the process-wide maps (rows, markers, files, memos): the next use loads them."""
        self._rows, self._pending, self._pending_files = None, {}, {}
        self._bodies = (-1, {})
        self._id_of_rowid, self._pending_rowids = None, {}
        self.scanned = None
        self._marks, self._memos = {}, {}
        self._id_of_path, self._stat_of_path, self._path_of_id = None, {}, {}
        self._fold_on, self._fold_last = False, None
        self._hot_armed = False
        self.hot.drop_caches()

    def _create(self, db: sqlite3.Connection) -> bool:
        """The empty schema; False when another process made it first."""
        db.execute("BEGIN IMMEDIATE")
        try:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'meta'").fetchone():
                db.execute("ROLLBACK")
                return False
            for sql in (TABLES, GRAPH_TABLES, FTS_TABLES, hot.HOT_TABLES):
                run_statements(db, sql)
            db.executemany(
                "INSERT INTO meta VALUES (?, ?)",
                [
                    ("format", str(FORMAT)),
                    ("folds", self._folds_key()),
                    ("sqlite", sqlite3.sqlite_version),
                    ("complete", "0"),
                    ("epoch", secrets.token_hex(8)),
                    ("gen", "0"),
                    ("gone_floor", "0"),
                    ("graph", "1"),
                    ("hot", "1"),
                    ("folds_blocking", index_cols.FOLDS_BLOCKING),
                ],
            )
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        return True

    @staticmethod
    def _add_graph(db: sqlite3.Connection) -> None:
        """The `ment` table in a file made before it. A process that loses the race finds the key
        set and does nothing."""
        db.execute("BEGIN IMMEDIATE")
        try:
            if not db.execute("SELECT 1 FROM meta WHERE k = 'graph'").fetchone():
                run_statements(db, GRAPH_TABLES)
                db.execute("INSERT OR REPLACE INTO meta VALUES ('graph', '1')")
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise

    @staticmethod
    def _add_hot(db: sqlite3.Connection) -> None:
        """The hot-postings tables (keepfold.hot) in a file made before them (no FORMAT bump)."""
        db.execute("BEGIN IMMEDIATE")
        try:
            if not db.execute("SELECT 1 FROM meta WHERE k = 'hot'").fetchone():
                run_statements(db, hot.HOT_TABLES)
                db.execute("INSERT OR REPLACE INTO meta VALUES ('hot', '1')")
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise

    def _folds_key(self) -> str:
        """What the stored derived rows depend on: the code of `index_cols` (its FOLDS). `derive`
        reads one page's text and nothing else, neither events nor the redaction ledger, so a
        move of the ledger (a forget, retire-key, another device's sync) derives no row again:
        it reaches the rows through the pages it rewrites (forget's sweep and `reapply` mark them,
        and `sync` puts them back). Older files stamped `<hash>:<ledger generation>`; the hash
        alone decides (`_levels`)."""
        return index_cols.FOLDS

    def _meta(self, k: str) -> str | None:
        """The value of `meta.k`, or None."""
        r = self.db.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
        return r[0] if r else None

    def _set_meta(self, k: str, v: str) -> None:
        """Set `meta.k` (inside a transaction, so it lands with the writes it describes)."""
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (k, v))

    def _levels(self) -> None:
        """The cheapest rebuild the stamps call for (see `rebuild`); never reads a page file."""
        if self._meta("sqlite") != sqlite3.sqlite_version:
            self.rebuild("fts")
        have, want = self._meta("folds"), self._folds_key()
        # current: this code's stamp (an old one's ledger part: extra) or one that derived alike
        if have and have.partition(":")[0] in {want, *consts.FOLDS_SAME}:
            if (
                have != want
                or self._meta("folds_next") is not None
                or self._meta("folds_blocking") != index_cols.FOLDS_BLOCKING
            ):
                with self._tx():  # also: a half-built new set of a code that is gone is dropped
                    self._set_meta("folds", want)
                    self._set_meta("folds_blocking", index_cols.FOLDS_BLOCKING)
                    self._fold_abort()
            return
        if self._fold_on:  # the batched rebuild runs (`sync` calls this at every start)
            return
        # a store without the stamp was made when "1" was the only value; the old tables serve
        # while the batches run, so their columns must be the ones this code's queries select
        # (a tokenizer change alone may be batched: each table is consistent with itself)
        if (
            (self._meta("folds_blocking") or "1") != index_cols.FOLDS_BLOCKING
            or not have
            or _shape(self.db) != _code_shape()
            or self.count() <= lazy.lazy_above()
        ):
            self.rebuild("folds")
        else:
            self._fold_begin(want)

    def is_open(self) -> bool:
        """Does the store hold an open connection?"""
        return self._db is not None

    def add_helper(self, helper) -> None:
        """Register an object whose `stop()` ends a thread that reads this store (the chat-page
        fold, cascade.ChatFlags). `release` calls it first, with no lock held, so the file is
        free and the thread is not left waiting for the lock a release holds."""
        self._helpers.add(helper)

    def release(self) -> None:
        """Close the connection; the next use opens it again (forget and compact need the
        file free). The dirty set stays."""
        for helper in list(self._helpers):
            helper.stop()
        with self.lock:
            self.stop_scanner()
            self._stop_check()
            if self._db is not None:
                self._checkpoint("TRUNCATE")  # the WAL ends empty; busy: the next open's
                with contextlib.suppress(sqlite3.Error):  # checkpoints take it
                    self._db.close()
            self._db, self._depth = None, 0
            self._reset_maps()

    def _quarantine_files(self, keep: bool = True) -> None:
        with self.lock:
            self.stop_scanner()
            self._stop_check()
            self._bad_check = False
            if self._db is not None:
                with contextlib.suppress(sqlite3.Error):
                    self._db.close()
            self._db, self._depth = None, 0
            self._reset_maps()
            if self.path is not None:
                bad = self.path.with_name(f"{DB_FILE}.bad-{int(time.time())}")
                if not keep or not _retry(os.replace, self.path, bad):
                    _unlink(self.path)  # a copy of the text must not outlive a failed rename
                for ext in ("-wal", "-shm"):
                    _unlink(self.path.with_name(DB_FILE + ext))
                self._checked = False
            self._import_pending = False

    def quarantine(self, reason: str) -> None:
        """Set the file aside (`index.db.bad-<ts>`, deleted at the next start) and start a new
        empty one; the next `sync` rebuilds it from the pages. `reason`: a type name, never text."""
        log.warning("index store quarantined (%s)", reason[:60])
        self._quarantine_files()

    def rebuild(self, level: Literal["fts", "folds", "full"]) -> None:
        """ "fts": the full-text index again from the view (SQLite changed). "folds": the derived
        rows and every search table again from the stored raw text (the derivation code or the
        redaction ledger changed). "full": an empty file; the next `sync` reads every page."""
        with self.lock:
            if level == "full":
                self._quarantine_files(keep=False)
                self.db  # noqa: B018  (opens a new file)
                return
            if level == "fts":
                with self._tx():
                    self.db.execute("INSERT INTO fts(fts) VALUES('rebuild')")
                    self._set_meta("sqlite", sqlite3.sqlite_version)
                    self.hot.clear()  # the tokens may differ: no stored count is trusted
                return
            with self._tx():
                self._fold_abort()  # a rebuild in batches is given up: this one makes all
                self._rebuild_folds()
            self._reset_maps()
