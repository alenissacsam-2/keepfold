"""Connector item store: the mirror of one upstream system, one SQLite file
per connector under `<root>/connectors/<cid>/` (`store.db`, `vectors.db`), folder mode 0o700.

- One writer (the sync job's `ConnStore.writer`) and read-only connections for requests
  (`ConnStore.reader`). WAL, `synchronous=NORMAL`, `secure_delete=ON`, FTS5 `secure-delete` on, a
  `meta` table with `format`, `cid`, `kind`, `tokenizer`. A file that is damaged, of another format
  or connector, or that fails `quick_check` is set aside (`store.db.bad-<ts>`) and made again empty:
  the store is a cache of the upstream, the next sync refills it. A reader that meets damage
  returns nothing (fail closed) and says `damaged`.
- Visibility is decided inside ONE SQL statement, before ranking: the caller's principals
  join `readers` and `ext_members`, and `scopes.state = 'ok'`, `verified_at` inside the stale bound
  and the ACL join are in the WHERE clause of `search` and `read`. No Python path filters after
  the fact, so no path can forget a rule. `recall` asks the same join for the allowed scope ids,
  masks the vector rows by scope BEFORE scoring, then fetches the hits through the same join again.
- Fail closed: a scope starts `unknown` (ACL NULL, invisible); an ACL is replaced whole or not
  at all (validated before any write); an item whose scope is not `ok`, or whose ACL was last
  confirmed before `now - stale_after`, is never returned; `*` is written only for a scope the
  connector marked public, and only this connector's own `c:<cid>:...` principals are written.
- Every string from upstream is cleaned (`conn.clean`) and its key, scope and kind are checked
  against strict patterns before any SQL; SQL values are always bound.

The store never fetches, never reads a vault and holds no secret. Items, cursors and ACLs commit
together through `batch()`."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

import numpy as np

from keepfold import index_cols, vecstore
from keepfold.index import STOPWORDS
from keepfold.textnorm import WORD_RE, normalize_for_search
from keepfold_business import conn

log = logging.getLogger(__name__)

FORMAT = "1"
DB_FILE, VEC_FILE = "store.db", "vectors.db"
BODY_CAP = 256 * 1024  # bytes of item text kept; more is cut and flagged (`cut`)
TITLE_CAP, AUTHOR_CAP, URL_CAP, PREVIEW = 500, 200, 2048, 240
GONE_DAYS = 30
MAX_WORDS = 32
KIND_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")  # an item kind: issue, pull, comment, file
REASON_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")  # an error word, never text
ORIGINS = ("member", "external")  # anything else is stored as `external`

_TABLES = """
CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE acls(acl INTEGER PRIMARY KEY, hash BLOB NOT NULL UNIQUE);
CREATE TABLE scopes(
  sid INTEGER PRIMARY KEY, ext TEXT NOT NULL UNIQUE,
  acl INTEGER REFERENCES acls(acl),
  state TEXT NOT NULL CHECK (state IN ('ok','unknown','gone')),
  verified_at TEXT,
  fails INTEGER NOT NULL DEFAULT 0, err TEXT);
CREATE INDEX scopes_acl ON scopes(acl);
CREATE TABLE readers(principal TEXT NOT NULL, acl INTEGER NOT NULL,
  PRIMARY KEY (principal, acl)) WITHOUT ROWID;
CREATE TABLE items(
  rowid INTEGER PRIMARY KEY, iid TEXT NOT NULL UNIQUE, ext TEXT NOT NULL UNIQUE,
  scope INTEGER NOT NULL REFERENCES scopes(sid), kind TEXT NOT NULL,
  title TEXT NOT NULL, body TEXT NOT NULL, url TEXT, author TEXT, origin TEXT NOT NULL,
  updated TEXT NOT NULL, fetched_at TEXT NOT NULL, size INTEGER NOT NULL, hash BLOB NOT NULL,
  cut INTEGER NOT NULL DEFAULT 0, seen INTEGER NOT NULL);
CREATE INDEX items_scope ON items(scope, seen);
CREATE INDEX items_updated ON items(updated);
CREATE TABLE ext_members(grp TEXT NOT NULL, member TEXT NOT NULL,
  PRIMARY KEY (member, grp)) WITHOUT ROWID;
CREATE TABLE cursors(name TEXT PRIMARY KEY, value TEXT NOT NULL, run INTEGER NOT NULL);
CREATE TABLE runs(run INTEGER PRIMARY KEY, kind TEXT NOT NULL, started TEXT NOT NULL,
  finished TEXT, ok INTEGER, counts TEXT);
CREATE TABLE gone(ext_hash BLOB PRIMARY KEY, at TEXT NOT NULL);
"""
_FTS = f"""
CREATE VIRTUAL TABLE fts USING fts5(title, body, content='items', content_rowid='rowid',
  tokenize="{index_cols.FTS_TOKENIZE}");
INSERT INTO fts(fts, rank) VALUES('secure-delete', 1);
"""

# the principal join: `:mine` is one JSON parameter, never formatted into the SQL. The group
# closure counts only while its `members:verified_at` stamp is inside the stale bound (X1 at read
# time, so a dead sync job cannot keep a group grant alive; an emptied closure clears the stamp)
_ME = """WITH me(p) AS (SELECT value FROM json_each(:mine)
       UNION SELECT grp FROM ext_members WHERE member IN (SELECT value FROM json_each(:mine))
         AND NOT EXISTS (SELECT 1 FROM cursors WHERE name = 'members:verified_at'
                         AND value <> '' AND value < :fresh)),
     ok(acl) AS (SELECT DISTINCT r.acl FROM readers r JOIN me ON r.principal = me.p)
"""
_VISIBLE = "s.state = 'ok' AND s.verified_at >= :fresh AND s.acl IN (SELECT acl FROM ok)"
_COLS = "i.iid, i.kind, i.title, i.origin, i.updated, i.url, substr(i.body, 1, :pv) AS preview"
_SEARCH = (
    _ME + f"SELECT {_COLS} FROM fts JOIN items i ON i.rowid = fts.rowid "
    f"JOIN scopes s ON s.sid = i.scope WHERE fts MATCH :q AND {_VISIBLE} "
    "AND (:since IS NULL OR i.updated >= :since) "
    "AND (:until IS NULL OR i.updated <= :until) "
    "ORDER BY bm25(fts, 10, 1), i.iid LIMIT :n"
)
_READ = (
    _ME + "SELECT i.iid, i.kind, i.title, i.body, i.url, i.author, i.origin, i.updated, "
    f"i.cut FROM items i JOIN scopes s ON s.sid = i.scope WHERE i.iid = :iid AND {_VISIBLE}"
)
_SIDS = _ME + f"SELECT s.sid FROM scopes s WHERE {_VISIBLE}"
_HITS = (
    _ME + f"SELECT {_COLS} FROM items i JOIN scopes s ON s.sid = i.scope "
    f"WHERE i.iid IN (SELECT value FROM json_each(:ids)) AND {_VISIBLE}"
)


class _Clean(NamedTuple):
    """An item's fields after checking and capping, ready to write."""

    key: str
    scope: str
    kind: str
    title: str
    body: str
    cut: int
    url: str | None
    author: str | None
    origin: str
    updated: str
    at: str
    hash: bytes

    def row_values(self) -> tuple:
        """The columns an item row takes from its content, in the order both SQL statements use:
        kind, title, body, url, author, origin, updated, fetched_at, size, hash, cut."""
        return (
            self.kind,
            self.title,
            self.body,
            self.url,
            self.author,
            self.origin,
            self.updated,
            self.at,
            len(self.body.encode()),
            self.hash,
            self.cut,
        )


class StoreError(Exception):
    """The store cannot be had (a folder that cannot be made, a file that cannot be set aside)."""


def stamp(t: datetime) -> str:
    """A time as a fixed-width UTC string, so string order is time order."""
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _now() -> datetime:
    return datetime.now(UTC)


def _norm_time(s, fallback: str) -> str:
    """An upstream time as `stamp` format, or `fallback` when it is not a time."""
    try:
        t = datetime.fromisoformat(s.strip())
    except ValueError, AttributeError:
        return fallback
    return stamp(t if t.tzinfo else t.replace(tzinfo=UTC))


def ext_hash(ext: str) -> bytes:
    """A 128-bit digest of an upstream key, so a deletion is remembered without the key."""
    return hashlib.blake2b(ext.encode(), digest_size=16).digest()


def _corrupt(e: sqlite3.Error) -> bool:
    return isinstance(e, sqlite3.DatabaseError) and (
        any(s in str(e).lower() for s in ("malformed", "not a database", "disk image"))
        or ((getattr(e, "sqlite_errorcode", None) or 0) & 0xFF) in (11, 26)
    )


def _set_aside(f: Path, dst: Path | None) -> None:
    """Move a store file to `dst` (three tries), or delete it when there is no `dst` or it cannot
    be moved. A file that is still there after that raises StoreError."""
    if not f.exists():
        return
    moved = False
    for i in range(3):
        try:
            if dst is not None:
                os.replace(f, dst)
                moved = True
            break
        except OSError:
            time.sleep(0.05 * i)
    if not moved:
        _unlink(f)
    if f.exists():
        raise StoreError("quarantine")


def _unlink(p: Path) -> None:
    with contextlib.suppress(OSError):
        p.unlink()


def folder(root, cid: str) -> Path:
    """`<root>/connectors/<cid>`, made with mode 0o700 where the OS honours it."""
    if not isinstance(cid, str) or not conn.CID_RE.fullmatch(cid):
        raise ValueError("connector id")
    d = Path(root) / "connectors" / cid
    d.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        for p in (d.parent, d):
            os.chmod(p, 0o700)
    return d


def _check_key(s, what: str) -> str:
    if not isinstance(s, str) or not conn.KEY_RE.fullmatch(s):
        raise ValueError(what)
    return s


def match_query(q, any_word: bool = False) -> str:
    """User text to a safe MATCH string: each word a quoted prefix term, ANDed, each once.
    `any_word`: stopwords dropped, the rest ORed (the vault's fallback for a question).
    '' when there is no word. shortcut: no Han segmentation (the items table has plain title and
    body columns), so a Han run matches as one token; upgrade with a derived column if needed."""
    words, seen = [], set()
    for w in WORD_RE.findall(normalize_for_search(q if isinstance(q, str) else "")):
        if w.casefold() not in seen and not (any_word and w.casefold() in STOPWORDS):
            seen.add(w.casefold())
            words.append(f'"{w}"*')
    return (" OR " if any_word else " ").join(words[:MAX_WORDS])


class ConnStore:
    """One connector's store. Build with `writer` (the sync job) or `reader` (a request)."""

    def __init__(
        self, root, cid: str, kind: str, clock: Callable[[], datetime] = _now, write: bool = False
    ):
        self.root, self.cid, self.kind, self.clock = Path(root), cid, kind, clock
        self.dir = folder(root, cid)
        self.path, self.vpath = self.dir / DB_FILE, self.dir / VEC_FILE
        self.write, self.rebuilt, self.damaged = write, False, False
        self._lock = threading.RLock()
        self._db: sqlite3.Connection | None = None
        self._depth = self._gen = 0
        self._pending_vec: list[str] = []
        self._vcon: sqlite3.Connection | None = None
        self._vcache: dict = {}
        self._vstamp = None
        self._vkey = None
        self._vmat: tuple | None = None

    # ---- open, close, quarantine -------------------------------------------------------------

    @classmethod
    def writer(cls, root, cid: str, kind: str, clock: Callable[[], datetime] = _now) -> ConnStore:
        """The one writer. A damaged store, one of another format or connector, or one failing
        `quick_check` is set aside and made again empty (`rebuilt`): the next sync refills it."""
        s = cls(root, cid, kind, clock, write=True)
        for old in s.dir.glob(f"{DB_FILE}.bad-*"):  # an old copy holds item text: never kept
            _unlink(old)
        try:
            s._open_writer()
        except sqlite3.DatabaseError as e:
            s._close_db()
            if not _corrupt(e):
                raise
            s.quarantine("damaged")  # sets it aside and opens a new empty file
        return s

    @classmethod
    def reader(
        cls, root, cid: str, kind: str = "", clock: Callable[[], datetime] = _now
    ) -> ConnStore | None:
        """A read-only connection, or None (no store yet, a damaged one, another format or
        connector): the caller has no hits from this connector. Never creates anything."""
        d = Path(root).resolve() / "connectors" / cid
        if not conn.CID_RE.fullmatch(cid) or not (d / DB_FILE).is_file():
            return None
        s = cls(root, cid, kind, clock)
        try:
            db = sqlite3.connect(
                f"{(d / DB_FILE).as_uri()}?mode=ro",
                uri=True,
                check_same_thread=False,
                isolation_level=None,
                timeout=5.0,
            )
            s._db = db
            db.execute("PRAGMA busy_timeout=5000")
            db.execute("PRAGMA query_only=ON")
            meta = dict(db.execute("SELECT k, v FROM meta"))
            if meta.get("format") != FORMAT or meta.get("cid") != cid:
                raise sqlite3.DatabaseError("meta")
        except sqlite3.Error:
            s.close()
            return None
        return s

    def _open_writer(self) -> None:
        db = self._db = sqlite3.connect(
            str(self.path), check_same_thread=False, isolation_level=None, timeout=5.0
        )
        db.execute("PRAGMA busy_timeout=5000")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("PRAGMA foreign_keys=ON")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'meta'").fetchone():
            self._create()
            return
        meta = dict(db.execute("SELECT k, v FROM meta"))
        if meta.get("format") != FORMAT or meta.get("cid") != self.cid:
            raise sqlite3.DatabaseError("database disk image is malformed (meta)")
        if db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError("database disk image is malformed (quick_check)")
        if meta.get("tokenizer") != index_cols.FTS_TOKENIZE:  # a new tokenizer: index again
            with self.batch():
                db.execute("DROP TABLE fts")
                for stmt in (x for x in _FTS.split(";\n") if x.strip()):
                    db.execute(stmt)
                db.execute("INSERT INTO fts(fts) VALUES('rebuild')")
                self._meta("tokenizer", index_cols.FTS_TOKENIZE)
        if meta.get("kind") != self.kind:
            with self.batch():
                self._meta("kind", self.kind)

    def _create(self) -> None:
        db = self._db
        with self.batch():
            for stmt in (x for x in (_TABLES + _FTS).split(";\n") if x.strip()):
                db.execute(stmt)
            for k, v in (
                ("format", FORMAT),
                ("cid", self.cid),
                ("kind", self.kind),
                ("tokenizer", index_cols.FTS_TOKENIZE),
            ):
                self._meta(k, v)

    def _meta(self, k: str, v: str) -> None:
        self._db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (k, v))

    def _close_db(self) -> None:
        with self._lock:
            for c in (self._db, self._vcon):
                if c is not None:
                    with contextlib.suppress(sqlite3.Error):
                        c.close()
            self._db = self._vcon = None
            self._depth = 0
            self._vcache, self._vstamp, self._vkey, self._vmat = {}, None, None, None

    def close(self) -> None:
        """Close the database."""
        self._close_db()

    def quarantine(self, reason: str) -> None:
        """Set the file aside and start an empty one (the next sync refills it). The vectors go
        too: their ids belong to the old file. `reason`: a word, never text. A copy that cannot be
        moved is deleted; a file that cannot be removed raises StoreError."""
        log.warning("connector store %s set aside (%s)", self.cid, reason[:40])
        with self._lock:
            self._close_db()
            bad = self.dir / f"{DB_FILE}.bad-{int(time.time())}"
            for p, dst in ((self.path, bad), (self.vpath, None)):
                for ext in ("", "-wal", "-shm"):
                    _set_aside(p.with_name(p.name + ext), dst if ext == "" else None)
            self.rebuilt = True
            if self.write:
                self._open_writer()

    # ---- transactions --------------------------------------------------------------------------

    @contextmanager
    def batch(self) -> Iterator[None]:
        """One write transaction (re-entrant: the outermost commits). Items and the cursor that
        covers them, or an ACL and its `verified_at`, go through one batch: whole or not at all."""
        with self._lock:
            db = self._db
            if db is None or (not self.write):
                raise StoreError("not a writer")
            outer = self._depth == 0
            if outer:
                db.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield
            except BaseException:
                self._depth -= 1
                if outer:
                    db.execute("ROLLBACK")
                    self._pending_vec.clear()
                raise
            self._depth -= 1
            if outer:
                db.execute("COMMIT")
                self._gen += 1
                self._flush_vectors()

    def _flush_vectors(self) -> None:
        ids, self._pending_vec = self._pending_vec, []
        if ids and self.vpath.exists():
            vecstore.delete(self._vecs(), ids)

    def _vecs(self) -> sqlite3.Connection:
        if self._vcon is None:
            self._vcon = vecstore.connect(self.vpath, create=self.write)
        return self._vcon

    def _q(self, sql: str, args=()) -> list:
        return self._db.execute(sql, args).fetchall()

    # ---- scopes and ACLs ----------------------------------------------------------------------

    def ensure_scope(self, ext: str) -> int:
        """The scope's id; a new scope is `unknown` with no ACL, so its items stay hidden."""
        _check_key(ext, "scope")
        with self.batch():
            r = self._q("SELECT sid FROM scopes WHERE ext = ?", (ext,))
            if r:
                return r[0][0]
            return self._db.execute(
                "INSERT INTO scopes(ext, state) VALUES (?, 'unknown')", (ext,)
            ).lastrowid

    def set_acl(
        self,
        scope: str,
        readers: Iterable[str],
        public: bool,
        etag: str | None = None,
        at: datetime | None = None,
    ) -> None:
        """Replace the scope's whole ACL and stamp `verified_at` (one transaction). Every reader
        is checked first and a bad one raises ValueError with nothing written: `*` only when
        `public`, else only this connector's own principals."""
        rs = set(readers)
        if not all(conn.reader_ok(self.cid, p, bool(public)) for p in rs):
            raise ValueError("reader")
        now = stamp(at or self.clock())
        h = hashlib.blake2b("\n".join(sorted(rs)).encode(), digest_size=16).digest()
        with self.batch():
            sid = self.ensure_scope(scope)
            old = self._q("SELECT acl FROM scopes WHERE sid = ?", (sid,))[0][0]
            r = self._q("SELECT acl FROM acls WHERE hash = ?", (h,))
            if r:
                acl = r[0][0]
            else:
                acl = self._db.execute("INSERT INTO acls(hash) VALUES (?)", (h,)).lastrowid
                self._db.executemany(
                    "INSERT INTO readers VALUES (?, ?)", [(p, acl) for p in sorted(rs)]
                )
            self._db.execute(
                "UPDATE scopes SET acl = ?, state = 'ok', verified_at = ?, fails = 0, "
                "err = NULL WHERE sid = ?",
                (acl, now, sid),
            )
            if old is not None and old != acl:
                self._gc_acl(old)
            if etag is not None:
                self.set_cursor(f"etag:{scope}", etag, 0)

    def _gc_acl(self, acl: int) -> None:
        if not self._q("SELECT 1 FROM scopes WHERE acl = ? LIMIT 1", (acl,)):
            self._db.execute("DELETE FROM readers WHERE acl = ?", (acl,))
            self._db.execute("DELETE FROM acls WHERE acl = ?", (acl,))

    def get_etag(self, scope: str) -> str | None:
        """The ETag kept for a scope's ACL, or None."""
        r = self._q("SELECT value FROM cursors WHERE name = ?", (f"etag:{scope}",))
        return r[0][0] if r else None

    def confirm(self, scope: str, at: datetime | None = None) -> bool:
        """An unchanged ACL (a 304) is confirmed: `verified_at` moves. Only for a scope that holds
        a whole ACL; an unknown or gone one stays hidden."""
        with self.batch():
            return (
                self._db.execute(
                    "UPDATE scopes SET verified_at = ?, fails = 0, err = NULL "
                    "WHERE ext = ? AND state = 'ok' AND acl IS NOT NULL",
                    (stamp(at or self.clock()), scope),
                ).rowcount
                > 0
            )

    def fail_scope(self, scope: str, reason: str) -> bool:
        """An ACL pass failed: the last good ACL stays, `verified_at` does not move, so
        the scope hides itself when the stale bound passes. `reason`: a word."""
        if not REASON_RE.fullmatch(reason or ""):
            reason = "error"
        with self.batch():
            return (
                self._db.execute(
                    "UPDATE scopes SET fails = fails + 1, err = ? WHERE ext = ?", (reason, scope)
                ).rowcount
                > 0
            )

    def gone_scope(self, scope: str) -> int:
        """The scope is gone upstream (a 404, or missing from a complete listing): hidden at once,
        its items deleted in the same transaction (secure delete). How many items went."""
        with self.batch():
            r = self._q("SELECT sid, acl FROM scopes WHERE ext = ?", (scope,))
            if not r:
                return 0
            sid, old = r[0]
            n = self._drop(
                self._q("SELECT rowid, iid, ext, title, body FROM items WHERE scope = ?", (sid,)),
                True,
            )
            self._db.execute(
                "UPDATE scopes SET state = 'gone', acl = NULL, verified_at = NULL WHERE sid = ?",
                (sid,),
            )
            self._db.execute("DELETE FROM cursors WHERE name = ?", (f"etag:{scope}",))
            if old is not None:
                self._gc_acl(old)
            return n

    def reconcile_scopes(self, listing: Iterable[str]) -> tuple[int, int]:
        """A COMPLETE scope listing: new scopes start `unknown`, scopes missing from it go (rule
        5), and a gone scope listed again starts over as `unknown` (verified before it shows).
        Never call it with a partial listing. (added or back, gone)."""
        now = {_check_key(s, "scope") for s in listing}
        with self.batch():
            have = {e: st for e, st in self._q("SELECT ext, state FROM scopes")}
            for e in sorted(now - set(have)):
                self.ensure_scope(e)
            back = sorted(e for e in now & set(have) if have[e] == "gone")
            for e in back:
                self._db.execute(
                    "UPDATE scopes SET state = 'unknown', fails = 0, err = NULL WHERE ext = ?", (e,)
                )
            gone = [e for e, st in have.items() if e not in now and st != "gone"]
            for e in gone:
                self.gone_scope(e)
            return len(now - set(have)) + len(back), len(gone)

    def scopes(self) -> list[dict]:
        """Every scope with its state, last verification, failures and reason word."""
        return [
            dict(zip(("ext", "state", "verified_at", "fails", "err"), r, strict=True))
            for r in self._q("SELECT ext, state, verified_at, fails, err FROM scopes ORDER BY ext")
        ]

    def scopes_due(self, older_than: timedelta) -> list[str]:
        """Scopes to verify, oldest first: never verified, or verified before `now - older_than`."""
        cut = stamp(self.clock() - older_than)
        return [
            r[0]
            for r in self._q(
                "SELECT ext FROM scopes WHERE state <> 'gone' AND (verified_at IS NULL "
                "OR verified_at < ?) ORDER BY verified_at IS NOT NULL, verified_at, ext",
                (cut,),
            )
        ]

    def counts(self, stale_after: timedelta) -> dict[str, int]:
        """Numbers for doctor and the sync record: scopes ok, stale, unknown, gone; items."""
        fresh = stamp(self.clock() - stale_after)
        c = {"ok": 0, "stale": 0, "unknown": 0, "gone": 0}
        for st, fresh_ok, n in self._q(
            "SELECT state, verified_at >= ?, count(*) FROM scopes GROUP BY 1, 2", (fresh,)
        ):
            c["stale" if st == "ok" and not fresh_ok else st] += n
        c["items"] = self._q("SELECT count(*) FROM items")[0][0]
        return c

    # ---- group closure -------------------------------------------------------------------------

    def set_members(self, pairs: Iterable[tuple[str, str]]) -> None:
        """Replace the upstream group closure: (group principal, member principal), each of this
        connector. The closure must be whole: a member lists every group it is in, nested ones
        included (the join looks one step). Checked first, written whole or not at all."""
        rows = sorted(set(pairs))
        for g, m in rows:
            gm, mm = conn.PRINCIPAL_RE.fullmatch(g), conn.PRINCIPAL_RE.fullmatch(m)
            if not (gm and mm and gm[1] == mm[1] == self.cid and gm[2] == "g" and mm[2] == "u"):
                raise ValueError("member")
        with self.batch():
            self._db.execute("DELETE FROM ext_members")
            self._db.executemany("INSERT INTO ext_members(grp, member) VALUES (?, ?)", rows)

    # ---- items ---------------------------------------------------------------------------------

    def put_item(self, it: conn.ItemText, run: int) -> tuple[str, str]:
        """Store one item (its scope is made `unknown` if new: hidden until an ACL lands). Text is
        cleaned and capped, key, scope and kind are checked (ValueError). `run` marks it seen for
        a reconcile. (iid, "new" | "changed" | "same")."""
        c = self._clean_item(it)
        with self.batch():
            sid = self.ensure_scope(c.scope)
            self._db.execute("DELETE FROM gone WHERE ext_hash = ?", (ext_hash(c.key),))
            r = self._q("SELECT rowid, iid, hash, title, body FROM items WHERE ext = ?", (c.key,))
            if r and r[0][2] == c.hash:
                self._db.execute(
                    "UPDATE items SET seen = ?, fetched_at = ?, updated = ? WHERE rowid = ?",
                    (run, c.at, c.updated, r[0][0]),
                )
                return r[0][1], "same"
            if r:
                rowid, iid = self._update_item(r[0], sid, c, run), r[0][1]
            else:
                iid = conn.new_iid()
                rowid = self._insert_item(iid, sid, c, run)
            self._db.execute(
                "INSERT INTO fts(rowid, title, body) VALUES (?, ?, ?)", (rowid, c.title, c.body)
            )
            return iid, "changed" if r else "new"

    def _clean_item(self, it: conn.ItemText) -> _Clean:
        """The item's fields checked and capped, with the stamps and hash that go with them."""
        key, scope = _check_key(it.key, "key"), _check_key(it.scope, "scope")
        if not isinstance(it.kind, str) or not KIND_RE.fullmatch(it.kind):
            raise ValueError("kind")
        title = conn.clean(it.title, TITLE_CAP).strip() or "(untitled)"
        raw = conn.clean(it.body, BODY_CAP + 1)
        body = raw.encode()[:BODY_CAP].decode(errors="ignore")
        cut = int(len(raw) > BODY_CAP or len(raw.encode()) > BODY_CAP)
        url = conn.clean(it.url, URL_CAP)
        url = url if re.match(r"https?://\S+\Z", url) else None
        author = conn.clean(it.author, AUTHOR_CAP) or None
        origin = it.origin if it.origin in ORIGINS else "external"
        at = stamp(self.clock())
        updated = _norm_time(it.updated, at)
        h = hashlib.blake2b(
            "\0".join((scope, it.kind, title, body, url or "", author or "", origin)).encode(),
            digest_size=16,
        ).digest()
        return _Clean(key, scope, it.kind, title, body, cut, url, author, origin, updated, at, h)

    def _update_item(self, row: tuple, sid: int, c: _Clean, run: int) -> int:
        """Rewrite a stored item whose content changed (its old text leaves the FTS index)."""
        rowid, _, _, old_title, old_body = row
        self._fts_delete(rowid, old_title, old_body)
        self._db.execute(
            "UPDATE items SET scope = ?, kind = ?, title = ?, body = ?, url = ?, "
            "author = ?, origin = ?, updated = ?, fetched_at = ?, size = ?, hash = ?, "
            "cut = ?, seen = ? WHERE rowid = ?",
            (sid, *c.row_values(), run, rowid),
        )
        return rowid

    def _insert_item(self, iid: str, sid: int, c: _Clean, run: int) -> int:
        """Insert a new item; returns its row id."""
        return self._db.execute(
            "INSERT INTO items(iid, ext, scope, kind, title, body, url, author, origin, "
            "updated, fetched_at, size, hash, cut, seen) VALUES "
            "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (iid, c.key, sid, *c.row_values(), run),
        ).lastrowid

    def _fts_delete(self, rowid: int, title: str, body: str) -> None:
        self._db.execute(
            "INSERT INTO fts(fts, rowid, title, body) VALUES ('delete', ?, ?, ?)",
            (rowid, title, body),
        )

    def _drop(self, rows: list, record: bool) -> int:
        at = stamp(self.clock())
        for rowid, iid, ext, title, body in rows:
            self._fts_delete(rowid, title, body)
            self._db.execute("DELETE FROM items WHERE rowid = ?", (rowid,))
            if record:
                self._db.execute("INSERT OR REPLACE INTO gone VALUES (?, ?)", (ext_hash(ext), at))
            self._pending_vec.append(iid)
        return len(rows)

    def delete_item(self, key: str) -> bool:
        """An upstream deletion: the item, its FTS row and its vector go (secure delete)."""
        with self.batch():
            return (
                self._drop(
                    self._q("SELECT rowid, iid, ext, title, body FROM items WHERE ext = ?", (key,)),
                    True,
                )
                > 0
            )

    def delete_unseen(self, scope: str, run: int) -> int:
        """After a COMPLETE reconcile of `scope` (every key listed and stored under `run`): the
        items of the scope not seen under `run` are deleted. Never call it after a partial one."""
        with self.batch():
            return self._drop(
                self._q(
                    "SELECT i.rowid, i.iid, i.ext, i.title, i.body FROM items i JOIN scopes s "
                    "ON s.sid = i.scope WHERE s.ext = ? AND i.seen <> ?",
                    (scope, run),
                ),
                True,
            )

    def delete_aged(self, cutoff: datetime) -> int:
        """Retention (`max_age_days`): items whose upstream `updated` is before `cutoff`."""
        with self.batch():
            return self._drop(
                self._q(
                    "SELECT rowid, iid, ext, title, body FROM items WHERE updated < ?",
                    (stamp(cutoff),),
                ),
                True,
            )

    def forget(self, iid: str) -> str | None:
        """Forget one item (admin): row, FTS row and vector go, nothing is recorded in `gone`.
        Its upstream key (for the caller's suppression), or None for an unknown id."""
        if not isinstance(iid, str) or not conn.IID_RE.fullmatch(iid):
            return None
        with self.batch():
            r = self._q("SELECT rowid, iid, ext, title, body FROM items WHERE iid = ?", (iid,))
            self._drop(r, False)
            return r[0][2] if r else None

    def was_gone(self, key: str) -> bool:
        """Was `key` deleted upstream within the last 30 days (a late change must not revive it)?"""
        return bool(
            self._q(
                "SELECT 1 FROM gone WHERE ext_hash = ? AND at >= ?",
                (ext_hash(key), stamp(self.clock() - timedelta(days=GONE_DAYS))),
            )
        )

    def prune(self) -> int:
        """Forget the `gone` rows older than 30 days (returns how many), and the finished runs
        started before then, never the newest: an item's `seen` names a run, so a number used
        again would look seen."""
        cut = stamp(self.clock() - timedelta(days=GONE_DAYS))
        with self.batch():
            self._db.execute(
                "DELETE FROM runs WHERE finished IS NOT NULL AND started < ? "
                "AND run < (SELECT max(run) FROM runs)",
                (cut,),
            )
            return self._db.execute("DELETE FROM gone WHERE at < ?", (cut,)).rowcount

    def key_of(self, iid: str) -> str | None:
        """The upstream key of a local item id, or None."""
        r = self._q("SELECT ext FROM items WHERE iid = ?", (iid,))
        return r[0][0] if r else None

    def keys_in(self, scope: str) -> set[str]:
        """The keys of the items stored under `scope` (reconcile's side of a whole listing)."""
        return {
            x[0]
            for x in self._q(
                "SELECT i.ext FROM items i JOIN scopes s ON s.sid = i.scope WHERE s.ext = ?",
                (scope,),
            )
        }

    def item_count(self) -> int:
        """How many items the store holds."""
        return self._q("SELECT count(*) FROM items")[0][0]

    # ---- cursors and runs ----------------------------------------------------------------------

    def set_cursor(self, name: str, value: str, run: int) -> None:
        """Keep a named cursor value, with the run that wrote it."""
        if not isinstance(name, str) or not 0 < len(name) <= 300 or not isinstance(value, str):
            raise ValueError("cursor")
        with self.batch():
            self._db.execute("INSERT OR REPLACE INTO cursors VALUES (?, ?, ?)", (name, value, run))

    def get_cursor(self, name: str) -> str | None:
        """A named cursor value, or None."""
        r = self._q("SELECT value FROM cursors WHERE name = ?", (name,))
        return r[0][0] if r else None

    def begin_run(self, kind: str) -> int:
        """Open a run row of the given kind and return its id."""
        if not REASON_RE.fullmatch(kind or ""):
            raise ValueError("run kind")
        with self.batch():
            return self._db.execute(
                "INSERT INTO runs(kind, started) VALUES (?, ?)", (kind, stamp(self.clock()))
            ).lastrowid

    def end_run(self, run: int, ok: bool, counts: dict[str, int | float] | None = None) -> None:
        """`counts`: a JSON object of numbers only (never text)."""
        c = {str(k): v for k, v in (counts or {}).items()}
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in c.values()):
            raise ValueError("counts")
        with self.batch():
            self._db.execute(
                "UPDATE runs SET finished = ?, ok = ?, counts = ? WHERE run = ?",
                (stamp(self.clock()), int(ok), json.dumps(c), run),
            )

    def unfinished_runs(self) -> list[tuple[int, str]]:
        """Runs that never ended (a crash): the next start redoes that pass from its cursor."""
        return [
            (r, k)
            for r, k in self._q("SELECT run, kind FROM runs WHERE finished IS NULL ORDER BY run")
        ]

    # ---- reading (one statement, the principal join inside) ------------------------------------

    def _params(self, mine: Iterable[str], stale_after: timedelta) -> dict:
        own = {
            p
            for p in mine
            if p == "*" or ((m := conn.PRINCIPAL_RE.fullmatch(str(p))) and m[1] == self.cid)
        }
        return {"mine": json.dumps(sorted(own | {"*"})), "fresh": stamp(self.clock() - stale_after)}

    def _read_rows(self, sql: str, args: dict) -> list:
        """Run one reading statement; any database error is a damaged store that answers nothing."""
        with self._lock:
            if self._db is None:
                return []
            try:
                cur = self._db.execute(sql, args)
                cols = [d[0] for d in cur.description]
                return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
            except sqlite3.ProgrammingError:
                raise  # a bad statement is our bug, not a damaged file: never hide it
            except sqlite3.DatabaseError as e:
                self.damaged = True
                log.warning("connector store %s unreadable (%s)", self.cid, type(e).__name__)
                return []

    def _hit(self, r: dict) -> dict:
        return {
            "id": conn.make_ref(self.cid, r["iid"]),
            "iid": r["iid"],
            "kind": r["kind"],
            "title": r["title"],
            "origin": r["origin"],
            "updated": r["updated"],
            "url": r["url"],
            "preview": " ".join((r["preview"] or "").split()),
        }

    def search(
        self,
        mine: Iterable[str],
        q: str,
        *,
        stale_after: timedelta,
        limit: int = 10,
        since: str | None = None,
        until: str | None = None,
    ) -> list[dict]:
        """Ranked hits the caller may see, best first (BM25, then iid). No score is returned
        (scores of different stores do not compare). `mine`: the caller's principals for this
        connector (`conn_ids`); `*` is always added. `since` and `until`: `stamp`-format bounds on
        `updated`."""
        match = match_query(q)
        if not match or limit < 1:
            return []
        n = min(int(limit), 200)
        par = {
            **self._params(mine, stale_after),
            "n": n,
            "pv": PREVIEW,
            "since": since,
            "until": until,
        }
        rows = self._read_rows(_SEARCH, {**par, "q": match})
        loose = match_query(q, any_word=True)
        if len(rows) < n and loose and loose != match:
            # same statement (ACL, state, stale filters inside), looser MATCH: AND hits stay first
            seen = {r["iid"] for r in rows}
            rows += [
                r for r in self._read_rows(_SEARCH, {**par, "q": loose}) if r["iid"] not in seen
            ][: n - len(rows)]
        return [self._hit(r) for r in rows]

    def read(self, mine: Iterable[str], iid: str, *, stale_after: timedelta) -> dict | None:
        """The whole item, or None: missing, hidden, forbidden and stale are the same answer."""
        if not isinstance(iid, str) or not conn.IID_RE.fullmatch(iid):
            return None
        rows = self._read_rows(_READ, {**self._params(mine, stale_after), "iid": iid})
        if not rows:
            return None
        r = rows[0]
        return {
            "id": conn.make_ref(self.cid, iid),
            "iid": iid,
            "kind": r["kind"],
            "title": r["title"],
            "text": r["body"],
            "url": r["url"],
            "author": r["author"],
            "origin": r["origin"],
            "updated": r["updated"],
            "cut": bool(r["cut"]),
        }

    # ---- vectors (vecstore as it is, in the connector's own vectors.db) -------------------------

    def embed_queue(self, limit: int = 64) -> list[tuple[str, str, str]]:
        """Items with no vector or a stale one: (iid, manifest, text to embed). The manifest is
        the item's content hash, so an edited item is embedded again."""
        have = vecstore.manifests(self._vecs()) if self.vpath.exists() else {}
        out = []
        for iid, h, title, body in self._db.execute(
            "SELECT iid, hash, title, body FROM items ORDER BY rowid"
        ):
            if have.get(iid) != h.hex():
                out.append((iid, h.hex(), f"{title}\n{body}"))
                if len(out) >= limit:
                    break
        return out

    def put_vectors(self, dim: int, items: dict[str, tuple]) -> int:
        """Save {iid: (manifest, full, starts, vectors)}. An id that is gone, or whose item changed
        since (manifest is not its hash), is skipped. How many were saved."""
        with self._lock:
            now = {
                i: h.hex()
                for i, h in self._q(
                    "SELECT iid, hash FROM items WHERE iid IN (SELECT value FROM json_each(?))",
                    (json.dumps(sorted(items)),),
                )
            }
            ok = {i: v for i, v in items.items() if now.get(i) == v[0]}
            con = self._vecs()
            vecstore.prepare(con, {"dim": int(dim)})
            vecstore.put(con, ok)
            return len(ok)

    def _matrix(self, dim: int):
        """(ids, page of each row, scope id of each page, matrix) of the vectors, rebuilt only
        when the vector file or the items moved."""
        con = self._vecs()
        if vecstore.get_meta(con, "settings") != {"dim": dim}:
            return None
        self._vstamp, changed = vecstore.sync(con, dim, self._vstamp, self._vcache, lambda m: m)
        key = (self._vstamp, self._gen, self._q("PRAGMA data_version")[0][0], dim)
        if changed or key != self._vkey or self._vmat is None:
            ids, page, _, mat = vecstore.stack(self._vcache, dim)
            # a vector made from an item's older text is not scored: edited-out words stay out
            man = vecstore.manifests(con)
            sids = {
                i: s
                for i, s, h in self._q("SELECT iid, scope, hash FROM items")
                if man.get(i) == h.hex()
            }
            self._vmat = (ids, page, np.array([sids.get(i, -1) for i in ids], np.int64), mat)
            self._vkey = key
        return self._vmat

    def recall(
        self,
        mine: Iterable[str],
        qvec,
        *,
        stale_after: timedelta,
        limit: int = 10,
        floor: float | None = None,
    ) -> list[dict]:
        """Nearest items by vector, among those the caller may see. The allowed scope ids come
        from the principal join and the vector rows are masked by them BEFORE scoring, so a
        forbidden near neighbour cannot push an allowed hit out of the top `limit`; the hits are
        fetched through the join again. `floor`: the model's cosine floor (`semantic.min_cos`),
        under which an item is not similar to the query and never comes back (None: no floor).
        Rank only, no score."""
        q = np.asarray(qvec, np.float32)
        n = float(np.linalg.norm(q)) if q.ndim == 1 and q.size else 0.0
        if not np.isfinite(n) or n == 0.0 or limit < 1 or not self.vpath.exists():
            return []
        p = self._params(mine, stale_after)
        allowed = [r["sid"] for r in self._read_rows(_SIDS, p)]
        if not allowed:
            return []
        try:
            with self._lock:
                m = self._matrix(len(q))
                if m is None or not len(m[0]):
                    return []
                ids, page, sid_of_page, mat = m
                rows = np.isin(sid_of_page[page], np.asarray(allowed, np.int64))
                best = np.full(len(ids), -np.inf, np.float32)
                np.maximum.at(best, page[rows], (mat[rows] @ (q / n)).astype(np.float32))
        except sqlite3.DatabaseError, ValueError:
            self.damaged = True
            return []
        low = -np.inf if floor is None else float(floor)
        order = sorted(
            (i for i in range(len(ids)) if best[i] > -np.inf and best[i] >= low),
            key=lambda i: (-float(best[i]), ids[i]),
        )[: min(int(limit), 200)]
        wanted = [ids[i] for i in order]
        rows = self._read_rows(_HITS, {**p, "pv": PREVIEW, "ids": json.dumps(wanted)})
        got = {r["iid"]: r for r in rows}
        return [self._hit(got[i]) for i in wanted if i in got]

    # ---- care ----------------------------------------------------------------------------------

    def check(self) -> list[str]:
        """Problems found by FTS5 `integrity-check` and `quick_check` (empty: sound)."""
        out = []
        with self._lock:
            try:
                self._db.execute("INSERT INTO fts(fts, rank) VALUES('integrity-check', 1)")
            except sqlite3.DatabaseError:
                out.append("fts")
            if (r := self._db.execute("PRAGMA quick_check(1)").fetchone()[0]) != "ok":
                out.append(f"quick_check {r}"[:80])
        return out

    def compact(self) -> None:
        """After a forget or a remove: reclaim the freed pages (secure delete wrote over them)
        and empty the WAL, so a deleted text leaves no copy in the file."""
        with self._lock:
            self._db.execute("VACUUM")
            self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
