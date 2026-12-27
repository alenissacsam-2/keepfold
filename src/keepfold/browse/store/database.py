"""The browsing store's file: where it lives, its tables, opening it (`connect`), the
`meta` key-value table and the stamp that says when it changed. Every other module of the package
opens the store through `database.connect`, so one patch of `connect` reaches them all."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager

from keepfold import localstate
from keepfold.vault import Vault, sqlite_ro_uri

__all__ = [
    "BACKUPS",
    "PATH",
    "_DDL",
    "_INDEXES",
    "IN_CHUNK",
    "_chunks",
    "bulk",
    "connect",
    "exists",
    "get_meta",
    "indexes",
    "set_meta",
    "version",
]


PATH = ".keepfold/browse/store.db"


BACKUPS = ".keepfold/backups"


_DDL = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS sources(key TEXT PRIMARY KEY, id_cursor INTEGER,
    time_cursor INTEGER, stat TEXT, read_at TEXT);
CREATE TABLE IF NOT EXISTS visits(
    source TEXT NOT NULL, native TEXT NOT NULL, ts REAL NOT NULL, day TEXT NOT NULL,
    url TEXT NOT NULL, title TEXT NOT NULL, host TEXT NOT NULL, site TEXT NOT NULL,
    category TEXT, maybe INTEGER NOT NULL DEFAULT 0, search TEXT, engine TEXT, video TEXT,
    channel TEXT NOT NULL DEFAULT '', excerpt TEXT NOT NULL DEFAULT '',
    secs REAL NOT NULL DEFAULT 0, tkey TEXT, PRIMARY KEY(source, native));
CREATE TABLE IF NOT EXISTS files(name TEXT PRIMARY KEY, stat TEXT);
CREATE TABLE IF NOT EXISTS dirty(day TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS unsummarised(day TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS verdicts(h TEXT PRIMARY KEY, label TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS hub_days(day TEXT NOT NULL, hub TEXT NOT NULL, secs REAL NOT NULL,
    last REAL NOT NULL, PRIMARY KEY(day, hub));
CREATE TABLE IF NOT EXISTS site_pages(site TEXT NOT NULL, hidden INTEGER NOT NULL,
    category TEXT, visits INTEGER, secs INTEGER, first INTEGER, last INTEGER, days TEXT,
    titles TEXT, searches TEXT, led TEXT, hubs TEXT, related TEXT, description TEXT,
    prof TEXT, PRIMARY KEY(site, hidden));
CREATE INDEX IF NOT EXISTS site_pages_last ON site_pages(last);
CREATE TABLE IF NOT EXISTS site_days(day TEXT NOT NULL, key TEXT NOT NULL, site TEXT NOT NULL,
    lean TEXT NOT NULL, counts TEXT NOT NULL, PRIMARY KEY(day, key));
CREATE INDEX IF NOT EXISTS site_days_site ON site_days(site);
CREATE TABLE IF NOT EXISTS judged(h TEXT PRIMARY KEY, kept TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS item_days(day TEXT NOT NULL, key TEXT NOT NULL, n INTEGER NOT NULL,
    secs REAL NOT NULL, ts REAL NOT NULL, url TEXT NOT NULL, title TEXT NOT NULL,
    host TEXT NOT NULL, site TEXT NOT NULL, category TEXT, maybe INTEGER NOT NULL, video TEXT,
    channel TEXT NOT NULL, PRIMARY KEY(day, key));
CREATE INDEX IF NOT EXISTS item_days_key ON item_days(key);
CREATE TABLE IF NOT EXISTS items(key TEXT PRIMARY KEY, url TEXT NOT NULL, title TEXT NOT NULL,
    host TEXT NOT NULL, site TEXT NOT NULL, category TEXT, maybe INTEGER NOT NULL, video TEXT,
    channel TEXT NOT NULL, first TEXT NOT NULL, last TEXT NOT NULL, n INTEGER NOT NULL,
    secs REAL NOT NULL, ts REAL NOT NULL, text TEXT NOT NULL);
"""


_INDEXES = (("visits_day", "visits(day, ts)"), ("visits_tkey", "visits(tkey)"))


def exists(vault: Vault) -> bool:
    """Whether the vault has a browsing store file."""
    return localstate.at(vault.root, PATH).is_file()


def connect(vault: Vault, *, memory: bool = False) -> sqlite3.Connection:
    """The store, its tables made when missing. `memory`: an in-memory copy (a dry run writes
    nothing to disk)."""
    p = localstate.at(vault.root, PATH)
    if memory:
        con = sqlite3.connect(":memory:")
        if p.is_file():
            with closing(sqlite3.connect(sqlite_ro_uri(p), uri=True)) as src:
                src.backup(con)
    else:
        con = localstate.connect(vault.root, PATH, timeout=5)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA busy_timeout=5000")
    con.execute("PRAGMA secure_delete=ON")  # a forgotten row is overwritten, not left in a page
    con.executescript(_DDL)
    if "prof" not in {r[1] for r in con.execute("PRAGMA table_info(site_pages)")}:
        try:  # a store made before the column
            con.execute("ALTER TABLE site_pages ADD COLUMN prof TEXT")
        except sqlite3.OperationalError as e:  # another process added it meanwhile
            if "duplicate column" not in str(e):
                raise
    indexes(con)
    return con


def indexes(con: sqlite3.Connection, make: bool = True) -> None:
    """Make the visits' indexes (when missing), or with `make` False drop them: a first
    import into an empty store saves its rows first and makes them once after (`bulk`)."""
    for name, on in _INDEXES:
        con.execute(
            f"CREATE INDEX IF NOT EXISTS {name} ON {on}" if make else f"DROP INDEX IF EXISTS {name}"
        )


@contextmanager
def bulk(con: sqlite3.Connection):
    """Around a first import into an empty store: the visits' indexes go while the rows are
    saved and are made once after (a stop or crash in between: `connect` makes them)."""
    empty = con.execute("SELECT 1 FROM visits LIMIT 1").fetchone() is None
    if empty:
        indexes(con, make=False)
    try:
        yield
    finally:
        if empty:
            indexes(con)


def version(vault: Vault) -> tuple:
    """A stamp that changes whenever the store does (its file and WAL's size and mtime): the
    read API's callers cache by it."""
    out = []
    for suffix in ("", "-wal"):
        try:
            st = localstate.at(vault.root, PATH + suffix).stat()
            out += [st.st_size, st.st_mtime_ns]
        except OSError:
            out += [0, 0]
    return tuple(out)


def get_meta(con: sqlite3.Connection, k: str, default=None):
    """The JSON value kept under `k` in the meta table; `default` when absent or unreadable."""
    row = con.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
    try:
        return json.loads(row[0]) if row else default
    except ValueError:
        return default


def set_meta(con: sqlite3.Connection, k: str, v) -> None:
    """Keep `v` (as JSON) under `k` in the meta table; the caller commits."""
    con.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (k, json.dumps(v)))


IN_CHUNK = 500  # values per `IN (...)`: SQLite caps the variables of one statement


def _chunks(xs: list, n: int):
    """`xs` in slices of `n`."""
    for i in range(0, len(xs), n):
        yield xs[i : i + n]


def rows_in(con: sqlite3.Connection, query: str, values: list):
    """The rows of `query` for `values`, IN_CHUNK values to a statement. `query` holds one `{}`
    where the `?, ?` marks of a chunk go (`... WHERE day IN ({})`); `values` are not
    re-sorted, so the rows come chunk by chunk in the order given."""
    for chunk in _chunks(values, IN_CHUNK):
        yield from con.execute(query.format(", ".join("?" * len(chunk))), chunk)
