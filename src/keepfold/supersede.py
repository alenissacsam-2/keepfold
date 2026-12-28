"""When the user states the asked attribute on several days, their newest own statement goes
first. Among the hits whose page holds a sentence in the user's own voice that states the asked
attribute (every content term of the question), the slots those hits hold are refilled newest
page first; same-day pages keep their order and every other hit keeps its slot. Nothing is
stored and no score, weight or level moves: the output is a permutation of the input. A recall
that asks for a date, an order or an as_of is not reordered (the caller skips it).

The user's own voice only: a `you` page (not a me/ page, whose lines carry a claim tier of their
own and whose newer-wins fold is implicit.py's) and the "My turns only" `**Me:**` turns of a chat
page, each with its pasted web span cut out (`origin.own_text`). An AI, web or browse page never
joins, so an outside claim cannot supersede the user. A sentence that ends in a question mark is
no statement.

A one-term question that does not ask "now" ("What is my rent?") reorders only when at most
ONE_TERM_CAP pages state it: a common word held in passing by many pages would put filler first.
shortcut: the cap is a count, not a measure of specificity; replace it with the term's document
frequency if real vaults show filler first or missed supersedes. Paraphrase ("I moved to X" for
"where do I live") shares no term and falls back to search order."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping

from keepfold import anchor, implicit, origin
from keepfold.textnorm import HAN_RE, han_bigrams, han_fold

ONE_TERM_CAP = 3
# a "now" question also looks past the ranked hits: up to PULL pages (of the SCAN newest that
# hold the attribute's words) whose own sentence says the attribute AND that it changed
PULL, SCAN = 2, 40
# the "can you tell me / please say" frame of a question, in script (ROMAN_FRAME holds the Latin
# spellings): not the attribute
FRAME = frozenset(
    "tell say give "
    "बता बताओ बताइए बताइये बताएं बताएँ बताना सकते सकती सकता सकें दूँ दूं दो दीजिए कृपया "
    "എന്താണെന്ന് എന്താണെന്നു പറയാമോ പറയൂ പറഞ്ഞുതരാമോ പറഞ്ഞു തരാമോ ഒന്ന് "
    "എവിടെയാണ് എപ്പോഴാണ് എത്രയാണ് ഏതാണ് ആരാണ് ".split()
)
# a question about how things stand now, in any script (by skeleton); Han is matched in the text
NOW = frozenset("now currently current nowadays ab abhi ajkal aajkal ippo ippol ipol".split())
_NOW_HAN = ("现在", "目前", "如今")
_SENT = re.compile(r"(?<=[.!?।])\s+|(?<=[。！？])")
_ASKS = "?？"
_CLOSERS = " \"'”’)»"
_WORD = re.compile(r"[^\W\d_]+|\d+")


def _han_units(w: str) -> set[str]:
    """A token's Han runs as bigrams (a one-character run as itself) after the Chinese frame and
    function strings are cut out, and its Latin words whole."""
    from keepfold.semantic import ZH_FRAME

    out: set[str] = set()
    for piece in implicit._HAN_STOP.split(ZH_FRAME.sub(" ", w)):
        for run in HAN_RE.findall(piece):
            run = han_fold(run)
            out.update(han_bigrams(run) if len(run) > 1 else [run])
        out.update(x.lower() for x in _WORD.findall(HAN_RE.sub(" ", piece)))
    return out


def _function(w: str) -> bool:
    """A frame word, or one of implicit's function and update words (by skeleton in script)."""
    from keepfold import translit
    from keepfold.semantic import ROMAN_FRAME

    if w in ROMAN_FRAME or w in FRAME:
        return True
    return w in implicit._STOP if w.isascii() else translit.skeleton(w) in implicit._skels()[0]


def terms(topic: str) -> set[str]:
    """The attribute a question asks: its content words as search reads them, less the request
    frames and implicit's function and update words; Han as bigrams."""
    from keepfold.semantic import _words

    out: set[str] = set()
    for w in _words(topic):
        if HAN_RE.search(w):
            out |= _han_units(w)
        elif not _function(w):
            out.add(w)
    return out


def asks_now(text: str) -> bool:
    """The question asks how things stand now: an update word by skeleton (ab, ippo, अब,
    ഇപ്പോൾ) or Han 现在 / 目前 / 如今."""
    from keepfold import translit
    from keepfold.textnorm import WORD_RE, normalize_for_search

    return any(
        any(h in w for h in _NOW_HAN) or (w if w.isascii() else translit.skeleton(w)) in NOW
        for w in WORD_RE.findall(normalize_for_search((text or "").lower()))
    )


def _units(sentence: str) -> set[str]:
    """The sentence's tokens as search folds them; Han as bigrams and single characters."""
    out: set[str] = set()
    for t in anchor.tokens(sentence):
        if not HAN_RE.search(t):
            out.add(t)
            continue
        for run in HAN_RE.findall(t):
            run = han_fold(run)
            out.update(han_bigrams(run))
            out.update(run)
        out.update(x.lower() for x in _WORD.findall(HAN_RE.sub(" ", t)))
    return out


def _holds(units: set[str], term: str) -> bool:
    """The sentence has the term: exactly, or (a term over 3 characters) as a prefix, as FTS
    matches it; in Devanagari and Malayalam also by 4 shared leading characters (inflection:
    താമസിക്കുന്നത് and താമസം)."""
    if term in units:
        return True
    if HAN_RE.search(term) or len(term) <= 3:
        return False
    if any(u.startswith(term) for u in units):
        return True
    return not term.isascii() and any(
        len(u) >= 4 and len(os.path.commonprefix([u, term])) >= 4 for u in units
    )


def states(lines: list[str], want: set[str], update: bool = False) -> str | None:
    """The first sentence of `lines` that holds every term and is no question, or None; with
    `update`, one that also says something changed (implicit.is_update: "ippo", "now")."""
    if not want:
        return None
    for line in lines:
        for s in _SENT.split(line):
            s = s.strip()
            if s and not s.rstrip(_CLOSERS).endswith(tuple(_ASKS)):
                units = _units(s)
                if all(_holds(units, t) for t in want) and (not update or implicit.is_update(s)):
                    return s
    return None


def _chat_lines(note: dict) -> list[str]:
    """The user's lines of a "My turns only" chat page: each `**Me:**` turn, the text of a pasted
    web span cut out (`anchor._chat_lines` drops such a turn whole)."""
    from keepfold.chat_import import MINE

    tl = origin._TIMELINE.search(note["body"])
    if not tl or MINE not in tl[0]:
        return []
    out: list[str] = []
    for turn in origin.me_turns(note["body"]):
        first, *rest = origin.own_text(turn).split("\n")
        out += [first.removeprefix(anchor._ME), *rest]
    return out


def own_lines(note: dict, tag: str) -> list[str]:
    """The lines of `note` that are the user's own words (see the module note)."""
    if note["kind"] in anchor.MACHINE:
        return []
    if tag == origin.CHAT:
        return _chat_lines(note)
    if tag == origin.YOU and note["kind"] != "me":
        return anchor._own_lines(note, set())
    return []


def latest_first(
    hits: list[dict],
    topic: str,
    text: str,
    og: Callable[[str], str],
    notes: Mapping[str, dict],
    more: Callable[[set[str]], list[dict]] | None = None,
) -> list[dict]:
    """`hits` with the pages that state the attribute `topic` asks (`text`: the question as
    typed, for its "now") refilled newest first in the slots they hold. `og(id)`: origin tag;
    `notes`: the index notes. The same list when fewer than two days state it.
    `more(want)`: for a question that asks "now", the newest pages (newest first) that hold the
    asked words whatever their rank. When every word of the question is common (every chat holds
    "work"), the ranking is noise and the page that says "I changed job, I now work at X" may sit
    past the cut. Such a page (`PULL` at most, its sentence says the change) enters only by
    taking the slot of a stating hit older than it."""
    from keepfold.semantic import is_current
    from keepfold.topics import page_date

    want = terms(topic)
    if not want or len(hits) < 2:
        return hits
    group = []
    for k, h in enumerate(hits):
        i = h["id"]
        n = notes.get(i)
        if n is None or og(i) not in (origin.CHAT, origin.YOU):
            continue
        body = n["body"]  # a lazy row reads it on demand and drops it from a ** copy
        day = page_date(i, n["fields"], body)
        if day and states(own_lines({"id": i, "kind": n["kind"], "body": body}, og(i)), want):
            group.append((k, day, h))
    ask_now = is_current(text) or asks_now(text)
    now = ask_now or len(want) >= 2
    cand = group + (
        _pulled(more(want), want, og, notes, len(hits)) if ask_now and more and group else []
    )
    if len({d for _, d, _ in cand}) < 2 or (not now and len(group) > ONE_TERM_CAP):
        return hits
    out = list(hits)
    for (k, _, _), (_, _, h) in zip(
        group, sorted(cand, key=lambda g: (g[1], -g[0]), reverse=True), strict=False
    ):
        out[k] = h if h in hits else {**h, "score": hits[k]["score"]}
    return out


def _pulled(
    found: list[dict],
    want: set[str],
    og: Callable[[str], str],
    notes: Mapping[str, dict],
    first: int,
) -> list[tuple[int, str, dict]]:
    """The first PULL of `found` (newest first) whose own sentence states `want` and says it
    changed, as (slot beyond the hits, day, hit)."""
    from keepfold.topics import page_date

    out: list[tuple[int, str, dict]] = []
    for h in found[:SCAN]:
        i, n = h["id"], notes.get(h["id"])
        if n is None or og(i) not in (origin.CHAT, origin.YOU):
            continue
        body = n["body"]
        day = page_date(i, n["fields"], body)
        if day and states(
            own_lines({"id": i, "kind": n["kind"], "body": body}, og(i)), want, update=True
        ):
            out.append((first + len(out), day, h))
            if len(out) == PULL:
                break
    return out
