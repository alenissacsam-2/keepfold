"""What is drawn over a page: the keys list (`?`, `/help`) and the toast. The command palette
(Ctrl+K) is a later addition to this module. An overlay is modal: while one is open every key
goes to `handle`, and the page behind it is drawn dimmed.
"""

from __future__ import annotations

from keepfold.tui.canvas import BAR, CREASE, DIM, PAPER, SEL, VERM, Canvas, ease
from keepfold.tui.cells import text_width
from keepfold.tui.messages import say

KEYS = "keys"
KEY_GROUPS = [
    (
        "keys.pages",
        [
            ("F1 - F6", "keys.fkeys"),
            ("ctrl+\u2190 / \u2192", "keys.pagenav"),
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
TOAST_FOR, TOAST_IN = 2.5, 0.05  # seconds shown, seconds to slide in


def handle(shell, key: str, now: float) -> None:
    """A key while an overlay is open: Esc (or ? on the keys list) closes it."""
    if key == "ESC" or (key == "?" and shell.overlay == KEYS):
        shell.overlay = None


def draw_keys(canvas: Canvas) -> None:
    box_w, box_h = min(84, canvas.w - 4), 19
    bx, by = (canvas.w - box_w) // 2, max(1, (canvas.h - box_h) // 3)
    canvas.box(bx, by, box_w, box_h, CREASE, fill=BAR)
    canvas.put(bx + 3, by + 1, say("keys.title"), fg=PAPER, bg=BAR, bold=True)
    canvas.put(bx + box_w - 15, by + 1, say("keys.close"), fg=DIM, bg=BAR)
    columns = [KEY_GROUPS[0:2], KEY_GROUPS[2:5]] if box_w >= 70 else [KEY_GROUPS]
    col_w = (box_w - 6) // len(columns)
    for index, groups in enumerate(columns):
        _key_column(canvas, bx + 3 + index * col_w, by + 3, col_w, groups)


def _key_column(canvas: Canvas, x: int, y: int, width: int, groups: list) -> None:
    for title, rows in groups:
        canvas.put(x, y, say(title), fg=DIM, bg=BAR, bold=True)
        y += 1
        for key, what in rows:
            canvas.put(x, y, key, fg=VERM if key == "ctrl+c" else CREASE, bg=BAR)
            canvas.put(x + 14, y, say(what)[: width - 16], fg=DIM, bg=BAR)
            y += 1
        y += 1


def draw(canvas: Canvas, shell) -> Canvas:
    """The page dimmed, with the open overlay on top."""
    dimmed = canvas.dimmed(9)
    draw_keys(dimmed)
    return dimmed


def draw_toast(canvas: Canvas, shell, row: int, now: float) -> None:
    """The toast, sliding in from the right with a vermilion edge; it clears itself."""
    if not shell.toast:
        return
    text, started = shell.toast
    age = now - started
    if age > TOAST_FOR:
        shell.toast = None
        return
    label = f" {text} "
    slide = round((1 - ease(age / TOAST_IN)) * (text_width(label) + 3))
    x = canvas.w - 3 - text_width(label) + slide
    canvas.put(x, row, "\u258c", fg=VERM, bg=SEL)
    canvas.put(x + 1, row, label, fg=PAPER, bg=SEL)
