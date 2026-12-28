"""The search index kept on disk, `.keepfold/index.db`, one per vault and device.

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

The package: `consts` (the numbers), `schema` (the SQL), `lazy` (`LazyRow`), `netcheck`, `dbutil`,
`registry` (the open stores of the process), and the store's methods in mixins by concern:
`connection`, `folds`, `writes`, `reads`, `maintenance`, `scanner`, `sync`. Callers and tests keep
using `keepfold.index_store.X`: reading X gives the owner module's value, and setting or deleting
X changes the owner module, so a patch on `keepfold.index_store` reaches the code that reads it.
"""

from __future__ import annotations

import json  # noqa: F401  (tests patch `index_store.json.loads`)
import logging
import os
import sqlite3
import threading
import weakref
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from keepfold import cachedir, hot, pkgforward, vault_format
from keepfold.vault import Vault

from . import consts, dbutil, lazy, netcheck, parallel, prepare, registry, schema, writes
from .connection import _ConnectionMixin
from .consts import DB_FILE, SQLITE_MIN
from .folds import _FoldsMixin
from .hidden import _HiddenMixin
from .maintenance import _MaintenanceMixin
from .mentions import _MentionsMixin
from .parallel import _ParallelMixin
from .prepare import _PrepareMixin
from .reads import _ReadsMixin
from .scanner import _ScannerMixin
from .sync import _SyncMixin
from .writes import _WritesMixin

log = logging.getLogger(__name__)


class IndexStore(
    _SyncMixin,
    _HiddenMixin,
    _ParallelMixin,
    _ScannerMixin,
    _FoldsMixin,
    _ReadsMixin,
    _MaintenanceMixin,
    _MentionsMixin,
    _WritesMixin,
    _PrepareMixin,
    _ConnectionMixin,
):
    """One vault's search index on disk, shared by every view of it in the process."""

    @classmethod
    def open(cls, vault: Vault, shared: bool = True) -> IndexStore:
        """The process's store for `vault`'s folder (the same object for every Vault of it).
        `shared=False`: a store of its own, in memory and in no registry, that never touches the
        folder's `.keepfold/` (a view that never writes: the app's dry runs, a team request)."""
        if not shared:
            return cls(vault, private=True)
        key = registry._identity(vault.root)
        with registry._REGISTRY_LOCK:
            store = registry._REGISTRY.get(key)
            if store is not None and (
                registry._identity(store.vault.root) != key  # the folder was deleted and made again
                or (
                    store._db is not None
                    and store.path is not None
                    and not store.path.parent.is_dir()
                )
            ):
                store.release()
                store = None
            if store is None:
                store = registry._REGISTRY[key] = cls(vault)
            return store

    def __init__(self, vault: Vault, private: bool = False):
        self.vault = vault
        self.lock = threading.RLock()
        self.gen = 0
        self.catalog: Any = None  # the last Index's: the exit flush needs one for planner.hidden
        self.mode, self.why_memory = self._pick_mode(vault, private)
        self.path = cachedir.at(vault.root, ".keepfold/" + DB_FILE) if self.mode == "disk" else None
        self._db: sqlite3.Connection | None = None
        self._init_maps()
        self._init_scan_state()
        self._init_check_state()
        # a folds rebuild in batches is under way in the file (`_fold_begin`); `_fold_last` is the
        # last rowid its new tables hold, read when a transaction begins (None: no rebuild)
        self._fold_on = False
        self._fold_last: int | None = None
        # the hot postings (keepfold.hot); `_hot_armed` says the open transaction logs its page
        # writes in `hot_chg` and `recent` (read when it begins, under the write lock)
        self.hot = hot.Hot(self)
        self._hot_armed = False
        self._dirs = [(d, k) for k in Vault.KIND_DIRS for d in Vault.dirs(k)]

    @staticmethod
    def _pick_mode(vault: Vault, private: bool) -> tuple[Literal["disk", "memory"], str | None]:
        """("disk", None), or ("memory", why): the file is used unless one of these holds."""
        if private:
            return "memory", "a view that never writes"
        if os.environ.get("KEEPFOLD_INDEX", "").lower() == "memory":
            return "memory", "KEEPFOLD_INDEX=memory is set"
        if not vault_format.writable(vault.root):  # a vault that refuses writes gets none
            return "memory", "the vault refuses writes"
        if tuple(map(int, sqlite3.sqlite_version.split("."))) < SQLITE_MIN:
            return "memory", f"SQLite {sqlite3.sqlite_version} is too old"
        # a file on this device (keepfold.cachedir) is no network file: WAL is safe there
        if cachedir.where(vault.root)[0] == "vault" and (
            why := netcheck.network_reason(vault.root)
        ):
            return "memory", f"the vault is on {why}"
        return "disk", None

    def _init_maps(self) -> None:
        """The process-wide maps, empty until a view first asks."""
        self._rows: dict[str, dict] | None = None
        self._lazy = False  # the loaded rows hold no body (LazyRow): set by `_load_rows`
        # (gen, id -> body): the last find's winners, read once by `remember_bodies` so a LazyRow
        # read of the same find is no query; good only while the store's gen is the one it holds
        self._bodies: tuple[int, dict[str, str]] = (-1, {})
        self._marks: dict[str, int] = {}  # id -> state of the marker pages (with `_rows`)
        # row-map changes of the open transaction: id -> (state, row); None: dropped
        self._pending: dict[str, tuple[int, dict | None] | None] = {}
        # the page files by path, built when a view first asks (`files`) and kept level after;
        # `_pending_files` (rel -> (id, mtime_ns, size) or None) is the open transaction's share
        self._id_of_path: dict[Path, str] | None = None
        self._stat_of_path: dict[Path, tuple[int, int]] = {}
        self._path_of_id: dict[str, Path] = {}
        self._pending_files: dict[str, tuple[str, int, int] | None] = {}
        # rowid -> id of every page row (`rowid_ids`), kept level with the writes: a rowid the
        # open transaction wrote waits in `_pending_rowids` (None: dropped) until it commits
        self._id_of_rowid: dict[int, str] | None = None
        self._pending_rowids: dict[int, str | None] = {}
        self._memos: dict[str, tuple[int, Any]] = {}
        # name -> (gen read as of, epoch, id -> value): `folded`'s per-page results
        self._folds: dict[str, tuple[int, str, dict[str, Any]]] = {}
        self._depth = 0
        self._dirty: set[Path] = set()
        # guards `_dirty` alone: a write never waits for a long `sync`, which holds `lock`
        self._dirty_lock = threading.Lock()
        # (monotonic time, the server's scan mark) of the last full stat scan a server's view of
        # this store ran; the next view within RESCAN_S under the same mark skips its own
        # (tools.keepfold.Keepfold._scan_due). Cleared with the maps: a reopened store is scanned.
        self.scanned: tuple[float, tuple] | None = None

    def _init_scan_state(self) -> None:
        """The background scan, the sync's bookkeeping and the write flags."""
        # the background scan (`start_scanner`): its thread and stop flag; `scan_gen` moves when
        # a scan brought in a change, so a server core knows to settle its view
        self._scanner: tuple[threading.Thread, threading.Event] | None = None
        self._helpers: weakref.WeakSet = weakref.WeakSet()  # with a `stop()`: add_helper
        self.scan_gen = 0
        self._was_big = False  # `big`: held pages enough once (a release forgets the rows)
        self._bad: dict[str, tuple[int, int]] = {}  # rel -> stat of a file that did not parse
        self._import_pending = False  # a new file: the first full sync may import the snapshot
        self._seen = (0, "", None)  # (gen, epoch, data_version) as of the last poll
        self._lost_text = False  # a page turned private since the last scrub
        self._rewrote = False  # a page was changed or dropped since the last WAL truncate

    def _init_check_state(self) -> None:
        """The background quick_check: its thread, connection and verdict."""
        self._checked = False  # quick_check was due once in this process
        self._bad_check = False  # it failed: the next sync quarantines the file
        self._check_thread: threading.Thread | None = None
        self._check_con: sqlite3.Connection | None = None
        self._check_stop = threading.Event()  # ends a check that still waits its delay


if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .consts import (  # noqa: F401
        BATCH,
        BG_SCAN_PAGES,
        BODY_MEMO_BYTES,
        BODY_MEMO_MAX,
        CHECK_DELAY_S,
        CHECK_EVERY_S,
        DROPPED,
        FLAGGING_KINDS,
        FOLDS_SAME,
        FORMAT,
        GONE_KEEP,
        HIDDEN,
        HIDING_KINDS,
        LAZY_ABOVE,
        MMAP_BYTES,
        OPEN,
        PARALLEL_MIN,
        PRIVATE,
        RACY_NS,
        SCAN_FLOOR_S,
        SCAN_IDLE_X,
        WAL_CAP,
    )
    from .dbutil import _busy, _corrupt, _now_ns, _retry, _unlink  # noqa: F401
    from .lazy import LazyRow, _thawing, lazy_above  # noqa: F401
    from .netcheck import _LOCAL_FUSE, _REMOTE_FS, network_reason, remote_fs  # noqa: F401
    from .parallel import _make_pool  # noqa: F401
    from .prepare import _hash, _Prep  # noqa: F401
    from .registry import (  # noqa: F401
        _REGISTRY,
        _REGISTRY_LOCK,
        _flush_at_exit,
        _identity,
        _on_track,
        let_go,
        release_root,
    )
    from .schema import (  # noqa: F401
        _FTS_COLS,
        _VIEW_COLS,
        DROP_FTS,
        FTS_TABLES,
        GRAPH_TABLES,
        NEW,
        SHAPED,
        TABLES,
        _code_shape,
        _derived_sql,
        _fts_tables,
        _shape,
        _tables,
        run_statements,
    )
    from .writes import _Clash  # noqa: F401

pkgforward.install(
    __name__,
    (consts, dbutil, schema, lazy, netcheck, registry, writes, prepare, parallel),
)
