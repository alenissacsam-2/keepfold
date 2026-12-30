"""Relative dates in chat text, resolved against the day each turn was said ("the dentist is next
Tuesday", said on 2026-03-02, also means 2026-03-03).

Read side only: nothing here writes a page. The index folds the resolved ISO days into a chat
page's search text (`index_cols.derive`), so the day finds the page, and a recall hit carries
them as a line of its own (`lines`), the person's words untouched. Chat pages keep each user turn
under a `### YYYY-MM-DD HH:MM` heading and a `**Me:**` line (chat_import.build); `found` reads
exactly that shape, so a journal, a note or a coding summary is never touched.

Words: English, Hindi and Malayalam (script and roman), Chinese; Bengali, Urdu, Marathi, Telugu,
Tamil and Nepali from their language packs. Only what names one day:
tomorrow, yesterday, the day after tomorrow and the day before yesterday (English, Chinese),
"next" and "last" plus a weekday. A weekday said on its own, "this Friday", "next week", "kal"
with no tense and "parson" are skipped: a wrong day is worse than none. Hindi "kal" is
tomorrow or yesterday, read by the verb in its own sentence: "hai", "hoga" ahead, "tha" back,
both or neither skipped. "Next Tuesday" and "last Friday" are read two ways in English (the first
such day after or before today, or that day of next or last Monday-to-Sunday week); when the
two differ both days are given, earlier first.
"""

from __future__ import annotations

import functools
import re
from datetime import date, timedelta
from typing import NamedTuple

from keepfold import dates
from keepfold.textnorm import WORD_RE, han_text, normalize_for_search

_D = timedelta(days=1)
SHOWN = 3  # lines a hit shows
_TURN = re.compile(r"^### (\d{4}-\d\d-\d\d) (\d\d:\d\d)[ \t]*\n(?=\*\*Me:\*\*)", re.MULTILINE)
_SENTENCE = re.compile(r"(?<=[.!?。！？।])\s*|\n+")
_B, _E = dates._B, dates._E


class Found(NamedTuple):
    said: date  # the day the turn was said
    phrase: str  # as typed
    days: tuple[date, ...]  # one day, or two when the readings differ
    sentence: str


def _both(a: date, b: date) -> tuple[date, ...]:
    return (a,) if a == b else tuple(sorted((a, b)))


def _next(t: date, idx: int) -> tuple[date, ...]:
    after = t + ((idx - t.weekday()) % 7 or 7) * _D  # the first such day after today
    return _both(after, t - t.weekday() * _D + (7 + idx) * _D)  # or that day of next week


def _last(t: date, idx: int) -> tuple[date, ...]:
    before = t - ((t.weekday() - idx) % 7 or 7) * _D
    return _both(before, t - t.weekday() * _D + (idx - 7) * _D)


def _rel(n: int):
    return lambda m, t, s: (t + n * _D,)


# present or ahead / back cues for a bare "kal", in its own sentence
_AHEAD = re.compile(rf"{_B}(?:hai|hain|है|हैं){_E}", re.IGNORECASE)
_BACK = re.compile(
    rf"{_B}(?:tha|thi|thin|hua|hui|kiya|gaya|gayi|gaye|था|थी|थीं|हुआ|हुई|किया|गया|गई|गए){_E}",
    re.IGNORECASE,
)


def _kal(m, t, s):
    ahead, back = bool(dates._FUTURE.search(s) or _AHEAD.search(s)), bool(_BACK.search(s))
    return (t + _D,) if ahead and not back else (t - _D,) if back and not ahead else ()


_EN = "|".join(dates._WEEKDAYS)
_NEXT = r"(?:agle|agla|agli|अगले|अगला|अगली|adutha|അടുത്ത)"
_PREV = r"(?:pichh?le|pichh?la|pichh?li|पिछले|पिछला|पिछली|kazhinja|കഴിഞ്ഞ)"
_ZW = rf"(?:{dates._ZWK})"
_ZIDX = {"下": _next, "上": _last}
# (pattern, days from the match, the sentence and today); longer phrases first. The Malayalam
# words take suffixes (നാളെയാണ്, ചൊവ്വാഴ്ചയാണ്), so they and every weekday have no end bound
_RULES = [
    (re.compile(p, re.IGNORECASE), f)
    for p, f in [
        (r"\bday\s+after\s+tomorrow\b", _rel(2)),
        (r"\bday\s+before\s+yesterday\b", _rel(-2)),
        (r"\btomorrow\b", _rel(1)),
        (r"\byesterday\b", _rel(-1)),
        (rf"\bnext\s+({_EN})\b", lambda m, t, s: _next(t, dates._WEEKDAYS.index(m[1].lower()))),
        (rf"\blast\s+({_EN})\b", lambda m, t, s: _last(t, dates._WEEKDAYS.index(m[1].lower()))),
        (
            rf"{_B}{_NEXT}\s+({dates._IWD})",
            lambda m, t, s: _next(t, dates._IWEEKDAYS[m[1].lower()]),
        ),
        (
            rf"{_B}{_PREV}\s+({dates._IWD})",
            lambda m, t, s: _last(t, dates._IWEEKDAYS[m[1].lower()]),
        ),
        (rf"{_B}(?:naale|naalae|naaley|നാളെ)", _rel(1)),
        (rf"{_B}(?:innale|innalae|ഇന്നലെ)", _rel(-1)),
        (rf"{_B}(?:kal|कल){_E}", _kal),
        (r"明天", _rel(1)),
        (r"昨天", _rel(-1)),
        (r"(?<!大)后天|(?<!大)後天", _rel(2)),
        (r"(?<!大)前天", _rel(-2)),
        (
            rf"([下上])(?:个)?{_ZW}([一二三四五六日天])",
            lambda m, t, s: _ZIDX[m[1]](t, dates._ZWD[m[2]]),
        ),
    ]
]


@functools.cache
def _pack(code: str = "") -> tuple[frozenset, tuple]:
    """(the gate's words, those rules): the pack languages'
    "yesterday", "tomorrow", the day before and after, and "next" or "last" before a weekday
    (`dates.weekdays`). Tried after `_RULES`, so a text they read is read as before. `code`: the
    one Latin pack (Swahili, Indonesian, Vietnamese) whose rules these are, for a text in its
    language (`dates._pack_rules`); "" the other packs together."""
    src = dates.PackWords(code)
    rules, needles = [], set()

    def add(pattern: str, f, ws) -> None:
        rules.append((pattern, f))  # compiled by `dates._pack_rules`
        needles.update(dates._needles(ws))

    for key, n in (
        ("day_before_yesterday", -2),
        ("day_after_tomorrow", 2),
        ("yesterday", -1),
        ("tomorrow", 1),
    ):
        if ws := src.words(key):
            add(rf"{src.before}{src.guard}(?:{dates._alt(ws)}){src.after}", _rel(n), ws)
    if (ws := src.words("either")) and (ahead := src.cue("ahead")) and (back := src.cue("back")):
        add(
            rf"{src.before}(?:{dates._alt(ws)}){src.after}",
            lambda m, t, s: _both(*dates._either(ahead, back, s, t)),
            ws,
        )
    weekday = src.indexed("weekdays")
    for key, f in (("next", _next), ("last", _last)):
        if weekday and (ws := src.words(key)):
            add(
                rf"{src.before}(?:{dates._alt(ws)})\s+({dates._alt(weekday)}){src.after}",
                lambda m, t, s, f=f: f(t, weekday[m[1].casefold()]),
                ws | weekday.keys(),
            )
    return frozenset(needles), tuple(rules)


def resolve(text: str, said: date) -> list[Found]:
    """The relative days `text` names, said on `said`, in the order they sit in the text."""
    out: list[Found] = []
    pack_rules = dates._pack_rules(text, _pack)
    rules = [*_RULES, *pack_rules] if pack_rules else _RULES
    for sentence in _SENTENCE.split(text):
        taken: list[tuple[int, int]] = []
        got: list[tuple[int, Found]] = []
        scan = sentence.replace("।", " ").replace("॥", " ")  # the danda sits in the word block
        for rx, f in rules:
            for m in rx.finditer(scan):
                if any(m.start() < b and a < m.end() for a, b in taken):
                    continue
                try:
                    days = f(m, said, scan)
                except OverflowError:  # a day before year 1 or past 9999
                    continue
                if days:
                    taken.append(m.span())
                    got.append(
                        (m.start(), Found(said, " ".join(m[0].split()), days, sentence.strip()))
                    )
        out += [f for _, f in sorted(got, key=lambda g: g[0])]
    return out


def found(body: str) -> list[Found]:
    """Every relative day in the user turns of a chat page body, each against its own turn's
    day; [] for a page with no such turn."""
    if "**Me:**" not in body:
        return []
    body = body.partition("\n### AI answers")[0]  # the AI's sentences are no turn of the user's
    marks = list(_TURN.finditer(body))
    out: list[Found] = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
        try:
            said = date.fromisoformat(m[1])
        except ValueError:
            continue
        out += resolve(body[m.end() : end], said)
    return out


def tail(body: str) -> str:
    """The ISO days `found` names, space-joined, for the index to add to the page's search text
    (never to the page)."""
    return " ".join(sorted({d.isoformat() for f in found(body) for d in f.days}))


def _score(f: Found, words: list[str]) -> int:
    """How many of the query's words (Han runs: bigrams) the sentence holds."""
    sent = normalize_for_search(f.sentence.lower())
    have = set(WORD_RE.findall(sent)) | set(han_text(sent).split())
    return sum(len(have & set(han_text(w).split())) or w in have for w in words)


def lines(body: str, words: list[str]) -> list[str]:
    """Up to SHOWN lines for a recall hit, the sentences that share most with the query first:
    `"<sentence>" (said 2026-03-02): next Tuesday = 2026-03-03`. Untrusted text: the caller
    wraps it."""
    got = found(body)
    got = sorted(got, key=lambda f: -_score(f, words))[:SHOWN] if words else got[:SHOWN]
    return [
        f'"{f.sentence[:160]}" (said {f.said}): {f.phrase} = '
        + " or ".join(d.isoformat() for d in f.days)
        for f in got
    ]
