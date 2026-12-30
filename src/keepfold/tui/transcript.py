"""The Home transcript: what each typed command printed, newest at the bottom.

An `Entry` is one command line and either the lines it printed or, while its job runs, a busy
label with a spinner. A printed line is a list of `(text, colour[, bold])` segments for
`Canvas.segs`. Output of child commands arrives as plain strings, already cleaned by
`jobs.clean_output`; `Canvas.put` strips control characters again on the way to the screen.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from keepfold.tui.canvas import AMBER, CREASE, DIM, GREEN, PAPER, VERM, Canvas
from keepfold.tui.cells import truncate
from keepfold.tui.widgets import spinner

Segment = tuple
Line = list[Segment]
LOG_LIMIT = 40  # entries kept; older ones scroll away
PROMPT = "\u203a "


@dataclass
class Entry:
    """One submitted line and its result."""

    command: str
    lines: list[Line] = field(default_factory=list)
    busy: str = ""  # while a job runs: the label next to the spinner


def plain_lines(texts: list[str]) -> list[Line]:
    """Printed output as one line per string."""
    return [[(text, CREASE)] for text in texts]


def ok_line(text: str) -> Line:
    return [("\u2713 ", GREEN), (text, CREASE)]


def warn_line(text: str, hint: str = "", hint_colour=VERM) -> Line:
    """An amber '!' line; `hint` (a command to try) follows, in vermilion unless told otherwise."""
    return [("! ", AMBER), (f"{text} ", CREASE), (hint, hint_colour)]


def rows(entry: Entry, now: float) -> list[Line]:
    """The transcript rows of one entry: its command, then its output or its spinner."""
    head: Line = [(PROMPT, VERM, True), (entry.command, PAPER, True)]
    if entry.busy:
        return [head, [(spinner(now) + " ", VERM, True), (entry.busy, CREASE)]]
    return [head, *entry.lines]


def draw(canvas: Canvas, entries: list[Entry], top: int, bottom: int, now: float) -> None:
    """The newest rows that fit between `top` and `bottom`, bottom-aligned."""
    lines: list[Line] = []
    for entry in entries:
        lines += [*rows(entry, now), []]
    shown = lines[-(bottom - top + 1) :]
    first = bottom - len(shown) + 1
    for offset, line in enumerate(shown):
        is_command = bool(line) and line[0][0] == PROMPT
        if is_command:  # a long echo ends in "..." at the edge instead of being cut
            line = [line[0], (truncate(line[1][0], canvas.w - 2 - 2 - 2), *line[1][1:])]
        canvas.segs(2 if is_command else 4, first + offset, line)


def trim(entries: list[Entry]) -> None:
    """Drop the oldest entries beyond LOG_LIMIT."""
    del entries[:-LOG_LIMIT]


def dim(text: str) -> Line:
    return [(text, DIM)]
