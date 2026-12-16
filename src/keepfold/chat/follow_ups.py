"""Reading a follow-up question: the topic it carries over from the last turn, and which
item of an earlier list a reply such as "the second one" picks."""

from __future__ import annotations

import re

from keepfold import chat_study
from keepfold.index import STOPWORDS
from keepfold.textnorm import WORD_RE

__all__ = [
    "_GENERIC",
    "topic",
    "_POINTS_BACK",
    "_OPENS_FOLLOW_UP",
    "_PICKS_ONE",
    "_RELATIVE_THAT",
    "_THIS_YEAR",
    "follow_up",
    "_ITEM",
    "_CITES",
    "_ORDS",
    "_ORD",
    "_PICK",
    "list_items",
    "picked",
]

_GENERIC = frozenset(
    "which what when where who whom did do does done i me my mine visit visited visiting see "
    "saw seen look looked looking site sites website websites page pages web read reading "
    "watched go went browse browsed open opened about on at the a an any anything something "
    "tell show find found was were have has had in of to for from there that this ago day "
    "days week weeks month months give example examples explain elaborate detail details "
    "please again".split()
)


def topic(text: str, span: tuple[int, int]) -> str:
    """`text` without the date phrase at `span` and without generic words: '' for "which
    sites did I visit yesterday?"."""
    rest = text[: span[0]] + " " + text[span[1] :]
    return " ".join(
        w
        for w in WORD_RE.findall(rest.lower())  # vowel signs kept in a word
        if w not in _GENERIC and w not in STOPWORDS
    )


_POINTS_BACK = frozenset(
    "it its it's that this these those they them their he she him his her same also else "
    "more former latter".split()
)

_OPENS_FOLLOW_UP = re.compile(r"\s*(?:and|but|so|also|what\s+about|how\s+about)\b", re.IGNORECASE)

# "the second one", "which one", "can a list be one?": a pick from the last answer ("one"
# elsewhere is too common: "one-hot encoding")
_PICKS_ONE = re.compile(
    r"\b(?:first|second|third|last|other|previous|which)\s+ones?\b|\bones?\W*$", re.IGNORECASE
)

# "the algorithms that I know": a relative clause, not "that" pointing back
_RELATIVE_THAT = re.compile(r"\bthat\s+(?:i|you|we|they|he|she|my|your|our|their)\b", re.IGNORECASE)

# "this year" is a date (chat_facts reads years; _when does not), never "this" pointing back
_THIS_YEAR = re.compile(r"\bthis\s+year\b", re.IGNORECASE)


def follow_up(text: str, got=None) -> bool:
    """Whether `text` leans on the previous question ("and its running time?", "why?", "what
    about heaps"): then both are searched together. A question that names its own topic is
    searched alone, so a new subject is not mixed with the last one. `got`: its date phrase,
    whose words ("this month") never point back."""
    own = text[: got[2][0]] + " " + text[got[2][1] :] if got else text
    own = _THIS_YEAR.sub(" ", _RELATIVE_THAT.sub(" ", own))
    if (
        _OPENS_FOLLOW_UP.match(text)
        or _PICKS_ONE.search(own)
        or _POINTS_BACK & set(re.findall(r"[\w']+", own.lower()))
    ):
        return True
    return not got and not topic(text, (0, 0))  # nothing of its own to search for


_ITEM = re.compile(r"(?:\d{1,2}[.)]|[-*•])\s+(\S.*)")

_CITES = re.compile(r"\s*\[\d{1,3}(?:\s*,\s*\d{1,3})*\]")

_ORDS = {
    "first": 1,
    "1st": 1,
    "second": 2,
    "2nd": 2,
    "third": 3,
    "3rd": 3,
    "fourth": 4,
    "4th": 4,
    "fifth": 5,
    "5th": 5,
    "sixth": 6,
    "6th": 6,
    "seventh": 7,
    "7th": 7,
    "eighth": 8,
    "8th": 8,
    "ninth": 9,
    "9th": 9,
    "tenth": 10,
    "10th": 10,
    "last": -1,
}

_ORD = "|".join(_ORDS)

# "the second one", "the 2nd", "number 2", "#2", "the last one", "the first", "the other one";
# never "the first time I ..." or "the last week"; a bare "the first" picks only when at most one
# word ends the clause ("what does the 2nd cover?"), never "what was the first course I took?"
_PICK = re.compile(
    rf"\bthe\s+({_ORD})\b(?!\s+(?:times?|days?|weeks?|months?|years?|steps?|part|half|place"
    rf"|things?)\b)(?=\s*(?:[\w'-]+\s*)?(?:[?.!,;:]|$))|\b({_ORD})\s+one\b"
    rf"|\bnumber\s+(\d{{1,2}})\b|#(\d{{1,2}})\b|\bthe\s+other\s+one\b",
    re.IGNORECASE,
)


def list_items(answer: str) -> list[str]:
    """The items of the list in an assistant's `answer`: top-level lines starting 1. 1) - * or
    •, as plain text (citations, links and markup out; a trailing "(...)" kept)."""
    out = []
    for ln in answer.splitlines():
        if (
            len(ln) - len(ln.lstrip()) < 2
            and (m := _ITEM.fullmatch(ln.strip()))
            and (item := chat_study._title(_CITES.sub("", m[1])))
        ):
            out.append(item)
    return out


def picked(text: str, got, items: list[str], prev: str) -> str | None:
    """The item of the assistant's last list (`items`) that `text` picks ("the second one",
    "#2", "the last one", "the other one" of two: the one `prev` did not name), or with a pronoun
    and no pick the only item of a one-item list; None otherwise. `got`: `text`'s date phrase."""
    m = _PICK.search(text)
    if m and m[0].lower().startswith("the other"):
        return _other_item(items, prev)
    if m:
        return _numbered_item(m, items)
    return _only_item(text, got, items)


def _other_item(items: list[str], prev: str) -> str | None:
    """ "The other one" of two items: the one `prev` did not name."""
    named = [i for i in items if i.split(" (")[0].casefold() in prev.casefold()]
    return next(i for i in items if i not in named) if len(items) == 2 and len(named) == 1 else None


def _numbered_item(m: re.Match, items: list[str]) -> str | None:
    """The item an ordinal, "number 2" or "#2" of match `m` names (-1: the last one)."""
    w = (m[1] or m[2] or "").lower()
    n = _ORDS[w] if w else int(m[3] or m[4])
    return items[n - 1 if n > 0 else n] if items and -1 <= n <= len(items) and n else None


def _only_item(text: str, got, items: list[str]) -> str | None:
    """With a pronoun pointing back and no pick, the only item of a one-item list."""
    own = text[: got[2][0]] + " " + text[got[2][1] :] if got else text
    own = _THIS_YEAR.sub(" ", _RELATIVE_THAT.sub(" ", own))
    if len(items) == 1 and _POINTS_BACK & set(re.findall(r"[\w']+", own.lower())):
        return items[0]
    return None
