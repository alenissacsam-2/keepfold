"""The title of a note as the UI shows it (display time only: nothing here rewrites a note).

Importers and the secret filter leave marks in titles: a masked span ("token [redacted]"), an
extraction label with a colon ("Files mentioned by the user:"), a cut in the middle of a bracket.
`display_title` cleans them; the mask stays in the note's body, hidden from the title only.
Dates in titles ("Journal 2026-12-22") are the web build's work: they need the reader's locale.
"""

from __future__ import annotations

import re

from keepfold.render import plain

TITLE_MAX = 120  # a longer title is cut at a word (render.plain's own limit)
FILES_LABEL = "Files from a Codex chat"

# the mask, with the words that name what was masked ("my key is [redacted]", "token [redacted]")
_MASK = re.compile(
    r"(?:\b(?:my|the|our|your)\s+)?(?:\b(?:api|access|secret)\s+)?"
    r"\b(?:key|token|password|passcode|secret|pin)\b\s*(?:is|=|:)?\s*\[redacted\]|\[redacted\]",
    re.IGNORECASE,
)
_TAIL = re.compile(r"[\s:;,\-–—]+$")
# a title that is only the label an extractor put in front of a list
_LABELS = re.compile(r"^files mentioned by the user$", re.IGNORECASE)
_ME_TURN = re.compile(r"\*\*Me:\*\*")


def _first_said(body: str) -> str:
    """The first line of the learner's first turn of a chat page that holds a word."""
    turn = _ME_TURN.search(body)
    if not turn:
        return ""
    for line in body[turn.end() :].splitlines():
        text = plain(line.lstrip("#> -"), 80)
        if any(ch.isalnum() for ch in text) and not _ME_TURN.search(line):
            return text
    return ""


def _cut(title: str, limit: int) -> str:
    """`title` cut at a word before `limit`, and before a bracket left open; "…" marks the cut."""
    if title.endswith("…"):  # the importer's cut: its last word may be a part word
        head, partial = title[:-1], True
    elif len(title) > limit:
        head, partial = title[: limit - 1], title[limit - 1] != " "
    else:
        return title
    if partial and " " in head:
        head = head.rsplit(" ", 1)[0]
    for opener, closer in ("()", "[]"):
        if head.count(opener) > head.count(closer):
            head = head[: head.rindex(opener)]
    return _TAIL.sub("", head.rstrip()) + "…"


def display_title(raw: object, body: str = "", fallback: str = "") -> str:
    """The title to show for a note whose stored title is `raw`.

    The first meaningful line, links and tags stripped; a masked span and the words naming it are
    removed; a trailing colon, comma or dash is dropped; an extraction label becomes the learner's
    first words of the chat (`body`) or FILES_LABEL; a long title is cut at a word and before an
    open bracket. A title with nothing left gives `fallback`."""
    line = next((x for x in str(raw or "").splitlines() if x.strip()), "")
    text = plain(line, 400)
    masked = "[redacted]" in text.lower()
    if masked:
        text = _MASK.sub("", text)
        # "Explain Dijkstra. My key is …" leaves a full stop
        text = " ".join(text.split()).rstrip(".")
    text = _TAIL.sub("", text)
    if _LABELS.match(text):
        return _cut(_first_said(body), TITLE_MAX) or FILES_LABEL
    if len(text) > TITLE_MAX or text.endswith("…"):
        text = _cut(text, TITLE_MAX)
    return text or fallback
