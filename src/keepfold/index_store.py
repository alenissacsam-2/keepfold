"""R71: the search index kept on disk, `.keepfold/index.db`, one per vault and device.

A page's text is stored once in `pages`; `fts` is an FTS5 table whose external content is a view
over `pages` and `derived`, so `snippet()` and `bm25()` see exactly the columns the in-memory
`Index` has always held. `phon` and `phw` (the phonetic shadows) are contentless. `nodes` and
`edges` are the graph. A private page, and a page hidden by a private parent, is a marker row:
its id, stat and flags, and no text.

The store is a cache. Markdown pages and JSONL events are the truth; `rebuild` and `quarantine`
bring the file back from them. Every write to the tables goes through `_put_page` and
`_drop_page` (forget's seam), one page at a time inside a transaction, the page's stat in the
same transaction as its text, so a crash leaves each page either old or new and the next stat
scan finishes the job. Nothing here writes Markdown or JSONL, or takes the vault lock.

`sync` reads the vault's files and brings the store level with them; `poll` takes in other
processes' commits; `rows()` is the process-wide `id -> {kind, title, fields, body}` map of the
open pages. Search quality is unchanged by construction: same tokenizers, same column text.
"""

from __future__ import annotations

import atexit
import contextlib
import hashlib
import json
import logging
import multiprocessing
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import weakref
from collections.abc import Iterable, Mapping
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Literal, NamedTuple

from ruamel.yaml.comments import CommentedMap

from keepfold import callgate, hot, index_cols, index_parse, seams, vault_format
from keepfold import vault as vault_mod
from keepfold.index_cols import Derived, plain
from keepfold.vault import ID_RE, PRIVATE_BROWSE_DIR, Note, Vault, is_private

log = logging.getLogger(__name__)

FORMAT = 1
SQLITE_MIN = (3, 43, 0)  # contentless_delete
DB_FILE = "index.db"
RACY_NS = 2_000_000_000  # git's racily-clean rule: a stat this close to the scan may hide an edit
BATCH = 500  # pages a bulk sync commits at once (each page still lands whole)
PARALLEL_MIN = 500  # pages to (re)parse before a sync uses worker processes (tests lower it)
GONE_KEEP = 10_000  # tombstones kept for other processes
MMAP_BYTES = 1 << 30  # reads of the file map it (no copy per page): a broad match reads thousands
OPEN, PRIVATE, HIDDEN = 0, 1, 2  # pages.state: text kept, own `private: true`, hidden by a parent
DROPPED = -1  # a pending row-map change: the page is gone
HIDING_KINDS = ("domain", "area", "concept", "mistake")  # their pages decide planner.hidden
BG_SCAN_PAGES = 20_000  # open pages from which a thread, not a tool call, scans for outside edits
SCAN_IDLE_X = 10  # the thread waits this many times its last scan's time before the next one
SCAN_FLOOR_S = 0.05  # and never scans more often than this (tests set the server's RESCAN_S to 0)
CHECK_DELAY_S = 60  # quick_check starts this long after the file opened (F4: never in a first call)
CHECK_EVERY_S = 86_400  # and at most once a day per store (the `checked` stamp)
WAL_CAP = 64 << 20  # the scan thread's idle step truncates a WAL bigger than this
# Older `index_cols.FOLDS` stamps whose `derive` made the very same rows as the code now: a change
# to the source text (a formatter, a comment, `re.I` to `re.IGNORECASE`) moves the hash, not the
# rows, and a store stamped by one of these is current, not re-derived (a 200k-page vault takes
# minutes, and a find waits for each batch). Add the old hash here (not in index_cols, whose text
# is hashed) in the commit that makes such an edit; a change that alters a row never goes here.
FOLDS_SAME = frozenset({"b7778e345880df32"})  # main before the style pass
LAZY_ABOVE = 200_000  # pages above which `rows()` holds no body (config index.lazy_bodies_above)
BODY_MEMO_MAX = 32  # pages whose body the last find's winners left in `IndexStore.body`'s memo
BODY_MEMO_BYTES = 2 << 20  # and the text they may hold together


def lazy_above() -> int:
    """The page count above which rows load without their body: config.yaml's
    `index: {lazy_bodies_above: N}`, else LAZY_ABOVE. Anything but a whole number >= 0 (a bool,
    a string, a negative) is the default, so a typo never turns it off or on by surprise."""
    from keepfold import taint

    index = taint.config().get("index")
    n = index.get("lazy_bodies_above") if isinstance(index, dict) else None
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else LAZY_ABOVE


class LazyRow(dict):
    """A row of `IndexStore.rows()` above the lazy threshold: `kind` and `title` are held; the
    `body` is read from the store when asked for (`row["body"]`, `row.get("body")`), never kept,
    so a loop over every page holds one body at a time; `fields` arrives as the stored JSON text
    and is decoded on first use (R71 F5: a reopen decodes none of them). A page that is gone
    reads as "".

    `fields` is a key like `kind`: every read that would list or copy the keys (`{**row}`,
    `dict(row)`, `keys`, `items`, `len`, `json.dumps`, `==`) decodes it first and then answers
    as a plain dict. `body` is the one key such a copy leaves out, as before."""

    __slots__ = ("_store", "_id", "_ftxt")

    def __init__(self, store: IndexStore, id: str, kind, title, fields):
        super().__init__(kind=kind, title=title)
        self._store, self._id = store, id
        self._ftxt = None
        if isinstance(fields, str):
            self._ftxt = fields
        else:
            dict.__setitem__(self, "fields", fields)

    def _thaw(self) -> None:
        if (txt := self._ftxt) is not None:
            dict.setdefault(self, "fields", json.loads(txt))  # a racing thread keeps the first
            self._ftxt = None

    def __missing__(self, key):
        if key == "body":
            return self._store.body(self._id)
        if key == "fields":
            self._thaw()  # a no-op once decoded: another thread may have decoded it meanwhile
            if dict.__contains__(self, "fields"):
                return dict.__getitem__(self, "fields")
        raise KeyError(key)

    def get(self, key, default=None):
        if key == "fields":
            self._thaw()
        return self["body"] if key == "body" else super().get(key, default)

    def __contains__(self, key) -> bool:
        return (
            key == "body"
            or (key == "fields" and self._ftxt is not None)
            or super().__contains__(key)
        )


def _thawing(name: str):
    base = getattr(dict, name)

    def method(self, *a, **k):
        self._thaw()
        return base(self, *a, **k)

    method.__name__ = name
    return method


# every other way to read or change the keys decodes `fields` first, so none sees it missing
for _n in (
    "__iter__",
    "__len__",
    "__eq__",
    "__ne__",
    "__repr__",
    "__reversed__",
    "__or__",
    "__ror__",
    "__ior__",
    "__setitem__",
    "__delitem__",
    "__reduce_ex__",
    "keys",
    "items",
    "values",
    "copy",
    "pop",
    "popitem",
    "setdefault",
    "update",
    "clear",
):
    setattr(LazyRow, _n, _thawing(_n))
del _n

_FTS_COLS = ("id", "kind", *index_cols.FTS_COLUMNS)
_VIEW_COLS = ("rowid", *_FTS_COLS)


def _derived_sql(s: str = "") -> str:
    """`derived` and the view `fts` reads, under the suffix `s` ("_new": the tables of a folds
    rebuild in batches, built beside the served ones)."""
    return f"""CREATE TABLE derived{s}(
  rowid INTEGER PRIMARY KEY,
  title TEXT, aliases TEXT, headings TEXT, body TEXT, summary TEXT, hnames TEXT, hbody TEXT);
CREATE VIEW fts_v{s}(rowid, id, kind, title, aliases, headings, body, hnames, hbody, summary) AS
  SELECT p.rowid, p.id, p.kind,
         coalesce(d.title, p.title), coalesce(d.aliases, p.aliases),
         coalesce(d.headings, p.headings), coalesce(d.body, p.body),
         d.hnames, d.hbody, coalesce(d.summary, p.summary)
  FROM pages p LEFT JOIN derived{s} d ON d.rowid = p.rowid WHERE p.state = 0;
"""


def _tables() -> str:
    return f"""
CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE pages(
  rowid INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, rel TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL, hash BLOB,
  confirmed INTEGER NOT NULL, state INTEGER NOT NULL,
  title TEXT, aliases TEXT, headings TEXT, summary TEXT, body TEXT, fields TEXT,
  parent TEXT, domain TEXT, pscope TEXT, mconcepts TEXT,
  flags INTEGER NOT NULL, gen INTEGER NOT NULL);
CREATE INDEX pages_gen ON pages(gen);
CREATE INDEX pages_state ON pages(state) WHERE state <> 0;
CREATE INDEX pages_flags ON pages(flags) WHERE flags <> 0;
CREATE INDEX pages_mistake ON pages(kind) WHERE kind = 'mistake';
CREATE INDEX pages_pscope ON pages(pscope) WHERE pscope IS NOT NULL;
CREATE INDEX pages_stat ON pages(rel, id, mtime_ns, size, confirmed);
{_derived_sql()}CREATE TABLE nodes(id TEXT PRIMARY KEY, kind TEXT, title TEXT);
CREATE TABLE edges(src TEXT, dst TEXT, type TEXT);
CREATE INDEX edges_src ON edges(src);
CREATE INDEX edges_dst ON edges(dst);
CREATE TABLE gone(id TEXT NOT NULL, gen INTEGER NOT NULL);
CREATE INDEX gone_gen ON gone(gen);
"""


TABLES = _tables()
# R60 G1: the name keys of the graph (keepfold.graph). Apart from TABLES: a file made before it
# gets it at open (`_add_graph`), with no FORMAT bump, so no user's index is built again
GRAPH_TABLES = """
CREATE TABLE IF NOT EXISTS ment(key TEXT NOT NULL, src TEXT NOT NULL, PRIMARY KEY (key, src))
  WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ment_src ON ment(src);
"""


def _fts_tables(s: str = "") -> str:
    """The three search tables under the suffix `s` (`content=` always names the served view
    `fts_v`, which a rebuild's new tables take over at the swap)."""
    return f"""
CREATE VIRTUAL TABLE fts{s} USING fts5(id UNINDEXED, kind UNINDEXED, title, aliases, headings,
  body, hnames, hbody, summary, content='fts_v', content_rowid='rowid',
  tokenize="{index_cols.FTS_TOKENIZE}");
INSERT INTO fts{s}(fts{s}, rank) VALUES('secure-delete', 1);
CREATE VIRTUAL TABLE phon{s} USING fts5(id UNINDEXED, names, body, latin,
  content='', contentless_delete=1, tokenize="{index_cols.PHON_TOKENIZE}");
INSERT INTO phon{s}(phon{s}, rank) VALUES('secure-delete', 1);
CREATE VIRTUAL TABLE phw{s} USING fts5(id UNINDEXED, words,
  content='', contentless_delete=1, tokenize="{index_cols.PHW_TOKENIZE}");
INSERT INTO phw{s}(phw{s}, rank) VALUES('secure-delete', 1);
"""


FTS_TABLES = _fts_tables()
DROP_FTS = "DROP TABLE IF EXISTS fts; DROP TABLE IF EXISTS phon; DROP TABLE IF EXISTS phw;"
NEW = "_new"  # the suffix of the tables a folds rebuild in batches builds beside the served ones


class _Clash(Exception):
    """Another file already holds this id (a hand-made clash `keepfold doctor` lists)."""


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


SHAPED = ("derived", "fts", "phon", "phw", "fts_v")  # what the queries read column by column


def _shape(db: sqlite3.Connection) -> dict[str, list[str]]:
    return {t: [r[1] for r in db.execute(f"PRAGMA table_info({t})")] for t in SHAPED}


def _code_shape() -> dict[str, list[str]]:
    """The column names this code's schema gives `SHAPED` (a scratch database in memory)."""
    db = sqlite3.connect(":memory:")
    try:
        for text in (_tables(), _fts_tables()):
            for s in (x for x in text.split(";\n") if x.strip()):
                db.execute(s)
        return _shape(db)
    finally:
        db.close()


def _corrupt(e: sqlite3.Error) -> bool:
    return isinstance(e, sqlite3.DatabaseError) and any(
        s in str(e).lower() for s in ("malformed", "not a database", "disk image")
    )


def _busy(e: sqlite3.Error) -> bool:
    return isinstance(e, sqlite3.OperationalError) and any(
        s in str(e).lower() for s in ("locked", "busy")
    )


def _retry(fn, *args) -> bool:
    """`fn(*args)` retried on PermissionError (Windows: antivirus, the search indexer or a
    reader holds the file for a moment); False when it never went through."""
    for i in range(6):
        try:
            fn(*args)
            return True
        except FileNotFoundError:
            return True
        except PermissionError:
            time.sleep(0.05 * 2**i)
    return False


def _unlink(path: Path) -> bool:
    return _retry(path.unlink)


# ---- where the file may live -------------------------------------------------------------

_LOCAL_FUSE = frozenset(
    {"fuseblk", "fuse.portal", "fuse.gvfsd-fuse", "fuse.snapfuse", "fuse.lxcfs", "fusectl"}
)  # fuse mounts of local things
_REMOTE_FS = frozenset(
    {
        "nfs",
        "nfs4",
        "cifs",
        "smb",
        "smb2",
        "smb3",
        "smbfs",
        "afpfs",
        "afs",
        "9p",
        "ncpfs",
        "davfs",
        "webdav",
        "sshfs",
    }
)


def remote_fs(mounts: str, path: str, fmt: Literal["proc", "mount"] = "proc") -> str | None:
    """The file-system type of the longest mount point holding `path` when it is a network or
    synced one, else None. `mounts`: /proc/mounts text ("proc") or `mount` output ("mount")."""
    best, kind = "", ""
    for line in mounts.splitlines():
        if fmt == "proc":
            f = line.split()
            point, fs = (f[1].replace("\\040", " "), f[2]) if len(f) > 2 else ("", "")
        else:  # macOS: "//user@host/share on /Volumes/share (smbfs, nodev, ...)"
            m = re.match(r".* on (.+) \(([^,)]+)", line)
            point, fs = (m[1], m[2]) if m else ("", "")
        if (
            point
            and (path == point or path.startswith(point.rstrip("/") + "/"))
            and len(point) >= len(best)
        ):
            best, kind = point, fs
    remote = kind in _REMOTE_FS or (kind.startswith("fuse") and kind not in _LOCAL_FUSE)
    return kind if remote else None


def network_reason(root: Path) -> str | None:
    """Why `root` is a place WAL cannot be trusted (shared memory over a network file system, or
    a synced folder), or None. shortcut: macOS reads `mount` output once and Windows trusts
    GetDriveTypeW and the OneDrive markers; a cloud folder with another name is not seen, so
    `KEEPFOLD_INDEX=memory` stays the override. Upgrade with statfs through ctypes when it bites."""
    p = os.path.realpath(root)
    try:
        if sys.platform == "win32":
            import ctypes

            if p.startswith("\\\\") and not p.startswith("\\\\?\\"):
                return "a network share"
            drive = os.path.splitdrive(p)[0]
            if drive and ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 4:  # DRIVE_REMOTE
                return "a network drive"
            if any(x.lower().startswith("onedrive") for x in Path(p).parts) or (
                getattr(os.stat(p), "st_file_attributes", 0) & 0x00400000
            ):  # RECALL_ON_DATA
                return "a OneDrive folder"
        elif sys.platform == "darwin":
            import subprocess

            from keepfold._proc import NO_WINDOW

            out = subprocess.run(
                ["mount"], capture_output=True, text=True, timeout=3, creationflags=NO_WINDOW
            ).stdout
            if fs := remote_fs(out, p, "mount"):
                return f"a {fs} volume"
        elif fs := remote_fs(Path("/proc/mounts").read_text("utf-8", "replace"), p):
            return f"a {fs} mount"
    except Exception as e:  # noqa: BLE001  (a failed probe must not stop search)
        log.info("index store: network check failed (%s)", type(e).__name__)
    return None


# ---- the store -------------------------------------------------------------------------

_REGISTRY: dict[Any, IndexStore] = {}
_REGISTRY_LOCK = threading.Lock()


def _identity(root: Path) -> Any:
    """The vault's identity: (st_dev, st_ino) of its root, so a junction or another letter case
    of one folder is one vault; the normalized real path when the inode is 0 (some network and
    FAT drives)."""
    try:
        st = os.stat(root)
        if st.st_ino:
            return (st.st_dev, st.st_ino)
    except OSError:
        pass
    return os.path.normcase(os.path.realpath(root))


class IndexStore:
    mode: Literal["disk", "memory"]
    why_memory: str | None
    path: Path | None

    @classmethod
    def open(cls, vault: Vault, shared: bool = True) -> IndexStore:
        """The process's store for `vault`'s folder (the same object for every Vault of it).
        `shared=False`: a store of its own, in memory and in no registry, that never touches the
        folder's `.keepfold/` (a view that never writes: the app's dry runs, a team request)."""
        if not shared:
            return cls(vault, private=True)
        key = _identity(vault.root)
        with _REGISTRY_LOCK:
            store = _REGISTRY.get(key)
            if store is not None and (
                _identity(store.vault.root) != key  # the folder was deleted and made again
                or (
                    store._db is not None
                    and store.path is not None
                    and not store.path.parent.is_dir()
                )
            ):
                store.release()
                store = None
            if store is None:
                store = _REGISTRY[key] = cls(vault)
            return store

    def __init__(self, vault: Vault, private: bool = False):
        self.vault = vault
        self.lock = threading.RLock()
        self.gen = 0
        self.catalog: Any = None  # the last Index's: the exit flush needs one for planner.hidden
        self.mode, self.why_memory = "disk", None
        if private:
            self.mode, self.why_memory = "memory", "a view that never writes"
        elif os.environ.get("KEEPFOLD_INDEX", "").lower() == "memory":
            self.mode, self.why_memory = "memory", "KEEPFOLD_INDEX=memory is set"
        elif not vault_format.writable(vault.root):  # a vault that refuses writes gets none
            self.mode, self.why_memory = "memory", "the vault refuses writes"
        elif tuple(map(int, sqlite3.sqlite_version.split("."))) < SQLITE_MIN:
            self.mode, self.why_memory = "memory", f"SQLite {sqlite3.sqlite_version} is too old"
        elif why := network_reason(vault.root):
            self.mode, self.why_memory = "memory", f"the vault is on {why}"
        self.path = vault.root / ".keepfold" / DB_FILE if self.mode == "disk" else None
        self._db: sqlite3.Connection | None = None
        self._rows: dict[str, dict] | None = None
        self._lazy = False  # the loaded rows hold no body (LazyRow): set by `_load_rows`
        # (gen, id -> body): the last find's winners, read once by `remember_bodies` so a LazyRow
        # read of the same find is no query; good only while the store's gen is the one it holds
        self._bodies: tuple[int, dict[str, str]] = (-1, {})
        self._marks: dict[str, int] = {}  # id -> state of the marker pages (with `_rows`)
        # row-map changes of the open transaction: id -> (state, row); None: dropped
        self._pending: dict[str, tuple[int, dict | None] | None] = {}
        # the page files by path, built when a view first asks (`files`) and kept level after;
        # `_pend_files` (rel -> (id, mtime_ns, size) or None) is the open transaction's share
        self._p_id: dict[Path, str] | None = None
        self._p_stat: dict[Path, tuple[int, int]] = {}
        self._id_p: dict[str, Path] = {}
        self._pend_files: dict[str, tuple[str, int, int] | None] = {}
        # rowid -> id of every page row (`rowid_ids`), kept level with the writes: a rowid the
        # open transaction wrote waits in `_pend_rid` (None: dropped) until it commits
        self._rid: dict[int, str] | None = None
        self._pend_rid: dict[int, str | None] = {}
        self._memos: dict[str, tuple[int, Any]] = {}
        # name -> (gen read as of, epoch, id -> value): `folded`'s per-page results
        self._folds: dict[str, tuple[int, str, dict[str, Any]]] = {}
        self._depth = 0
        self._dirty: set[Path] = set()
        # (monotonic time, the server's scan mark) of the last full stat scan a server's view of
        # this store ran; the next view within RESCAN_S under the same mark skips its own
        # (tools.keepfold.Keepfold._scan_due). Cleared with the maps: a reopened store is scanned.
        self.scanned: tuple[float, tuple] | None = None
        # the background scan (`start_scanner`): its thread and stop flag; `scan_gen` moves when
        # a scan brought in a change, so a server core knows to settle its view
        self._scanner: tuple[threading.Thread, threading.Event] | None = None
        self._helpers: weakref.WeakSet = weakref.WeakSet()  # with a `stop()`: add_helper
        self.scan_gen = 0
        self._was_big = False  # `big`: held pages enough once (a release forgets the rows)
        self._bad: dict[str, tuple[int, int]] = {}  # rel -> stat of a file that did not parse
        self._import_pending = False  # a new file: the first full sync may import the snapshot
        self._seen = (0, "", None)  # (gen, epoch, data_version) as of the last poll
        self._checked = False  # quick_check was due once in this process
        self._bad_check = False  # it failed: the next sync quarantines the file
        self._check_thread: threading.Thread | None = None
        self._check_con: sqlite3.Connection | None = None
        self._check_stop = threading.Event()  # ends a check that still waits its delay
        self._lost_text = False  # a page turned private since the last scrub
        self._rewrote = False  # a page was changed or dropped since the last WAL truncate
        # R71 B9: a folds rebuild in batches is under way in the file (`_fold_begin`); `_fold_last`
        # is the last rowid its new tables hold, read when a transaction begins (None: no rebuild)
        self._fold_on = False
        self._fold_last: int | None = None
        # R71 B3: the hot postings (keepfold.hot); `_hot_armed` says the open transaction logs its
        # page writes in `hot_chg` and `recent` (read when it begins, under the write lock)
        self.hot = hot.Hot(self)
        self._hot_armed = False
        self._dirs = [(d, k) for k in Vault.KIND_DIRS for d in Vault.dirs(k)]

    # ---- the connection -------------------------------------------------------------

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
                db.execute(f"PRAGMA mmap_size={MMAP_BYTES}")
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
        after CHECK_DELAY_S and when the `checked` stamp is a day old, never inside a first call
        (F4). It holds a read transaction only: a writer never waits for it, and the checkpoints
        that would (TRUNCATE) never wait either (`_checkpoint`). A bad result makes the next
        `sync` quarantine the file. shortcut: a process that ends first (a short CLI command)
        never learns the result; the next long-lived one checks."""
        path, stop = self.path, threading.Event()
        self._check_stop = stop

        def run() -> None:
            con, bad = None, False
            if stop.wait(CHECK_DELAY_S):  # a release first: the next open starts it again
                return
            self._checked = True  # the check runs (or is not due) once per process
            try:
                con = sqlite3.connect(str(path), timeout=5.0, check_same_thread=False)
                self._check_con = con
                row = con.execute("SELECT v FROM meta WHERE k = 'checked'").fetchone()
                if row and time.time() - float(row[0]) < CHECK_EVERY_S:
                    return
                bad = self._run_check(con)
                # The stamp waits for the lock (the opener may still hold it: a slow box ran the
                # check twice a day); short waits, so a release holding the lock ends us at once.
                while not bad and not stop.is_set():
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
            except (sqlite3.Error, ValueError) as e:  # busy or interrupted: no verdict
                bad = isinstance(e, sqlite3.Error) and _corrupt(e)
            finally:
                if con is not None:
                    with contextlib.suppress(sqlite3.Error):
                        con.close()
            self._bad_check = self._bad_check or bad

        self._check_thread = threading.Thread(target=run, name="keepfold-index-check", daemon=True)
        self._check_thread.start()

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
        self._rows, self._pending, self._pend_files = None, {}, {}
        self._bodies = (-1, {})
        self._rid, self._pend_rid = None, {}
        self.scanned = None
        self._marks, self._memos = {}, {}
        self._p_id, self._p_stat, self._id_p = None, {}, {}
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
            for stmt in (TABLES, GRAPH_TABLES, FTS_TABLES, hot.HOT_TABLES):
                for s in (x for x in stmt.split(";\n") if x.strip()):  # one statement at a time
                    db.execute(s)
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
                for s in (x for x in GRAPH_TABLES.split(";\n") if x.strip()):
                    db.execute(s)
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
                for s in (x for x in hot.HOT_TABLES.split(";\n") if x.strip()):
                    db.execute(s)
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
        r = self.db.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
        return r[0] if r else None

    def _set_meta(self, k: str, v: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (k, v))

    def _levels(self) -> None:
        """The cheapest rebuild the stamps call for (see `rebuild`); never reads a page file."""
        if self._meta("sqlite") != sqlite3.sqlite_version:
            self.rebuild("fts")
        have, want = self._meta("folds"), self._folds_key()
        # current: this code's stamp (an old one's ledger part: extra) or one that derived alike
        if have and have.partition(":")[0] in {want, *FOLDS_SAME}:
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
            or self.count() <= lazy_above()
        ):
            self.rebuild("folds")
        else:
            self._fold_begin(want)

    def is_open(self) -> bool:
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
                self._checkpoint("TRUNCATE")  # the WAL ends empty (F4); busy: the next open's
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

    def _rebuild_folds(self) -> None:
        """Every search table again from the stored raw text, in the caller's transaction (the
        tables, `derived` and its view are recreated, so a change of a tokenizer or a column
        lands too)."""
        self.db.execute("DROP VIEW IF EXISTS fts_v")
        self.db.execute("DROP TABLE IF EXISTS derived")
        for s in (x for x in _derived_sql().split(";\n") if x.strip()):
            self.db.execute(s)
        for s in DROP_FTS.split("; "):
            self.db.execute(s.rstrip(";"))
        for s in (x for x in FTS_TABLES.split(";\n") if x.strip()):
            self.db.execute(s)
        self.hot.clear()  # every count changes with the tables: none is kept, none is logged
        last = 0
        while rows := self.db.execute(
            "SELECT rowid, rel, kind, mtime_ns, size, confirmed, hash, id, fields, body"
            " FROM pages WHERE state = 0 AND rowid > ? ORDER BY rowid LIMIT ?",
            (last, BATCH),
        ).fetchall():
            for r in rows:
                note = Note(Path(r[1]), r[2], r[7], json.loads(r[8]), r[9])
                self._put_page(r[1], r[2], r[3], r[4], note, OPEN, r[5], r[6], reindex=True)
            last = rows[-1][0]
        self._set_meta("folds", self._folds_key())
        self._set_meta("folds_blocking", index_cols.FOLDS_BLOCKING)

    # ---- the folds rebuild in batches (R71 B9) ----------------------------------------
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
                stmts = _derived_sql(NEW) + _fts_tables(NEW)
                for st in (x for x in stmts.split(";\n") if x.strip()):
                    self.db.execute(st)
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
                (last, BATCH),
            ).fetchall()
            if not rows:
                self._fold_swap()
                return False
            for rowid, rel, kind, id, fields, body in rows:
                note = Note(Path(rel), kind, id, json.loads(fields), body)
                d = index_cols.derive(note)
                self._index_row(NEW, rowid, id, kind, body, d)
                c.execute("DELETE FROM edges WHERE src = ?", (id,))  # as `rebuild` does: the
                c.execute("DELETE FROM ment WHERE src = ?", (id,))  # graph fills them again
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
            c.execute(_derived_sql().split(";\n")[1])  # the view again, over the renamed table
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
                self.db.execute("DELETE FROM gone WHERE gen <= ?", (gen - GONE_KEEP,))
                self._set_meta("gone_floor", str(max(0, gen - GONE_KEEP)))
            self._pending[old[1]] = (DROPPED, None)
            self._pend_files[rel] = None
            self._pend_rid[old[0]] = None
            return old[1]

    # ---- reading the store ------------------------------------------------------------

    def rows(self) -> Mapping[str, dict]:
        """id -> {kind, title, fields, body} of the open pages, one copy per process."""
        with self.lock:
            if self._rows is None:
                self._load_rows()
            assert self._rows is not None
            return self._rows

    def _row(self, id: str, kind: str, title, fields: dict | str, body: str) -> dict:
        """One open page's row for `rows()`: with its body, or a LazyRow without it (`fields`:
        the stored JSON text, which a LazyRow decodes on first use, or the decoded dict)."""
        if self._lazy:
            return LazyRow(self, id, kind, title, fields)
        return {"kind": kind, "title": title, "fields": fields, "body": body}

    def _load_rows(self) -> None:
        db = self.db
        rows, marks, rid = {}, {}, {}
        # above the threshold the load leaves the body column unread (it is most of the file)
        self._lazy = db.execute("SELECT count(*) FROM pages").fetchone()[0] > lazy_above()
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
        self._p_id, self._p_stat, self._id_p = None, {}, {}  # built again by `files`
        self._seen = (
            int(self._meta("gen") or 0),
            self._meta("epoch") or "",
            db.execute("PRAGMA data_version").fetchone()[0],
        )
        self.gen = self._seen[0]
        self._rid = rid  # the load walked every row already

    def rowid_ids(self, fresh: bool = False) -> Mapping[int, str]:
        """rowid -> id of every page row (the rowid the search tables carry), one per process,
        updated in place by a write (`fresh`: read again, for a rowid the map lacks); read it,
        never change it."""
        with self.lock:
            self.rows()
            if fresh or self._rid is None:
                self._rid = dict(self.db.execute("SELECT rowid, id FROM pages"))
            return self._rid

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
            marks = ",".join("?" * len(rowids[:BODY_MEMO_MAX]))
            got, size = {}, 0
            for id, body in self.db.execute(
                f"SELECT id, body FROM pages WHERE rowid IN ({marks}) AND state = 0",
                tuple(rowids[:BODY_MEMO_MAX]),
            ):
                size += len(body)
                if size > BODY_MEMO_BYTES:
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
        with self.lock:
            return self.db.execute(
                f"SELECT rowid, id, body, title FROM pages WHERE state = 0 AND rowid > ?{where} "
                "ORDER BY rowid LIMIT ?",
                (last, *kinds, BATCH),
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
            if self._p_id is None:
                root = self.vault.root
                self._p_id, self._p_stat, self._id_p = {}, {}, {}
                for rel, id, mt, sz in self.db.execute("SELECT rel, id, mtime_ns, size FROM pages"):
                    path = root / rel
                    self._p_id[path], self._p_stat[path], self._id_p[id] = id, (mt, sz), path
            return self._p_id, self._p_stat

    def count(self, open_only: bool = True) -> int:
        """How many pages the file holds: the open ones, or every row (markers too)."""
        with self.lock:
            return self.db.execute(
                "SELECT count(*) FROM pages" + (" WHERE state = 0" if open_only else "")
            ).fetchone()[0]

    EXACT_MAX = 2_000  # pages: up to this many, `mentioning` returns every open page

    _FIELD_WS = re.compile(r"(?:\s|\\[nrt])+")  # a run of space, or JSON's escape of one

    @staticmethod
    def _field_needles(phrases: list[str]) -> re.Pattern:
        """A pattern that finds any of `phrases` in a row's `fields` JSON as `_field_text` makes
        it: each phrase whole (casefolded, one space between words, its first 60 characters), or
        for one with a quote, backslash or control character (JSON writes those another way) its
        longest word that has none. A needle that starts or ends in a word character must not
        touch another, as the caller's own pattern has it (id `page-1` is not in `page-12`). One
        regex trie, so a row costs a few microseconds however many phrases (a forget of 100
        pages sweeps ~900). A phrase with no needle at all makes every row a candidate."""
        # as forget's `_edge`: no edge on CJK, which has no spaces between words (a looser
        # needle than the caller's pattern is fine; a stricter one would lose a row)
        edge = re.compile(r"(?![\u3040-\u30ff\u3400-\u9fff])[\w-]")
        words: dict[str, str] = {}  # needle -> the lookahead its end needs ("" for none)
        for p in phrases:
            norm = " ".join(p.casefold().split())
            if not norm:
                return re.compile("")
            if not (norm.isprintable() and '"' not in norm and "\\" not in norm):
                ok = [w for w in norm.split() if '"' not in w and "\\" not in w and w.isprintable()]
                if not ok:
                    return re.compile("")
                norm = max(ok, key=len)
            cut = norm[:60]
            end = r"(?![\w-])" if len(cut) == len(norm) and edge.match(cut[-1]) else ""
            words[cut] = end if words.get(cut, end) == end else ""

        def trie(needles: dict[str, str]) -> str:
            root: dict = {}
            for w, end in needles.items():
                node = root
                for ch in w:
                    node = node.setdefault(ch, {})
                node[None] = end  # None: a needle ends here

            def rx(node: dict) -> str:
                alts = [re.escape(ch) + rx(sub) for ch, sub in node.items() if ch is not None]
                if None in node:
                    if not alts and not node[None]:
                        return ""
                    alts.append(node[None])  # one that ends here, whatever goes on past it
                return alts[0] if len(alts) == 1 else "(?:" + "|".join(alts) + ")"

            return rx(root)

        left = {w: e for w, e in words.items() if edge.match(w[0])}
        rest = {w: e for w, e in words.items() if w not in left}
        alts = ([r"(?<![\w-])" + trie(left)] if left else []) + ([trie(rest)] if rest else [])
        return re.compile("|".join(f"(?:{a})" for a in alts) or "(?!)")  # no phrase: no row

    @classmethod
    def _field_text(cls, fields: str) -> str:
        return cls._FIELD_WS.sub(" ", fields.casefold())

    def mentioning(self, phrases: Iterable[str], ids: Iterable[str]) -> list[tuple[str, str, str]]:
        """(rel, body, fields JSON) of the open pages that may mention one of `phrases` (each
        matched as a full-text phrase through the table's tokenizer) or link to one of `ids`: a
        superset the caller checks with its own pattern, which costs the full-text index and the
        graph instead of a read of every page (forget's "your pages that still mention it", per
        forget). Up to EXACT_MAX pages it returns them all. Above that the body, title, aliases,
        headings and summary come from the full-text index, and every front-matter field (any
        key) from a scan of the stored `fields` JSON for one word of each phrase (casefolded, as
        written): no page is parsed, and the rows read are `fields` only."""
        words, ids = list(phrases), list(ids)
        with self.lock:
            db = self.db
            cols = "rel, body, fields"
            if (
                db.execute("SELECT count(*) FROM pages WHERE state = 0").fetchone()[0]
                <= self.EXACT_MAX
            ):
                return db.execute(f"SELECT {cols} FROM pages WHERE state = 0").fetchall()
            out: dict[str, tuple[str, str, str]] = {}
            needles = self._field_needles(words)
            hit = [
                rel
                for rel, fields in db.execute("SELECT rel, fields FROM pages WHERE state = 0")
                if needles.search(self._field_text(fields))
            ]
            for chunk in (hit[i : i + 400] for i in range(0, len(hit), 400)):
                for r in db.execute(
                    f"SELECT {cols} FROM pages WHERE rel IN ({','.join('?' * len(chunk))})", chunk
                ):
                    out[r[0]] = r
            if words:
                q = " OR ".join('"' + w.replace('"', "") + '"' for w in words)
                try:
                    for r in db.execute(
                        f"SELECT {cols} FROM pages WHERE state = 0 AND rowid IN "
                        "(SELECT rowid FROM fts WHERE fts MATCH ?)",
                        (q,),
                    ):
                        out[r[0]] = r
                except sqlite3.OperationalError as e:  # a query FTS5 cannot parse: no hits
                    log.info("index store: mention query refused (%s)", type(e).__name__)
            for chunk in (ids[i : i + 400] for i in range(0, len(ids), 400)):
                for r in db.execute(
                    f"SELECT {cols} FROM pages WHERE state = 0 AND id IN (SELECT src FROM "
                    f"edges WHERE dst IN ({','.join('?' * len(chunk))}))",
                    chunk,
                ):
                    out[r[0]] = r
            return list(out.values())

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
            for id, title, body in self.iter_bodies((kind,), titles=True):
                if (v := parse(title, body)) is not None:
                    got[id] = v
        else:  # the pages written since: a page that is gone, private or of another kind drops
            last = seen
            while True:  # one batch a lock hold; gens are unique, so `gen > last` loses none
                with self.lock:
                    if self._db is None:
                        return got
                    rows = self.db.execute(
                        "SELECT gen, id, state, kind, title, CASE WHEN state = 0 AND kind = ?1 "
                        "THEN body END FROM pages WHERE gen > ?2 ORDER BY gen LIMIT ?3",
                        (kind, last, BATCH),
                    ).fetchall()
                for _, id, state, k, title, body in rows:
                    if state == OPEN and k == kind and (v := parse(title, body)) is not None:
                        got[id] = v
                    else:
                        got.pop(id, None)
                if len(rows) < BATCH:
                    break
                last = rows[-1][0]
        with self.lock:  # as of `gen`: a write after it has a higher gen, read at the next call
            self._folds[name] = (gen, epoch, got)
        return got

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
                old = set(self._rows) | set(self._marks)  # rebuilt elsewhere, or too far behind
                self._rows = None
                self._load_rows()
                assert self._rows is not None
                return old | set(self._rows) | set(self._marks)
            changed: set[str] = set()
            for (id,) in self.db.execute("SELECT id FROM gone WHERE gen > ?", (seen,)):
                changed.add(id)
                self._rows.pop(id, None)
                self._marks.pop(id, None)
                self._rid = None  # a tombstone does not carry the rowid
                if self._p_id is not None and (path := self._id_p.pop(id, None)) is not None:
                    self._p_id.pop(path, None)
                    self._p_stat.pop(path, None)
            body_col = "''" if self._lazy else "body"
            for r in self.db.execute(
                f"SELECT id, state, kind, title, fields, {body_col}, rel, "
                "mtime_ns, size, rowid FROM pages WHERE gen > ?",
                (seen,),
            ):
                changed.add(r[0])
                if self._rid is not None:
                    self._rid[r[9]] = r[0]
                if r[1] == OPEN:
                    self._rows[r[0]] = self._row(
                        r[0], r[2], r[3], r[4] if self._lazy else json.loads(r[4]), r[5]
                    )
                    self._marks.pop(r[0], None)
                else:
                    self._rows.pop(r[0], None)
                    self._marks[r[0]] = r[1]
                if self._p_id is not None:
                    self._set_file(r[6], r[0], r[7], r[8])
            self._seen, self.gen = (gen, epoch, dv), gen
            return changed

    def scrub(self) -> None:
        """Leave no text of a page that turned private or was dropped in the file: the
        contentless tables (phon, phw) keep a deleted row's words in their segments until a
        merge, so rewrite them without it (`optimize`; secure_delete zeroes what that frees),
        then truncate the WAL, whose old frames hold the page images. Forget calls it after
        its `_drop_page`s (F2). Costs a rewrite of those two tables."""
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
            with contextlib.suppress(sqlite3.Error):  # busy: a reader pins a frame; F2 retries
                self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()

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

    # ---- bringing the store level with the vault --------------------------------------

    def mark_dirty(self, path: Path) -> None:
        """The `Vault._track` callback: `sync` reads this file next time (a page file only)."""
        if self._rel_kind(path) is not None:
            with self.lock:
                self._dirty.add(Path(path))

    def pending(self) -> bool:
        """Has this process written a page file `sync` has not read yet?"""
        return bool(self._dirty)

    # ---- the background scan for outside edits ----------------------------------------

    def big(self) -> bool:
        """Does the store hold `BG_SCAN_PAGES` open pages or more (once seen, it stays so across
        a release)? Then a thread scans for outside edits and a tool call does not."""
        if self._rows is not None:
            self._was_big = len(self._rows) >= BG_SCAN_PAGES
        elif self._db is not None and not self._was_big:  # rows not loaded yet: ask the file
            self._was_big = self.count() >= BG_SCAN_PAGES
        return self._was_big

    def resumable_big(self) -> bool:
        """Is the file on disk a finished store of `BG_SCAN_PAGES` pages or more? A start-up
        then answers from it as it is and lets the thread scan, instead of scanning first."""
        if not seams.allowed(self.vault.root, "read"):
            return False
        with self.lock:
            if self._meta("complete") != "1" or self.count(open_only=False) < BG_SCAN_PAGES:
                return False
            self._was_big = True
            return True

    def scanning(self) -> bool:
        """Is the background scan running?"""
        s = self._scanner
        return s is not None and s[0].is_alive()

    def start_scanner(self, min_s: float, context=None) -> None:
        """Start the one thread of this store that scans for outside edits (`scan_outside`),
        every `min_s` seconds at least and each time SCAN_IDLE_X times the last scan's time
        after it, so a slow scan never takes more than a tenth of the time. A call while it
        runs does nothing; `release` stops it. `context`: the thread's contextvars."""
        if self.scanning():  # without the lock: a tool call must not wait for the scan's holds
            return
        with self.lock:
            if self.scanning():
                return
            stop = threading.Event()
            th = threading.Thread(
                target=self._scan_loop,
                args=(stop, min_s),
                daemon=True,
                name="keepfold-index-scan",
                context=context,
            )
            self._scanner = (th, stop)
            th.start()

    def stop_scanner(self, join: bool = False) -> None:
        """Tell the scan thread to end. `join` waits for it: never with the lock held (the
        thread may be waiting for it)."""
        s, self._scanner = self._scanner, None
        if s is not None:
            s[1].set()
            if join:
                s[0].join(10)

    def _scan_loop(self, stop: threading.Event, min_s: float) -> None:
        with callgate.background():  # R71 B8: every step below rests while a tool call runs
            self._scan_steps(stop, min_s)

    def _scan_steps(self, stop: threading.Event, min_s: float) -> None:
        wait = 0.0
        while not stop.wait(wait):
            t = time.monotonic()
            try:
                callgate.yield_now()
                self.scan_outside(stop)
                self._idle_checkpoint()
            except Exception as e:  # noqa: BLE001  (a failed scan is tried again, never fatal)
                log.warning("index store: background scan failed (%s)", type(e).__name__)
            spent = time.monotonic() - t
            try:  # a folds rebuild gets SCAN_IDLE_X times the scan's time, then the next scan
                more = self._fold_step(stop, max(1.0, SCAN_IDLE_X * spent))
            except Exception as e:  # noqa: BLE001  (tried again at the next step, never fatal)
                more = False
                log.warning("index store: folds rebuild step failed (%s)", type(e).__name__)
            try:  # the hot postings' step (R71 B3): one build or fold at a time, between scans
                end, hot_more = time.monotonic() + max(1.0, SCAN_IDLE_X * spent), False
                callgate.yield_now()
                while self.hot.step(stop):
                    callgate.yield_now()  # no lock is held here
                    if hot_more := time.monotonic() >= end:
                        break
            except Exception as e:  # noqa: BLE001  (tried again at the next step, never fatal)
                hot_more = False
                log.warning("index store: hot postings step failed (%s)", type(e).__name__)
            wait = max(min_s, SCAN_FLOOR_S, 0 if more or hot_more else SCAN_IDLE_X * spent)

    def _unconfirmed(self, stop: threading.Event | None = None) -> set[str]:
        """The rels whose stat was taken in the racy window (their hash is yet to be checked),
        read on a read-only connection of its own (never creating the file, which a release,
        forget or rebuild may have just removed) so the store's lock is free meanwhile. Empty
        once `stop` is set; never opens a released store."""
        sql = "SELECT rel FROM pages WHERE confirmed = 0"
        if stop is not None and stop.is_set():
            return set()
        if self.path is not None:
            from keepfold.index_ro import _uri

            con = None
            try:
                con = sqlite3.connect(_uri(self.path), uri=True, timeout=5.0)
                return {r for (r,) in con.execute(sql)}
            except sqlite3.Error:
                pass  # busy, or the file is gone: read it through the store's own connection
            finally:
                if con is not None:
                    with contextlib.suppress(sqlite3.Error):
                        con.close()
        with self.lock:
            if (stop is not None and stop.is_set()) or self._db is None:
                return set()
            return {r for (r,) in self._db.execute(sql)}

    def scan_outside(self, stop: threading.Event | None = None) -> int:
        """Bring the store level with edits made outside this process (Obsidian, a sync): list
        and stat every page file with the lock free, find the files whose stat differs from
        `_p_stat` (and the unconfirmed rows), then read just those under the lock. Own writes
        go first (`mark_dirty`). Returns how many pages changed. shortcut: a listing with no
        page at all against a store with pages is a vanished folder, not a delete: skipped."""
        root = self.vault.root
        if not seams.allowed(root, "read"):
            return 0
        with self.lock:
            if (stop is not None and stop.is_set()) or self._db is None or self.catalog is None:
                return 0
            known = dict(self.files()[1])  # taken before the listing: a page made between the
            # two is new to `known`, never missing from the listing
        n = len(str(root)) + 1
        seen = self._scan()
        if (stop is not None and stop.is_set()) or (known and not seen):
            return 0  # released while listing, or a vanished folder
        # paced: a scan thread rests for a running tool call every few hundred paths
        have = {str(p): st for p, st in callgate.paced(known.items())}
        cand = {rel: v for rel, v in callgate.paced(seen.items()) if have.get(v[3]) != (v[1], v[2])}
        paths = {v[3] for v in callgate.paced(seen.values())}
        gone = [p[n:].replace("\\", "/") for p in callgate.paced(have) if p not in paths]
        unconf = self._unconfirmed(stop)
        cand |= {rel: seen[rel] for rel in unconf if rel in seen}
        with self.lock:
            if (stop is not None and stop.is_set()) or self._db is None:
                return 0
            catalog = self.catalog
            self.sync(catalog, ())  # own writes first: they are not in the listing's picture
            changed = self.sync(catalog, outside=(cand, gone, unconf))
            if changed:
                self.scan_gen += 1
            return len(changed)

    def _rel_kind(self, path: Path) -> tuple[str, str] | None:
        try:
            rel = Path(path).relative_to(self.vault.root).as_posix()
        except ValueError:
            return None
        head, _, name = rel.rpartition("/")
        if not name.lower().endswith(".md") or not ID_RE.fullmatch(name[:-3]):
            return None
        if rel.startswith(PRIVATE_BROWSE_DIR + "/"):
            return None
        for d, kind in self._dirs:
            if head == d or (kind == "browse" and head.startswith(d + "/")):
                return rel, kind
        return None

    def _scan(self) -> dict[str, tuple[str, int, int, str]]:
        """rel -> (kind, mtime_ns, size, path) of every page file, from the directory listing
        (shortcut: on Windows a file open for writing may show its old stat; the racy-stat
        hash check and the next scan after it closes cover that)."""
        root = str(self.vault.root)
        n, out = len(root) + 1, {}
        for kind in Vault.KIND_DIRS:
            for e in callgate.paced(self.vault.note_entries(kind)):
                if not ID_RE.fullmatch(e.name[:-3]):
                    continue
                try:
                    st = e.stat()
                except OSError:
                    continue
                out[e.path[n:].replace("\\", "/")] = (kind, st.st_mtime_ns, st.st_size, e.path)
        return out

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
        racy = mt > start - RACY_NS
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
        if snap is None and len(rest) >= PARALLEL_MIN:
            rest = self._build_parallel(rest, start, errors, hidden, changed)
        for i in range(0, len(rest), BATCH):
            self._write(
                self._prepare_items(rest[i : i + BATCH], start, snap, errors), hidden, changed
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
                big = self.path.with_name(DB_FILE + "-wal").stat().st_size > WAL_CAP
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
                    if mt <= start - RACY_NS:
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
                (rel, kind, str(path), mt > start - RACY_NS, root)
                for (rel, kind, path, mt, _sz, _f), _forced in need
            ]
            ahead = pool.map(index_parse.parse_one, jobs[:BATCH], chunksize=16)
            for i in range(0, len(need), BATCH):
                cur = ahead
                ahead = (
                    pool.map(index_parse.parse_one, jobs[i + BATCH : i + 2 * BATCH], chunksize=16)
                    if i + BATCH < len(need)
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
                for res, (item, _forced) in zip(results, need[i : i + BATCH], strict=True):
                    rel, kind, _p, mt, sz, _f = item
                    if res[0] == "ok":
                        racy = mt > start - RACY_NS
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
        for i in range(0, len(hide), BATCH):
            ids = hide[i : i + BATCH]
            with self._tx():
                for r in db.execute(
                    "SELECT rel, kind, mtime_ns, size, confirmed, hash, id, fields, body "
                    f"FROM pages WHERE state = 0 AND id IN ({','.join('?' * len(ids))})",
                    ids,
                ).fetchall():
                    note = Note(Path(r[0]), r[1], r[6], json.loads(r[7]), r[8])
                    self._put_page(r[0], r[1], r[2], r[3], note, HIDDEN, r[4], r[5])
                    changed.add(r[6])
        for i in range(0, len(lift), BATCH):
            ids = lift[i : i + BATCH]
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


# ---- what a write in this process tells the store ---------------------------------------


def _on_track(root: Path, path: Path) -> None:
    """`Vault._track`'s callback: a write or removal through any Vault of a root with a store
    in this process marks the file for the store's next `sync` (read your writes, no scan)."""
    store = _REGISTRY.get(_identity(root))
    if store is not None:
        store.mark_dirty(path)


def release_root(root: Path) -> None:
    """Close and forget every store at or under the folder `root` (vaults about to be deleted
    or moved: an open file keeps a Windows folder from going)."""
    root = Path(root).resolve()
    with _REGISTRY_LOCK:
        gone = [k for k, st in _REGISTRY.items() if st.vault.root.is_relative_to(root)]
        stores = [_REGISTRY.pop(k) for k in gone]
    for store in stores:
        store.release()


def let_go(root: Path) -> bool:
    """Close the connection of the store `root` has in this process, if any, but keep it in the
    registry (its views keep their object, which opens the file again on use): another process
    is about to compact or scrub the files and a held connection would pin a WAL frame (F2's
    `compact` op). True when a store was open."""
    with _REGISTRY_LOCK:
        store = _REGISTRY.get(_identity(Path(root)))
    if store is None or not store.is_open():
        return False
    store.release()
    return True


def _flush_at_exit() -> None:
    """A process that wrote pages and ends (a one-shot CLI command) brings the store level, so
    the next process does not wait for a scan. Gives up after 2 s: never holds the exit."""
    for store in list(_REGISTRY.values()):
        if not store._dirty or store.catalog is None or store._db is None:
            if store._rewrote and store._db is not None:  # F4: the WAL still holds old frames
                store._checkpoint("TRUNCATE")
            continue
        if store.lock.acquire(timeout=2):
            try:
                store.sync(store.catalog, paths=())
                if store._rewrote:
                    store._checkpoint("TRUNCATE")
            except Exception as e:  # noqa: BLE001  (the stat scan finishes it next time)
                log.warning("index store: exit flush failed (%s)", type(e).__name__)
            finally:
                store.lock.release()


if _on_track not in vault_mod.on_track:
    vault_mod.on_track.append(_on_track)
atexit.register(_flush_at_exit)
