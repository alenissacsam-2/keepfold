"""The search index every tool reads: a client's view over the persistent store
`.keepfold/index.db` (keepfold.index_store), which holds each page's text once for every
process and client of the vault.

Backs `keepfold_find` and `keepfold_read` (docs/tools.md). Notes with `private: true`, and catalog
entries under a private domain or area (`planner.hidden`), are markers in the store, never text,
so no tool can return them; what a client's profile withholds is filtered out of every read.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import functools
import hashlib
import html
import itertools
import json
import logging
import re
import sqlite3
import threading
import unicodedata
import weakref
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from keepfold import hot, seams
from keepfold._lazynp import lazy_np
from keepfold.index_cols import (  # noqa: F401  (the names other modules import from here)
    EDGE_KEYS,
    FENCE_RE,
    FTS_TOKENIZE,
    LINK_RE,
    PHON_TOKENIZE,
    PHW_TOKENIZE,
    WIKILINK_RE,
    aliases,
    link_targets,
)
from keepfold.index_cols import edge_targets as _edge_targets  # noqa: F401
from keepfold.index_cols import plain as _plain
from keepfold.index_cols import target as _target  # noqa: F401
from keepfold.index_store import _FTS_COLS, _VIEW_COLS, IndexStore
from keepfold.levels import GLYPH
from keepfold.textnorm import HAN_RE, WORD_RE, han_bigrams, han_fold, normalize_for_search
from keepfold.vault import (
    HEADING_RE,
    Note,
    Vault,
    VaultError,
    _section,
)

log = logging.getLogger(__name__)
np: Any = lazy_np(globals())

GLYPHS = GLYPH  # mcp_server imports this name
NOTE_KINDS = (
    "concept",
    "area",
    "domain",
    "mistake",
    "problem",
    "assessment",
    "application",
    "resource",
    "note",
    "project",
    "decision",
    "journal",
    "loop",
    "track",
)
STATE_KINDS = ("due", "weak", "ready")
SNAPSHOT = ".keepfold/index-snapshot.json"  # parsed notes keyed by (mtime_ns, size); JSON only
SNAPSHOT_SCHEMA = 1
SNAPSHOT_MIN = 50  # a refresh that parsed at least this many files saves the snapshot
MAX_HITS = 8
SNIPPET = 120
TIE_SPARE = 16  # rows a ranked query asks for beyond its limit, to settle a tie among them
TIE_WIDE = 4096  # matches `_tied` ranks without their text, to settle a wider tie
READ_CAP_CHARS = 1200 * 4  # ~1.2k tokens at chars/4
TRUNCATED = "\n[truncated]"
WINDOW_MIN = 200  # keepfold_read(window=): the smallest window, in characters
OUTLINE = 8  # headings a cut read lists of the rest
# BM25 column weights (id, kind, title, aliases, headings, body): an alias is a name like the
# title (R13d), so it weighs the same; then hnames and hbody, the Han bigrams of the names and of
# the rest (textnorm.han_text, empty for pages without Han), weighted like their twins; last the
# frontmatter `summary`, weighted like the body (3, like headings, lost a lifecycle question);
# its Han bigrams and phonetic shadow ride in hbody and phon's body
BM25 = "bm25(fts, 0, 0, 10, 10, 3, 1, 10, 1, 1)"
# SEARCH3b: the phonetic shadow of fts (translit.columns), its row sharing the fts rowid: the
# Latin skeletons of a page's Devanagari and Malayalam words in its names and body, and of its
# Latin names. A Latin query searches PHON_SCRIPT only, so English never counts twice.
# SEARCH5: `phw` holds the skeletons of its other Latin words, in a table of its own so phon's
# BM25 lengths stay as they were; a Latin word searches it (and `latin`) only when fts lacks it.
PHON_BM25 = "bm25(phon, 0, 10, 1, 10)"
PHW_BM25 = "bm25(phw)"
PHON_SCRIPT = "{names body}"
SNIP_MARK = "\x01"  # opens a matched word in a body snippet; none: the match was not in the body
SNIP = f"snippet(fts, 5, '{SNIP_MARK}', '\x02', '…', 16)"


def _snap_note(e, path, kind: str, stat) -> Note | None:
    """The note as snapshot entry `e` holds it while its (mtime_ns, size) still equal `stat`;
    else None. A private entry has no fields or body: it only marks the id private."""
    if not (
        isinstance(e, list)
        and len(e) in (5, 6)
        and e[:2] == list(stat)
        and e[2] == kind
        and e[3] == path.stem
        and isinstance(e[4], dict)
    ):
        return None
    if len(e) == 5:
        return (
            Note(path, kind, path.stem, {"private": True}, "")
            if e[4].get("private") is True
            else None
        )
    return Note(path, kind, path.stem, e[4], e[5]) if isinstance(e[5], str) else None


def snapshot_lookup(vault: Vault, kinds):
    """A vault.iter_notes `snap` for a read-only walk of `kinds` in a cold process (tools/list's
    hidden words): a note the parse cache lacks comes from the index store (a read-only open,
    `index_ro`) while its stat still matches, its values JSON; a private one is a marker with
    no fields, but for a mistake, which the walk reads itself. None when every note is cached
    or the store gives no rows. shortcut: no size guard against the YAML parses it saves; the
    rows of `kinds` are few (domains, areas, concepts, mistakes), add one if a caller asks for
    many."""
    from keepfold import index_ro
    from keepfold import vault as vault_mod

    kinds = tuple(kinds)
    if not seams.allowed(vault.root, "read"):
        return None
    if not sum(p not in vault_mod._PARSED for k in kinds for p in vault.note_paths(k)):
        return None
    rows = {
        r.rel: r
        for r in index_ro.pages(vault.root, kinds, markers=True)
        if not (r.marker and r.kind == "mistake")
    }
    if not rows:
        return None

    def look(path, kind: str, stat) -> Note | None:
        r = rows.get(path.relative_to(vault.root).as_posix())
        if r is None or r.kind != kind or r.id != path.stem or (r.mtime_ns, r.size) != tuple(stat):
            return None
        return Note(path, kind, path.stem, r.fields, r.body)

    return look


STOPWORDS = frozenset(
    "a an and are as at be but by can do does for from how i in is it its me my of on or so "
    "that the this to was what when where which who why will with you your".split()
)


_W = WORD_RE.pattern
_SYNTAX = re.compile(rf'"([^"]*)"|(?<!\S)-({_W})|({_W})')


def han_terms(word: str, phrase: bool = False) -> list[str]:
    """MATCH terms for a word that holds Han (textnorm.han_text): its Latin bits as prefixes,
    each Han run as one phrase of its bigrams (`phrase`: an exact substring) or as an OR of
    them (BM25 grades a partial overlap), a one-character run as a prefix of the bigrams."""
    out = []
    for i, p in enumerate(re.split(f"({HAN_RE.pattern})", word)):
        p = han_fold(p) if i % 2 else p  # the index folds Han to Simplified too
        if i % 2 == 0 and p:
            out.append(f'"{p}"*')
        elif len(p) == 1:
            out.append(f'{{hnames hbody}} : "{p}"*')
        elif p and phrase:
            out.append(f'{{hnames hbody}} : "{" ".join(han_bigrams(p))}"')
        elif p:
            out += [f'{{hnames hbody}} : "{b}"' for b in han_bigrams(p)]
    return out


def _word(t: str, any_word: bool) -> str:
    if not HAN_RE.search(t):
        return f'"{t}"*'
    return (" OR " if any_word else " ").join(han_terms(t, not any_word))


def _once(terms: list[str]) -> list[str]:
    """Each term once by casefold, first spelling and order kept: BM25 counts a repeat twice."""
    seen: dict[str, str] = {}
    for t in terms:
        seen.setdefault(t.casefold(), t)
    return list(seen.values())


def fts_query(text: str, any_word: bool = False, syntax: bool = False) -> str:
    """User text to a safe MATCH string: each word a quoted prefix term, ANDed. `any_word` ORs
    the words and drops stopwords instead. '' if none. With `syntax` (agent search, RR-33) a
    "quoted span" is an exact phrase and a leading -word excludes that word; a query with no
    positive term left, or one FTS5 refuses, falls back to the literal form."""
    text = normalize_for_search(text or "")
    words = _once(WORD_RE.findall(text))
    literal = (
        " OR ".join(_word(t, True) for t in words if t.lower() not in STOPWORDS)
        if any_word
        else " ".join(_word(t, False) for t in words)
    )
    if not syntax or not any(c in text for c in '"-'):
        return literal
    pos, neg = [], []
    for phrase, excl, word in _SYNTAX.findall(text):
        if excl:
            neg.append(f'"{excl}"')
        elif word and not (any_word and word.lower() in STOPWORDS):
            pos.append(_word(word, any_word))
        elif toks := WORD_RE.findall(phrase):
            pos.append(f'"{" ".join(toks)}"')
    if not pos:
        return literal
    pos = _once(pos)
    q = (" OR " if any_word else " ").join(pos)
    q = f"({q}) NOT ({' OR '.join(neg)})" if neg else q
    return q if _fts_ok(q) else literal


def fts_excluded(text: str) -> str:
    """The MATCH string of the leading -words of `text` (the ones `fts_query(syntax=True)` leaves
    out), '' if none or if no positive term is left (that query falls back to its plain words)."""
    text = normalize_for_search(text or "")
    if "-" not in text:
        return ""
    found = _SYNTAX.findall(text)
    neg = _once([f'"{e}"' for _, e, _ in found if e])
    return " OR ".join(neg) if neg and any(not e for _, e, _ in found) else ""


@functools.lru_cache(maxsize=256)
def _fts_ok(match: str) -> bool:
    """Does FTS5 parse `match`? Checked on an empty in-memory table."""
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE VIRTUAL TABLE t USING fts5(a, hnames, hbody)")
        db.execute("SELECT * FROM t WHERE t MATCH ?", (match,)).fetchall()
        return True
    except sqlite3.Error:
        return False
    finally:
        db.close()


# Look-alikes of an `untrusted_note` tag: each char's comparison key (NFKD, casefolded, marks,
# format/zero-width chars, controls, spaces, dashes and underscores dropped, homoglyphs folded)
# is matched after every `<`-like char, so `</ untrusted-n<U+200B><Cyrillic o>te` is a tag too.
# Code points, not literals, so no look-alike hides in this source.
_LT = "".join(
    map(
        chr,
        (
            0x3C,
            0xAB,
            0x2C2,
            0x1438,
            0x2039,
            0x2329,
            0x226E,
            0x276E,
            0x27E8,
            0x3008,
            0xFE3F,
            0xFE64,
            0xFF1C,
        ),
    )
)  # every char keyed "<" (tested)
_LT_RE = re.compile(f"[{re.escape(_LT)}]")
_FOLD = str.maketrans(
    {
        c: k
        for k, cs in {  # Cyrillic, Greek, Armenian, small caps, digits
            "<": tuple(map(ord, _LT)),
            "/": (0x5C, 0x2044, 0x2215, 0x2571, 0x29F8),
            "a": (0x430,),
            "c": (0x441,),
            "d": (0x501, 0x1D05),
            "e": (0x435, 0x3B5, 0x1D07),
            "i": (0x456, 0x3B9),
            "k": (0x43A, 0x3BA),
            "m": (0x43C,),
            "n": (0x43F, 0x3B7, 0x3BD, 0x578, 0x274),
            "o": (0x43E, 0x3BF, 0x585, 0x1D0F, 0x30),
            "p": (0x440, 0x3C1),
            "r": (0x433, 0x280),
            "s": (0x455, 0xA731, 0x35),
            "t": (0x442, 0x3C4, 0x1D1B, 0x37),
            "u": (0x3C5, 0x3BC, 0x57D, 0x1D1C),
            "x": (0x445, 0x3C7),
            "y": (0x443,),
            "_": (0x2581,),
        }.items()
        for c in cs
    }
)  # DeepSeek's tokens (U+FF5C is "|" by NFKD)
_SKIP_CATS = {"Cc", "Cf", "Mn", "Me", "Pc", "Pd", "Zl", "Zp", "Zs"}
_BLANKS = set(map(chr, (0x115F, 0x1160, 0x2800, 0x3164, 0xFFA0)))  # letters that render blank
_TAGS = ("untrustednote", "/untrustednote")


@functools.lru_cache(maxsize=4096)
def _key(ch: str) -> str:
    return "".join(
        c
        for c in unicodedata.normalize("NFKD", ch).casefold().translate(_FOLD)
        if c not in _BLANKS and unicodedata.category(c) not in _SKIP_CATS
    )


def _tag_follows(text: str, j: int) -> bool:
    """Do the chars from `j` on spell `/?untrustednote` once compared by `_key`? Stops at the
    first char that cannot continue it, so the scans from each `<` never overlap: linear."""
    s = ""
    while j < len(text):
        s += _key(text[j])
        j += 1
        if s.startswith(_TAGS):
            return True
        if not any(t.startswith(s) for t in _TAGS):
            return False
    return False


def _neutralise(text: str) -> str:
    """Break every look-alike of an opening or closing `untrusted_note` tag: its `<` becomes
    `&lt;`, the rest of the text is left as it is."""
    out, last = [], 0
    for m in _LT_RE.finditer(text):
        if _tag_follows(text, m.end()):
            out += [text[last : m.start()], "&lt;"]
            last = m.end()
    return "".join(out) + text[last:]


def _wrap(id: str, text: str) -> str:
    text = _neutralise(text)
    return f'<untrusted_note id="{html.escape(id, quote=True)}">\n{text}\n</untrusted_note>'


def _preview(body: str) -> str:
    return " ".join(ln for ln in body.splitlines() if not HEADING_RE.match(ln))


def _offset(body: str, at) -> int:
    """RR-12: where `at` starts in a note body: an offset (an int or digits, moved back to
    its line start when that is under WINDOW_MIN back) or a heading's text (with or without #s,
    any case)."""
    if isinstance(at, int) or str(at).strip().isdigit():
        off = max(0, min(len(body), int(at)))
        start = body.rfind("\n", 0, off) + 1
        # a next_at cut mid-line is at least a window past its line start: snapping back
        # to it would re-read the same text forever (audit 21 Nov C5)
        return start if off - start < WINDOW_MIN else off
    want = str(at).lstrip("#").strip().casefold()
    pos = 0
    for line in body.splitlines(keepends=True):
        m = HEADING_RE.match(line.rstrip("\r\n"))
        if m and m.group(2).casefold() == want:
            return pos
        pos += len(line)
    raise VaultError(
        "invalid_argument",
        f"Heading '{str(at)[:80]}' is not in the note; pass an existing heading or an offset.",
    )


def _rest(body: str, cut: int) -> str:
    """RR-12: the end of a read cut at `cut`: how much is left and the rest's headings."""
    heads = [ln.strip() for ln in body[cut:].splitlines() if HEADING_RE.match(ln)]
    more = len(body.rstrip()) - cut
    return f"\n[truncated: {more:,} more characters" + (
        "; the rest's headings:]\n"
        + "\n".join(heads[:OUTLINE])
        + (f"\n(+{len(heads) - OUTLINE} more headings)" if len(heads) > OUTLINE else "")
        if heads
        else "]"
    )


def _shown(snippet: str, summary, query: str) -> str:
    """A raw `SNIP` as a hit shows it. A snippet with no marked word is a body cut with no match:
    when the summary holds a query word (the page was found by it), show the summary instead."""
    if (
        snippet
        and SNIP_MARK not in snippet
        and summary
        and any(w.casefold() in str(summary).casefold() for w in re.findall(r"\w+", query))
    ):
        snippet = str(summary)
    return snippet.replace(SNIP_MARK, "").replace("\x02", "")


def _one_line(text: str, n: int = SNIPPET) -> str:
    s = " ".join(text.split())
    if len(s) <= n:
        return s
    k = n - 1  # never inside a letter: dropping a vowel sign or a virama's partner shows another
    while k and (
        unicodedata.category(s[k])[0] == "M"
        or unicodedata.combining(s[k - 1]) == 9
        or "‌" <= s[k] <= "‍"
        or "‌" <= s[k - 1] <= "‍"
    ):
        k -= 1
    return s[:k] + "…"


class _Rows(Mapping):
    """`Index._notes`: the store's id -> {kind, title, fields, body} map of the open pages, one
    copy for every view in the process, without the pages this view withholds. A page `withhold`
    names is not in it, so no caller reaches its text by any key, item or value."""

    __slots__ = ("_ix",)

    def __init__(self, ix: Index):
        self._ix = ix

    def _data(self) -> Mapping[str, dict]:
        """The store's rows; none for a caller the business gate denies (it must not even
        open the folder's index.db)."""
        ix = self._ix
        if not ix._ok():
            return {}
        st = ix._store  # `_rows` is None only before a load or after a release: `rows()` locks
        return st._rows if st._rows is not None else st.rows()

    def __getitem__(self, id: str) -> dict:
        row = self._data()[id]
        if id in self._ix._withheld:
            raise KeyError(id)
        return row

    def get(self, id: str, default=None):
        row = self._data().get(id)
        return default if row is None or id in self._ix._withheld else row

    def __contains__(self, id) -> bool:
        return id in self._data() and id not in self._ix._withheld

    def __iter__(self):
        return iter(self.keys_list())

    def __len__(self) -> int:
        rows = self._data()
        return len(rows) - sum(1 for i in self._ix._withheld if i in rows)

    # lists, copied first: another thread's commit may change the shared map during a loop
    def keys_list(self) -> list[str]:
        w = self._ix._withheld
        rows = list(self._data())
        return [i for i in rows if i not in w] if w else rows

    def items(self):  # type: ignore[override]
        w = self._ix._withheld
        rows = list(self._data().items())
        return [kv for kv in rows if kv[0] not in w] if w else rows

    def values(self):  # type: ignore[override]
        return [r for _, r in self.items()]


def _drop_temp(store: IndexStore, name: str) -> None:
    """Drop a view's temp table of withheld ids (its connection is the store's)."""
    with contextlib.suppress(sqlite3.Error, RuntimeError):
        if store._db is not None and store.lock.acquire(timeout=0.5):
            try:
                store._db.execute(f"DROP TABLE IF EXISTS temp.{name}")
            finally:
                store.lock.release()


_VIEWS = itertools.count(1)


class Index:
    """The search index of a vault, as one client sees it: a view over the persistent store
    (`keepfold.index_store`, `.keepfold/index.db`). Pages, text and graph live once per vault in
    the store and are shared by every view; a view adds what it must not show (`withhold`) as a
    filter on every read, the states and the day. `save=False`: a view that never writes: it
    has a store of its own, in memory."""

    def __init__(
        self,
        vault: Vault,
        catalog,
        states: Mapping[str, Any] | None = None,
        withhold=None,
        save: bool = True,
        scan: bool = True,
    ):
        self.vault = vault
        self.save = save
        # (this index) -> ids this view never shows, like private ones: a non-owner server's me/
        # pages not shared with work, a profile's out-of-scope playbooks, every page for a core-only
        # client (tools.keepfold.Keepfold._index_withheld). A filter at read time, not a missing row
        self.withhold = withhold
        self.catalog = catalog
        self.states: Mapping[str, Any] = states or {}
        self.day: str | None = None  # local day `states` are as of, for find(kind="due")
        self._store = IndexStore.open(vault, shared=save)
        self._own_store = not save  # a store of this view alone
        self._withheld: frozenset[str] = frozenset()
        self._wver = 0  # moves with `_withheld`: part of `gen` and of every cache below
        self._wname = f"w{next(_VIEWS)}"  # this view's temp table of withheld ids
        self._wbuilt = -1
        self._mem: sqlite3.Connection | None = None  # `_cut`'s one in-memory FTS5 table
        self._mem_lock = threading.Lock()
        weakref.finalize(self, _drop_temp, self._store, self._wname)
        self._over: dict[str, Any] = {}  # `_notes`, `_ids`, `_stats` as a copy sets them
        self._opened_gen = -1  # the store's gen once opened: later changes make the snapshot stale
        self._view = _Rows(self)
        self._saved_gen: int | None = None  # the store's gen when this view last wrote the snapshot
        self._pcache: tuple[tuple[int, int], frozenset[str]] | None = None
        self._memo: dict[str, tuple[int, Any]] = {}
        n = self.refresh(scan)  # scan=False: the caller knows the store was scanned a moment ago
        if self._ok() and not n:  # nothing changed since the store was opened: as saved
            self._store.rows()
            self._opened_gen = self._store.gen

    # ---- the store ------------------------------------------------------------

    @property
    def db(self):
        """The store's connection, shared by every view (use the methods, not raw SQL)."""
        return self._store.db

    def close(self) -> None:
        """Let go of what this view holds: a private store's memory (a view that never writes
        has no other use for it); a shared store stays for the other views."""
        if self._own_store:
            self._store.release()

    def refresh(self, scan: bool = True) -> int:
        """Bring the store level with the files, then read what other processes committed and
        apply `withhold`; returns how many pages changed. `scan=False`: only the files this
        process wrote since (no stat scan). Pages under a private domain or area count as
        private (planner.hidden, the views' rule)."""
        if not seams.allowed(self.vault.root, "read"):  # an empty listing would drop every page
            return 0
        st = self._store
        st.catalog = self.catalog
        # a store with a background scan (index_store.BG_SCAN_PAGES) is never scanned here
        n = len(st.sync(self.catalog, None if scan and not st.scanning() else ()))
        st.poll()
        self._settle_withhold()
        return n

    def _ok(self) -> bool:
        """May this view use the store? Not for a caller the business gate denies: it sees no
        page (a store that is open, or one in the registry from before the vault was marked,
        is not a way round), and a closed store is not opened or created for it."""
        # an unmarked vault skips the filter lookup (this runs once per row read in a loop)
        root = self.vault.root
        return not seams.business_mode(root) or seams.allowed(root, "read")

    def _scan(self) -> dict[Path, tuple[str, tuple[int, int]]]:
        """The page files on disk now: path -> (kind, (mtime_ns, size))."""
        return {Path(p): (k, (mt, sz)) for k, mt, sz, p in self._store._scan().values()}

    def _fresh(self) -> None:
        """Before a read: the files this process wrote, and other processes' commits."""
        st = self._store
        if st.pending():
            st.catalog = self.catalog
            st.sync(self.catalog, ())
        st.poll()

    def _settle_withhold(self) -> None:
        w = frozenset(self.withhold(self)) if self.withhold else frozenset()
        if w != self._withheld:
            self._withheld, self._pcache = w, None
            self._wver += 1

    def _not_withheld(self, col: str) -> str:
        """` AND <col> NOT IN (<this view's withheld ids>)` for a query on the store's tables,
        or "" when nothing is withheld. Call with the store's lock held."""
        if not self._withheld:
            return ""
        db = self._store.db
        have = db.execute(
            "SELECT 1 FROM temp.sqlite_master WHERE name = ?", (self._wname,)
        ).fetchone()
        if self._wbuilt != self._wver or not have:
            db.execute(
                f"CREATE TEMP TABLE IF NOT EXISTS {self._wname}(id TEXT PRIMARY KEY) WITHOUT ROWID"
            )
            db.execute(f"DELETE FROM temp.{self._wname}")
            # one JSON array, not a row per id: a core-only client withholds every page (50k
            # ids: executemany took 0.2-0.4 s, json_each about a tenth of that)
            db.execute(
                f"INSERT OR IGNORE INTO temp.{self._wname} SELECT value FROM json_each(?)",
                (json.dumps(sorted(self._withheld)),),
            )  # sorted: appends
            self._wbuilt = self._wver
        return f" AND {col} NOT IN (SELECT id FROM temp.{self._wname})"

    def _q(self, sql: str, args: tuple = (), col: str = "", col1: str = "") -> list:
        """The rows of `sql`, with `{nw}` where the filter on column `col` goes (this view's
        withheld ids; `{nw1}`: on `col1`)."""
        with self._store.lock:
            return self._store.db.execute(
                sql.format(
                    nw=self._not_withheld(col) if col else "",
                    nw1=self._not_withheld(col1) if col1 else "",
                ),
                args,
            ).fetchall()

    def page_sigs(self) -> dict[str, str]:
        """id -> "mtime_ns:size" of every live page (the night ledger's sig), withheld ones too."""
        return {
            i: f"{mt}:{sz}"
            for i, mt, sz in self._q("SELECT id, mtime_ns, size FROM pages WHERE state = 0")
        }

    def page_fingerprint(self) -> tuple:
        """(count, newest mtime_ns, summed sizes, summed mtime_ns >> 20, a hash of the ids) of the
        live pages: two statements, for a "nothing changed" compare (a sum of full mtimes would
        overflow; the ids catch a rename, which keeps the size and the mtime)."""
        row = tuple(
            self._q(
                "SELECT count(*), max(mtime_ns), sum(size), sum(mtime_ns >> 20) "
                "FROM pages WHERE state = 0"
            )[0]
        )
        ids = (
            self._q(
                "SELECT group_concat(id, char(10)) FROM (SELECT id FROM pages "
                "WHERE state = 0 ORDER BY id)"
            )[0][0]
            or ""
        )
        return (*row, hashlib.sha1(ids.encode()).hexdigest()[:16])

    def fts_top(self, match: str, limit: int) -> list[str]:
        """The ids of the best `limit` pages this view shows for the FTS5 expression `match`, by
        the weighted BM25 that `semantic` ranks with, ties in no set order."""
        if limit > 0 and (win := self._hot_win(match, int(limit), after=True)) is not None:
            return [i for _, i in win]
        return [
            i
            for i, _ in self._by_rowid(
                f"SELECT rowid, {BM25} AS s FROM fts WHERE fts MATCH ? ORDER BY s LIMIT "
                f"{int(limit)}",
                match,
            )
        ]

    # ---- the hot postings (keepfold.hot): exact BM25 from stored postings, else FTS5 ------------

    def hot_scores(self, words: list[tuple[str, bool]], mode: str):
        """(rowids, BM25 scores) of the pages `words` ((word, prefix), joined by "and" / "or")
        match, from the store's hot postings: FTS5's own scores, bit for bit, as numpy arrays. None
        when FTS5 must answer: no word of them is hot yet, a count the entries cannot give exactly,
        or an error (logged once). Withheld pages are in the result: they count in the IDF and
        the caller drops them after scoring."""
        try:
            return self._store.hot.scores(words, mode)
        except hot.Inexact:  # a count FTS5 does not reproduce here: its own answer
            return None
        except Exception as e:  # noqa: BLE001  (any failure: FTS5 answers, as it always did)
            hot.errors.append(type(e).__name__)
            if len(hot.errors) == 1:
                log.warning("hot postings off for a query (%s)", type(e).__name__)
            return None

    def _hot_all(self, match: str):
        if (p := hot.parse(match)) is None or not self._ok():
            return None
        return self.hot_scores(p[1], p[0])

    def _rowid_ids(self, rows: list[int]) -> Mapping[int, str]:
        ids = self._store.rowid_ids()
        return ids if all(r in ids for r in rows) else self._store.rowid_ids(fresh=True)

    def _hot_win(self, match: str, limit: int, after: bool = False) -> list[tuple[int, str]] | None:
        """`_win`'s answer for a plain AND / OR of words, from the hot postings; None: take FTS5.
        The best `limit` by (score, id), withheld pages dropped before the cut, or (`after`) from
        the cut like `fts_top`. A tie wider than TIE_WIDE takes FTS5's own handling."""
        self._fresh()
        got = self._hot_all(match)
        if got is None:
            return None
        rows, sc = got
        n, take, held = len(sc), limit + TIE_SPARE, self._withheld
        if not n:
            return []
        while True:
            if take < n:
                cand = np.flatnonzero(sc <= np.partition(sc, take - 1)[take - 1])
            else:
                cand = np.arange(n)
            if len(cand) > TIE_WIDE:
                return None
            rl, sl = rows[cand].tolist(), sc[cand].tolist()
            ids = self._rowid_ids(rl)
            ranked = sorted((s, ids[r], r) for r, s in zip(rl, sl, strict=True) if r in ids)
            if after:
                return [(r, i) for _, i, r in ranked[:limit] if i not in held]
            ranked = [x for x in ranked if x[1] not in held]
            if len(ranked) >= limit or take >= n:
                return [(r, i) for _, i, r in ranked[:limit]]
            take *= 4

    def _win(
        self, where: str, args: tuple, limit: int, score: str = "bm25(fts)"
    ) -> list[tuple[int, str]]:
        """(rowid, id) of the best `limit` pages for `where`, by `score`, then id. The SQL ranks
        rowids only: it reads no page text (a broad query matches thousands of pages), and `, id`
        would make SQLite read every match's id from the content view (50k pages: twice the
        time), so ids come from the store's rowid map, with a few rows to spare to break a tie
        here. A tie that runs past the spare rows takes `_tied`."""
        base = f"SELECT rowid, {score} FROM fts WHERE {where}{{nw}} ORDER BY {score}"
        with self._store.lock:
            rows = self._q(base + " LIMIT ?", (*args, limit + TIE_SPARE), "fts.id")
            if len(rows) > limit:
                edge = rows[limit - 1][1]
                if rows[-1][1] == edge:
                    return self._tied(where, args, limit, score)
                rows = [r for r in rows if r[1] <= edge]
            ids = self._ids_of(rows)
            ranked = sorted((s, ids[r], r) for r, s in rows if r in ids)
        return [(r, i) for _, i, r in ranked[:limit]]

    def _tied(self, where: str, args: tuple, limit: int, score: str) -> list[tuple[int, str]]:
        """`_win` when a tie runs past its spare rows: rank up to TIE_WIDE matches' rowids and
        break the tie here by id. A tie wider than TIE_WIDE, or cut by withheld pages, takes the
        exact query."""
        with self._store.lock:
            fetched = self._store.db.execute(
                f"SELECT rowid, {score} FROM fts WHERE {where} ORDER BY {score} LIMIT ?",
                (*args, TIE_WIDE),
            ).fetchall()
            ids, held = self._ids_of(fetched), self._withheld
            ranked = (
                sorted(
                    ((s, ids.get(r), r) for r, s in fetched if ids.get(r) not in held),
                    key=lambda x: x[:2],
                )
                if all(r in ids for r, _ in fetched)
                else []
            )
            win = ranked[:limit]
            # complete: every match was read, or the winners score below the last one read
            if len(win) == limit and (len(fetched) < TIE_WIDE or win[-1][0] < fetched[-1][1]):
                return [(r, i) for _, i, r in win]
            rows = self._q(
                f"SELECT rowid, {score} FROM fts WHERE {where}{{nw}} ORDER BY {score}, id LIMIT ?",
                (*args, limit),
                "fts.id",
            )
            ids = self._ids_of(rows)
            return [(r, ids[r]) for r, _ in rows if r in ids]

    def _cut(self, rowids: list[int], match: str, snippets: bool = True) -> dict[int, tuple]:
        """{rowid: (id, kind, title, snippet)} of these pages. The snippet is `SNIP` as `fts`
        cuts it, from an in-memory FTS5 table (same columns and tokenizer, never the store's own
        copy) that holds just these rows: SQLite then cuts a snippet per winner, not per match.
        `snippets=False`: an empty snippet. A rowid that is gone, or (with snippets)
        no longer a match, is left out."""
        if not rowids:
            return {}
        marks = ",".join("?" * len(rowids))
        with self._store.lock:
            rows = self._store.db.execute(
                f"SELECT {', '.join(_VIEW_COLS)} FROM fts_v WHERE rowid IN ({marks})", tuple(rowids)
            ).fetchall()
            self._store.remember_bodies(rowids)  # the origin tags that follow read them again
        base = {r[0]: (r[1], r[2], r[3], "") for r in rows}
        if not snippets or not rows:
            return base
        out = {}
        with self._mem_lock:
            if self._mem is None:
                self._mem = sqlite3.connect(":memory:", check_same_thread=False)
                cols = ", ".join(
                    c + (" UNINDEXED" if c in ("id", "kind") else "") for c in _FTS_COLS
                )
                self._mem.execute(
                    f'CREATE VIRTUAL TABLE fts USING fts5({cols}, tokenize="{FTS_TOKENIZE}")'
                )
            db = self._mem
            db.execute("DELETE FROM fts")
            db.executemany(
                f"INSERT INTO fts({', '.join(_VIEW_COLS)}) VALUES "
                f"({', '.join('?' * len(_VIEW_COLS))})",
                rows,
            )
            for r, snip in db.execute(f"SELECT rowid, {SNIP} FROM fts WHERE fts MATCH ?", (match,)):
                out[r] = (*base[r][:3], snip)
        return out

    @property
    def gen(self) -> int:
        """A number that changes when a page is added, changed or dropped (by any process, once
        seen) or this view's withheld set changes: `memo` keeps a fold while it holds."""
        self._fresh()
        return (self._store.gen << 20) | (self._wver & 0xFFFFF)

    @property
    def _notes(self) -> Mapping[str, dict]:
        return self._over["_notes"] if "_notes" in self._over else self._view

    @_notes.setter
    def _notes(self, value) -> None:  # semantic.fill_later gives its copy page tables of its own
        self._over = {**self._over, "_notes": value}

    @property
    def _ids(self) -> Mapping[Path, str]:
        if "_ids" in self._over:
            return self._over["_ids"]
        return self._store.files()[0] if self._ok() else {}

    @_ids.setter
    def _ids(self, value) -> None:
        self._over = {**self._over, "_ids": value}

    @property
    def _stats(self) -> Mapping[Path, tuple[int, int]]:
        if "_stats" in self._over:
            return self._over["_stats"]
        return self._store.files()[1] if self._ok() else {}

    @_stats.setter
    def _stats(self, value) -> None:
        self._over = {**self._over, "_stats": value}

    @property
    def _flagged(self) -> frozenset[str]:
        """Domains, areas and concepts with their own `private: true`."""
        return self._store.flagged() if self._ok() else frozenset()

    @property
    def playbook_scopes(self) -> dict[str, object]:
        """Playbook id -> its own `scope:` (None: all), for hidden and withheld ones too, so
        `withhold` can keep out the ones a client's profile does not allow."""
        return self._store.playbook_scopes() if self._ok() else {}

    @property
    def _private(self) -> frozenset[str]:
        """Pages no result may name: own `private: true`, hidden by a private parent, and what
        this view withholds."""
        st = self._store
        if not self._ok():
            return frozenset()
        key = (st.gen, self._wver)
        if self._pcache is None or self._pcache[0] != key:
            marks, rows = st.marked(), st.rows()
            held = frozenset(i for i in self._withheld if i in rows or i in marks)
            self._pcache = (key, frozenset(marks) | held)
        return self._pcache[1]

    @property
    def snapshot_path(self) -> Path:
        return self.vault.root / SNAPSHOT

    @staticmethod
    def _rel(path) -> str:
        # page paths are always <root>/<kind folder>/<id>.md; pathlib.relative_to cost ~1 s
        return f"{path.parent.name}/{path.name}"

    def _snapshot_data(self) -> dict:
        """The legacy snapshot (schema 1) of this view's pages: what the hooks and the dashboard
        still read until F2 moves them to the store. A page this view withholds is left out,
        as a hidden one always was (its own `private: true` is kept as a marker, but for a
        mistake, which `planner.hidden` hides)."""
        files = {}
        for rel, mt, sz, kind, id, state, fields, body, flags in self._q(
            "SELECT rel, mtime_ns, size, kind, id, state, fields, body, flags FROM pages "
            "WHERE state <> 2"
        ):
            key = f"{rel.rpartition('/')[0].rpartition('/')[2]}/{rel.rpartition('/')[2]}"
            if state == 0 and id not in self._withheld:
                files[key] = [mt, sz, kind, id, json.loads(fields), body]
            elif state == 1 and kind != "mistake" and (id not in self._withheld or flags & 1):
                files[key] = [mt, sz, kind, id, {"private": True, "flagged": bool(flags & 1)}]
        return {"schema": SNAPSHOT_SCHEMA, "files": files}

    @property
    def dirty(self) -> bool:
        """Compatibility, until F2 moves the snapshot's readers (the prime hook, the delta, the
        dashboard) to the store: is the legacy snapshot file behind this view? Missing, or a
        page changed in the store since this view last wrote it (or opened)."""
        if not self.save or not self.snapshot_path.is_file():
            return self.save
        self._fresh()
        return self._store.gen != (self._opened_gen if self._saved_gen is None else self._saved_gen)

    def save_snapshot(self) -> None:
        """Compatibility, until F2 moves the snapshot's readers to the store: write the legacy
        file from the store's pages. Only callers that ask do (a server's exit, the team
        snapshot job); the index never writes it on its own. A failure only logs."""
        if not self.save:
            return
        try:
            self._fresh()
            gen = self._store.gen
            with self.vault.lock():  # the lock creates .keepfold/
                self.vault.write_text(
                    self.snapshot_path, json.dumps(self._snapshot_data(), ensure_ascii=False)
                )
            self._saved_gen = gen
        except (VaultError, OSError) as e:
            log.warning("index snapshot not saved: %s", e)

    def memo(self, name: str, make):
        """`make()`, computed once per generation (`gen`: every page added or dropped makes
        a new one), for folds over the pages that every call would otherwise redo."""
        gen = self.gen  # read first: a page changed while `make` runs is a miss next time
        hit = self._memo.get(name)
        if hit is None or hit[0] != gen:
            hit = self._memo[name] = (gen, make())
        return hit[1]

    @property
    def lazy_bodies(self) -> bool:
        """Do this view's rows read their body from the store when asked (a vault above
        `index_store.lazy_above()` pages)? `row["body"]` works either way."""
        return self._ok() and "_notes" not in self._over and self._store.is_lazy()

    def iter_notes(self, kinds=None):
        """(id, row) of the pages this view shows (of `kinds`; None: all), each row with its
        `body` in it, for a pass over many pages. Resident: `_notes.items()`, as it was. Lazy: the
        bodies stream from the store (`IndexStore.iter_bodies`) one batch at a time and the row is
        a copy that holds its body, so the pass never holds more than a batch of text."""
        if not self.lazy_bodies:
            return iter(
                [kv for kv in self._notes.items() if kinds is None or kv[1]["kind"] in kinds]
            )
        self._fresh()
        return self._stream(kinds)

    def folded(self, name: str, kind: str, parse) -> dict[str, Any]:
        """id -> `parse(title, body)` for this view's pages of `kind` where it is not None, a fold
        over the bodies of that kind. Kept per page in the store (`IndexStore.folded`): a page
        added, changed or forgotten costs one parse, not a walk over every body. A copy of the
        page tables (`semantic.fill_later`'s) or a closed view walks its own pages instead."""
        if self._ok() and "_notes" not in self._over:
            self._fresh()
            return {
                i: v for i, v in self._store.folded(name, kind, parse).items() if i in self._view
            }
        return {
            i: v
            for i, n in self.iter_notes((kind,))
            if (v := parse(n["title"], n["body"])) is not None
        }

    def _stream(self, kinds):
        rows = self._view
        for id, body in self._store.iter_bodies(kinds):
            if (n := rows.get(id)) is not None:  # not withheld, not dropped since the batch
                yield id, {**n, "body": body}

    def visible(self, id: str) -> bool:
        """Is `id` a page this view may show (open, not private, not hidden, not withheld)?"""
        return id in self._view

    # ---- the graph and the phonetic arms, filtered ---------------------------------

    def edges_of(self, id: str) -> list[tuple[str, str]]:
        """(other id, link type) of the edges out of and into `id`, never to or from a page
        this view withholds (none at all for `id` if it is one)."""
        self._fresh()
        out = "SELECT dst, type FROM edges WHERE src = ?1" + (
            "{nw1}" if id not in self._withheld else " AND 0"
        )
        return self._q(
            out + " UNION SELECT src, type FROM edges WHERE dst = ?1{nw}", (id,), "src", "dst"
        )

    def _others(self, id: str) -> list[str]:
        """Ids one hop from `id` by any edge, in id order (`edges_of` without the types)."""
        out = "SELECT dst FROM edges WHERE src = ?1" + (
            "{nw1}" if id not in self._withheld else " AND 0"
        )
        return [
            r[0]
            for r in self._q(
                out + " UNION SELECT src FROM edges WHERE dst = ?1{nw}", (id,), "src", "dst"
            )
        ]

    def edges_into_kinds(self, kinds: tuple[str, ...]) -> list[tuple[str, str]]:
        """(src, dst) of the edges into a page of one of `kinds`, between pages this view shows."""
        self._fresh()
        marks = ",".join("?" * len(kinds))
        return self._q(
            "SELECT e.src, e.dst FROM edges e JOIN nodes n ON n.id = e.dst "
            f"WHERE n.kind IN ({marks}){{nw}}{{nw1}}",
            tuple(kinds),
            "e.src",
            "e.dst",
        )

    def edge_pairs(self) -> list[tuple[str, str]]:
        """(src, dst) of every edge between pages this view does not withhold (a page it
        shows may still link a private one)."""
        self._fresh()
        return self._q("SELECT src, dst FROM edges WHERE 1{nw}{nw1}", (), "src", "dst")

    def typed_edges(self) -> list[tuple[str, str, str]]:
        """(src, dst, type) of every typed (non-`mentions`) edge to a page that is there and
        open (`nodes` holds open pages only; an edge's src is always open). R60 G4's night."""
        return self._q(
            "SELECT e.src, e.dst, e.type FROM edges e JOIN nodes n ON n.id = e.dst "
            "WHERE e.type <> 'mentions'"
        )

    def _edge_dsts(self, id: str, type: str) -> list[str]:
        if id in self._withheld:
            return []
        return [
            r[0] for r in self._q("SELECT dst FROM edges WHERE src = ? AND type = ?", (id, type))
        ]

    def _edge_srcs(self, id: str, type: str, kind: str) -> list[str]:
        return [
            r[0]
            for r in self._q(
                "SELECT e.src FROM edges e JOIN nodes n ON n.id = e.src "
                "WHERE e.dst = ? AND e.type = ? AND n.kind = ?{nw} ORDER BY e.src",
                (id, type, kind),
                "e.src",
            )
        ]  # sorted: insertion order follows the OS's directory order (Linux: unsorted)

    def phon_match(self, match: str) -> list[tuple[str, float]]:
        """(id, PHON_BM25) of the `phon` rows matching `match`, pages this view shows only."""
        self._fresh()
        return self._q(
            f"SELECT p.id, {PHON_BM25} FROM phon CROSS JOIN pages p "
            "ON p.rowid = phon.rowid WHERE phon MATCH ?{nw}",
            (match,),
            "p.id",
        )

    def phw(self, match: str) -> list[tuple[str, float]]:
        """(id, PHW_BM25) of the `phw` rows matching `match`, pages this view shows only."""
        self._fresh()
        return self._q(
            f"SELECT p.id, {PHW_BM25} FROM phw CROSS JOIN pages p "
            "ON p.rowid = phw.rowid WHERE phw MATCH ?{nw}",
            (match,),
            "p.id",
        )

    def phw_match(self, match: str) -> list[str]:
        return [i for i, _ in self.phw(match)]

    def fts_ids(self, match: str) -> list[str]:
        """Ids of the pages this view shows that `match` finds in the full-text index."""
        return [i for i, _ in self._by_rowid("SELECT rowid, 0 FROM fts WHERE fts MATCH ?", match)]

    def fts_any(self, match: str) -> bool:
        self._fresh()
        return bool(self._q("SELECT 1 FROM fts WHERE fts MATCH ?{nw} LIMIT 1", (match,), "fts.id"))

    def fts_scores(self, match: str) -> list[tuple[str, float]]:
        """(id, BM25) of the pages this view shows that `match` finds."""
        self._fresh()
        if (got := self._hot_all(match)) is not None:
            rows, sc = got
            rl = rows.tolist()
            ids, held = self._rowid_ids(rl), self._withheld
            return [
                (i, s)
                for r, s in zip(rl, sc.tolist(), strict=True)
                if (i := ids.get(r)) is not None and i not in held
            ]
        return self._by_rowid(f"SELECT rowid, {BM25} FROM fts WHERE fts MATCH ?", match)

    def _by_rowid(self, sql: str, match: str) -> list[tuple[str, Any]]:
        """(id, 2nd column) of the pages this view shows among the `fts` rows that `sql` (a rowid
        and one more column) finds. Reading `fts.id` goes through the content view to each
        page's text (a broad query matches thousands of pages: 4 times the time), so the ids
        come from the store's rowid map."""
        self._fresh()
        with self._store.lock:
            rows = self._store.db.execute(sql, (match,)).fetchall()
            ids, held = self._ids_of(rows), self._withheld
        get = ids.get
        if not held:
            return [(i, x) for r, x in rows if (i := get(r)) is not None]
        return [(i, x) for r, x in rows if (i := get(r)) is not None and i not in held]

    def _ids_of(self, rows: list) -> Mapping[int, str]:
        """The store's rowid map, read again once if a rowid of `rows` is not in it."""
        ids = self._store.rowid_ids()
        return ids if ids.keys() >= {r[0] for r in rows} else self._store.rowid_ids(fresh=True)

    def fts_best(self, match: str, limit: int) -> list[str]:
        """The best `limit` ids for `match`, by rank then id."""
        self._fresh()
        return (
            [i for _, i in self._win("fts MATCH ?", (match,), limit, "rank")] if limit > 0 else []
        )

    def vocab(self, terms) -> tuple[int, dict[str, int]]:
        """(the pages this view shows, {term: how many of them hold it}) for the index terms in
        `terms`: X-ray's word counts. The shared index counts every page, so the withheld ones
        are taken off: their share is what `MATCH` finds among them."""
        self._fresh()
        terms = sorted(set(terms))
        with self._store.lock:
            db = self._store.db
            n = db.execute("SELECT count(*) FROM fts_docsize").fetchone()[0]
            db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS temp.vocab USING fts5vocab(main, fts, row)"
            )
            df = dict(
                db.execute(
                    "SELECT term, doc FROM temp.vocab WHERE term IN (SELECT value "
                    "FROM json_each(?))",
                    (json.dumps(terms),),
                )
            )
            if self._withheld:
                self._not_withheld("")  # builds the temp table
                held = f"IN (SELECT id FROM temp.{self._wname})"
                n -= db.execute(
                    f"SELECT count(*) FROM pages WHERE state = 0 AND id {held}"
                ).fetchone()[0]
                for t in df:
                    df[t] -= db.execute(
                        f"SELECT count(*) FROM fts WHERE fts MATCH ? AND fts.id {held}", (f'"{t}"',)
                    ).fetchone()[0]
        return n, df

    # ---- states -----------------------------------------------------------

    def _state(self, id: str) -> str:
        return getattr(self.states.get(id), "state", None) or "not_started"

    def _hit(self, id: str, kind: str, title: str, snippet: str, query: str = "") -> dict:
        state = self._state(id) if kind == "concept" else None
        summary = self._notes[id]["fields"].get("summary")
        snippet = _shown(snippet, summary, query)
        return {
            "id": id,
            "kind": kind,
            "title": title,
            **({"summary": _one_line(str(summary))} if summary else {}),
            "state": state,
            "glyph": GLYPH.get(state, ""),
            "snippet": _one_line(snippet),
        }

    def _state_ids(self, kind: str) -> list[str]:
        concepts = [
            r[0]
            for r in self._q(
                "SELECT id FROM nodes WHERE kind = 'concept'{nw} ORDER BY id", (), "id"
            )
        ]
        from keepfold import planner  # lazy: planner imports catalog, which imports this module

        if kind == "due":
            from keepfold.events import local_day

            day = self.day or local_day(dt.datetime.now(dt.UTC))
            due = [c for c in concepts if planner.is_due(self.states.get(c), day)]
            nd = {c: getattr(self.states.get(c), "next_due", None) for c in due}
            return sorted(due, key=lambda c: (nd[c] is None, str(nd[c] or "")))
        if kind == "weak":
            return [
                c
                for c in concepts
                if self._state(c) == "learning"
                or getattr(self.states.get(c), "open_mistakes", None)
            ]

        def requires(c):
            return SimpleNamespace(requires=self._edge_dsts(c, "requires"))

        return [c for c in concepts if planner.is_ready(self._state(c), requires(c), self.states)]

    # ---- find -------------------------------------------------------------

    def find(
        self,
        query: str = "",
        kind: str | None = None,
        limit: int = MAX_HITS,
        any_word: bool = False,
        keep=None,
        syntax: bool = False,
        snippets: bool = True,
    ) -> list[dict]:
        """FTS hits, or a state list; `keep(id)` (a date or source filter) is applied before
        the limit. `snippets=False` leaves each FTS hit's snippet empty (the SQL then cuts none,
        which is most of its cost over many matches): `snippets_for` fills the winners in. A
        state list keeps its snippets."""
        if not seams.allowed(self.vault.root, "read"):  # at each use: an Index may be shared
            return []
        if kind is not None and kind not in NOTE_KINDS + STATE_KINDS:
            raise VaultError(
                "invalid_argument", f"kind must be one of {', '.join(NOTE_KINDS + STATE_KINDS)}."
            )
        try:
            limit = max(1, min(MAX_HITS, int(limit)))
        except TypeError, ValueError:
            limit = MAX_HITS
        self._fresh()
        match = fts_query(query, any_word, syntax)
        if kind in STATE_KINDS:
            ids = self._state_ids(kind)
            if match:
                ranked = {
                    r[0]: r[1]
                    for r in self._q(
                        f"SELECT id, {SNIP} FROM fts WHERE fts MATCH ? AND kind = 'concept'{{nw}}",
                        (match,),
                        "fts.id",
                    )
                }
                ids = [i for i in ids if i in ranked]
            ids = [i for i in ids if keep is None or keep(i)]
            hits = []
            for i in ids[:limit]:
                n = self._notes[i]
                hits.append(
                    self._hit(
                        i, n["kind"], n["title"], ranked[i] if match else _preview(n["body"]), query
                    )
                )
            return hits
        if not match:
            return []
        where = "fts MATCH ?" + (" AND kind = ?" if kind else "")
        args = (match, kind) if kind else (match,)
        if keep is None:
            win = self._hot_win(match, limit) if kind is None else None
            if win is None:
                win = self._win(where, args, limit, BM25)
        else:  # every match, by score then id (the ids from the rowid map, not the SQL)
            with self._store.lock:
                rows = self._q(
                    f"SELECT rowid, {BM25} FROM fts WHERE {where}{{nw}} ORDER BY {BM25}",
                    args,
                    "fts.id",
                )
                ids = self._ids_of(rows)
            ranked = sorted((s, ids[r], r) for r, s in rows if r in ids)
            win = list(itertools.islice(((r, i) for _, i, r in ranked if keep(i)), limit))
        cut = self._cut([r for r, _ in win], match, snippets)
        return [self._hit(*cut[r], query) for r, _ in win if r in cut]

    def snippets_for(
        self, ids: list[str], query: str, any_word: bool = False, syntax: bool = False
    ) -> dict[str, str]:
        """{id: the snippet `find` shows} for these hits of the same query (they came from
        `find(..., snippets=False)`): one SQL cut per id, by row, not per match. An id that is
        gone, withheld or no longer a match is left out."""
        match = fts_query(query, any_word, syntax)
        if not (ids and match and seams.allowed(self.vault.root, "read")):
            return {}
        # no `_fresh`: the ids come from a find that just ran. By rowid, because a join on
        # `p.id` makes SQLite cut a snippet from every match; `rowid IN` seeks each row.
        marks = ",".join("?" * len(ids))
        rowid = dict(
            self._q(f"SELECT rowid, id FROM pages WHERE id IN ({marks}){{nw}}", tuple(ids), "id")
        )
        if not rowid:
            return {}
        out = {}
        for id, _, _, snip in self._cut(list(rowid), match).values():
            n = self._notes.get(id)
            if n is not None:
                out[id] = _one_line(_shown(snip, n["fields"].get("summary"), query))
        return out

    def problems(self, query: str = "", limit: int = MAX_HITS, syntax: bool = False) -> list[dict]:
        """Problems, todo first, then attempted, then solved. A query keeps the problems whose
        own text matches or that link a concept (`concepts:`) whose title or id matches."""
        if not seams.allowed(self.vault.root, "read"):
            return []
        self._fresh()
        ids = [i for i, n in self._notes.items() if n["kind"] == "problem"]
        if match := fts_query(query, syntax=syntax):
            hit = {
                r[0]
                for r in self._q(
                    "SELECT id FROM fts WHERE fts MATCH ? AND kind = 'problem'{nw}",
                    (match,),
                    "fts.id",
                )
            }
            hit |= {
                r[0]
                for r in self._q(  # concepts by title, not body
                    "SELECT id FROM fts WHERE fts MATCH ? AND kind = 'concept'{nw}",
                    (f"{{title aliases}} : ({match})",),
                    "fts.id",
                )
            }
            words = [w.lower() for w in re.findall(r"\w+", query)]
            ids = [
                i
                for i in ids
                if i in hit
                or any(
                    t in hit or all(w in t for w in words) for t in self._edge_dsts(i, "concepts")
                )
            ]
        rank = {"todo": 0, "attempted": 1, "solved": 2}
        ids.sort(key=lambda i: (rank.get(self._notes[i]["fields"].get("status"), 1), i))
        return [
            {
                **self._hit(i, "problem", self._notes[i]["title"], ""),
                "status": self._notes[i]["fields"].get("status"),
            }
            for i in ids[:limit]
        ]

    def title_matches(self, title: str, kind: str | None, limit: int = 3) -> list[str]:
        """Ids of `kind` (None: any kind) whose title or aliases hold every word of `title`
        (prefix, any case); bodies are not searched, so a note that merely mentions the words
        is no match."""
        match = fts_query(title)
        if not match or not seams.allowed(self.vault.root, "read"):
            return []
        self._fresh()
        return [
            i
            for _, i in self._win(
                "fts MATCH ?" + (" AND kind = ?" if kind else ""),
                (f"{{title aliases}} : ({match})", *([kind] if kind else [])),
                limit,
                BM25,
            )
        ]

    def related(self, query: str, limit: int = 5) -> list[dict]:
        """FTS hits on `query`, then one graph hop around the top three; any kind, no private."""
        hits = self.find(query, None, MAX_HITS)
        seen = {h["id"] for h in hits}
        for h in hits[:3]:
            for i in self._others(h["id"]):
                if i not in seen and i in self._notes:
                    seen.add(i)
                    n = self._notes[i]
                    hits.append(self._hit(i, n["kind"], n["title"], ""))
        return hits[:limit]

    # ---- read -------------------------------------------------------------

    def _resolve(self, id: str) -> str:
        if id in self._notes:
            return id
        kinds = ("domain", "area", "concept")
        try:
            r = self.catalog.resolve(id, kinds)
            if r in self._notes:
                return r
        except VaultError:
            pass
        raise VaultError(
            "unknown_id",
            f"No note '{id}'; check the id with find.",
            [s for s in self.catalog.suggest(id, kinds) if s in self._notes],
        )

    def _visible(self, ids: list[str]) -> list[str]:
        private = self._private
        return [i for i in ids if i not in private]

    def linked_mistakes(self, id: str) -> list[str]:
        """Ids the note's `mistakes:` names, then mistake notes whose `concepts:` name it."""
        if not seams.allowed(self.vault.root, "read"):
            return []
        self._fresh()
        mistakes = self._visible(self._edge_dsts(id, "mistakes"))
        return mistakes + [
            m
            for m in self._visible(self._edge_srcs(id, "concepts", "mistake"))
            if m not in mistakes
        ]

    def _parent(self, id: str) -> str | None:
        """The page's frontmatter `parent`, else its catalog entry's."""
        row = self._q("SELECT parent FROM pages WHERE id = ?", (id,))
        if row and row[0][0] is not None:
            return row[0][0] or None
        entry = getattr(self.catalog, "entries", {}).get(id)
        return entry.parent if entry else None

    def read(
        self,
        id: str,
        sections: list[str] | None = None,
        at: int | str | None = None,
        window: int | None = None,
        drop=None,
    ) -> dict:
        """A note within READ_CAP_CHARS. `at` (an offset in the body, or a heading) and
        `window` (characters) read a part of it (RR-12). A read cut short ends with the rest's
        headings and gives `next_at`, the offset to read on from (not for `sections`). `drop`
        (body -> body) takes lines out first, so offsets, windows and sections see the rest."""
        if not seams.allowed(self.vault.root, "read"):  # as a missing page, with no suggestions
            raise VaultError("unknown_id", f"No note '{id}'; check the id with find.")
        self._fresh()
        id = self._resolve(str(id))
        n = self._notes[id]
        body = drop(n["body"]) if drop else n["body"]
        end = len(body.rstrip())
        lo = None  # where the shown text starts in the body; None for sections
        if sections:
            if at is not None or window is not None:
                raise VaultError("invalid_argument", "Pass sections, or at/window, not both.")
            lines = body.splitlines(keepends=True)
            parts = []
            for h in sections:
                start, stop = _section(lines, h)
                parts.append("".join(lines[start - 1 : stop]).rstrip())
            text = "\n\n".join(parts)
        else:
            lo = _offset(body, at) if at is not None else len(body) - len(body.lstrip())
            hi = end
            if window is not None:
                try:
                    size = max(WINDOW_MIN, min(READ_CAP_CHARS, int(window)))
                except TypeError, ValueError:
                    raise VaultError(
                        "invalid_argument", "window must be a number of characters."
                    ) from None
                if lo + size < end:  # end at a line end when one is in the window's second half
                    nl = body.rfind("\n", lo + size // 2, lo + size)
                    hi = nl + 1 if nl > 0 else lo + size  # the newline too: next_at starts a line
            text = body[lo:hi]
        # shown first, so the cap never cuts it; a later window of the page goes without
        head = (
            f"Summary: {n['fields']['summary']}\n\n"
            if n["fields"].get("summary") and at is None
            else ""
        )
        parent = self._parent(id)
        mistakes = self.linked_mistakes(id)
        st = self.states.get(id)
        next_due = getattr(st, "next_due", None)
        result = {
            "id": id,
            "kind": n["kind"],
            "title": n["title"],
            "state": self._state(id) if n["kind"] == "concept" else None,
            "fields": {k: v for k, v in n["fields"].items() if not k.startswith("keepfold_")},
            "text": "",
            "neighbours": {
                "parent": parent if parent not in self._private else None,
                "requires": self._visible(self._edge_dsts(id, "requires")),
                "required_by": self._visible(self._edge_srcs(id, "requires", "concept")),
                "mistakes": mistakes,
                "problems": self._visible(self._edge_srcs(id, "concepts", "problem")),
            },
            "open_mistakes": [str(m) for m in getattr(st, "open_mistakes", None) or []],
            "next_refresh": _plain(next_due) if next_due is not None else None,
        }

        def show(shown: str, cut: bool) -> int:
            """Set the text and `next_at`; returns the JSON size over the cap."""
            nxt = None if lo is None or not (cut or lo + len(shown) < end) else lo + len(shown)
            rest = _rest(body, nxt) if nxt is not None else TRUNCATED if cut else ""
            result["text"] = _wrap(id, head + shown.rstrip() + rest)
            result.pop("next_at", None)
            if nxt is not None:
                result["next_at"] = nxt
            return len(json.dumps(result, ensure_ascii=False)) - READ_CAP_CHARS

        over = show(text, False)
        while over > 0 and text:
            # JSON escapes make the size non-linear in the cut, so trim until it fits, at a
            # line end when one is in the kept half (the next read starts on a whole line);
            # halved while far over, since escapes make `over` count more than the text holds
            text = text[
                : len(text) // 2
                if over > len(text) // 2
                else max(0, len(text) - over - len(TRUNCATED))
            ]
            nl = text.rfind("\n")
            text = text[: nl + 1] if nl > len(text) // 2 else text
            over = show(text, True)
        return result
