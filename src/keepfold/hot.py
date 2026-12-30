"""Exact BM25 for hot words, from stored postings, with FTS5 as the fallback.

Above `hot_df` pages a word's FTS5 phrase costs a walk of every posting (the IDF) before any score,
so `Index.find`, `fts_top` and prime's OR arm score the words that are *hot* (an entry in the
`hot` table: that phrase's rowids and column-weighted frequencies, written by the scan thread)
from those entries with numpy. The result is FTS5's own `bm25()`, bit for bit, by reproducing its
formula and its order of floating-point operations; the id and the weighted count `f` of every
posting come from FTS5 itself (a phrase's `bm25` inverted, then checked by computing it forward:
a posting that does not reproduce its score never makes an entry).

What changed since an entry was built is exact too. Every page write (`IndexStore._put_page`,
`_drop_page`) logs its rowid and generation in `hot_chg` and keeps the page's current text in the
contentless FTS5 table `recent`, once the tables are armed (`meta.hot_on`, before the first entry
is built). A query masks an entry's rows that the log names after the entry's generation and
takes their counts from `recent`; `compact` folds the log into the entries and empties it. A
count that does not add up (a writer that does not log: an older Keepfold) or anything FTS5
would do differently (a phrase, a `-word`, a column filter, a `kind` filter, a quoted
multi-word span) answers through FTS5 as it always did.

Nothing here reads or stores page text: the tables hold rowids, counts, token totals and the hot
words themselves (terms already in `fts`).
"""

from __future__ import annotations

import contextlib
import functools
import json
import logging
import math
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from typing import Any, NamedTuple

from keepfold import callgate, index_cols
from keepfold._lazynp import lazy_np

np: Any = lazy_np(globals())
log = logging.getLogger(__name__)

K1, B = 1.2, 0.75  # FTS5's bm25 constants
WEIGHTS = (0, 0, 10, 10, 3, 1, 10, 1, 1)  # = the weights of keepfold.index.BM25 (a test holds them)
HOT_DF_MIN = 500  # a word is hot from this many pages ...
HOT_DF_SHARE = 0.01  # ... or this share of the pages, whichever is more
RECENT_MAX = 2000  # changed rows `recent` holds before the scan thread folds them into the entries
LOG_FALLBACK = 10 * RECENT_MAX  # more than this many changed rows and a query takes FTS5
HOT_IDLE_S = 30.0  # the store untouched this long: the scan thread folds a smaller log too
CAP_BYTES = 300 << 20  # the entries' size on disk; the least recently used go first
CACHE_BYTES = 256 << 20  # decoded entries kept in memory (they are views of the blobs)
SEED_WORDS = 512  # the most frequent words an idle store builds entries for before a query asks ...
SEED_BYTES = CAP_BYTES * 2 // 3  # ... as far as their entries (6 bytes a page) fit this
F_MAX = 65535  # a weighted count above this does not fit an entry: that word takes FTS5
MAX_TERMS = 16
EST_MEMO_MAX = 4096  # words whose page-count estimate `Hot._est_memo` keeps
SETTINGS_TTL_S = 10.0


errors: list[str] = []  # the exception types a query's numpy path raised (tests read it empty)


class Inexact(Exception):
    """The numpy path cannot answer exactly: the caller takes FTS5."""


# ---- settings ---------------------------------------------------------------------------------

_SETTINGS: tuple[float, tuple[bool, int | None]] = (0.0, (True, None))


def settings() -> tuple[bool, int | None]:
    """(on, hot_df) from config.yaml's `index: {hot_postings: false, hot_df: N}`: anything but the
    literal `false` leaves the path on, anything but a whole number >= 1 leaves the default. Read
    again every SETTINGS_TTL_S (the file is YAML: a call must not parse it)."""
    global _SETTINGS
    now = time.monotonic()
    if now - _SETTINGS[0] > SETTINGS_TTL_S or _SETTINGS[0] == 0.0:
        from keepfold import taint

        index = taint.config().get("index")
        index = index if isinstance(index, dict) else {}
        df = index.get("hot_df")
        _SETTINGS = (
            now,
            (
                index.get("hot_postings") is not False,
                df if isinstance(df, int) and not isinstance(df, bool) and df >= 1 else None,
            ),
        )
    return _SETTINGS[1]


def hot_df(pages: int) -> int:
    over = settings()[1]
    return over if over is not None else max(HOT_DF_MIN, int(pages * HOT_DF_SHARE))


# ---- the query ----------------------------------------------------------------------------------

_BARE = re.compile("[0-9A-Za-z_\x80-\U0010ffff]+")  # FTS5's bareword characters
_QUOTED = re.compile(r'"([^"\s*]+)"(\*?)')
_KEYWORDS = frozenset({"AND", "OR", "NOT", "NEAR"})


def parse(match: str) -> tuple[str, list[tuple[str, bool]]] | None:
    """(mode, [(word, prefix)]) of a MATCH string that is only words joined by one operator (AND,
    implicit AND, or OR), the words quoted (`"w"` or `"w"*`) or barewords, the whole in one pair
    of parentheses or none; None for anything else (a phrase, NOT, a column filter, nesting)."""
    s = match.strip()
    if s.startswith("(") and s.endswith(")"):
        s = s[1:-1]
    ops, terms, want = set(), [], True
    for t in s.split():
        if t in ("AND", "OR"):
            if want:
                return None
            ops.add(t)
            want = True
            continue
        if not want:
            ops.add("AND")  # two words in a row: FTS5's implicit AND
        m = _QUOTED.fullmatch(t)
        if m:
            terms.append((m[1], bool(m[2])))
        elif _BARE.fullmatch(t) and t not in _KEYWORDS:
            terms.append((t, False))
        else:
            return None
        want = False
    if want or not terms or len(terms) > MAX_TERMS or len(ops) > 1:
        return None
    return ("or" if ops == {"OR"} else "and"), terms


def key_of(word: str, prefix: bool) -> str:
    return word + "*" if prefix else word


def phrase_of(key: str) -> str:
    """The MATCH phrase of an entry's key (`word` or `word*`)."""
    return f'"{key[:-1]}"*' if key.endswith("*") else f'"{key}"'


def bm25_sql(table: str) -> str:
    return f"bm25({table}, {', '.join(map(str, WEIGHTS))})"


# ---- FTS5's tokens, df estimate ------------------------------------------------------------------

_TOK_LOCK = threading.Lock()
_TOK_DB: sqlite3.Connection | None = None


@functools.lru_cache(maxsize=4096)
def tokens(word: str) -> tuple[str, ...]:
    """The index terms FTS5's tokenizer makes of `word` (an in-memory table of the same
    tokenizer, read through fts5vocab)."""
    global _TOK_DB
    with _TOK_LOCK:
        if _TOK_DB is None:
            _TOK_DB = sqlite3.connect(":memory:", check_same_thread=False)
            _TOK_DB.execute(
                f'CREATE VIRTUAL TABLE s USING fts5(a, tokenize="{index_cols.FTS_TOKENIZE}")'
            )
            _TOK_DB.execute("CREATE VIRTUAL TABLE v USING fts5vocab(s, row)")
        db = _TOK_DB
        db.execute("DELETE FROM s")
        db.execute("INSERT INTO s(a) VALUES (?)", (word,))
        return tuple(r[0] for r in db.execute("SELECT term FROM v ORDER BY term"))


def est_df(con: sqlite3.Connection, word: str, prefix: bool) -> int | None:
    """An upper bound of the pages holding the phrase, from the vocabulary (no posting walk); None
    when it cannot be told (the word has no token, or its prefix has no upper bound)."""
    toks = tokens(word)
    if not toks:
        return None
    # the phrase's tokens appear in order in the word's pages: the rarest token bounds them
    best = None
    for i, t in enumerate(toks):
        if prefix and i == len(toks) - 1:
            if ord(t[-1]) >= 0x10FFFF:
                continue
            n = con.execute(
                "SELECT coalesce(sum(doc), 0) FROM temp.hotvocab WHERE term >= ? AND term < ?",
                (t, t[:-1] + chr(ord(t[-1]) + 1)),
            ).fetchone()[0]
        else:
            n = con.execute(
                "SELECT coalesce(sum(doc), 0) FROM temp.hotvocab WHERE term = ?", (t,)
            ).fetchone()[0]
        best = n if best is None else min(best, n)
    return best


# ---- FTS5's formula ------------------------------------------------------------------------------


def varint_sums(blob: bytes) -> int:
    """The sum of the varints of an `fts_docsize` blob: the row's token count."""
    if not blob:
        return 0
    if max(blob) < 0x80:
        return sum(blob)
    total = v = 0
    for c in blob:
        v = (v << 7) | (c & 0x7F)
        if c < 0x80:
            total += v
            v = 0
    return total


def averages(con: sqlite3.Connection, table: str) -> tuple[int, int]:
    """(rows, total tokens) of an FTS5 table, from its `<table>_data` averages record."""
    r = con.execute(f"SELECT block FROM {table}_data WHERE id = 1").fetchone()
    vals, i, buf = [], 0, r[0] if r else b""
    while i < len(buf):
        v = 0
        for k in range(9):
            c = buf[i + k]
            if k == 8:
                v = (v << 8) | c
                k += 1
                break
            v = (v << 7) | (c & 0x7F)
            if not c & 0x80:
                k += 1
                break
        vals.append(v)
        i += k
    return (vals[0], sum(vals[1:])) if vals else (0, 0)


def idf_of(rows: int, n: int) -> float:
    x = math.log((rows - n + 0.5) / (n + 0.5))
    return x if x > 0.0 else 1e-6


class DocLens:
    """Token count of every row: `d` by rowid (as of the table's generation), `pr`/`pd` the rows
    that changed since (their counts from `fts_docsize`)."""

    __slots__ = ("d", "pd", "pr")

    def __init__(self, d, pr, pd):
        self.d, self.pr, self.pd = d, pr, pd

    def get(self, rows):
        out = np.zeros(len(rows), np.float64)
        known = np.zeros(len(rows), np.bool_)
        inb = rows < len(self.d)
        out[inb] = self.d[rows[inb]]
        known |= inb
        if len(self.pr):
            i = np.minimum(np.searchsorted(self.pr, rows), len(self.pr) - 1)
            m = self.pr[i] == rows
            out[m] = self.pd[i[m]]
            known |= m
        if not known.all():
            raise Inexact("doc length missing")
        return out


class Term:
    """A phrase's postings as one query sees them: `ra`/`fa` the entry's rows that did not change
    (sorted), `rb`/`fb` the changed rows that still match (sorted, from `recent`)."""

    __slots__ = ("fa", "fb", "idf", "n", "ra", "rb")

    def __init__(self, ra, fa, rb, fb, rows: int):
        self.ra, self.fa, self.rb, self.fb = ra, fa, rb, fb
        self.n = len(ra) + len(rb)
        self.idf = idf_of(rows, self.n)

    def top_row(self) -> int:
        return max(int(r[-1]) if len(r) else -1 for r in (self.ra, self.rb))

    def f_at(self, common):
        f = np.zeros(len(common), np.float64)
        for r, v in ((self.ra, self.fa), (self.rb, self.fb)):
            if len(r):
                i = np.minimum(np.searchsorted(r, common), len(r) - 1)
                m = r[i] == common
                f[m] = v[i[m]]
        return f

    def all(self):
        return (
            np.concatenate((self.ra, self.rb)).astype(np.int64),
            np.concatenate((self.fa, self.fb)).astype(np.float64),
        )


def _kd(d, avgdl: float):
    return K1 * (1 - B + B * d / avgdl)


def score_and(terms: list[Term], dl: DocLens, avgdl: float):
    """(rows, scores) of the rows every term holds, FTS5's bm25 for the phrases in query order."""
    if not terms or any(t.n == 0 for t in terms):
        return np.zeros(0, np.int64), np.zeros(0)
    small = min(range(len(terms)), key=lambda i: terms[i].n)
    cand = terms[small].all()[0]
    size = max(t.top_row() for t in terms) + 1
    mask, keep = np.zeros(size, np.bool_), np.ones(len(cand), np.bool_)
    for j, t in enumerate(terms):
        if j != small:
            mask[t.ra] = mask[t.rb] = True
            keep &= mask[cand]
            mask[t.ra] = mask[t.rb] = False
    common = cand[keep]
    kd = _kd(dl.get(common), avgdl)
    s = None
    for t in terms:  # in query order, as FTS5 accumulates
        f = t.f_at(common)
        c = t.idf * ((f * (K1 + 1.0)) / (f + kd))
        s = c if s is None else s + c
    return common, -1.0 * s


def score_or(terms: list[Term], dl: DocLens, avgdl: float):
    """(rows, scores) of every row any term holds."""
    if not terms:
        return np.zeros(0, np.int64), np.zeros(0)
    size = max(t.top_row() for t in terms) + 1
    acc, hit = np.zeros(size), np.zeros(size, np.bool_)
    for t in terms:
        rows, f = t.all()
        if not len(rows):
            continue
        c = t.idf * ((f * (K1 + 1.0)) / (f + _kd(dl.get(rows), avgdl)))
        acc[rows] = acc[rows] + c
        hit[rows] = True
    rows = np.flatnonzero(hit)
    return rows, -1.0 * acc[rows]


def invert(rows, scores, nrows: int, avgdl: float, d, n: int | None = None):
    """The weighted counts `f` of a phrase's postings from FTS5's own scores of that phrase alone
    (`f = K S / (idf (k1 + 1) - S)`, the formula solved for f), each checked by computing the
    score forward: Inexact unless every one comes back bit for bit."""
    n = len(rows) if n is None else n
    idf = idf_of(nrows, n)
    s = -np.asarray(scores, np.float64)
    kd = _kd(d, avgdl)
    with np.errstate(all="ignore"):
        f = np.rint(kd * s / (idf * (K1 + 1.0) - s))
        ok = bool(np.isfinite(f).all()) and bool((f >= 1.0).all())
        if ok:
            ok = bool(np.array_equal(-1.0 * (idf * ((f * (K1 + 1.0)) / (f + kd))), -s))
    if not ok:
        raise Inexact("a posting does not reproduce its score")
    return f


@functools.lru_cache(maxsize=1)
def exact_here() -> bool:
    """Does this SQLite's bm25 equal the formula bit for bit on this machine (a compiler may fuse a
    multiply and an add)? Tried once on a small in-memory table: single words and sums of two and
    three. False turns the numpy path off for the process."""
    try:
        db = sqlite3.connect(":memory:")
        cols = ", ".join(("id UNINDEXED", "kind UNINDEXED", *index_cols.FTS_COLUMNS))
        db.execute(
            f'CREATE VIRTUAL TABLE t USING fts5({cols}, tokenize="{index_cols.FTS_TOKENIZE}")'
        )
        words = ["alpha", "beta", "gamma", "delta", "omega"]
        docs, lens = [], []
        for i in range(1, 80):
            toks = [
                words[(i * j + j * j) % 5] if j % 3 else f"x{i}z{j % 7}"
                for j in range(1, 3 + (i * 7) % 41)
            ]
            title = words[i % 5] if i % 4 == 0 else ""
            db.execute(
                "INSERT INTO t(rowid, id, kind, title, body) VALUES (?, ?, ?, ?, ?)",
                (i, "i", "k", title, " ".join(toks)),
            )
            docs.append((title, toks))
            lens.append(len(toks) + (1 if title else 0))
        db.commit()  # FTS5 writes its averages when the transaction ends
        nrows, tot = averages(db, "t")
        avgdl = float(tot) / float(nrows)
        dl = DocLens(np.array([0, *lens], np.uint32), np.zeros(0, np.int64), np.zeros(0))
        for q in (("alpha",), ("alpha", "beta"), ("gamma", "alpha", "delta"), ("omega", "beta")):
            terms = []
            for w in q:
                rows = db.execute(
                    f"SELECT rowid, {bm25_sql('t')} FROM t WHERE t MATCH ?", (f'"{w}"*',)
                ).fetchall()
                r = np.array([x[0] for x in rows], np.int64)
                o = np.argsort(r)
                r, sc = r[o], np.array([x[1] for x in rows])[o]
                f = invert(r, sc, nrows, avgdl, dl.get(r))
                terms.append(
                    Term(
                        r.astype(np.int32),
                        f.astype(np.uint16),
                        r[:0].astype(np.int32),
                        np.zeros(0),
                        nrows,
                    )
                )
            for mode, fn in (("AND", score_and), ("OR", score_or)):
                want = dict(
                    db.execute(
                        f"SELECT rowid, {bm25_sql('t')} FROM t WHERE t MATCH ?",
                        (f" {mode} ".join(f'"{w}"*' for w in q),),
                    ).fetchall()
                )
                rows, sc = fn(terms, dl, avgdl)
                got = dict(zip(rows.tolist(), sc.tolist(), strict=True))
                if got != want:
                    return False
        return True
    except sqlite3.Error, Inexact, ValueError, ZeroDivisionError:
        return False


# ---- the store's hot tables ----------------------------------------------------------------------

# no FTS5 secure-delete on `recent` (contentless_delete: a no-op before SQLite 3.55, an error
# from it); `purge_gone` runs `optimize` instead
HOT_TABLES = f"""
CREATE TABLE hot(word TEXT PRIMARY KEY, gen INTEGER NOT NULL, n INTEGER NOT NULL,
  r BLOB NOT NULL, f BLOB NOT NULL, used INTEGER NOT NULL DEFAULT 0);
CREATE TABLE hot_dl(k INTEGER PRIMARY KEY, gen INTEGER NOT NULL, d BLOB NOT NULL);
CREATE TABLE hot_chg(pid INTEGER NOT NULL, gen INTEGER NOT NULL);
CREATE INDEX hot_chg_gen ON hot_chg(gen);
CREATE VIRTUAL TABLE recent USING fts5(id UNINDEXED, kind UNINDEXED, title, aliases, headings,
  body, hnames, hbody, summary, content='', contentless_delete=1,
  tokenize="{index_cols.FTS_TOKENIZE}");
"""


class _State(NamedTuple):
    key: tuple[int, int]  # (epoch, gen): what a snapshot of the store is, as far as hot goes
    gen: int
    rows: int  # N of fts
    avgdl: float
    lrows: Any  # the logged rowids, in generation order
    lgens: Any
    dl: DocLens | None
    dlgen: int


class Hot:
    """The hot postings of one store: the query, the scan thread's build and compaction steps."""

    def __init__(self, store):
        self.store = store
        self._state: _State | None = None
        self._entries: OrderedDict[str, tuple[int, Any, Any, int]] = OrderedDict()
        self._cache_bytes = 0
        self._recent: dict[tuple, tuple] = {}  # (state key, phrase) -> (rows, f) of `recent`
        self._stale: dict[tuple, Any] = {}
        self._want: dict[str, int] = {}  # key -> df estimate: words a query met with no entry
        # key -> (its count, gen) when a build found it below the threshold
        self._skip: dict[str, tuple[int, int]] = {}
        self._never: set[str] = set()  # words that cannot be an entry (a count over uint16)
        self._seeds: list[str] = []  # keys `_plan_seeds` chose, built when no query waits
        self._seeded = False
        # key -> (df estimate, store gen, epoch it was taken at): a word seen small stays small
        # while its count cannot have grown to the threshold, so no snapshot or vocabulary walk
        self._est_memo: dict[str, tuple[int, int, str]] = {}
        self._used: dict[str, float] = {}
        self._seen_gen = (-1, 0.0)
        self._vocab_for: sqlite3.Connection | None = None

    # ---- state --------------------------------------------------------------------------------

    def drop_caches(self) -> None:
        self._state = None
        self._entries.clear()
        self._cache_bytes = 0
        self._recent.clear()
        self._stale.clear()
        self._est_memo.clear()

    @staticmethod
    def _meta(con, *keys) -> dict[str, str]:
        marks = ",".join("?" * len(keys))
        return dict(con.execute(f"SELECT k, v FROM meta WHERE k IN ({marks})", keys))

    def load_state(self, con, keep: bool = True) -> _State | None:
        """The hot state as `con`'s snapshot has it, cached by (epoch, gen) when `keep` (a
        snapshot that no write of this thread has touched). None: not armed, or the table is
        empty."""
        m = self._meta(con, "hot_on", "hot_epoch", "gen")
        if m.get("hot_on") != "1":
            return None
        key = (int(m.get("hot_epoch") or 0), int(m.get("gen") or 0))
        st = self._state
        if st is not None and st.key == key:
            return st
        nrows, tot = averages(con, "fts")
        if not nrows or not tot:
            return None
        logrows = con.execute("SELECT pid, gen FROM hot_chg ORDER BY gen").fetchall()
        lrows = np.array([r[0] for r in logrows], np.int64)
        lgens = np.array([r[1] for r in logrows], np.int64)
        dl, dlgen = None, 0
        row = con.execute("SELECT gen, d FROM hot_dl WHERE k = 0").fetchone()
        if row is not None:
            dlgen = row[0]
            fresh = lrows[lgens > dlgen] if len(lrows) else lrows
            pr = np.unique(fresh)
            pd = np.zeros(len(pr))
            if len(pr):
                docs = dict(
                    con.execute(
                        "SELECT id, sz FROM fts_docsize WHERE id IN (SELECT value FROM "
                        "json_each(?))",
                        (json.dumps(pr.tolist()),),
                    )
                )
                pd = np.array(
                    [float(varint_sums(docs[r])) if r in docs else -1.0 for r in pr.tolist()]
                )
                pr, pd = pr[pd >= 0], pd[pd >= 0]  # a row that left the index has no length
            dl = DocLens(np.frombuffer(row[1], np.uint32), pr, pd)
        st = _State(key, key[1], nrows, float(tot) / float(nrows), lrows, lgens, dl, dlgen)
        # a state with no doc lengths is not kept: another process may add them
        if keep and dl is not None:
            self._state, self._recent, self._stale = st, {}, {}
        return st

    def stale_since(self, st: _State, gen: int):
        """The rowids the log names after generation `gen` (sorted, once each), or None when the
        log does not account for every write since (a writer that does not log)."""
        hit = self._stale.get((st.key, gen))
        if hit is None:
            i = int(np.searchsorted(st.lgens, gen, side="right"))
            if len(st.lgens) - i != st.gen - gen:
                return None
            hit = self._stale[(st.key, gen)] = np.unique(st.lrows[i:])
        return hit

    # ---- one query ----------------------------------------------------------------------------

    def _est(self, con, key: str, word: str, prefix: bool) -> int | None:
        """`est_df` of a word, kept with the generation it was taken at (see `_est_memo`)."""
        est = est_df(con, word, prefix)
        if est is not None:
            if len(self._est_memo) >= EST_MEMO_MAX:
                self._est_memo.clear()
            self._est_memo[key] = (est, self.store.gen, self.store._seen[1])
        return est

    def _small(self, key: str, limit: int) -> bool:
        """Is this word known to have too few pages for an entry, by the rule `_skip` uses: its
        last count plus one page per write since (every write adds one page at most) is below the
        threshold? A new epoch (a rebuild) forgets the count."""
        gen, epoch = self.store.gen, self.store._seen[1]
        if (sk := self._skip.get(key)) is not None and sk[0] + max(0, gen - sk[1]) < limit:
            return True
        m = self._est_memo.get(key)
        return m is not None and m[2] == epoch and m[0] + max(0, gen - m[1]) < limit

    @contextlib.contextmanager
    def _snapshot(self):
        """One read snapshot of the store's file for the several statements of a query (another
        process may commit between them), inside the store's lock."""
        store = self.store
        with store.lock:
            con = store.db
            if store._depth or con.in_transaction:  # this thread's write transaction is open: its
                yield None  # rows are not yet a generation the cache could be keyed by
                return
            if self._vocab_for is not con:  # the df estimate's vocabulary table (per connection)
                con.execute("DROP TABLE IF EXISTS temp.hotvocab")
                con.execute("CREATE VIRTUAL TABLE temp.hotvocab USING fts5vocab(main, fts, row)")
                self._vocab_for = con
            con.execute("BEGIN")
            try:
                yield con
            finally:
                with contextlib.suppress(sqlite3.Error):
                    con.execute("ROLLBACK")

    def _entry(self, con, key: str):
        """(gen, rows, f) of the entry for `key`, from memory when its generation is the file's."""
        row = con.execute("SELECT gen FROM hot WHERE word = ?", (key,)).fetchone()
        if row is None:
            return None
        hit = self._entries.get(key)
        if hit is not None and hit[0] == row[0]:
            self._entries.move_to_end(key)
        else:
            r = con.execute("SELECT gen, r, f FROM hot WHERE word = ?", (key,)).fetchone()
            if r is None:
                return None
            ra, fa = np.frombuffer(r[1], np.int32), np.frombuffer(r[2], np.uint16)
            size = len(r[1]) + len(r[2])
            if old := self._entries.pop(key, None):
                self._cache_bytes -= old[3]
            hit = self._entries[key] = (r[0], ra, fa, size)
            self._cache_bytes += size
            while self._cache_bytes > CACHE_BYTES and len(self._entries) > 1:
                _, old = self._entries.popitem(last=False)
                self._cache_bytes -= old[3]
        self._used[key] = time.time()
        return hit[0], hit[1], hit[2]

    def recent_matches(self, con, st: _State, phrase: str):
        """(rows, f) of every row of `recent` the phrase matches: the changed pages' counts now."""
        hit = self._recent.get((st.key, phrase))
        if hit is not None:
            return hit
        rows = con.execute(
            f"SELECT rowid, {bm25_sql('recent')} FROM recent WHERE recent MATCH ?", (phrase,)
        ).fetchall()
        if not rows:
            hit = (np.zeros(0, np.int64), np.zeros(0))
        else:
            nr, tot = averages(con, "recent")
            r = np.array([x[0] for x in rows], np.int64)
            o = np.argsort(r)
            r, sc = r[o], np.array([x[1] for x in rows], np.float64)[o]
            hit = (r, invert(r, sc, nr, float(tot) / float(nr), st.dl.get(r)))
        self._recent[(st.key, phrase)] = hit
        return hit

    def _patched(self, con, st: _State, key: str, gen: int, ra, fa):
        """Term arrays (ra, fa, rb, fb) of an entry at `gen` as of the snapshot, or None."""
        stale = self.stale_since(st, gen)
        if stale is None:
            return None
        if not len(stale):
            return ra, fa, ra[:0], np.zeros(0)
        if len(ra):
            pos = np.minimum(np.searchsorted(ra, stale), len(ra) - 1)
            drop = pos[ra[pos] == stale]
            ra, fa = np.delete(ra, drop), np.delete(fa, drop)
        br, bf = self.recent_matches(con, st, phrase_of(key))
        m = np.isin(br, stale)
        return ra, fa, br[m].astype(np.int32), bf[m]

    def scores(self, parsed: list[tuple[str, bool]], mode: str):
        """(rowids, scores) of the pages the words match, exactly FTS5's bm25; None when FTS5 must
        answer (and a word met with no entry is queued for the scan thread). Not for a query with
        no hot word: FTS5 is fast enough for those."""
        on, _ = settings()
        rows = self.store._rows
        if not on or rows is None or len(rows) < hot_df(len(rows)) or not exact_here():
            return None  # small vaults never get here past one comparison: FTS5 is fast enough
        limit = hot_df(len(rows))
        keys = [key_of(w, p) for w, p in parsed]
        if all(k in self._never or self._small(k, limit) for k in keys):
            return None  # FTS5 answers: nothing here can be an entry, so no snapshot to find out
        with self._snapshot() as con:
            got = self._scored_terms(con, parsed, keys, limit) if con is not None else None
        if got is None:
            return None
        st, terms = got
        return (score_and if mode == "and" else score_or)(terms, st.dl, st.avgdl)

    def _scored_terms(self, con, parsed, keys, limit):
        """(state, one Term per word) for the scoring, or None when FTS5 must answer."""
        st = self.load_state(con)
        if st is None or st.dl is None:  # nothing built yet: queue the big words for the thread
            self._queue_big(con, parsed, keys, limit)
            return None
        plan = self._plan(con, st, parsed, keys, limit)
        if plan is None or all(e is None for e in plan):
            return None
        terms = self._terms(con, st, keys, plan)
        return None if terms is None else (st, terms)

    def _queue_big(self, con, parsed, keys, limit) -> None:
        for k, (w, p) in zip(keys, parsed, strict=True):
            if k not in self._want and k not in self._never and k not in self._skip:
                est = self._est(con, k, w, p)
                if est is not None and est >= limit:
                    self._want[k] = est

    def _plan(self, con, st: _State, parsed, keys, limit):
        """Per word: its entry, or None for a small word; None when FTS5 must answer."""
        plan: list[Any] = []
        for k, (w, p) in zip(keys, parsed, strict=True):
            if k in self._never:
                return None
            e = self._entry(con, k)
            if e is not None:
                plan.append(e)
                continue
            est = self._est(con, k, w, p)
            if est is None:
                return None
            # a word a build found small stays small while its count cannot have grown past
            # the threshold (every write adds one page at most)
            if est >= limit and not (
                k in self._skip and self._skip[k][0] + st.gen - self._skip[k][1] < limit
            ):
                self._want[k] = est
                return None
            plan.append(None)
        return plan

    def _terms(self, con, st: _State, keys, plan):
        """One Term per word (a small word inverted from FTS5's postings), or None."""
        terms = []
        for k, e in zip(keys, plan, strict=True):
            if e is None:
                terms.append(self._small_term(con, st, k))
                continue
            got = self._patched(con, st, k, e[0], e[1], e[2])
            if got is None:
                return None
            terms.append(Term(got[0], got[1], got[2], got[3], st.rows))
        return terms

    @staticmethod
    def _small_term(con, st: _State, k: str) -> Term:
        """FTS5's postings of a small word, inverted to the same shape as an entry."""
        rows = con.execute(
            f"SELECT rowid, {bm25_sql('fts')} FROM fts WHERE fts MATCH ?",
            (phrase_of(k),),
        ).fetchall()
        r = np.array([x[0] for x in rows], np.int64)
        o = np.argsort(r)
        r, sc = r[o], np.array([x[1] for x in rows], np.float64)[o]
        f = invert(r, sc, st.rows, st.avgdl, st.dl.get(r)) if len(r) else np.zeros(0)
        return Term(r.astype(np.int32), f, r[:0].astype(np.int32), np.zeros(0), st.rows)

    # ---- writes: arm, clear, build, fold the log in, purge --------------------------------------

    def arm(self) -> None:
        """From now on every page write logs its rowid and keeps its current text in `recent`
        (before the first snapshot an entry is built from)."""
        store = self.store
        with store.lock, store._tx():
            if self._meta(store.db, "hot_on").get("hot_on") != "1":
                store._set_meta("hot_on", "1")
            store._hot_armed = True

    def clear(self) -> None:
        """Every hot table empty and the log disarmed, in the caller's transaction: the search
        tables were made again (a folds rebuild or swap, an FTS5 rebuild), so no count in an entry
        is trusted. The epoch moves, so a build that read the old tables cannot write."""
        store = self.store
        db = store.db
        for t in ("hot", "hot_dl", "hot_chg", "recent"):
            db.execute(f"DELETE FROM {t}")
        epoch = int(self._meta(db, "hot_epoch").get("hot_epoch") or 0) + 1
        store._set_meta("hot_epoch", str(epoch))
        store._set_meta("hot_on", "0")
        store._hot_armed = False
        self.drop_caches()
        self._want.clear()
        self._skip.clear()
        self._never.clear()
        self._seeds, self._seeded = [], False

    def _ro(self) -> sqlite3.Connection:
        from keepfold.index_ro import _uri

        return sqlite3.connect(
            _uri(self.store.path), uri=True, timeout=5.0, check_same_thread=False
        )

    def _write(self, key: tuple[int, int], fn) -> bool:
        """`fn(db)` in one transaction, unless the tables were cleared since `key`'s snapshot."""
        store = self.store
        with store.lock, store._tx():
            m = self._meta(store.db, "hot_on", "hot_epoch")
            if m.get("hot_on") != "1" or int(m.get("hot_epoch") or 0) != key[0]:
                return False
            fn(store.db)
        return True

    def build(self, key: str, stop: threading.Event | None = None) -> str:
        """Make the entry for `key` ("done"), or the doc-length table when it is missing ("dl": call
        again), or learn the word is below the threshold or cannot be an entry ("skip"). The
        reads run on a connection of their own in one snapshot (the store is free meanwhile) and
        yield between chunks; the store's lock is taken for the final write only."""
        store = self.store
        if store.path is None or store._fold_on or not exact_here():
            return "skip"
        self.arm()
        con = self._ro()
        try:
            con.execute("BEGIN")
            st = self.load_state(con, keep=False)
            if st is None:
                return "skip"
            if st.dl is None:
                d = self._doc_lengths(con, stop)
                if d is None:
                    return "skip"
                gen, blob = st.gen, d.tobytes()
                ok = self._write(
                    st.key,
                    lambda db: db.execute(
                        "INSERT OR REPLACE INTO hot_dl VALUES (0, ?, ?)", (gen, blob)
                    ),
                )
                self.drop_caches()
                return "dl" if ok else "skip"
            rows, scores = [], []
            cur = con.execute(
                f"SELECT rowid, {bm25_sql('fts')} FROM fts WHERE fts MATCH ?", (phrase_of(key),)
            )
            while chunk := cur.fetchmany(20000):
                rows.append(np.array([c[0] for c in chunk], np.int64))
                scores.append(np.array([c[1] for c in chunk], np.float64))
                if stop is not None and stop.is_set():
                    return "skip"
                time.sleep(0.001)  # the GIL goes to a tool call between chunks
                callgate.yield_now()  # and stays with it while one runs
            r = np.concatenate(rows) if rows else np.zeros(0, np.int64)
            s = np.concatenate(scores) if scores else np.zeros(0)
            o = np.argsort(r, kind="stable")
            r, s = r[o], s[o]
            if len(r) < hot_df(st.rows):
                self._skip[key] = (len(r), st.gen)
                return "skip"
            f = invert(r, s, st.rows, st.avgdl, st.dl.get(r))
            if f.max() > F_MAX:
                raise Inexact("a count over uint16")
        except Inexact as e:
            log.info("hot postings: %r is not an entry (%s)", key, e)
            self._never.add(key)
            return "skip"
        finally:
            with contextlib.suppress(sqlite3.Error):
                con.execute("ROLLBACK")
            con.close()
        rb, fb, gen, n = r.astype(np.int32).tobytes(), f.astype(np.uint16).tobytes(), st.gen, len(r)
        self._write(
            st.key,
            lambda db: db.execute(
                "INSERT OR REPLACE INTO hot VALUES (?, ?, ?, ?, ?, ?)",
                (key, gen, n, rb, fb, int(time.time())),
            ),
        )
        self.housekeeping()
        return "done"

    @staticmethod
    def _doc_lengths(con, stop):
        """Every row's token count by rowid, from `fts_docsize` (the varints summed), in chunks."""
        top = con.execute("SELECT max(id) FROM fts_docsize").fetchone()[0] or 0
        d = np.zeros(top + 1, np.uint32)
        cur = con.execute("SELECT id, sz FROM fts_docsize ORDER BY id")
        while chunk := cur.fetchmany(20000):
            for rid, sz in callgate.paced(chunk, 500):  # rests for a running call
                d[rid] = varint_sums(sz)
            if stop is not None and stop.is_set():
                return None
            time.sleep(0.001)
        return d

    # ---- folding the log into the entries -------------------------------------------------------

    def _distinct(self, db) -> int:
        return db.execute("SELECT count(DISTINCT pid) FROM hot_chg").fetchone()[0]

    def compact_due(self) -> bool:
        """Is the log long enough (RECENT_MAX changed rows) or the store quiet (HOT_IDLE_S) with
        something logged?"""
        store = self.store
        if not store.lock.acquire(blocking=False):
            return False
        try:
            if store._db is None or self._meta(store.db, "hot_on").get("hot_on") != "1":
                return False
            n = self._distinct(store.db)
            gen = int(self._meta(store.db, "gen").get("gen") or 0)
            now = time.monotonic()
            if gen != self._seen_gen[0]:
                self._seen_gen = (gen, now)
            return n >= RECENT_MAX or (n > 0 and now - self._seen_gen[1] >= HOT_IDLE_S)
        finally:
            store.lock.release()

    def compact_one(self) -> bool:
        """One step of bringing the hot tables level with the log: the oldest of the doc-length
        table and the entries is rewritten as of now (`recent` gives the changed rows' counts),
        then the log and `recent` lose what every table already holds. True while a table is
        still older than the store. A log far longer than RECENT_MAX is not folded: everything is
        dropped and built again on demand."""
        store = self.store
        with store.lock, store._tx():
            db = store.db
            if self._meta(db, "hot_on").get("hot_on") != "1":
                return False
            pages = db.execute("SELECT count(*) FROM pages WHERE state = 0").fetchone()[0]
            if self._distinct(db) > max(LOG_FALLBACK, pages // 10):
                self.clear()
                return False
            st = self.load_state(db, keep=False)
            if st is None:  # no live page has a word: nothing to fold the log into
                self.clear()
                return False
            ents = db.execute(
                "SELECT word, gen FROM hot WHERE gen < ? ORDER BY gen", (st.gen,)
            ).fetchall()
            if st.dl is None and not db.execute("SELECT 1 FROM hot LIMIT 1").fetchone():
                self.clear()
                return False
            if st.dl is not None and st.dlgen < st.gen and (not ents or st.dlgen <= ents[0][1]):
                self._patch_dl(db, st)
            elif ents:
                self._patch_entry(db, st, *ents[0])
            self._prune(db)
            self.drop_caches()
            return bool(ents) or (
                st.dl is not None
                and st.dlgen < st.gen
                and db.execute("SELECT gen FROM hot_dl").fetchone()[0] < st.gen
            )

    @staticmethod
    def _patch_dl(db, st: _State) -> None:
        changed = np.unique(st.lrows[st.lgens > st.dlgen])
        d = np.zeros(max(len(st.dl.d), int(changed.max()) + 1 if len(changed) else 0), np.uint32)
        d[: len(st.dl.d)] = st.dl.d
        d[changed] = 0  # a row that left the index keeps no length
        d[st.dl.pr] = st.dl.pd.astype(np.uint32)
        db.execute("UPDATE hot_dl SET gen = ?, d = ? WHERE k = 0", (st.gen, d.tobytes()))

    def _patch_entry(self, db, st: _State, key: str, gen: int) -> None:
        r, f = db.execute("SELECT r, f FROM hot WHERE word = ?", (key,)).fetchone()
        try:
            got = self._patched(
                db, st, key, gen, np.frombuffer(r, np.int32), np.frombuffer(f, np.uint16)
            )
            if got is None:
                raise Inexact("the log does not account for the writes")
            ra, fa, rb, fb = got
            rows = np.concatenate((ra, rb))
            freq = np.concatenate((fa.astype(np.float64), fb))
            o = np.argsort(rows, kind="stable")
            rows, freq = rows[o], freq[o]
            if len(freq) and freq.max() > F_MAX:
                raise Inexact("a count over uint16")
        except Inexact:
            db.execute("DELETE FROM hot WHERE word = ?", (key,))
            return
        db.execute(
            "UPDATE hot SET gen = ?, n = ?, r = ?, f = ? WHERE word = ?",
            (
                st.gen,
                len(rows),
                rows.astype(np.int32).tobytes(),
                freq.astype(np.uint16).tobytes(),
                key,
            ),
        )

    @staticmethod
    def _prune(db) -> None:
        """Forget the log up to the oldest generation any table holds, and `recent`'s rows that
        no log row names any more."""
        gens = [g for (g,) in db.execute("SELECT gen FROM hot")]
        gens += [g for (g,) in db.execute("SELECT gen FROM hot_dl")]
        if not gens:
            return
        g = min(gens)
        old = {p for (p,) in db.execute("SELECT DISTINCT pid FROM hot_chg WHERE gen <= ?", (g,))}
        if not old:
            return
        db.execute("DELETE FROM hot_chg WHERE gen <= ?", (g,))
        keep = {p for (p,) in db.execute("SELECT DISTINCT pid FROM hot_chg")}
        db.executemany("DELETE FROM recent WHERE rowid = ?", [(p,) for p in old - keep])

    def compact(self) -> None:
        while self.compact_one():
            pass

    def purge_gone(self) -> None:
        """In the caller's transaction (`IndexStore.scrub`): no entry and no doc length keeps a row
        of a page that was dropped or turned private, so no count of it outlives the scrub. An
        entry left with no row goes."""
        store = self.store
        db = store.db
        if self._meta(db, "hot_on").get("hot_on") != "1":
            return
        gone = [
            p
            for (p,) in db.execute(
                "SELECT DISTINCT pid FROM hot_chg h WHERE NOT EXISTS "
                "(SELECT 1 FROM pages p WHERE p.rowid = h.pid AND p.state = 0)"
            )
        ]
        if not gone:
            return
        gone_a = np.array(sorted(gone), np.int64)
        for key, rb, fb in db.execute("SELECT word, r, f FROM hot").fetchall():
            ra = np.frombuffer(rb, np.int32)
            hit = np.isin(ra, gone_a)
            if not hit.any():
                continue
            if hit.all():
                db.execute("DELETE FROM hot WHERE word = ?", (key,))
                continue
            keep = ~hit
            db.execute(
                "UPDATE hot SET n = ?, r = ?, f = ? WHERE word = ?",
                (
                    int(keep.sum()),
                    ra[keep].tobytes(),
                    np.frombuffer(fb, np.uint16)[keep].tobytes(),
                    key,
                ),
            )
        row = db.execute("SELECT d FROM hot_dl WHERE k = 0").fetchone()
        if row is not None:
            d = np.frombuffer(row[0], np.uint32).copy()
            at = gone_a[gone_a < len(d)]
            if d[at].any():
                d[at] = 0
                db.execute("UPDATE hot_dl SET d = ? WHERE k = 0", (d.tobytes(),))
        # a deleted row's terms stay in its segments until a merge
        db.execute("INSERT INTO recent(recent) VALUES('optimize')")
        self.drop_caches()

    def housekeeping(self) -> None:
        """Note which entries were used and drop the least recently used past the cap."""
        store = self.store
        used, self._used = self._used, {}
        with store.lock, store._tx():
            db = store.db
            db.executemany(
                "UPDATE hot SET used = ? WHERE word = ?", [(int(t), k) for k, t in used.items()]
            )
            total = db.execute(
                "SELECT coalesce(sum(length(r) + length(f)), 0) FROM hot"
            ).fetchone()[0]
            while total > CAP_BYTES:
                key, size = db.execute(
                    "SELECT word, length(r) + length(f) FROM hot ORDER BY used, gen LIMIT 1"
                ).fetchone()
                db.execute("DELETE FROM hot WHERE word = ?", (key,))
                total -= size
                self._entries.pop(key, None)

    # ---- the scan thread's step -----------------------------------------------------------------

    def _plan_seeds(self) -> list[str] | None:
        """The keys to build before a query asks, most pages first: the words (as prefixes, as
        every query's words are) with `hot_df` pages or more and no entry, SEED_WORDS of them
        at most and as many as SEED_BYTES holds. A first query of a hot word otherwise walks every
        posting in FTS5 (the IDF) while its entry waits for the thread: ~0.3 s at 200,000 pages,
        and more with the pages. One walk of the vocabulary, on a connection of its own. None while
        the store's rows are not loaded yet (right after a first build): nothing to plan from, so
        `step` asks again."""
        rows = self.store._rows
        if rows is None:
            return None
        limit = hot_df(len(rows))
        if len(rows) < limit:
            return []
        con = self._ro()
        try:
            con.execute("BEGIN")
            con.execute("CREATE VIRTUAL TABLE temp.seedvocab USING fts5vocab(main, fts, row)")
            have = {r[0] for r in con.execute("SELECT word FROM hot")}
            top = con.execute(
                "SELECT term, doc FROM temp.seedvocab WHERE doc >= ? ORDER BY doc DESC LIMIT ?",
                (limit, SEED_WORDS),
            ).fetchall()
        finally:
            con.close()
        keys, room = [], SEED_BYTES
        for term, doc in top:
            if (room := room - 6 * doc) < 0:
                break
            if (key := key_of(term, True)) not in have and key not in self._never:
                keys.append(key)
        return keys

    def step(self, stop: threading.Event, seed: bool = False) -> bool:
        """One unit of background work, between two scans: fold the log in when it is due, else
        build the entry of one word a query asked for, else (`seed`) of the next most frequent
        word, else note which entries were used. True while more is waiting."""
        store = self.store
        if (
            store.path is None
            or store._db is None
            or store._fold_on
            or stop.is_set()
            or not settings()[0]
            or not exact_here()
        ):
            return False
        if self.compact_due():
            self.compact_one()
            return True
        if self._want:
            key = next(iter(self._want))
            if self.build(key, stop) != "dl":
                self._want.pop(key, None)
            return True
        if seed and not self._seeded and (plan := self._plan_seeds()) is not None:
            self._seeds, self._seeded = plan, True
        if seed and self._seeds:
            key = self._seeds[0]
            if self.build(key, stop) != "dl" and self._seeds[:1] == [key]:
                self._seeds.pop(0)  # not when a clear() emptied the list during the build
            return True
        if self._used:
            self.housekeeping()
        return False
