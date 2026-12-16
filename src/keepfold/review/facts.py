"""What two claim lines say, compared on their words: the stemmed bag, polarity, tense, numbers,
`(until ...)` stamp and comparative order. `same_facts` and `opposed` decide what Keepfold may
retire by itself; `apart` and `since_for` support them. Pure text functions: no vault, no log."""

from __future__ import annotations

import functools
import re
import unicodedata

from keepfold import claims

__all__ = (
    "_STOP",
    "_NEG",
    "_NEG_PHRASE",
    "_ENDED",
    "_NUM",
    "_CMP",
    "_COMPARE",
    "_SUFFIX",
    "_word",
    "_words",
    "negated",
    "_stem",
    "_bag",
    "ended",
    "_past",
    "_facts",
    "same_facts",
    "_swapped",
    "_POLE",
    "opposed_key",
    "opposed",
    "since_for",
    "apart",
)


_STOP = frozenset(
    "a an the i me my mine to of and or in on at for with is are be am it its "
    "this that so as by from you your".split()
)
# a line "says no" with one of these, a `_NEG_PHRASE` or any word ending n't: never/always,
# don't/do, avoid/prefer, stopped using/uses
_NEG = frozenset(
    "no not never none nothing nor neither without avoid avoids avoiding stop "
    "stops stopped stopping quit quits quitting refuse refuses refused "
    "hate hates dislike dislikes dont cannot".split()
)
_NEG_PHRASE = re.compile(r"\b(?:no longer|g(?:ive|ives|ave|iving|iven) up)\b")
# W1: a line that says something ended ("used to", "ex-") is never the same fact as one that
# does not; past verb forms the stemmer merges ("lived") are `_past`'s
_ENDED = re.compile(r"\b(?:used to|formerly|previously|no longer|back in \d{4})\b|\bex-")
_NUM = re.compile(r"(\d+(?:[.,]\d+)*)\s*([^\s\d]\S*|)")  # a number and the word after it
_CMP = re.compile(r"\b(rather than|instead of|over|than|before|after)\b")  # comparative order
_COMPARE = re.compile(
    r"(\S+)\s+(rather than|instead of|over|than|before|after)\s+"
    r"(\S+)"
)  # a comparative with the word on each side (of `_words`)
_SUFFIX = re.compile(r"(?:(?<=..)ing|(?<!e)ed|es|s)$")


@functools.cache
def _word() -> re.Pattern:
    """R30c: a word is Unicode letters and digits (not `_`) with their combining marks (a Hindi
    matra or virama, which Python's word class leaves out) and apostrophes, so "München",
    "दिल्ली" and "東京" are words. Built on first use (about 30 ms), so importing this module
    stays cheap.
    shortcut: marks of the Basic Multilingual Plane only; all planes if a script needs it."""
    spans: list[list[int]] = []
    for c in range(0x300, 0x10000):
        if unicodedata.category(chr(c))[0] == "M":
            if spans and spans[-1][1] == c - 1:
                spans[-1][1] = c
            else:
                spans.append([c, c])
    marks = "".join(chr(a) if a == b else f"{chr(a)}-{chr(b)}" for a, b in spans)
    return re.compile(rf"(?:[^\W_]|['{marks}])+")


def _words(text: str) -> list[str]:
    return _word().findall(unicodedata.normalize("NFC", claims.norm(text)).replace("’", "'"))


def negated(text: str) -> bool:
    """Does the line say no (a `_NEG` word or phrase, or a word ending n't)?"""
    return any(w in _NEG or w.endswith("n't") for w in _words(text)) or bool(
        _NEG_PHRASE.search(" ".join(_words(text)))
    )


def _stem(w: str) -> str:
    """shortcut: a crude suffix strip (use, uses, using, used -> us; study, studies, studying,
    studied -> study); it misses doubled consonants (running) and irregular forms. Tense is
    `same_facts`' job, not the stemmer's. A real stemmer if pairs are missed."""
    if len(w) > 4 and w.endswith(("ies", "ied")):
        return w[:-3] + "y"
    if len(w) > 3:
        w = _SUFFIX.sub("", w)
    return w.rstrip("e") if len(w) > 2 else w


def _bag(text: str) -> frozenset:
    return frozenset(
        _stem(w)
        for w in _NEG_PHRASE.sub(" ", " ".join(_words(text))).split()
        if w not in _STOP and w not in _NEG and not w.endswith("n't")
    )


def ended(text: str) -> bool:
    """W1: does the line say something ended (`_ENDED`: used to, formerly, no longer, ex-)?"""
    return bool(_ENDED.search(" ".join(_words(text))))


def _past(text: str) -> frozenset:
    """W1: the stems of the line's past verb forms, any word ending -ed (lived, used, studied).
    shortcut: an adjective (based, interested) counts too, so such lines stay two (the safe
    side); a part-of-speech tagger if that keeps real copies apart."""
    return frozenset(_stem(w) for w in _words(text) if len(w) > 3 and w.endswith("ed"))


@functools.lru_cache(maxsize=8192)  # settle compares every pair: each line is parsed once
def _facts(text: str) -> tuple:
    """W1: what `same_facts` compares: the bag, polarity, tense (`ended`, `_past`), the
    numbers with their units (a multiset), the raw `(until …)` stamp (claims.norm drops it),
    and the content words on each side of every comparative (`_CMP`)."""
    norm = " ".join(_words(text))
    m = claims._UNTIL.search(text)
    order = tuple(s if k % 2 else _bag(s) for k, s in enumerate(_CMP.split(norm)))
    return (
        _bag(text),
        negated(text),
        ended(text),
        _past(text),
        tuple(sorted(_NUM.findall(norm))),
        m and m.group(1),
        order,
    )


def same_facts(a: str, b: str) -> bool:
    """W1: the two lines say the same thing, so Keepfold may retire one by itself: equal bags and
    the same polarity, tense, numbers, `(until …)` stamp and comparative order (`_facts`). A
    strict subset ("…peanuts" / "…peanuts and shellfish") never is."""
    return _facts(a) == _facts(b)


@functools.lru_cache(maxsize=8192)
def _swapped(text: str) -> tuple:
    """The (word before, comparative, word after) of each comparative in the line."""
    return tuple(_COMPARE.findall(" ".join(_words(text))))


# the words a `_NEG` word answers (never/always, avoid/prefer, dislike/like, hate/love): left
# out of the bags `opposed` compares, so "Always uses tabs" / "Never uses tabs" are opposites
_POLE = frozenset(map(_stem, ("always", "prefer", "like", "love")))


def opposed_key(text: str) -> frozenset:
    """What opposed lines share: their bag less `_POLE`."""
    return _facts(text)[0] - _POLE


def opposed(a: str, b: str) -> bool:
    """W1: the two lines say opposite things: equal bags (negation words and `_POLE` left
    out) and exactly one negated, or equal bags and a comparative reversed ("Rust over Go" /
    "Go over Rust")."""
    fa, fb = _facts(a), _facts(b)
    if fa[0] - _POLE != fb[0] - _POLE:
        return False
    x, y = _swapped(a), _swapped(b)
    return fa[1] != fb[1] or (bool(x) and x != y and y == tuple((r, c, w) for w, c, r in x))


def since_for(old: dict, new: dict, day: str, newer: bool | None = None) -> str | None:
    """R13a: the `(since …)` day line `new` gets when it replaces `old` (rows with `text`, and
    `day` when `newer` is None), or None. A line saying the same facts keeps the old line's own
    since day; a newer line saying something else gets `day`; an older one (the owner's line
    kept over a later guess) none. `newer` None: `new`'s tier day is after `old`'s."""
    if same_facts(old["text"], new["text"]):
        return claims.since(old["text"])
    if newer is None:
        newer = str(new.get("day") or "") > str(old.get("day") or "")
    return day if newer else None


def apart(a: str, b: str) -> bool:
    """Each line names something the other does not ("reads news" / "reads papers", "uses
    Python" / "uses Rust"): two facts however close they score, so Keepfold never retires one
    for the other by itself (22 Nov QA: the sweep retired "Reads news every morning")."""
    x, y = _bag(a), _bag(b)
    return bool(x - y) and bool(y - x)
