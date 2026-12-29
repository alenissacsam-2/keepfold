"""The styled grid every frame is drawn on, and the screen that writes it to the terminal.

A frame is a fresh Canvas (cells of text, colours, bold). `Screen` compares it with the
previous one and sends only the rows that changed, in one write wrapped in synchronized output.
Rules this module keeps:
- `Canvas.put` is the one place text enters the grid and it drops every control character
  (see `cells.clean`), so the renderer only ever emits cell text plus its own SGR, CUP and CHA.
- The last cell of the last row is never written (it would scroll the terminal).
- After a run of Indic or other shaped text the row is re-anchored with CHA, because terminals
  disagree about how wide a conjunct is.
"""

from collections import namedtuple
from collections.abc import Mapping
from functools import lru_cache

from keepfold.tui.cells import clean, text_width, widens, width

ESC = "\x1b["
RESET = f"{ESC}0m"
SYNC_ON, SYNC_OFF = f"{ESC}?2026h", f"{ESC}?2026l"

RGB = tuple[int, int, int]

# ---------- palette ----------
INK, PAPER, EYE = (0x14, 0x14, 0x14), (0xF4, 0xF1, 0xE8), (0xF6, 0xF2, 0xEA)
GREIGE, CREASE, DIM = (0xDD, 0xD6, 0xC9), (0xB9, 0xB1, 0xA1), (0x8A, 0x84, 0x7A)
FAINT, GHOST, BAR, SEL = (
    (0x55, 0x50, 0x4A),
    (0x2A, 0x28, 0x25),
    (0x23, 0x21, 0x1E),
    (0x36, 0x33, 0x2E),
)
VERM, GREEN, AMBER = (0xE2, 0x49, 0x2B), (0x6F, 0xB5, 0x7E), (0xE0, 0xA4, 0x3B)
SHADOW = (0x6A, 0x64, 0x5C)
HUES = {
    "sage": (0x8F, 0xA9, 0x8B),
    "slate": (0x7F, 0x95, 0xB0),
    "ochre": (0xC2, 0xA1, 0x5F),
    "plum": (0xA0, 0x84, 0x9E),
    "teal": (0x6F, 0xA3, 0xA0),
    "clay": (0xB4, 0x8A, 0x74),
}
DEFAULT_FG = (0xCC, 0xCC, 0xCC)
DIMS = {DIM, FAINT, GHOST}  # with no colour these three read as SGR "dim"
REVERSED = {SEL, PAPER}  # and these backgrounds as SGR "reverse"

# ---------- small maths ----------


def hash32(*keys: int) -> int:
    """A fixed hash: the same inputs give the same result, so every frame is reproducible."""
    x = 2166136261
    for k in keys:
        x = ((x ^ (k & 0xFFFFFFFF)) * 16777619) & 0xFFFFFFFF
    x ^= x >> 13
    x = (x * 0x5BD1E995) & 0xFFFFFFFF
    return x ^ (x >> 15)


def frac(*keys: int) -> float:
    """The hash as a number in [0, 1)."""
    return (hash32(*keys) % 10000) / 10000


def clamp(v: float) -> float:
    return 0.0 if v < 0 else 1.0 if v > 1 else v


def mix(a: RGB, b: RGB, t: float) -> RGB:
    return (
        int(a[0] + (b[0] - a[0]) * t),
        int(a[1] + (b[1] - a[1]) * t),
        int(a[2] + (b[2] - a[2]) * t),
    )


def ease(t: float) -> float:
    return 1 - (1 - clamp(t)) ** 3


def ease_in(t: float) -> float:
    return clamp(t) ** 3


def ease_io(t: float) -> float:
    t = clamp(t)
    return 4 * t**3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


@lru_cache(maxsize=65536)
def shade(col: RGB | None, level: int, toward: RGB = GHOST) -> RGB:
    """A colour pulled toward `toward` by level/16; memoised because a fold touches every cell."""
    return mix(col or DEFAULT_FG, toward, level / 16)


# ---------- colour depth ----------

Style = namedtuple("Style", "depth accent", defaults=("truecolor", "vermilion"))
Style.__doc__ = (
    "How cells are written: depth is truecolor, 256, 16 or none; accent 'ink' draws the "
    "vermilion accent as bold paper instead."
)
DEFAULT_STYLE = Style()
_TRUECOLOR_TERMS = ("vscode", "iTerm.app", "WezTerm")


def detect_depth(env: Mapping[str, str], setting: str = "auto") -> str:
    """The colour depth: NO_COLOR wins, then the `shell.colour` setting, then the terminal."""
    if env.get("NO_COLOR") or setting == "none":
        return "none"
    if setting == "16":
        return "16"
    if env.get("COLORTERM") in ("truecolor", "24bit") or env.get("WT_SESSION"):
        return "truecolor"
    return "truecolor" if env.get("TERM_PROGRAM") in _TRUECOLOR_TERMS else "256"


_PAL16 = (
    (0, 0, 0), (170, 0, 0), (0, 170, 0), (170, 85, 0), (0, 0, 170), (170, 0, 170), (0, 170, 170),
    (170, 170, 170), (85, 85, 85), (255, 85, 85), (85, 255, 85), (255, 255, 85), (85, 85, 255),
    (255, 85, 255), (85, 255, 255), (255, 255, 255),
)  # fmt: skip
_CUBE = (0, 95, 135, 175, 215, 255)


def _dist(a: RGB, b: RGB) -> int:
    return sum((x - y) ** 2 for x, y in zip(a, b, strict=True))


def _code16(rgb: RGB, *, background: bool) -> int:
    i = min(range(16), key=lambda k: _dist(rgb, _PAL16[k]))
    base = (40 if background else 30) if i < 8 else (100 if background else 90)
    return base + i % 8


def _index256(rgb: RGB) -> int:
    """The nearest xterm-256 colour: the 6x6x6 cube or the 24-step grey ramp."""
    cube = [min(range(6), key=lambda i: abs(_CUBE[i] - v)) for v in rgb]
    cube_rgb = (_CUBE[cube[0]], _CUBE[cube[1]], _CUBE[cube[2]])
    step = min(23, max(0, round((sum(rgb) / 3 - 8) / 10)))
    level = 8 + 10 * step
    if _dist(rgb, (level, level, level)) < _dist(rgb, cube_rgb):
        return 232 + step
    return 16 + 36 * cube[0] + 6 * cube[1] + cube[2]


def _color_code(depth: str, rgb: RGB, *, background: bool) -> str:
    target = 48 if background else 38
    if depth == "truecolor":
        return f"{target};2;{rgb[0]};{rgb[1]};{rgb[2]}"
    if depth == "256":
        return f"{target};5;{_index256(rgb)}"
    return str(_code16(rgb, background=background))


def _color_codes(style: Style, fg: RGB | None, bg: RGB | None) -> list[str]:
    if style.depth == "none":  # only bold, dim and reverse carry meaning
        return ["2"] * (fg in DIMS) + ["7"] * (bg in REVERSED)
    codes = []
    if fg:
        codes.append(_color_code(style.depth, fg, background=False))
    if bg:
        codes.append(_color_code(style.depth, bg, background=True))
    return codes


@lru_cache(maxsize=16384)
def sgr(style: Style, fg: RGB | None, bg: RGB | None, bold: bool) -> str:
    """The SGR escape that sets a full cell style from scratch."""
    if style.accent == "ink" and fg == VERM:
        fg, bold = EYE, True
    codes = ["0"] + ["1"] * bold + _color_codes(style, fg, bg)
    return f"{ESC}{';'.join(codes)}m"


# ---------- canvas ----------

BLANK = (" ", None, None, False)  # the shared empty cell; a cell is (text, fg, bg, bold)
_WIDE_TAIL = ""  # the cell a two-column character leaves behind


class Canvas:
    """A w x h grid of cells. A wide character leaves an empty-text cell behind it."""

    def __init__(self, w: int, h: int):
        self.w, self.h = w, h
        self.cells = [[BLANK] * w for _ in range(h)]

    def put(self, x: int, y: int, text: str, *, fg=None, bg=None, bold: bool = False) -> int:
        """Write text at (x, y), clipped and cleaned; returns the column after it."""
        if not 0 <= y < self.h:
            return x + text_width(text)
        row, style = self.cells[y], (fg, bg, bold)
        base, prev = None, ""  # base: the column the next zero-width mark belongs to
        for ch in clean(text):
            step = width(ch)
            if step == 0:
                if widens(prev, ch):  # VS16 turns a one-column symbol into a two-column emoji
                    x += 1
                    self._widen(row, base)
                self._attach(row, base, ch)
            else:
                base = self._place(row, x, ch, step, style)
                x += step
            prev = ch
        return x

    def _attach(self, row: list, base: int | None, mark: str) -> None:
        if base is not None:
            text, *style = row[base]
            row[base] = (text + mark, *style)

    def _widen(self, row: list, base: int | None) -> None:
        if base is not None and base + 1 < self.w:
            self._set(row, base + 1, _WIDE_TAIL, row[base][1:])

    def _place(self, row: list, x: int, ch: str, step: int, style: tuple) -> int | None:
        """Store one character; a wide one that does not fit becomes a space. Returns its column."""
        if not 0 <= x < self.w:
            return None
        if step == 2 and x + 1 >= self.w:
            ch, step = " ", 1
        self._set(row, x, ch, style)
        if step == 2:
            self._set(row, x + 1, _WIDE_TAIL, style)
        return x

    @staticmethod
    def _set(row: list, x: int, text: str, style: tuple) -> None:
        """Write a cell without leaving half of a wide character behind."""
        if row[x][0] == _WIDE_TAIL and x > 0:  # overwrote a tail: its lead is now broken
            row[x - 1] = (" ", *row[x - 1][1:])
        elif x + 1 < len(row) and row[x + 1][0] == _WIDE_TAIL:  # overwrote a lead: orphaned tail
            row[x + 1] = (" ", *row[x + 1][1:])
        row[x] = (text, *style)

    def segs(self, x: int, y: int, segments, *, bg=None) -> int:
        """Write [(text, colour, bold?), ...] left to right; returns the end column."""
        for seg in segments:
            x = self.put(x, y, seg[0], fg=seg[1], bg=bg, bold=len(seg) > 2 and seg[2])
        return x

    def band(self, y: int, bg) -> None:
        """Paint a whole row's background, clearing what was on it."""
        if 0 <= y < self.h:
            self.cells[y] = [(" ", None, bg, False)] * self.w

    def fill(self, x: int, y: int, w: int, h: int, bg) -> None:
        for yy in range(max(0, y), min(self.h, y + h)):
            self.put(x, yy, " " * w, bg=bg)

    def box(self, x: int, y: int, w: int, h: int, edge, *, fill=None) -> None:
        """A rounded box; `fill` paints the inside background."""
        self.put(x, y, "\u256d" + "\u2500" * (w - 2) + "\u256e", fg=edge, bg=fill)
        for yy in range(y + 1, y + h - 1):
            self.put(x, yy, "\u2502" + " " * (w - 2) + "\u2502", fg=edge, bg=fill)
        self.put(x, y + h - 1, "\u2570" + "\u2500" * (w - 2) + "\u256f", fg=edge, bg=fill)

    def dimmed(self, level: int) -> Canvas:
        """A copy with every colour pulled toward the ink background (behind overlays)."""
        out = Canvas(self.w, self.h)
        for y, row in enumerate(self.cells):
            out.cells[y] = [
                (text, shade(fg, level, INK), shade(bg, level, INK) if bg else None, bold)
                for text, fg, bg, bold in row
            ]
        return out


# ---------- rendering ----------


def _is_shaped(text: str) -> bool:
    """True for text whose width terminals disagree on (all but Latin-1, quotes, arrows, boxes)."""
    o = ord(text[0])
    simple = o < 0x100 or 0x2010 <= o <= 0x2027 or 0x2190 <= o <= 0x21FF or 0x2500 <= o <= 0x25FF
    return len(text) > 1 or not simple


def _drop_last_cell(cells: list) -> list:
    """The row without its last cell, and without the wide character that would spill into it."""
    cells = cells[:-1]
    if cells and text_width(cells[-1][0]) == 2:
        cells[-1] = BLANK
    return cells


def render_row(cells: list, *, last: bool, style: Style = DEFAULT_STYLE) -> str:
    """One row as an escape string, run-length styled; `last` drops the screen's final cell."""
    if last:
        cells = _drop_last_cell(cells)
    out, current, prev, unanchored = [], None, None, False
    for col, cell in enumerate(cells, start=1):
        if cell is prev:  # the shared BLANK and other repeats: same style, same text
            out.append(cell[0])
            continue
        prev = cell
        text, fg, bg, bold = cell
        if text == _WIDE_TAIL:
            continue
        shaped = _is_shaped(text)
        if unanchored and not shaped:
            out.append(f"{ESC}{col}G")  # the terminal's own column may have drifted
        unanchored = shaped
        if current != (fg, bg, bold) or not out:
            out.append(sgr(style, fg, bg, bold))
            current = (fg, bg, bold)
        out.append(text)
    return "".join(out) + RESET


class Screen:
    """Writes only the rows that changed, all inside one synchronized-output write per frame.

    Every frame must be a new Canvas: the screen keeps the last one to compare against.
    """

    def __init__(self, term, style: Style = DEFAULT_STYLE):
        self.term, self.style = term, style
        self.prev: list | None = None
        self.size: tuple[int, int] | None = None

    def invalidate(self) -> None:
        """Forget what is on screen, so the next frame repaints everything (after a suspend)."""
        self.size = None

    def frame(self, canvas: Canvas) -> str:
        """The escape string that turns the screen into `canvas`; empty when nothing changed."""
        parts = []
        if self.prev is None or self.size != (canvas.w, canvas.h):
            parts.append(f"{ESC}2J")
            self.prev, self.size = [None] * canvas.h, (canvas.w, canvas.h)
        for y, row in enumerate(canvas.cells):
            if self.prev[y] != row:
                body = render_row(row, last=y == canvas.h - 1, style=self.style)
                parts.append(f"{ESC}{y + 1};1H{body}")
        self.prev = canvas.cells
        return f"{SYNC_ON}{''.join(parts)}{SYNC_OFF}" if parts else ""

    def show(self, canvas: Canvas) -> None:
        """Draw the canvas with one terminal write (nothing when no row changed)."""
        data = self.frame(canvas)
        if data:
            self.term.write(data)
