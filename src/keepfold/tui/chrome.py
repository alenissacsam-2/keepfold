"""The frame around every page: header bar, tabs, page title row, input box, slash popup, status.

Layout (rows from the top): 0 header, 1 tabs, 2 rule with the active tab's vermilion underline,
3 free, 4 page title row, 6.. page content, then the toast row, the 3-row input box and the
status line on the last row. Pages draw inside the `Grid` and never touch these rows.
"""

from __future__ import annotations

from datetime import datetime
from typing import NamedTuple

from keepfold.tui import cells
from keepfold.tui.canvas import (
    BAR,
    CREASE,
    DIM,
    FAINT,
    INK,
    PAPER,
    SEL,
    VERM,
    Canvas,
)
from keepfold.tui.cells import text_width, truncate
from keepfold.tui.commands import match_cmds
from keepfold.tui.messages import say
from keepfold.tui.pages import ORDER, PAGES
from keepfold.tui.widgets import highlight, hint_row

MIN_W, MIN_H = 60, 20
MAX_CONTENT_W = 140
GLOBAL_HINTS = [
    ("/", "hint.commands"),
    ("ctrl+k", "hint.palette"),
    ("?", "hint.keys"),
    ("ctrl+c", "hint.quit"),
]
POPUP_ROWS, POPUP_W = 7, 58
CARET_HZ = 1.9


class Grid(NamedTuple):
    """Where page content goes: left column, width, first and last row."""

    x: int
    w: int
    top: int
    bot: int


def grid(canvas: Canvas) -> Grid:
    width = min(canvas.w - 4, MAX_CONTENT_W)
    return Grid((canvas.w - width) // 2, width, 6, canvas.h - 7)  # row h-6 is the toast row


def too_small(w: int, h: int) -> Canvas:
    canvas = Canvas(w, h)
    msg = say("too_small", cols=MIN_W, rows=MIN_H)
    canvas.put(max(0, (w - text_width(msg)) // 2), h // 2, truncate(msg, w), fg=CREASE)
    return canvas


def page_head(canvas: Canvas, g: Grid, title: str, summary: str, hints: list) -> None:
    """Row 4: title and summary on the left, the page's keys on the right (dropped to fit)."""
    summary = truncate(summary, max(0, g.w - text_width(title) - 3))  # a clipped one ends in "…"
    end = canvas.segs(g.x, 4, [(title, PAPER, True), ("   " + summary, DIM)])
    hints = list(hints)

    def width() -> int:
        return sum(text_width(key) + text_width(label) + 4 for key, label in hints) - 2

    while hints and g.x + g.w - width() < end + 4:
        hints.pop()
    x = g.x + g.w - width()
    for key, label in hints:
        x = canvas.put(x, 4, key, fg=CREASE)
        x = canvas.put(x, 4, f" {label}  ", fg=DIM) + 1


# ---------- header and tabs ----------


def header(canvas: Canvas, shell, now: float) -> None:
    canvas.band(0, BAR)
    canvas.segs(
        1,
        0,
        [("\u25c6 ", VERM, True), ("KEEPFOLD", PAPER, True), (f"  {shell.version}", DIM)],
        bg=BAR,
    )
    dot, label = shell.header_status()
    right = [("\u25cf " if dot else "\u25cb ", dot or FAINT), (label, CREASE)]
    right.append((f"   {datetime.fromtimestamp(now):%H:%M} ", DIM))
    right_w = sum(text_width(seg[0]) for seg in right)
    canvas.segs(canvas.w - right_w - 1, 0, right, bg=BAR)
    vault = shell.vault_label
    x = (canvas.w - text_width(vault)) // 2
    if vault and x > 22 and x + text_width(vault) < canvas.w - right_w - 4:
        canvas.put(x, 0, vault, fg=DIM, bg=BAR)


def tab_spans(shell) -> list[tuple[str, int, int, str]]:
    """[(page, label x, label width, badge text)] for the tab row, left to right."""
    spans, x = [], 2
    for name in ORDER:
        label, badge = PAGES[name].title(), shell.badge(name)
        spans.append((name, x, text_width(label), badge))
        x += text_width(label) + (text_width(badge) + 1 if badge else 0) + 3
    return spans


def tabs(canvas: Canvas, shell) -> None:
    canvas.put(0, 2, "\u2500" * canvas.w, fg=FAINT)
    for name, x, label_w, badge in tab_spans(shell):
        active = name == shell.page
        canvas.put(x, 1, PAGES[name].title(), fg=PAPER if active else CREASE, bold=active)
        if badge:
            canvas.put(x + label_w + 1, 1, badge, fg=shell.badge_colour(name))
        if active:
            canvas.put(x, 2, "\u2501" * label_w, fg=VERM)


# ---------- input box and popup ----------


def caret_on(now: float) -> bool:
    return int(now * CARET_HZ) % 2 == 0


def scroll_start(text: str, cur: int, room: int) -> int:
    """First index to draw from so the caret at `cur` stays inside the box.

    The smallest start in the last 4 * room chars (a mark takes no column) whose
    text[start:cur] fits room - 1 columns. Width only grows as start moves left, so gallop
    out from the caret, then bisect: O(visible) per frame, not O(len(text))."""
    floor, fits = max(0, cur - 4 * room), room - 1
    good, step = cur, 1  # `good` always fits
    while True:
        cand = max(floor, cur - step)
        if text_width(text[cand:cur]) > fits:
            break
        good = cand
        if cand == floor:
            return good
        step *= 2
    bad = cand
    while good - bad > 1:
        mid = (good + bad) // 2
        if text_width(text[mid:cur]) <= fits:
            good = mid
        else:
            bad = mid
    return good


def input_box(canvas: Canvas, shell, top: int, placeholder: str, now: float) -> None:
    canvas.box(1, top, canvas.w - 2, 3, CREASE if shell.text else FAINT)
    canvas.put(3, top + 1, "\u203a", fg=VERM, bold=True)
    x0, room = 5, canvas.w - 8
    if not shell.text:
        canvas.put(x0 + 1, top + 1, truncate(placeholder, room - 1), fg=DIM)
        if caret_on(now):
            canvas.put(x0, top + 1, " ", fg=INK, bg=PAPER)
        return
    start = scroll_start(shell.text, shell.cur, room)
    while start < shell.cur and cells.width(shell.text[start]) == 0:
        start += 1  # never begin on a mark whose consonant has scrolled away
    canvas.put(x0, top + 1, cells.fit(shell.text[start:], room), fg=PAPER)
    if caret_on(now):
        under = shell.text[shell.cur] if shell.cur < len(shell.text) else " "
        column = x0 + text_width(shell.text[start : shell.cur])
        canvas.put(column, top + 1, under, fg=INK, bg=PAPER)


def popup(canvas: Canvas, shell, box_top: int) -> None:
    """The slash-command list above the input box: fuzzy matches, hits in vermilion."""
    found = match_cmds(shell.text)
    if not found:
        return
    shell.sel = min(shell.sel, len(found) - 1)
    first = 0
    if len(found) > POPUP_ROWS:
        first = max(0, min(shell.sel - POPUP_ROWS + 1, len(found) - POPUP_ROWS))
    shown = found[first : first + POPUP_ROWS]
    width = min(POPUP_W, canvas.w - 4)
    y0 = box_top - len(shown) - 2
    canvas.box(2, y0, width, len(shown) + 2, FAINT, fill=BAR)
    for i, match in enumerate(shown):
        _popup_row(canvas, y0 + 1 + i, width, match, first + i == shell.sel)
    if len(found) > POPUP_ROWS:
        canvas.put(2 + width - 8, y0, f" {len(found)} \u00b7 \u2191\u2193 ", fg=DIM, bg=BAR)


def _popup_row(canvas: Canvas, y: int, width: int, match: tuple, selected: bool) -> None:
    cmd, hits = match
    bg = SEL if selected else BAR
    canvas.put(3, y, " " * (width - 2), bg=bg)
    canvas.put(4, y, "\u25b8" if selected else " ", fg=VERM, bg=bg)
    highlight(
        canvas, 6, y, cmd.name, hits, base=PAPER if selected else CREASE, bg=bg, bold=selected
    )
    if cmd.arg:
        canvas.put(6 + len(cmd.name), y, f" <{cmd.arg}>", fg=DIM, bg=bg)
    canvas.put(26, y, truncate(cmd.desc, width - 26), fg=DIM, bg=bg)


def status_line(canvas: Canvas, shell) -> None:
    y = canvas.h - 1
    scope = say("scope.hub" if shell.joined else "scope.local")
    hints = [(key, say(label)) for key, label in GLOBAL_HINTS]
    limit = canvas.w - text_width(scope) - 12
    need = [text_width(key) + text_width(label) + 5 for key, label in hints]
    for drop in (1, 0, 2):  # narrow: ctrl+k goes first, then "/"; quit and "?" stay
        if sum(n for n in need if n) <= limit:
            break
        need[drop] = 0
    hints = [h for h, n in zip(hints, need, strict=True) if n]
    hint_row(canvas, 3, y, hints, limit)
    canvas.put(canvas.w - text_width(scope) - 3, y, scope, fg=DIM)
