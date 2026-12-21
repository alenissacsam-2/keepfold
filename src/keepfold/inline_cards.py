"""Flashcards written inside a concept page's text, in the Obsidian spaced-repetition plugin's
syntax: `Question :: Answer`, `Question ::: Answer` (both ways round) and the cloze
`{{c1::text}}` or `{{c1::text::hint}}` (anki.CLOZE). Cards are derived from the page text on every
read and never stored; the review's history rides on the question text of the grade events, so
editing other lines keeps it. Text stays raw and untrusted: the caller escapes it."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from keepfold.anki import CLOZE

_FENCE = re.compile(r"^\s*(```|~~~)")
_CODE = re.compile(r"`[^`\n]*`")
_BULLET = re.compile(r"^\s*(?:[-*+>]|\d+[.)])\s+")
# `::` counts only with a space on each side: not std::vector, http://, C:\ or a::b
_PAIR = re.compile(r"^(.+?)\s+(:::?)\s+(.+)$")
BLANK = "[...]"


@dataclass(frozen=True)
class Card:
    id: str  # note id, line hash and side or cloze number: edits to other lines keep it
    question: str
    answer: str


def _card(note: str, line: str, tag: str, question: str, answer: str) -> Card:
    digest = hashlib.sha1(line.encode()).hexdigest()[:8]
    return Card(f"{note}.{digest}{tag}", question, answer)


def _blank(m: re.Match) -> str:
    return f"[{m.group(3).strip()}]" if m.group(3) else BLANK


def _line_cards(note: str, line: str) -> list[Card]:
    """The cards one body line holds (none for most lines). Inline code is masked, with the
    same length, before any marker is looked for."""
    if "::" not in line:
        return []
    text = _BULLET.sub("", line).strip()
    masked = _CODE.sub(lambda m: " " * len(m.group()), text)
    if cloze := list(CLOZE.finditer(masked)):
        out = []
        for n in dict.fromkeys(m.group(1) for m in cloze):  # one card per cloze number
            shown = CLOZE.sub(lambda m, n=n: _blank(m) if m.group(1) == n else m.group(2), text)
            hidden = [m.group(2).strip() for m in CLOZE.finditer(text) if m.group(1) == n]
            if all(hidden):
                out.append(_card(note, line, f".c{n}", shown, ", ".join(hidden)))
        return out
    m = _PAIR.match(masked)
    if not m:
        return []
    q, a = text[: m.end(1)].strip(), text[m.start(3) :].strip()
    out = [_card(note, line, "", q, a)]
    if m.group(2) == ":::":
        out.append(_card(note, line, ".r", a, q))
    return out


def parse(note_id: str, body: str) -> list[Card]:
    """Every card in `body`, in page order, skipping fenced code; a repeated line is one card."""
    cards: dict[str, Card] = {}
    fence = None
    for line in body.splitlines():
        if f := _FENCE.match(line):
            fence = None if fence == f.group(1) else (fence or f.group(1))
            continue
        if fence is None:
            for c in _line_cards(note_id, line):
                cards.setdefault(c.id, c)
    return list(cards.values())
