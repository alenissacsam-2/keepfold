"""What is drawn over a page: the command palette (Ctrl+K), the keys list (`?`, `/help`) and the
toast. An overlay is modal: while one is open every key goes to `handle`, and the page behind it
is drawn dimmed. Both overlays appear at once, with no animation (the learner opened them).
"""

from __future__ import annotations

from typing import Any

from keepfold.tui import commands
from keepfold.tui.canvas import BAR, CREASE, DIM, GHOST, INK, PAPER, SEL, VERM, Canvas, ease
from keepfold.tui.cells import text_width, truncate
from keepfold.tui.messages import say
from keepfold.tui.pages import ORDER, PAGES
from keepfold.tui.widgets import highlight

KEYS = "keys"
PALETTE = "palette"
KEY_GROUPS = [
    (
        "keys.pages",
        [
            ("F1 - F6", "keys.fkeys"),
            ("ctrl+\u2190 / \u2192", "keys.pagenav"),
            ("ctrl+k", "keys.palette"),
            ("/", "keys.slash"),
            ("?", "keys.this"),
        ],
    ),
    (
        "keys.input",
        [
            ("enter", "keys.enter"),
            ("tab", "keys.tab"),
            ("esc", "keys.esc"),
            ("\u2191 \u2193", "keys.updown"),
            ("\u2190 \u2192 home end", "keys.move"),
        ],
    ),
    (
        "keys.lists",
        [
            ("\u2191 \u2193", "keys.select"),
            ("enter", "keys.open"),
            ("\u2190 \u2192", "keys.change"),
        ],
    ),
    ("keys.study", [("space", "keys.answer"), ("1 2 3 4", "keys.grade"), ("esc", "keys.leave")]),
    ("keys.always", [("ctrl+c", "keys.quit")]),
]
ESSENTIAL_KEYS = [  # the short list for a screen under 24 rows
    ("F1 - F6", "keys.fkeys"),
    ("ctrl+k", "keys.palette"),
    ("/", "keys.slash"),
    ("?", "keys.this"),
    ("enter", "keys.enter"),
    ("tab", "keys.tab"),
    ("esc", "keys.esc"),
    ("ctrl+c", "keys.quit"),
]
TOAST_FOR, TOAST_IN = 2.5, 0.05  # seconds shown, seconds to slide in


def palette_items() -> list[tuple[str, str, Any]]:
    """(kind, label, payload): every page in F-key order, then every slash command."""
    items: list[tuple[str, str, Any]] = [("page", PAGES[name].title(), name) for name in ORDER]
    items += [("command", cmd.name, cmd) for cmd in commands.CMDS]
    return items


def palette_matches(query: str) -> list[tuple[tuple[str, str, Any], list[int]]]:
    """The items whose label fuzzy-matches `query`, best first, with the hit positions."""
    found = []
    for order, item in enumerate(palette_items()):
        got = commands.fuzzy(query, item[1])
        if got:
            found.append((got[0], order, item, got[1]))
    found.sort(key=lambda m: (m[0], m[1]))
    return [(item, positions) for _score, _order, item, positions in found]


def open_palette(shell) -> None:
    shell.overlay, shell.pal = PALETTE, {"q": "", "sel": 0}


def choose(shell, item: tuple[str, str, Any], now: float) -> str | None:
    """Run what the row stands for, as if it were typed: a page opens, a command is submitted
    (or, when it takes words, put in the input line for them). Returns `commands.QUIT` to leave."""
    kind, _label, payload = item
    shell.overlay = None
    if kind == "page":
        shell.goto(payload, now)
        return None
    if payload.arg:
        shell.set_text(payload.name + " ", now)
        return None
    shell.set_text(payload.name, now)
    return shell.submit(now)


def handle(shell, key: str, now: float) -> str | None:
    """A key while an overlay is open: Esc (or Ctrl+K, or ? on the keys list) closes it; in the
    palette the arrows move, Enter runs the selected row and typing filters the list."""
    if key in ("ESC", "C-K") or (key == "?" and shell.overlay == KEYS):
        shell.overlay = None
        return None
    if shell.overlay != PALETTE:
        return None
    pal = shell.pal
    matches = palette_matches(pal["q"])
    if key in ("UP", "DOWN"):
        pal["sel"] = max(0, min(len(matches) - 1, pal["sel"] + (1 if key == "DOWN" else -1)))
    elif key == "ENTER" and matches:
        return choose(shell, matches[min(pal["sel"], len(matches) - 1)][0], now)
    elif key == "BACKSPACE":
        pal["q"], pal["sel"] = pal["q"][:-1], 0
    elif len(key) == 1 and key.isprintable():
        pal["q"], pal["sel"] = pal["q"] + key, 0
    return None


# ---------- drawing ----------


def draw_palette(canvas: Canvas, shell) -> None:
    box_w, box_h = min(62, canvas.w - 4), min(16, canvas.h - 6)
    bx, by = (canvas.w - box_w) // 2, max(2, (canvas.h - box_h) // 3)
    canvas.box(bx, by, box_w, box_h, CREASE, fill=BAR)
    query = shell.pal["q"]
    canvas.put(bx + 2, by + 1, "\u203a", fg=VERM, bg=BAR, bold=True)
    if query:
        canvas.put(bx + 4, by + 1, query, fg=PAPER, bg=BAR)
    else:
        canvas.put(bx + 5, by + 1, say("palette.placeholder"), fg=DIM, bg=BAR)
    canvas.put(bx + 4 + text_width(query), by + 1, " ", fg=INK, bg=PAPER)
    canvas.put(bx + 1, by + 2, "\u2500" * (box_w - 2), fg=GHOST, bg=BAR)
    _palette_rows(canvas, shell, x=bx, y=by, w=box_w, h=box_h)
    canvas.put(bx + 2, by + box_h - 2, say("palette.hint"), fg=DIM, bg=BAR)


def _palette_rows(canvas: Canvas, shell, *, x: int, y: int, w: int, h: int) -> None:
    """The matching rows in the box at (x, y) of size w by h, scrolled to keep the selection in
    view; each row's kind sits on its right."""
    rows = h - 5
    matches = palette_matches(shell.pal["q"])
    if not matches:
        canvas.put(x + 4, y + 4, say("palette.none"), fg=DIM, bg=BAR)
        return
    sel = min(shell.pal["sel"], len(matches) - 1)
    first = max(0, min(sel - rows + 1, len(matches) - rows))
    for i, ((kind, label, _payload), hits) in enumerate(matches[first : first + rows]):
        row, on = y + 3 + i, first + i == sel
        bg = SEL if on else BAR
        canvas.put(x + 1, row, " " * (w - 2), bg=bg)
        canvas.put(x + 2, row, "\u25b8" if on else " ", fg=VERM, bg=bg)
        highlight(canvas, x + 4, row, label, hits, base=PAPER if on else CREASE, bg=bg, bold=on)
        kind_text = say(f"palette.kind.{kind}")
        canvas.put(x + w - 3 - text_width(kind_text), row, kind_text, fg=DIM, bg=bg)


def _column_rows(groups: list) -> int:
    return sum(len(rows) + 2 for _title, rows in groups) - 1


def draw_keys(canvas: Canvas) -> None:
    """The keys list. On a screen too short to hold it above the input box it falls back to
    ESSENTIAL_KEYS, in as many columns as the height needs."""
    box_w = min(84, canvas.w - 4)
    columns = [KEY_GROUPS[0:2], KEY_GROUPS[2:5]] if box_w >= 70 else [KEY_GROUPS]
    need = max(_column_rows(groups) for groups in columns) + 4
    room = canvas.h - 5 - 2  # box rows that end above the toast and input rows, from row 2
    if need > room:
        per = max(1, room - 4)
        columns = [[("", ESSENTIAL_KEYS[i : i + per])] for i in range(0, len(ESSENTIAL_KEYS), per)]
        need = min(len(ESSENTIAL_KEYS), per) + 4
    box_h = min(need, room)
    bx, by = (canvas.w - box_w) // 2, max(2, min((canvas.h - box_h) // 3, canvas.h - 5 - box_h))
    canvas.box(bx, by, box_w, box_h, CREASE, fill=BAR)
    canvas.put(bx + 3, by + 1, say("keys.title"), fg=PAPER, bg=BAR, bold=True)
    canvas.put(bx + box_w - 15, by + 1, say("keys.close"), fg=DIM, bg=BAR)
    col_w = (box_w - 6) // len(columns)
    for index, groups in enumerate(columns):
        _key_column(canvas, bx + 3 + index * col_w, by + 3, col_w, groups)


def _key_column(canvas: Canvas, x: int, y: int, width: int, groups: list) -> None:
    for title, rows in groups:
        if title:
            canvas.put(x, y, say(title), fg=DIM, bg=BAR, bold=True)
            y += 1
        for key, what in rows:
            canvas.put(x, y, key, fg=VERM if key == "ctrl+c" else CREASE, bg=BAR)
            canvas.put(x + 14, y, truncate(say(what), width - 16), fg=DIM, bg=BAR)
            y += 1
        y += 1


def draw(canvas: Canvas, shell) -> Canvas:
    """The page dimmed, with the open overlay on top."""
    dimmed = canvas.dimmed(9)
    if shell.overlay == PALETTE:
        draw_palette(dimmed, shell)
    else:
        draw_keys(dimmed)
    return dimmed


def draw_toast(canvas: Canvas, shell, row: int, now: float) -> None:
    """The toast, sliding in from the right with a vermilion edge; it clears itself. One toast
    at a time: a new one replaces the old and starts its own 2.5 seconds."""
    if not shell.toast:
        return
    text, started = shell.toast
    age = now - started
    if age > TOAST_FOR:
        shell.toast = None
        return
    canvas.put(0, row, " " * canvas.w)  # the hints come back when the toast clears
    label = f" {text} "
    slide = round((1 - ease(age / TOAST_IN)) * (text_width(label) + 3))
    x = canvas.w - 3 - text_width(label) + slide
    canvas.put(x, row, "\u258c", fg=VERM, bg=SEL)
    canvas.put(x + 1, row, label, fg=PAPER, bg=SEL)
