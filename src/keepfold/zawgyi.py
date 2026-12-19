"""Zawgyi, a font hack for Burmese that reuses Unicode Myanmar code points with other meanings:
a note pasted from an old phone or site never matches a Unicode query. This module tells the
two apart and converts Zawgyi to Unicode, so the index can hold Unicode for both.

`index_cols.search_cols` converts a note's search columns when the note as a whole is Zawgyi;
`index.fts_match` converts a query that alone is. The note file is never changed. Stdlib only,
no network; the detector model and the rules load on first use, and text with no Myanmar letter
never loads them.

The detector (a character-pair likelihood model) and the converter (CLDR's rules, as regex
phases) are ports of google/myanmar-tools, Apache-2.0: assets/zawgyi.LICENSE.txt.
"""

from __future__ import annotations

import functools
import json
import math
import re
import struct
from array import array
from pathlib import Path
from typing import NamedTuple

# the Myanmar block and its two extensions: text with none of these pays only this one scan
_GATE = re.compile("[\u1000-\u109f\ua9e0-\ua9ff\uaa60-\uaa7f]")
# the vendor's tuned cut-off: above it a wrong "Zawgyi" costs more than a missed one
THRESHOLD = 0.95

_ASSETS = Path(__file__).parent / "assets"
# the model's alphabet, in the order of its states (the vendor's own, not code point order)
_ALPHABET = (
    list(range(0x1000, 0x1040))
    + list(range(0x104A, 0x10A0))
    + list(range(0xAA60, 0xAA80))
    + list(range(0xA9E0, 0xAA00))
    + list(range(0x2000, 0x200C))
)


def _has_myanmar(text: str) -> bool:
    """Does `text` hold a Myanmar character? ASCII is ruled out without a scan."""
    return not text.isascii() and _GATE.search(text) is not None


class _Model(NamedTuple):
    state: dict[str, int]  # character -> state; 0 is every other character
    size: int
    params: array  # log-likelihood ratio of "Zawgyi over Unicode" for a pair of states


@functools.cache
def _model() -> _Model:
    data = (_ASSETS / "zawgyi_model.dat").read_bytes()
    tag, version, ssv, bmarkov, bversion = struct.unpack_from(">8sii8si", data)
    if (tag, version, ssv, bmarkov, bversion) != (b"UZMODEL ", 2, 0, b"BMARKOV ", 0):
        raise ValueError("zawgyi_model.dat is not the model this module reads")
    (size,) = struct.unpack_from(">h", data, 28)
    params = array("f", bytes(4 * size * size))
    at = 30
    for row in range(size):
        (count,) = struct.unpack_from(">h", data, at)
        at += 2
        if not count:
            continue
        (default,) = struct.unpack_from(">f", data, at)
        base = row * size
        params[base : base + size] = array("f", [default]) * size
        for col, value in struct.iter_unpack(">hf", data[at + 4 : at + 4 + 6 * count]):
            params[base + col] = value
        at += 4 + 6 * count
    params[0] = math.nan  # a pair of two foreign characters says nothing
    return _Model({chr(c): i + 1 for i, c in enumerate(_ALPHABET)}, size, params)


def probability(text: str) -> float | None:
    """How likely `text` is Zawgyi rather than Unicode, 0 to 1, assuming it is one of the two;
    None when it has no Myanmar letter to judge. Short text scores near the middle."""
    if not _has_myanmar(text):
        return None
    model = _model()
    state, size, params = model
    total, seen, before = 0.0, False, 0
    for after in (*(state.get(c, 0) for c in text), 0):  # 0 first and last: the text's edges
        value = params[before * size + after]
        if value == value:  # not the NaN of two foreign characters
            total += value
            seen = True
        before = after
    if not seen:
        return None
    # 1 / (1 + exp(total)) without overflow
    return 1 / (1 + math.exp(total)) if total < 0 else math.exp(-total) / (1 + math.exp(-total))


def is_zawgyi(text: str, threshold: float = THRESHOLD) -> bool:
    """Does `text` look Zawgyi enough to convert (and, for a note, to say so)?"""
    p = probability(text)
    return p is not None and p > threshold


class _Rule(NamedTuple):
    pattern: re.Pattern  # matched at a position, the JSON's leading ^ dropped
    repl: str
    revisit: bool  # the replacement is scanned again from its start
    start_only: bool  # applies only at the start of the text
    first: re.Pattern  # what the first character can be, to skip rules that cannot match
    plain: bool  # the replacement has no group reference, so it is used as it is


def _first_char(pattern: str) -> re.Pattern:
    """What a rule's first character can be: its first element, a class or one literal. An element
    that may repeat zero times (`x*`, `x?`) lets the next come first, so then any character."""
    body = pattern.removeprefix("^").removeprefix("(")
    end = body.index("]") + 1 if body[0] == "[" else 1
    if body[end:].removeprefix(")")[:1] in ("*", "?", "{"):
        return re.compile("")
    return re.compile(body[:end] if body[0] == "[" else re.escape(body[0]))


@functools.cache
def _phases() -> tuple[tuple[_Rule, ...], ...]:
    data = json.loads((_ASSETS / "zawgyi_z2u.json").read_text("utf-8"))
    return tuple(
        tuple(
            _Rule(
                re.compile(p.removeprefix("^")),
                r,
                bool(rev),
                bool(start),
                _first_char(p),
                "\\" not in r,
            )
            for p, r, rev, start in phase
        )
        for phase in data
    )


@functools.cache
def _scanner(phase: int) -> re.Pattern | None:
    """One regex that finds the next position where any rule of the phase, but a start-only one,
    can match; None when no such rule. The text before that position is copied as it is. Rules of
    one character or one plain class are merged into a single class, which keeps the scan quick."""
    chars, others = "", []
    for rule in _phases()[phase]:
        p = rule.pattern.pattern
        if rule.start_only:
            continue
        if len(p) == 1 and ord(p) > 127:
            chars += p
        elif p[0] == "[" and p[-1] == "]" and p.count("]") == 1 and p[1] not in "^\\":
            chars += p[1:-1]
        else:
            others.append(f"(?:{p})")
    parts = ([f"[{chars}]"] if chars else []) + others
    return re.compile("|".join(parts)) if parts else None


class _Candidates(dict):
    """A phase's rules that can start with a character, with their order in the phase; a
    character met for the first time is worked out then."""

    def __init__(self, rules: tuple[_Rule, ...]) -> None:
        super().__init__()
        self.rules = rules

    def __missing__(self, char: str) -> tuple[tuple[int, _Rule], ...]:
        found = tuple((i, r) for i, r in enumerate(self.rules) if r.first.match(char))
        self[char] = found
        return found


@functools.cache
def _candidates(phase: int) -> _Candidates:
    return _Candidates(_phases()[phase])


def _rules_at(
    phase: int, out: list[str], text: str, pos: int, at_start: bool
) -> tuple[str, int, bool]:
    """Try the rules of a phase at `pos`, in order; a rule that matches replaces its match (the
    replacement goes to `out`, or back into `text` for a revisit), and the rules after it see
    what follows. Returns the new (text, pos) and whether any rule matched."""
    found, last = False, -1
    table = _candidates(phase)
    cands = table[text[pos]]
    k, count = 0, len(cands)
    while k < count:
        i, rule = cands[k]
        k += 1
        if i <= last:
            continue
        m = None if rule.start_only and not at_start else rule.pattern.match(text, pos)
        if not m:
            continue
        found, last = True, i
        repl = rule.repl if rule.plain else m.expand(rule.repl)
        if rule.revisit:
            text = text[:pos] + repl + text[m.end() :]
        else:
            out.append(repl)
            pos = m.end()
        if pos >= len(text):
            break
        cands = table[text[pos]]
        k, count = 0, len(cands)
    return text, pos, found


def _run_phase(phase: int, text: str) -> str:
    """The vendor's loop: at each position the rules apply (`_rules_at`); a position no rule
    matches is copied. Only position 0 sees the start-only rules, and past it `_scanner` jumps to
    the next position a rule can match, so the stretches between are copied in one piece."""
    out: list[str] = []
    pos, at_start = 0, True
    scan = _scanner(phase)
    while pos < len(text):
        if not at_start:
            m = scan.search(text, pos) if scan else None
            end = m.start() if m else len(text)
            out.append(text[pos:end])
            pos = end
            if pos >= len(text):
                break
        text, pos, found = _rules_at(phase, out, text, pos, at_start)
        if not found:
            out.append(text[pos])
            pos += 1
        at_start = False
    return "".join(out)


def to_unicode(text: str) -> str:
    """`text` read as Zawgyi, written as Unicode. Unicode text comes back unchanged."""
    if not _has_myanmar(text):
        return text
    for phase in range(len(_phases())):
        text = _run_phase(phase, text)
    return text


def maybe_unicode(text: str, threshold: float = THRESHOLD) -> str:
    """`to_unicode(text)` when `text` is Zawgyi by `is_zawgyi`, else `text` untouched."""
    return to_unicode(text) if is_zawgyi(text, threshold) else text
