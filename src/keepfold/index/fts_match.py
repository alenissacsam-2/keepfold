"""User text to a safe FTS5 MATCH string."""

from __future__ import annotations

import functools
import re
import sqlite3

from keepfold import zawgyi
from keepfold.textnorm import (
    HAN_RE,
    RUN_RE,
    WORD_RE,
    han_fold,
    normalize_for_search,
    run_bigrams,
    run_units,
)

STOPWORDS = frozenset(
    "a an and are as at be but by can do does for from how i in is it its me my of on or so "
    "that the this to was what when where which who why will with you your".split()
)


_W = WORD_RE.pattern
_SYNTAX = re.compile(rf'"([^"]*)"|(?<!\S)-({_W})|({_W})')


def han_terms(word: str, phrase: bool = False) -> list[str]:
    """MATCH terms for a word that holds Han or a Thai, Lao, Khmer or Myanmar run
    (textnorm.han_text): its Latin bits as prefixes, each run as one phrase of its bigrams
    (`phrase`: an exact substring) or as an OR of them (BM25 grades a partial overlap), a
    one-unit run as a prefix of the bigrams."""
    out = []
    for i, p in enumerate(re.split(f"({RUN_RE.pattern})", word)):
        if not p:
            continue
        if i % 2 == 0:
            out.append(f'"{p}"*')
            continue
        if HAN_RE.match(p):
            p = han_fold(p)  # the index folds Han to Simplified too
        if len(run_units(p)) == 1:
            out.append(f'{{hnames hbody}} : "{p}"*')
        elif phrase:
            out.append(f'{{hnames hbody}} : "{" ".join(run_bigrams(p))}"')
        else:
            out += [f'{{hnames hbody}} : "{b}"' for b in run_bigrams(p)]
    return out


def _word(t: str, any_word: bool) -> str:
    if not RUN_RE.search(t):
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
    the words and drops stopwords instead. '' if none. With `syntax` (agent search) a
    "quoted span" is an exact phrase and a leading -word excludes that word; a query with no
    positive term left, or one FTS5 refuses, falls back to the literal form."""
    text = normalize_for_search(zawgyi.maybe_unicode(text or ""))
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
    text = normalize_for_search(zawgyi.maybe_unicode(text or ""))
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


__all__ = (
    "STOPWORDS",
    "_W",
    "_SYNTAX",
    "han_terms",
    "_word",
    "_once",
    "fts_query",
    "fts_excluded",
    "_fts_ok",
)
