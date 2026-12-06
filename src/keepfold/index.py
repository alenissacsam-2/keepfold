"""In-memory SQLite index with FTS5, nodes and edges, rebuilt from a stat-scan per process.
Unchanged files load from `.keepfold/index-snapshot.json` instead of being parsed again.

Backs `keepfold_find` and `keepfold_read` (docs/tools.md). Notes with `private: true`, and catalog
entries under a private domain or area (`planner.hidden`), never enter the index, so neither
tool can return them.
"""

from __future__ import annotations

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
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from keepfold import seams, translit
from keepfold.levels import GLYPH
from keepfold.textnorm import (
    HAN_RE,
    MARKS,
    WORD_RE,
    han_bigrams,
    han_fold,
    han_text,
    normalize_for_search,
)
from keepfold.vault import (
    HEADING_RE,
    ID_RE,
    Note,
    Vault,
    VaultError,
    _section,
    is_private,
    parse_error,
    warm,
)

log = logging.getLogger(__name__)

GLYPHS = GLYPH  # mcp_server imports this name
NOTE_KINDS = ("concept", "area", "domain", "mistake", "problem", "assessment", "application",
              "resource", "note", "project", "decision", "journal", "loop", "track")
STATE_KINDS = ("due", "weak", "ready")
EDGE_KEYS = ("parent", "areas", "requires", "related", "mistakes", "concepts", "tests", "covers",
             "applies", "decisions", "project", "assessments", "application")
SNAPSHOT = ".keepfold/index-snapshot.json"  # parsed notes keyed by (mtime_ns, size); JSON only
SNAPSHOT_SCHEMA = 1
SNAPSHOT_MIN = 50  # a refresh that parsed at least this many files saves the snapshot
MAX_HITS = 8
SNIPPET = 120
READ_CAP_CHARS = 1200 * 4  # ~1.2k tokens at chars/4
TRUNCATED = "\n[truncated]"
WINDOW_MIN = 200  # keepfold_read(window=): the smallest window, in characters
OUTLINE = 8  # headings a cut read lists of the rest
WIKILINK_RE = re.compile(r"^\[\[([^\]|#^]+)(?:[|#^][^\]]*)?\]\]$")
LINK_RE = re.compile(r"\[\[([^\]]+)\]\]")  # a [[link]] anywhere in text
FENCE_RE = re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.M | re.S)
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

# SEARCH3a: every script's combining marks (vowel signs, viramas, harakat: textnorm.MARKS) are
# word characters, not separators; remove_diacritics 2 still folds Latin accents (café -> cafe).
# The table lives in memory and is filled afresh each process (the snapshot keeps raw note
# text), so a tokenizer change needs no on-disk rebuild.
SCHEMA = f"""
CREATE VIRTUAL TABLE fts USING fts5(id UNINDEXED, kind UNINDEXED, title, aliases, headings,
                                    body, hnames, hbody, summary,
                                    tokenize="unicode61 remove_diacritics 2 tokenchars '{MARKS}'");
CREATE VIRTUAL TABLE phon USING fts5(id UNINDEXED, names, body, latin,
                                     tokenize="unicode61 remove_diacritics 2");
CREATE VIRTUAL TABLE phw USING fts5(id UNINDEXED, words, tokenize="unicode61");
CREATE TABLE nodes(id TEXT PRIMARY KEY, kind TEXT, title TEXT, parent TEXT, domain TEXT);
CREATE TABLE edges(src TEXT, dst TEXT, type TEXT);
CREATE INDEX edges_src ON edges(src);
CREATE INDEX edges_dst ON edges(dst);
"""


def _plain(v):
    """ruamel values to JSON-safe Python values."""
    if type(v) is str:  # most leaves, and every one of a snapshot's: skip the ABC checks
        return v
    if isinstance(v, Mapping):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, int):
        return int(v)
    if isinstance(v, float):
        return float(v)
    return str(v)


def _snap_note(e, path, kind: str, stat) -> Note | None:
    """The note as snapshot entry `e` holds it while its (mtime_ns, size) still equal `stat`;
    else None. A private entry has no fields or body: it only marks the id private."""
    if not (isinstance(e, list) and len(e) in (5, 6) and e[:2] == list(stat)
            and e[2] == kind and e[3] == path.stem and isinstance(e[4], dict)):
        return None
    if len(e) == 5:
        return Note(path, kind, path.stem, {"private": True}, "") \
            if e[4].get("private") is True else None
    return Note(path, kind, path.stem, e[4], e[5]) if isinstance(e[5], str) else None


def snapshot_lookup(vault: Vault, kinds):
    """A vault.iter_notes `snap` for a read-only walk of `kinds` in a cold process (tools/list's
    hidden words): a note the parse cache lacks comes from the index snapshot while it still
    matches, its values JSON. None when every note is cached or the snapshot would cost more
    than the YAML parses it saves (~4.5 ms a note against ~10 ms a MB of snapshot)."""
    from keepfold import vault as vault_mod

    if not seams.allowed(vault.root, "read"):
        return None
    cold = sum(p not in vault_mod._PARSED for k in kinds for p in vault.note_paths(k))
    try:
        if not cold or (vault.root / SNAPSHOT).stat().st_size > cold * 200_000:
            return None
        data = json.loads((vault.root / SNAPSHOT).read_bytes())
        files = data["files"] if data.get("schema") == SNAPSHOT_SCHEMA else None
    except (OSError, ValueError, AttributeError, KeyError):
        return None
    if not isinstance(files, dict):
        return None
    return lambda path, kind, stat: _snap_note(files.get(Index._rel(path)), path, kind, stat)


def _target(raw) -> str | None:
    """'[[x]]', 'x', 'concept:x', '[[x|label]]', '[[x#heading]]' or '[[x^block]]' to the id
    'x'; None if it is not an id. The one link-target parser (audit F25)."""
    s = str(raw).strip()
    m = WIKILINK_RE.match(s)
    if m:
        s = m.group(1).strip()
    s = s.split(":", 1)[1] if ":" in s else s
    return s if ID_RE.fullmatch(s) else None


def link_targets(text: str) -> list[str]:
    """The ids of the [[links]] in `text`, in order, by `_target`'s rules."""
    return [t for m in LINK_RE.finditer(text) if (t := _target(f"[[{m.group(1)}]]"))]


def aliases(fields: Mapping) -> list[str]:
    """A page's `aliases:` (Obsidian's convention: a YAML list or one string), stripped, empty
    ones dropped. Untrusted note text, like a title."""
    a = fields.get("aliases") or []
    return [s for x in (a if isinstance(a, (list, tuple)) else [a])
            if x is not None and (s := str(x).strip())]


def _edge_targets(value) -> list[str]:
    items = value.keys() if isinstance(value, Mapping) else \
        value if isinstance(value, (list, tuple)) else [value]
    return [t for t in (_target(x) for x in items if x is not None) if t]


STOPWORDS = frozenset(
    "a an and are as at be but by can do does for from how i in is it its me my of on or so "
    "that the this to was what when where which who why will with you your".split())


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
    literal = " OR ".join(_word(t, True) for t in words if t.lower() not in STOPWORDS) \
        if any_word else " ".join(_word(t, False) for t in words)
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
_LT = "".join(map(chr, (0x3C, 0xAB, 0x2C2, 0x1438, 0x2039, 0x2329, 0x226E, 0x276E, 0x27E8,
                        0x3008, 0xFE3F, 0xFE64, 0xFF1C)))  # every char keyed "<" (tested)
_LT_RE = re.compile(f"[{re.escape(_LT)}]")
_FOLD = str.maketrans({c: k for k, cs in {  # Cyrillic, Greek, Armenian, small caps, digits
    "<": tuple(map(ord, _LT)), "/": (0x5C, 0x2044, 0x2215, 0x2571, 0x29F8),
    "a": (0x430,), "c": (0x441,), "d": (0x501, 0x1D05), "e": (0x435, 0x3B5, 0x1D07),
    "i": (0x456, 0x3B9), "k": (0x43A, 0x3BA), "m": (0x43C,),
    "n": (0x43F, 0x3B7, 0x3BD, 0x578, 0x274), "o": (0x43E, 0x3BF, 0x585, 0x1D0F, 0x30),
    "p": (0x440, 0x3C1), "r": (0x433, 0x280), "s": (0x455, 0xA731, 0x35),
    "t": (0x442, 0x3C4, 0x1D1B, 0x37), "u": (0x3C5, 0x3BC, 0x57D, 0x1D1C),
    "x": (0x445, 0x3C7), "y": (0x443,),
    "_": (0x2581,)}.items() for c in cs})  # DeepSeek's tokens (U+FF5C is "|" by NFKD)
_SKIP_CATS = {"Cc", "Cf", "Mn", "Me", "Pc", "Pd", "Zl", "Zp", "Zs"}
_BLANKS = set(map(chr, (0x115F, 0x1160, 0x2800, 0x3164, 0xFFA0)))  # letters that render blank
_TAGS = ("untrustednote", "/untrustednote")


@functools.lru_cache(maxsize=4096)
def _key(ch: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", ch).casefold().translate(_FOLD)
                   if c not in _BLANKS and unicodedata.category(c) not in _SKIP_CATS)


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
            out += [text[last:m.start()], "&lt;"]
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
    raise VaultError("invalid_argument", f"Heading '{str(at)[:80]}' is not in the note; pass "
                     "an existing heading or an offset.")


def _rest(body: str, cut: int) -> str:
    """RR-12: the end of a read cut at `cut`: how much is left and the rest's headings."""
    heads = [ln.strip() for ln in body[cut:].splitlines() if HEADING_RE.match(ln)]
    more = len(body.rstrip()) - cut
    return (f"\n[truncated: {more:,} more characters"
            + ("; the rest's headings:]\n" + "\n".join(heads[:OUTLINE])
               + (f"\n(+{len(heads) - OUTLINE} more headings)" if len(heads) > OUTLINE else "")
               if heads else "]"))


def _one_line(text: str, n: int = SNIPPET) -> str:
    s = " ".join(text.split())
    if len(s) <= n:
        return s
    k = n - 1  # never inside a letter: dropping a vowel sign or a virama's partner shows another
    while k and (unicodedata.category(s[k])[0] == "M" or unicodedata.combining(s[k - 1]) == 9
                 or "‌" <= s[k] <= "‍" or "‌" <= s[k - 1] <= "‍"):
        k -= 1
    return s[:k] + "…"


@functools.cache
def _folds() -> str | None:
    """The stamp of the snapshot's `phon` rows (each page's translit.columns): a hash of the
    code that makes them (translit, textnorm's normalize_for_search, this module's call), so
    a fold change computes them again. None when a source cannot be read: then never kept."""
    from keepfold import textnorm
    h = hashlib.sha256()
    try:
        for f in (translit.__file__, textnorm.__file__, __file__):
            h.update(Path(f).read_bytes())
    except (OSError, TypeError):
        return None
    return h.hexdigest()[:16]


class Index:
    def __init__(self, vault: Vault, catalog, states: Mapping[str, Any] | None = None,
                 withhold=None, save: bool = True):
        self.vault = vault
        self.save = save  # False (the app's dry run): never write the snapshot
        # (this index) -> ids kept out like hidden ones (so out of the snapshot too): a non-owner
        # server's me/ pages not shared with work, a profile's out-of-scope playbooks
        # (mcp_server.Keepfold._index_withheld)
        self.withhold = withhold
        self.catalog = catalog
        self.states: Mapping[str, Any] = states or {}
        self.day: str | None = None  # local day `states` are as of, for find(kind="due")
        # the server builds the index in a start-up thread, then uses it on the loop thread only
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.executescript(SCHEMA)
        self._stats: dict = {}  # path -> (mtime_ns, size)
        # the last scan's str -> Path: a reused Path keeps its parsed parts and hash, which
        # cost more than the scan itself to rebuild for every page on every call
        self._paths: dict[str, Path] = {}
        self._ids: dict = {}  # path -> id it was indexed under
        self._notes: dict[str, dict] = {}  # id -> {kind, title, fields, body}
        self._rowid: dict[str, int] = {}  # id -> fts rowid: a delete by the UNINDEXED id scans
        self._private: set[str] = set()
        self._flagged: set[str] = set()  # domains, areas, concepts with their own private: true
        self._hidden: set[str] = set()  # planner.hidden as of the last refresh
        self._mistakes: dict[str, Note] = {}  # id -> mistake note, private ones too
        self._held: dict[str, Note] = {}  # id -> its note, private only by `_hidden`: lifting
        # that re-adds it from here, without a parse
        # id -> (body, names, search columns, phonetic columns, phw words): a page re-added with
        # the same body object (a withhold switch, as the X-ray's dry runs do) skips the folds
        self._derived: dict[str, tuple] = {}
        # relpath -> a page's translit.columns as the snapshot kept them (its `phon` rows, when
        # their stamp is `_folds()`'s); id -> (the body they fold, them) once its entry loads:
        # both for the first refresh only (~0.2 s of folds a 1,000 pages)
        self._phon_rows: dict = {}
        self._pre: dict[str, tuple] = {}
        # rowid -> (id, its phw words) not yet in `phw`: `phw()` inserts them on its first query
        # (SEARCH5 reads phw only for a Latin word fts lacks), so a start skips them
        self._phw_todo: dict[int, tuple[str, str]] = {}
        self._phw_lock = threading.Lock()
        # playbook id -> its own `scope:` (None: all), parsed even while hidden, so `withhold`
        # can keep out the ones a client's profile does not allow (access.scope_own)
        self.playbook_scopes: dict[str, object] = {}
        self.dirty = False  # the snapshot on disk is behind this index
        self.gen = 0  # bumped by every _add and _drop: `memo` keeps a fold while it holds
        self._memo: dict[str, tuple[int, Any]] = {}
        self._refolded = 0  # snapshot pages whose phon rows the last refresh folded again
        self._snap = self._load_snapshot()  # relpath -> entry; read by the first refresh only
        self.refresh()

    # ---- building ---------------------------------------------------------

    def _scan(self) -> dict:
        out, known, self._paths = {}, self._paths, {}
        for kind in self.vault.KIND_DIRS:
            for e in self.vault.note_entries(kind):
                if ID_RE.fullmatch(e.name[:-3]):  # the stem: note_entries ends each in .md
                    try:
                        # the listing's own data on Windows (a tenth of a stat per file); a
                        # real stat on Linux and macOS.
                        # shortcut: a file still open for writing on Windows may show its old
                        # (mtime_ns, size) until it is closed; the first call after the close
                        # re-reads it. Upgrade to os.stat per file if a writer that keeps
                        # pages open appears.
                        st = e.stat()
                    except OSError:
                        continue
                    path = self._paths[e.path] = known.get(e.path) or Path(e.path)
                    out[path] = (kind, (st.st_mtime_ns, st.st_size))
        return out

    def refresh(self) -> int:
        """Re-index files whose (mtime_ns, size) changed, and drop deleted ones. Pages under a
        private domain or area count as private (planner.hidden, the views' rule)."""
        if not seams.allowed(self.vault.root, "read"):  # an empty listing would drop every page
            return 0
        self._parsed = self._refolded = 0
        n = self._refresh()
        if self._snap:  # entries for files that are gone
            self.dirty = True
        self._snap, self._phon_rows, self._pre = {}, {}, {}
        # a snapshot without its pages' phon rows (an older Keepfold's, a fold change) is
        # saved with them at once; else every process folds them again (~4 s on 6k pages)
        if self._parsed >= SNAPSHOT_MIN or (self._refolded and _folds()):
            self.save_snapshot()
        return n

    def memo(self, name: str, make):
        """`make()`, computed once per generation (`gen`: every page added or dropped makes a
        new one), for folds over the pages that every call would otherwise redo."""
        gen = self.gen  # read first: a page changed while `make` runs is a miss next time
        hit = self._memo.get(name)
        if hit is None or hit[0] != gen:
            hit = self._memo[name] = (gen, make())
        return hit[1]

    def _refresh(self) -> int:
        from keepfold import planner  # lazy: planner imports catalog, which imports this module

        seen = self._scan()
        n = 0
        fresh = [p for p, (_, st) in seen.items()
                 if self._stats.get(p) != st and self._rel(p) not in self._snap]
        if len(fresh) > 32:  # a build, not a one-file refresh: open them side by side first
            warm(fresh)
        with self.db:
            for path in [p for p in self._stats if p not in seen]:
                self._derived.pop(self._ids.get(path), None)
                self._drop(self._ids.pop(path, None))
                del self._stats[path]
                self.dirty = True
                n += 1
            for path, (kind, stat) in seen.items():
                if self._stats.get(path) == stat:
                    continue
                self._drop(self._ids.pop(path, None))
                self._stats[path] = stat
                n += 1
                note = self._from_snapshot(path, kind, stat)
                if note is None:
                    self._parsed += 1
                    self.dirty = True
                    try:
                        note = self._parse(path, kind)
                    except Exception as e:  # YAML, fence, encoding or containment errors
                        log.warning("not indexing %s: %s", path, parse_error(e))
                        continue
                self._ids[path] = note.id
                self._add(note)
        # From the flags just indexed, not a second vault walk: that would cost ~3x per refresh.
        hidden = planner.hidden(self.vault, self.catalog, self._flagged,
                                self._mistakes.values()) | (
            self.withhold(self) if self.withhold else set())
        if hidden != self._hidden:  # privacy inherited or lifted: re-add those pages once
            changed = hidden ^ self._hidden
            self._hidden, self.dirty = hidden, True  # hidden pages stay out of the snapshot
            with self.db:  # from the rows already parsed, not the files: a withhold switch
                for path, id in self._ids.items():  # (the X-ray's dry runs) flips thousands
                    if id not in changed or id in self._flagged:  # flagged stay private anyway
                        continue
                    if (note := self._held.get(id)) is None and (e := self._notes.get(id)):
                        # the snapshot's own form of a page (its _snapshot_data row)
                        note = Note(path, e["kind"], id, e["fields"], e["body"])
                    if note is not None:  # else its own private: true keeps it private anyway
                        self._add(note)
                        n += 1
        return n

    # ---- snapshot -----------------------------------------------------------

    @property
    def snapshot_path(self) -> Path:
        return self.vault.root / SNAPSHOT

    @staticmethod
    def _rel(path) -> str:
        # _scan paths are always <root>/<kind folder>/<id>.md; pathlib.relative_to cost ~1 s
        return f"{path.parent.name}/{path.name}"

    def _load_snapshot(self) -> dict:
        p = self.snapshot_path
        if not p.is_file() or not seams.allowed(self.vault.root, "read"):
            return {}
        try:
            data = json.loads(p.read_bytes())  # JSON, never pickle: loading runs no vault code
            if data.get("schema") != SNAPSHOT_SCHEMA or not isinstance(data.get("files"), dict):
                raise ValueError(f"schema {data.get('schema')!r}, want {SNAPSHOT_SCHEMA}")
            ph = data.get("phon")  # an older Keepfold's snapshot has none: it folds again
            if isinstance(ph, dict) and isinstance(ph.get("rows"), dict) and (
                    stamp := _folds()) and ph.get("stamp") == stamp:
                self._phon_rows = ph["rows"]
            return data["files"]
        except (OSError, ValueError, AttributeError) as e:
            log.warning("index snapshot ignored, rebuilding it: %s", e)
            self.dirty = True
            return {}

    def _from_snapshot(self, path, kind: str, stat) -> Note | None:
        """The note as the snapshot holds it when its (mtime_ns, size) still match; else None.
        A private entry has no fields or body: it only marks the id private (and flagged)."""
        rel = self._rel(path)
        e, row = self._snap.pop(rel, None), self._phon_rows.pop(rel, None)
        note = _snap_note(e, path, kind, stat)
        if note is None or len(e) == 5:
            return note
        if isinstance(row, list) and len(row) == 4 and all(isinstance(x, str) for x in row):
            self._pre[path.stem] = (e[5], row)  # `_add` takes them for this very body only
        else:
            self._refolded += 1
        return note

    def _snapshot_data(self) -> dict:
        kinds = {d: k for k, d in self.vault.KIND_DIRS.items()}
        files, rows = {}, {}
        for path, id in self._ids.items():
            stat, n = self._stats.get(path), self._notes.get(id)
            # a browse site page sits in browse/sites/<category>/: its kind is the parsed one
            kind = kinds.get(path.parent.name) or (n["kind"] if n else None)
            if stat is None:
                continue
            if n is not None and n["kind"] == kind:
                files[self._rel(path)] = [*stat, kind, id, n["fields"], n["body"]]
                if (d := self._derived.get(id)) and d[0] is n["body"]:
                    rows[self._rel(path)] = [*d[3], d[4]]
            # Own private: true only. Pages private by inheritance (planner.hidden) are left
            # out and reparsed, so lifting the parent's flag brings them back in full.
            elif id in self._private and (id not in self._hidden or id in self._flagged):
                files[self._rel(path)] = [*stat, kind, id,
                                          {"private": True, "flagged": id in self._flagged}]
        stamp = _folds()
        return {"schema": SNAPSHOT_SCHEMA, "files": files,
                **({"phon": {"stamp": stamp, "rows": rows}} if stamp else {})}

    def save_snapshot(self, force: bool = False) -> None:
        """Write the snapshot under the vault lock; a failure only logs (the next build redoes
        the parse). `force` writes even a `save=False` index: only the team server's SYSTEM
        job passes it (ee spaces.py), so a request path still never writes."""
        if not self.save and not force:
            return
        try:
            with self.vault.lock():  # the lock creates .keepfold/
                self.vault.write_text(self.snapshot_path,
                                      json.dumps(self._snapshot_data(), ensure_ascii=False))
            self.dirty = False
        except (VaultError, OSError) as e:
            log.warning("index snapshot not saved: %s", e)

    def _parse(self, path, kind: str) -> Note:
        # The vault's cached parse: the planner and levels then reuse these notes for free.
        return self.vault._parse(self.vault._contained(path), kind)

    def _drop(self, id: str | None) -> None:
        self.gen += 1
        if id is None:
            return
        self._private.discard(id)
        self._mistakes.pop(id, None)
        self._held.pop(id, None)
        self._flagged.discard(id)
        self.playbook_scopes.pop(id, None)
        self._notes.pop(id, None)
        if (rowid := self._rowid.pop(id, None)) is not None:
            self.db.execute("DELETE FROM fts WHERE rowid = ?", (rowid,))
            self.db.execute("DELETE FROM phon WHERE rowid = ?", (rowid,))
            with self._phw_lock:
                if self._phw_todo.pop(rowid, None) is None:
                    self.db.execute("DELETE FROM phw WHERE rowid = ?", (rowid,))
        self.db.execute("DELETE FROM nodes WHERE id = ?", (id,))
        self.db.execute("DELETE FROM edges WHERE src = ?", (id,))

    def _add(self, note) -> None:
        # Invariant: ids are unique across kinds (Vault.create_note refuses a clash and
        # `keepfold doctor` lists hand-made ones), so keying nodes by id alone is safe.
        self.gen += 1
        if note.id in self._notes or note.id in self._private:  # a fresh build drops nothing
            self._drop(note.id)
        if is_private(note) and note.kind in ("domain", "area", "concept"):
            self._flagged.add(note.id)
        if note.kind == "mistake":  # planner.hidden reads these, not a second walk of mistakes/
            self._mistakes[note.id] = note
        tags = note.fields.get("tags")  # prime.PLAYBOOK_TAG; kept for hidden pages too
        if note.kind == "note" and "playbook" in (tags if isinstance(tags, list) else [tags]):
            self.playbook_scopes[note.id] = note.fields.get("scope")
        else:
            self.playbook_scopes.pop(note.id, None)
        if is_private(note) or note.id in self._hidden:
            self._private.add(note.id)
            if not is_private(note):
                self._held[note.id] = note
            return
        f = note.fields
        headings = [m.group(2) for line in note.body.splitlines()
                    if line[:1] == "#" and (m := HEADING_RE.match(line))]
        title = str(f.get("title") or (headings[0] if headings else note.id))
        entry = getattr(self.catalog, "entries", {}).get(note.id)
        parent = (_edge_targets(f["parent"]) or [None])[0] if f.get("parent") else \
            (entry.parent if entry else None)
        domain = str(f.get("domain") or (entry.domain if entry else "") or "")
        self._notes[note.id] = {"kind": note.kind, "title": title, "fields": _plain(f),
                                "body": note.body}
        names = (title, " ".join(aliases(f)), str(f.get("summary") or ""))
        if (hit := self._derived.get(note.id)) and hit[0] is note.body and hit[1] == names:
            cols, phon, words = hit[2:]
        else:
            cols = [*map(normalize_for_search, (*names[:2], " ".join(headings), note.body))]
            summ = normalize_for_search(names[2])
            rest = f"{cols[2]} {summ} {cols[3]}"
            cols += [han_text(f"{cols[0]} {cols[1]}"), han_text(rest), summ]
            pre = self._pre.pop(note.id, None)  # the snapshot's folds of this very text
            # the rows were folded with the summary (an older index.py's rows fail _folds' stamp)
            *phon, words = pre[1] if pre and pre[0] is note.body else translit.columns(
                f"{cols[0]} {cols[1]}", rest)
            self._derived[note.id] = (note.body, names, cols, phon, words)
        rowid = self._rowid[note.id] = self.db.execute(
            f"INSERT INTO fts VALUES (?, ?{', ?' * len(cols)})", (note.id, note.kind, *cols)
        ).lastrowid
        self.db.execute("INSERT INTO phon(rowid, id, names, body, latin) VALUES (?, ?, ?, ?, ?)",
                        (rowid, note.id, *phon))
        if words:
            with self._phw_lock:
                self._phw_todo[rowid] = (note.id, words)
        self.db.execute("INSERT INTO nodes VALUES (?, ?, ?, ?, ?)",
                        (note.id, note.kind, title, parent, domain))
        edges = {(t, key) for key in EDGE_KEYS if f.get(key) is not None
                 for t in _edge_targets(f[key])}
        # Body [[links]] are `mentions` edges for every kind (RETR-6). Journals keep their old
        # rule exactly; other kinds skip code fences and targets a frontmatter edge already has.
        journal, body = note.kind == "journal", note.body
        if not journal and "[[" in body and ("```" in body or "~~~" in body):  # else a no-op
            body = FENCE_RE.sub("", body)
        typed = set() if journal else {t for t, _ in edges}
        edges |= {(t, "mentions") for t in link_targets(body) if t not in typed}
        if edges:
            self.db.executemany("INSERT INTO edges VALUES (?, ?, ?)",
                                [(note.id, t, key) for t, key in sorted(edges)])

    def phw(self, match: str) -> list[tuple[str, float]]:
        """(id, PHW_BM25) of the `phw` rows matching `match`, after inserting the pending ones
        (under the lock, so a query never sees part of them)."""
        with self._phw_lock:
            self._fill_phw()
            return self.db.execute(f"SELECT id, {PHW_BM25} FROM phw WHERE phw MATCH ?",
                                   (match,)).fetchall()

    def _fill_phw(self) -> None:
        """Insert the pending `phw` rows; the caller holds `_phw_lock`. No commit of its own:
        a refresh on another thread may have its transaction open on this connection."""
        if self._phw_todo:
            self.db.executemany("INSERT INTO phw(rowid, id, words) VALUES (?, ?, ?)",
                                [(r, *x) for r, x in self._phw_todo.items()])
            self._phw_todo.clear()

    # ---- states -----------------------------------------------------------

    def _state(self, id: str) -> str:
        return getattr(self.states.get(id), "state", None) or "not_started"

    def _hit(self, id: str, kind: str, title: str, snippet: str, query: str = "") -> dict:
        state = self._state(id) if kind == "concept" else None
        summary = self._notes[id]["fields"].get("summary")
        # a snippet with no marked word is a body cut with no match: when the summary holds a
        # query word (the page was found by it), show the summary instead
        if snippet and SNIP_MARK not in snippet and summary and any(
                w.casefold() in str(summary).casefold() for w in re.findall(r"\w+", query)):
            snippet = str(summary)
        snippet = snippet.replace(SNIP_MARK, "").replace("\x02", "")
        return {"id": id, "kind": kind, "title": title,
                **({"summary": _one_line(str(summary))} if summary else {}),
                "state": state, "glyph": GLYPH.get(state, ""), "snippet": _one_line(snippet)}

    def _state_ids(self, kind: str) -> list[str]:
        concepts = [r[0] for r in self.db.execute(
            "SELECT id FROM nodes WHERE kind = 'concept' ORDER BY id")]
        from keepfold import planner  # lazy: planner imports catalog, which imports this module
        if kind == "due":
            from keepfold.events import local_day
            day = self.day or local_day(dt.datetime.now(dt.UTC))
            due = [c for c in concepts if planner.is_due(self.states.get(c), day)]
            nd = {c: getattr(self.states.get(c), "next_due", None) for c in due}
            return sorted(due, key=lambda c: (nd[c] is None, str(nd[c] or "")))
        if kind == "weak":
            return [c for c in concepts if self._state(c) == "learning"
                    or getattr(self.states.get(c), "open_mistakes", None)]

        def requires(c):
            return SimpleNamespace(requires=[r[0] for r in self.db.execute(
                "SELECT dst FROM edges WHERE src = ? AND type = 'requires'", (c,))])

        return [c for c in concepts
                if planner.is_ready(self._state(c), requires(c), self.states)]

    # ---- find -------------------------------------------------------------

    def find(self, query: str = "", kind: str | None = None, limit: int = MAX_HITS,
             any_word: bool = False, keep=None,
             syntax: bool = False) -> list[dict]:
        """FTS hits, or a state list; `keep(id)` (a date or source filter) is applied before
        the limit."""
        if not seams.allowed(self.vault.root, "read"):  # at each use: an Index may be shared
            return []
        if kind is not None and kind not in NOTE_KINDS + STATE_KINDS:
            raise VaultError("invalid_argument", f"kind must be one of "
                             f"{', '.join(NOTE_KINDS + STATE_KINDS)}.")
        try:
            limit = max(1, min(MAX_HITS, int(limit)))
        except (TypeError, ValueError):
            limit = MAX_HITS
        match = fts_query(query, any_word, syntax)
        if kind in STATE_KINDS:
            ids = self._state_ids(kind)
            if match:
                ranked = {r[0]: r[1] for r in self.db.execute(
                    f"SELECT id, {SNIP} FROM fts WHERE fts MATCH ? "
                    "AND kind = 'concept'", (match,))}
                ids = [i for i in ids if i in ranked]
            ids = [i for i in ids if keep is None or keep(i)]
            hits = []
            for i in ids[:limit]:
                n = self._notes[i]
                hits.append(self._hit(i, n["kind"], n["title"],
                                      ranked[i] if match else _preview(n["body"]), query))
            return hits
        if not match:
            return []
        sql = (f"SELECT id, kind, title, {SNIP} FROM fts "
               "WHERE fts MATCH ?" + (" AND kind = ?" if kind else "") +
               f" ORDER BY {BM25}, id")
        if keep is None:
            sql += " LIMIT ?"
        args = (match, kind) if kind else (match,)
        rows = self.db.execute(sql, (*args, limit) if keep is None else args)
        return [self._hit(*row, query) for row in itertools.islice(
            (r for r in rows if keep is None or keep(r[0])), limit)]

    def problems(self, query: str = "", limit: int = MAX_HITS, syntax: bool = False
                 ) -> list[dict]:
        """Problems, todo first, then attempted, then solved. A query keeps the problems whose
        own text matches or that link a concept (`concepts:`) whose title or id matches."""
        if not seams.allowed(self.vault.root, "read"):
            return []
        ids = [i for i, n in self._notes.items() if n["kind"] == "problem"]
        if match := fts_query(query, syntax=syntax):
            hit = {r[0] for r in self.db.execute(
                "SELECT id FROM fts WHERE fts MATCH ? AND kind = 'problem'", (match,))}
            hit |= {r[0] for r in self.db.execute(  # concepts by title, not body
                "SELECT id FROM fts WHERE fts MATCH ? AND kind = 'concept'",
                (f"{{title aliases}} : ({match})",))}
            words = [w.lower() for w in re.findall(r"\w+", query)]
            ids = [i for i in ids if i in hit or any(
                t in hit or all(w in t for w in words) for (t,) in self.db.execute(
                    "SELECT dst FROM edges WHERE src = ? AND type = 'concepts'", (i,)))]
        rank = {"todo": 0, "attempted": 1, "solved": 2}
        ids.sort(key=lambda i: (rank.get(self._notes[i]["fields"].get("status"), 1), i))
        return [{**self._hit(i, "problem", self._notes[i]["title"], ""),
                 "status": self._notes[i]["fields"].get("status")} for i in ids[:limit]]

    def title_matches(self, title: str, kind: str | None, limit: int = 3) -> list[str]:
        """Ids of `kind` (None: any kind) whose title or aliases hold every word of `title`
        (prefix, any case); bodies are not searched, so a note that merely mentions the words
        is no match."""
        match = fts_query(title)
        if not match or not seams.allowed(self.vault.root, "read"):
            return []
        return [r[0] for r in self.db.execute(
            "SELECT id FROM fts WHERE fts MATCH ?" + (" AND kind = ?" if kind else "")
            + f" ORDER BY {BM25}, id LIMIT ?",
            (f"{{title aliases}} : ({match})", *([kind] if kind else []), limit))]

    def related(self, query: str, limit: int = 5) -> list[dict]:
        """FTS hits on `query`, then one graph hop around the top three; any kind, no private."""
        hits = self.find(query, None, MAX_HITS)
        seen = {h["id"] for h in hits}
        for h in hits[:3]:
            for (i,) in self.db.execute(
                    "SELECT dst FROM edges WHERE src = ?1 UNION SELECT src FROM edges "
                    "WHERE dst = ?1", (h["id"],)):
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
        raise VaultError("unknown_id", f"No note '{id}'; check the id with find.",
                         [s for s in self.catalog.suggest(id, kinds) if s in self._notes])

    def _ids_where(self, sql: str, *args) -> list[str]:
        return [r[0] for r in self.db.execute(sql, args) if r[0] not in self._private]

    def linked_mistakes(self, id: str) -> list[str]:
        """Ids the note's `mistakes:` names, then mistake notes whose `concepts:` name it."""
        if not seams.allowed(self.vault.root, "read"):
            return []
        mistakes = self._ids_where("SELECT dst FROM edges WHERE src = ? AND type = ?",
                                   id, "mistakes")
        return mistakes + [m for m in self._ids_where(
            "SELECT e.src FROM edges e JOIN nodes n ON n.id = e.src "
            "WHERE e.dst = ? AND e.type = ? AND n.kind = ?", id, "concepts", "mistake")
            if m not in mistakes]

    def read(self, id: str, sections: list[str] | None = None, at: int | str | None = None,
             window: int | None = None, drop=None) -> dict:
        """A note within READ_CAP_CHARS. `at` (an offset in the body, or a heading) and
        `window` (characters) read a part of it (RR-12). A read cut short ends with the rest's
        headings and gives `next_at`, the offset to read on from (not for `sections`). `drop`
        (body -> body) takes lines out first, so offsets, windows and sections see the rest."""
        if not seams.allowed(self.vault.root, "read"):  # as a missing page, with no suggestions
            raise VaultError("unknown_id", f"No note '{id}'; check the id with find.")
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
                except (TypeError, ValueError):
                    raise VaultError("invalid_argument", "window must be a number of "
                                     "characters.") from None
                if lo + size < end:  # end at a line end when one is in the window's second half
                    nl = body.rfind("\n", lo + size // 2, lo + size)
                    hi = nl + 1 if nl > 0 else lo + size  # the newline too: next_at starts a line
            text = body[lo:hi]
        # shown first, so the cap never cuts it; a later window of the page goes without
        head = f"Summary: {n['fields']['summary']}\n\n" if n["fields"].get("summary") \
            and at is None else ""
        out_of = "SELECT dst FROM edges WHERE src = ? AND type = ?"
        into = "SELECT e.src FROM edges e JOIN nodes n ON n.id = e.src " \
               "WHERE e.dst = ? AND e.type = ? AND n.kind = ?"
        parent = self.db.execute("SELECT parent FROM nodes WHERE id = ?", (id,)).fetchone()[0]
        mistakes = self.linked_mistakes(id)
        st = self.states.get(id)
        next_due = getattr(st, "next_due", None)
        result = {
            "id": id, "kind": n["kind"], "title": n["title"],
            "state": self._state(id) if n["kind"] == "concept" else None,
            "fields": {k: v for k, v in n["fields"].items() if not k.startswith("keepfold_")},
            "text": "",
            "neighbours": {
                "parent": parent if parent not in self._private else None,
                "requires": self._ids_where(out_of, id, "requires"),
                "required_by": self._ids_where(into, id, "requires", "concept"),
                "mistakes": mistakes,
                "problems": self._ids_where(into, id, "concepts", "problem"),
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
            text = text[: len(text) // 2 if over > len(text) // 2
                        else max(0, len(text) - over - len(TRUNCATED))]
            nl = text.rfind("\n")
            text = text[:nl + 1] if nl > len(text) // 2 else text
            over = show(text, True)
        return result
