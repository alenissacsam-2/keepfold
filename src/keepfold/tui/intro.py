"""The intro, "Gathering": a spark, a crease, the page unfolds, scattered code fragments lift off
the screen, stream into the box and land as the name, the mascot wakes, and the boot log fills
in with the real start-up steps (`boot.Boot`).

Every animated thing is a function of the time and a seeded hash, so any moment can be rendered:
`frame(w, h, t, rows, bar, ...)` is pure. `tv` is the show clock (it jumps ahead when a key skips
the show); `t` is the wall clock (spinner, light sweep, orbit, blink). `play` runs the show on a
`Screen`. `mode` is the Motion setting: "full", "reduced" (no fragment flight, half-length
unfold and fold) or "off" (the finished logo and the boot log, no motion).
"""

import math
import time
from collections.abc import Callable, Sequence
from functools import lru_cache
from typing import NamedTuple

from keepfold.tui import boot as boot_mod
from keepfold.tui import cells as text_cols
from keepfold.tui import fold, intro_text, mascot
from keepfold.tui.boot import INTRO_MIN, Boot, intro_may_end
from keepfold.tui.canvas import (
    AMBER,
    CREASE,
    DIM,
    EYE,
    FAINT,
    GHOST,
    GREEN,
    GREIGE,
    PAPER,
    SHADOW,
    VERM,
    Canvas,
    clamp,
    ease,
    ease_in,
    frac,
    hash32,
    mix,
)

DECODE_END = 1.4  # the name has landed
SHOW_DONE = 2.0  # the show clock a skip jumps to: everything has landed and the mascot is awake
WAKE_AT = 0.95
OPEN_AT = WAKE_AT + 10 / mascot.FPS  # the flap opens at wake frame 10
GROUND = (12, 12, 12)
FRAG = "0123456789abcdef{}<>/\\=+*:;"
ROW_TINT = [EYE, PAPER, (0xEA, 0xE5, 0xDA), GREIGE, (0xCF, 0xC7, 0xB8), CREASE]
TYPE_SPEED = 0.006  # seconds a character takes to type in the boot log
LABEL_W = 16
LAND = 0.16  # how long a cell scrambles after a fragment lands
BLOCK_H = 10
BOOT_AT = 0.45  # the boot log appears
FRAME_S = 1 / 60
BAR_RATE = 12.0  # how fast the bar follows the steps (per second)
SPIN = "\u280b\u2819\u2839\u2838\u283c\u2834\u2826\u2827\u2807\u280f"
SHAPES_INK, SHAPES_SHADOW = "\u2591\u2592\u2593", "\u2500\u2502\u250c\u2510\u2514\u2518\u2571\u2572"

_LETTERS = {  # ANSI Shadow
    "K": ["██╗  ██╗", "██║ ██╔╝", "█████╔╝ ", "██╔═██╗ ", "██║  ██╗", "╚═╝  ╚═╝"],
    "E": ["███████╗", "██╔════╝", "█████╗  ", "██╔══╝  ", "███████╗", "╚══════╝"],
    "P": ["██████╗ ", "██╔══██╗", "██████╔╝", "██╔═══╝ ", "██║     ", "╚═╝     "],
    "F": ["███████╗", "██╔════╝", "█████╗  ", "██╔══╝  ", "██║     ", "╚═╝     "],
    "O": [" ██████╗ ", "██╔═══██╗", "██║   ██║", "██║   ██║", "╚██████╔╝", " ╚═════╝ "],
    "L": ["██╗     ", "██║     ", "██║     ", "██║     ", "███████╗", "╚══════╝"],
    "D": ["██████╗ ", "██╔══██╗", "██║  ██║", "██║  ██║", "██████╔╝", "╚═════╝ "],
}  # fmt: skip
WORDMARK = ["".join(_LETTERS[ch][r] for ch in "KEEPFOLD") for r in range(6)]
WM_W = len(WORDMARK[0])
# the ink cells of the name (x, row)
INK = [(x, r) for r in range(6) for x in range(WM_W) if WORDMARK[r][x] != " "]
# when each wordmark cell is landed on: from the middle (the fold) outward, with jitter
WORD_T = [
    [0.50 + 0.55 * abs(x - WM_W / 2) / (WM_W / 2) + 0.10 * frac(x, r, 9) for x in range(WM_W)]
    for r in range(6)
]


@lru_cache(maxsize=1)
def _version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("keepfold")
    except PackageNotFoundError:
        return ""


# ---------- boot rows: what a frame draws, in show time ----------


class Row(NamedTuple):
    """One boot-log row. `t0` is when the step began on the show clock; it ran `ms` milliseconds."""

    label: str
    state: str = boot_mod.PENDING
    detail: str = ""
    t0: float = 0.0
    ms: int = 0
    critical: bool = True


def rows_of(main: Boot, t0: float, warm: Boot | None = None) -> list[Row]:
    """A row per planned step (started or not), in display order, with times on the show clock
    that began at `t0` of the boot's clock. A reader sees a finished state only after its detail
    and `ms` are set, so the state is read first."""
    out = []
    for boot, critical in ((main, True), (warm, False)):
        if boot is None:
            continue
        steps = list(boot.steps)
        for i, planned in enumerate(boot.plan):
            step = steps[i] if i < len(steps) else None
            if step is None:
                out.append(Row(planned.label, critical=critical and planned.critical))
                continue
            state = step.state
            out.append(
                Row(
                    planned.label,
                    state,
                    step.detail,
                    step.started - t0,
                    step.ms,
                    critical and planned.critical,
                )
            )
    known = intro_text.ORDER
    return sorted(out, key=lambda r: known.index(r.label) if r.label in known else len(known))


def progress(rows: Sequence[Row]) -> float:
    """The share of the steps the intro waits for that are finished (all steps if none are)."""
    pool = [r for r in rows if r.critical] or list(rows)
    return sum(r.state in boot_mod.FINISHED for r in pool) / len(pool) if pool else 1.0


def eased_bar(bar: float, target: float, dt: float) -> float:
    """The bar one frame later: it follows `target` smoothly and never moves backwards."""
    new = bar + (target - bar) * min(1.0, max(0.0, dt) * BAR_RATE)
    new = target if target - new < 0.004 else new
    return max(bar, min(new, target))


# ---------- layout ----------


class Layout(NamedTuple):
    mascot: bool
    x0: int
    bw: int  # the logo block's width
    y0: int
    cy: int  # its middle row: the fold
    wx: int  # the name's left
    wy: int
    log_y: int
    n: int  # boot rows
    prog_y: int
    small: bool  # too narrow for the big letters


def layout(w: int, h: int, n: int) -> Layout:
    big = w >= WM_W + 30
    bw = WM_W + (24 if big else 0)
    y0 = max(0, (h - (13 + n + 1)) // 2)
    x0 = max(0, (w - bw) // 2)
    wx = x0 + (24 if big else 0)
    return Layout(big, x0, bw, y0, y0 + 4, wx, y0 + 1, y0 + 12, n, y0 + 12 + n + 1, w < WM_W + 4)


# ---------- fragments: the scattered code that gathers into the name ----------


class Frag(NamedTuple):
    kind: str  # "fly": lifts and lands on a cell; "fade": flickers, then fades out
    x: int
    y: int
    glyph: int
    a: float  # when it lifts (fly) or starts to fade (fade)
    b: float  # when it lands
    p0: tuple[float, float] | None
    ctl: tuple[float, float] | None
    p2: tuple[float, float] | None
    red: bool
    phase: float = 0.0  # when in its 0.3 s flicker cycle it starts


def _origins(lay: Layout, w: int, h: int) -> list[tuple[int, int]]:
    """Where fragments sit: sparse cells over the screen outside the logo area, nearest first."""
    zone = (lay.x0 - 3, lay.y0 - 2, lay.x0 + lay.bw + 3, lay.prog_y + 2)
    cx, cy = lay.x0 + lay.bw / 2, lay.cy
    cells = [
        (x, y)
        for y in range(h)
        for x in range(w)
        if not (zone[0] <= x <= zone[2] and zone[1] <= y <= zone[3]) and hash32(x, y, 3) % 16 == 0
    ]
    return sorted(cells, key=lambda p: (p[0] - cx) ** 2 + ((p[1] - cy) * 2) ** 2)


def _targets(lay: Layout) -> list[tuple[int, int, float]]:
    """The cells fragments land on (x, y, arrival time): the name's ink and a few of the mascot."""
    out = [(lay.wx + x, lay.wy + r, WORD_T[r][x]) for x, r in INK]
    if lay.mascot:  # the mascot's box absorbs a few
        cells = [
            (c, r)
            for r, row in enumerate(mascot.OPEN)
            for c, (top, bot) in enumerate(row)
            if top or bot
        ]
        out += [
            (lay.x0 + c, lay.y0 + r, 0.55 + 0.35 * frac(c, r, 6))
            for c, r in cells
            if hash32(c, r, 8) % 3 == 0
        ]
    return out


def _flight(i: int, ox: int, oy: int, target: tuple[int, int, float]) -> Frag:
    """A fragment's curve: a quadratic Bezier with a seeded side offset, in a space where a row
    is twice a column."""
    tx, ty, arrives = target
    start = (ox, oy * 2)
    end = (tx, ty * 2)
    mx, my = (start[0] + end[0]) / 2, (start[1] + end[1]) / 2
    dx, dy = end[0] - start[0], end[1] - start[1]
    ln = math.hypot(dx, dy) or 1.0
    side = 0.28 * ln * (1 if hash32(i, 2) % 2 else -1)
    ctl = (mx - dy / ln * side, my + dx / ln * side)
    lift = 0.35 + frac(i, 1) * max(0.0, arrives - 0.55)
    glyph = hash32(ox, oy, 1) % len(FRAG)
    return Frag("fly", ox, oy, glyph, lift, arrives, start, ctl, end, i % 12 == 0, frac(ox, oy, 7))


@lru_cache(maxsize=8)
def plan(w: int, h: int, n: int) -> tuple[Frag, ...]:
    """Seeded fragments over the screen outside the logo area, and the cell each one flies to."""
    lay = layout(w, h, n)
    origins = _origins(lay, w, h)
    targets = _targets(lay)
    count = min(260, int(0.8 * len(origins)), len(targets))
    by_hash = sorted(targets, key=lambda t: hash32(int(t[0]), int(t[1]), 5))[:count]
    chosen = sorted(by_hash, key=lambda t: t[2])
    frags = []
    for i, (ox, oy) in enumerate(origins):
        if i < count:
            frags.append(_flight(i, ox, oy, chosen[i]))
        else:
            glyph = hash32(ox, oy, 1) % len(FRAG)
            frags.append(
                Frag(
                    "fade",
                    ox,
                    oy,
                    glyph,
                    0.6 + frac(i, 4) * 0.3,
                    0,
                    None,
                    None,
                    None,
                    False,
                    frac(ox, oy, 7),
                )
            )
    return tuple(frags)


def sprinkle_colour(x: int, y: int):
    return FAINT if hash32(x, y, 6) % 3 == 0 else mix(GHOST, FAINT, 0.6)


def flight_colour(s: float, red: bool):
    if red:
        return VERM
    if s < 0.33:
        return mix(FAINT, DIM, s / 0.33)
    if s < 0.66:
        return mix(DIM, CREASE, (s - 0.33) / 0.33)
    return mix(CREASE, EYE, (s - 0.66) / 0.34)


def _bezier(f: Frag, s: float) -> tuple[int, int]:
    assert f.p0 and f.ctl and f.p2
    q = 1 - s
    x = q * q * f.p0[0] + 2 * q * s * f.ctl[0] + s * s * f.p2[0]
    y = (q * q * f.p0[1] + 2 * q * s * f.ctl[1] + s * s * f.p2[1]) / 2
    return round(x), round(y)


def draw_fragments(c: Canvas, frags: Sequence[Frag], t: float) -> None:
    """Sprinkled code, flickering in place until it lifts off along its own curve and lands."""
    for f in frags:
        glyph = FRAG[(f.glyph + int(t / 0.3 + f.phase)) % len(FRAG)]
        if f.kind == "fade":
            k = 1.0 if t < f.a else 1 - (t - f.a) / (1.0 - f.a)
            if k > 0:
                c.put(f.x, f.y, glyph, fg=mix(GROUND, sprinkle_colour(f.x, f.y), k))
        elif t < f.a:
            c.put(f.x, f.y, glyph, fg=sprinkle_colour(f.x, f.y))
        elif t < f.b:
            s = ease_in((t - f.a) / (f.b - f.a))
            x, y = _bezier(f, s)
            c.put(x, y, FRAG[f.glyph], fg=flight_colour(s, f.red))


def draw_orbit(c: Canvas, lay: Layout, t: float) -> None:
    """Waiting: a few quiet dots circle the logo on an ellipse. Soft dots, not letters: in a still
    frame letters read as debris, dots read as motion."""
    cx, cy = lay.x0 + lay.bw / 2, lay.cy
    rx = min(lay.bw / 2 + 7, c.w / 2 - 2)
    for i in range(8):
        ang = i * 0.7854 + t * 0.32
        x, y = round(cx + rx * math.cos(ang)), round(cy + 6.5 * math.sin(ang))
        if 0 <= x < c.w and 0 <= y < c.h and y < lay.log_y - 1 and c.cells[y][x][0] == " ":
            near = 0.5 + 0.5 * math.sin(ang)  # the lower half of the ellipse is "in front"
            c.put(x, y, "\u2022" if near > 0.7 else "\u00b7", fg=mix(GHOST, DIM, near))


# ---------- the box: spark, crease, unfold ----------


def _draw_crease(c: Canvas, lay: Layout, tv: float) -> None:
    """The spark (one block), then a vermilion line growing outward from it."""
    mid = lay.x0 + lay.bw // 2
    if tv < 0.10:
        c.put(mid, lay.cy, "\u258c", fg=VERM)
        return
    half = round(ease((tv - 0.10) / 0.20) * lay.bw / 2)
    c.put(mid - half, lay.cy, "\u2501" * (2 * half + 1), fg=VERM)


def _draw_sheet(c: Canvas, lay: Layout, tv: float, mode: str) -> None:
    """The band open from the crease to the logo block, with dot paper inside."""
    x0, bw, y0, cy = lay.x0, lay.bw, lay.y0, lay.cy
    u = 1.0 if mode == "off" else clamp((tv - 0.30) / 0.25)
    up, down = round(ease(u) * (cy - y0)), round(ease(u) * (y0 + BLOCK_H - 1 - cy))
    # the dot paper is the inside of the opened sheet: it fades once the name has landed
    dot = mix(GROUND, GHOST, ease(u) * (1 - clamp((tv - 0.95) / 0.3)))
    for y in range(cy - up, cy + down + 1):
        if (y - y0) % 2 == 0 and dot != GROUND:
            for x in range(x0, x0 + bw, 4):
                c.put(x, y, "\u00b7", fg=dot)
    if u < 1:  # the crease cools as the sheet opens
        line = mix(VERM, CREASE, u * 2) if u < 0.5 else mix(CREASE, GROUND, (u - 0.5) * 2)
        c.put(x0, cy, "\u2501" * bw, fg=line)


def draw_band(c: Canvas, lay: Layout, tv: float, mode: str) -> None:
    """Spark, then a crease line growing outward, then the band opens to the logo block."""
    if mode == "reduced":
        tv *= 2  # half-length
    if mode != "off" and tv < 0.30:
        _draw_crease(c, lay, tv)
    else:
        _draw_sheet(c, lay, tv, mode)


# ---------- the mascot (no tile: it stands on the terminal ground) ----------


def put_pixels(c: Canvas, x: int, y: int, cell: mascot.Cell) -> None:
    """One mascot cell: two stacked pixels, either may be None (the ground shows through)."""
    top, bot = cell
    if top is None and bot is None:
        return
    if bot is None:
        c.put(x, y, "\u2580", fg=top)
    elif top is None:
        c.put(x, y, "\u2584", fg=bot)
    else:
        c.put(x, y, "\u2580", fg=top, bg=bot)


def _mascot_pose(tv: float, t: float, mode: str) -> tuple[list, range]:
    """The frame to draw and which of its rows are open at this moment."""
    if mode == "off":
        return mascot.OPEN, range(10)
    wake = mascot.WAKE
    frame = wake[min(int((tv - WAKE_AT) * mascot.FPS), len(wake) - 1)] if tv >= WAKE_AT else wake[0]
    if tv >= 2.0 and (t % 3.0) < 0.12:
        frame = mascot.BLINK  # blinks about every three seconds while start-up runs
    half = ease((tv - 0.55) / 0.25) * 5  # its own small unfold: rows open from its middle
    return frame, range(max(0, round(5 - half)), min(10, round(5 + half)))


def draw_mascot(c: Canvas, lay: Layout, tv: float, t: float, mode: str) -> None:
    if mode != "off" and tv < 0.55:
        return
    frame, rows = _mascot_pose(tv, t, mode)
    for r in rows:
        if r < len(frame):
            for col, cell in enumerate(frame[r]):
                put_pixels(c, lay.x0 + col, lay.y0 + r, cell)
    if mode == "off" or tv >= 0.8:
        c.put(lay.x0 + 3, lay.y0 + 9, "\u2580" * 14, fg=GHOST)  # a soft shadow on the ground


def draw_memory(c: Canvas, lay: Layout, tv: float) -> None:
    """Three vermilion dots rise from the flap as it opens (memory moving out)."""
    for i in range(3):
        k = clamp((tv - OPEN_AT - 0.08 * i) / 0.32)
        if 0 < k < 1:
            c.put(
                lay.x0 + 8 + 2 * i,
                lay.y0 + 1 - int(k * 5),
                "\u00b7",
                fg=mix(VERM, GROUND, k * k),
                bold=True,
            )


# ---------- the name ----------


def wordmark_colour(ch: str, r: int, x: int, age: float, *, t: float, tv: float):
    """A wordmark cell's colour: eye-white settle, then its row tint, plus the light sweep."""
    col = EYE if age < LAND + 0.034 else ROW_TINT[r] if ch == "\u2588" else SHADOW
    if tv >= DECODE_END:
        pos = ((t - DECODE_END) % 2.2) / 2.2 * (WM_W + 30) - 15
        d = abs(x + r * 1.5 - pos)
        if d < 6:
            col = mix(col, EYE if ch == "\u2588" else CREASE, (1 - d / 6) * 0.6)
    return col


def draw_wordmark(c: Canvas, lay: Layout, tv: float, t: float, mode: str) -> None:
    for x, r in INK:
        ch = WORDMARK[r][x]
        age = tv - WORD_T[r][x] if mode != "off" else 9.0
        if age < 0:
            continue
        if age >= LAND:
            c.put(lay.wx + x, lay.wy + r, ch, fg=wordmark_colour(ch, r, x, age, t=t, tv=tv))
            continue
        p = age / LAND  # shape-aware scramble: block cells stay blocks, line cells stay lines
        pick = hash32(x, r, int(tv * 25))
        if ch == "\u2588":
            c.put(lay.wx + x, lay.wy + r, SHAPES_INK[pick % 3], fg=mix(DIM, CREASE, p))
        else:
            c.put(lay.wx + x, lay.wy + r, SHAPES_SHADOW[pick % 8], fg=mix(FAINT, DIM, p))


def draw_tagline(c: Canvas, lay: Layout, tv: float) -> None:
    tagline = intro_text.tagline()
    n = round(len(tagline) * clamp((tv - 1.05) / 0.25))
    y = lay.wy + 7
    c.put(lay.wx, y, tagline[:n], fg=CREASE)
    if 0 < n < len(tagline):
        c.put(lay.wx + n, y, "#%&@$*+=-:<>/"[hash32(n, int(tv * 40)) % 13], fg=VERM)
    if tv > 1.25 and (ver := _version()):
        label = f"v{ver}"
        c.put(lay.wx + WM_W - len(label), y, label, fg=DIM)


# ---------- boot log: every row is reserved from the start, so nothing jumps ----------

MARK = {  # finished state -> (mark, mark colour, detail colour)
    boot_mod.OK: ("\u2713", GREEN, DIM),
    boot_mod.WARN: ("!", AMBER, AMBER),
    boot_mod.FAIL: ("\u2717", VERM, VERM),
    boot_mod.SKIPPED: ("\u2013", FAINT, FAINT),
}


def took(ms: int) -> str:
    return f"{ms} ms" if ms < 1000 else f"{ms / 1000:.1f} s"


def spinner(t: float) -> str:
    return SPIN[int(t * 12) % len(SPIN)]


def _draw_running(
    c: Canvas, lay: Layout, y: int, row: Row, *, t: float, ctx: tuple[str, bool]
) -> None:
    mode, joined = ctx
    elapsed = f"{max(0.0, t - row.t0):.1f} s"
    word = intro_text.live(row.label, joined=joined)
    info = f"{word} \u00b7 {elapsed}" if word else elapsed
    mark = spinner(t) + " " if mode != "off" else "\u203a "
    c.segs(
        lay.wx,
        y,
        [
            (mark, VERM, True),
            (text_cols.pad(intro_text.label(row.label), LABEL_W), PAPER),
            (info, DIM),
        ],
    )


def _draw_done(c: Canvas, lay: Layout, y: int, row: Row, *, t: float, animated: bool) -> None:
    mark, mark_col, detail_col = MARK.get(row.state, MARK[boot_mod.OK])
    if row.detail == "not_downloaded":  # a hint, not a problem: search works on words
        mark, mark_col, detail_col = "\u00b7", DIM, DIM
    text = text_cols.truncate(
        intro_text.detail(row.label, row.state, row.detail), WM_W - LABEL_W - 12
    )
    typed = int((t - (row.t0 + row.ms / 1000)) / TYPE_SPEED) if animated else len(text)
    label = text_cols.pad(intro_text.label(row.label), LABEL_W)
    c.segs(
        lay.wx,
        y,
        [(mark + " ", mark_col), (label, FAINT if row.state == boot_mod.SKIPPED else CREASE)]
        + [(text[: max(0, typed)], detail_col)],
    )
    if typed >= len(text) and row.state != boot_mod.SKIPPED:
        ms = took(row.ms)
        c.put(lay.wx + WM_W - len(ms), y, ms, fg=DIM)


def draw_boot(c: Canvas, lay: Layout, rows: Sequence[Row], t: float, ctx: tuple[str, bool]) -> None:
    """One line per step: faint and waiting, running with live seconds, or done with its detail."""
    mode, _joined = ctx
    for i, row in enumerate(rows[: lay.n]):
        y = lay.log_y + i
        if row.state == boot_mod.PENDING:
            label = intro_text.label(row.label)
            c.segs(lay.wx, y, [("\u00b7  ", FAINT), (label, FAINT)])
        elif row.state == boot_mod.RUNNING:
            _draw_running(c, lay, y, row, t=t, ctx=ctx)
        else:
            _draw_done(c, lay, y, row, t=t, animated=mode != "off")


def draw_progress(c: Canvas, lay: Layout, bar: float) -> None:
    """One blank row under the log, as wide as the wordmark."""
    width = WM_W - 5
    k = round(bar * width)
    c.put(lay.wx, lay.prog_y, "\u2501" * k, fg=VERM)
    c.put(lay.wx + k, lay.prog_y, "\u2500" * (width - k), fg=FAINT)
    c.put(lay.wx + width + 1, lay.prog_y, f"{int(bar * 100):>3}%", fg=DIM)


# ---------- the frame ----------


def frame(
    w: int,
    h: int,
    t: float,
    rows: Sequence[Row],
    bar: float,
    *,
    mode: str = "full",
    joined: bool = False,
    tv: float | None = None,
) -> Canvas:
    """One intro frame for a w x h window at wall time `t`. `rows`: one `Row` per planned step
    (pending ones too, so the log never changes height); `bar` 0..1. `tv` is the show clock when
    it is not `t` (after a skip)."""
    tv = t if tv is None else tv
    c = Canvas(w, h)
    lay = layout(w, h, len(rows))
    if lay.small:  # too narrow for the big letters
        name = intro_text.SMALL_NAME
        shown = name[: round(len(name) * clamp(tv / 1.2))] if mode == "full" else name
        c.put(max(0, (w - len(name)) // 2), lay.wy + 2, shown, fg=PAPER, bold=True)
        return c
    if mode == "full":
        draw_fragments(c, plan(w, h, lay.n), tv)
    draw_band(c, lay, tv, mode)
    if lay.mascot:
        draw_mascot(c, lay, tv, t, mode)
        if mode == "full":
            draw_memory(c, lay, tv)
    draw_wordmark(c, lay, tv, t, mode)
    draw_tagline(c, lay, tv if mode != "off" else 9)
    if mode == "full" and tv >= DECODE_END + 0.3:
        draw_orbit(c, lay, t)
    if mode == "off" or t >= BOOT_AT:
        draw_boot(c, lay, rows, t, (mode, joined))
        draw_progress(c, lay, bar)
    return c


# ---------- the show ----------


def _read_keys(keys, typed: list[str]) -> bool:
    """Collect the typed letters; True when any key came (it skips the show). Ctrl+C raises."""
    got = keys.read()
    for k in got:
        if k == "C-C":
            raise KeyboardInterrupt
        if len(k) == 1 and k.isprintable():
            typed.append(k)
    return bool(got)


def _fold_out(screen, ctx: tuple[Canvas, str, list[str]], keys, clock, sleep) -> None:
    """The intro folds shut over its last frame and stops on the eye-white flash; the caller
    unfolds the next screen from there. Letters typed meanwhile are still collected."""
    last, mode, typed = ctx
    scale = fold.SCALE.get(mode)
    if not scale:
        return
    t0 = clock()
    while (p := (clock() - t0) / (fold.FOLD_IN_S * scale)) < 1:
        _read_keys(keys, typed)
        screen.show(fold.fold_in(last, p))
        sleep(FRAME_S)
    _read_keys(keys, typed)
    screen.show(fold.fold_in(last, 1.0))
    sleep(fold.FLASH_S * scale)


def play(
    screen,
    keys,
    boot: Boot,
    *,
    joined: bool,
    mode: str,
    warm: Boot | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Draw the intro over the real start-up work until `boot.intro_may_end` says so, fold it
    shut and return the letters typed meanwhile (type-ahead). Any key skips the show but not the
    wait for the critical steps; Ctrl+C raises KeyboardInterrupt. `warm`: the model's own Boot,
    shown as a row but never waited for. The screen is left on the eye-white flash."""
    typed: list[str] = []
    skipped, bar, last_t = False, 0.0, 0.0
    t0 = boot.clock()
    last = Canvas(1, 1)
    with boot_mod.fast_switch():
        while True:
            started = boot.clock()
            t = started - t0
            skipped = _read_keys(keys, typed) or skipped
            rows = rows_of(boot, t0, warm)
            target = progress(rows)
            bar = eased_bar(bar, target, t - last_t)
            last_t = t
            waiting = t if not (skipped or mode == "off") else max(t, INTRO_MIN)
            done = intro_may_end(waiting, boot, joined=joined)
            bar = target if done else bar
            w, h = screen.term.size()
            last = frame(
                w, h, t, rows, bar, mode=mode, joined=joined, tv=max(t, SHOW_DONE) if skipped else t
            )
            screen.show(last)
            if done:
                break
            sleep(max(0.0, FRAME_S - (boot.clock() - started)))
        _fold_out(screen, (last, mode, typed), keys, boot.clock, sleep)
    return "".join(typed)
