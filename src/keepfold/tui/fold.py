"""The fold: a screen creases toward its middle row and a vermilion line grows along the crease.

`fold_in` squashes the old screen (0.25 s), one frame of eye-white shows at the crease, and
`unfold` opens the new screen from the same crease (0.30 s). Both take progress p in 0..1, so
a caller maps its own clock (and the Motion setting) to p: `fold_in(c, 0)` is `c` itself,
`fold_in(c, 1)` is the flash, `unfold(c, 0)` is the flat crease and `unfold(c, 1)` is `c`.
"""

import time
from collections.abc import Callable

from keepfold.tui.canvas import CREASE, EYE, GHOST, VERM, Canvas, clamp, ease_io, mix, shade

FOLD_IN_S, FLASH_S, UNFOLD_S = 0.25, 0.02, 0.30
FOLD_S = FOLD_IN_S + FLASH_S + UNFOLD_S  # the whole transition
SCALE = {"full": 1.0, "reduced": 0.5}  # `off` has no entry: it cuts
FRAME_S = 1 / 60

_SHADED: dict[int, dict] = {}  # level -> {cell: darker cell}; equal cells stay one object


def _shade_row(row: list, level: int) -> list:
    cache = _SHADED.setdefault(level, {})
    if len(cache) > 50000:
        cache.clear()
    out = []
    for cell in row:
        got = cache.get(cell)
        if got is None:
            text, fg, bg, bold = cell
            got = cache[cell] = (
                text,
                shade(fg, level, GHOST),
                shade(bg, level, GHOST) if bg else None,
                bold,
            )
        out.append(got)
    return out


def _squash(src: Canvas, p: float, line_w: float, line_col) -> Canvas:
    """Rows of `src` pulled toward the centre row by p (0 untouched, 1 flat), darker near the
    crease, with a crease line `line_w` (0..1) of the width."""
    out = Canvas(src.w, src.h)
    cy = (src.h - 1) / 2
    p = min(p, 0.985)
    for y in range(src.h):
        sy = round(cy + (y - cy) / (1 - p))
        if not 0 <= sy < src.h:
            continue
        near = 1 - abs(y - cy) / (cy + 1)  # 1 on the crease row, 0 at the screen edge
        level = int(p * (3 + 10 * near))
        out.cells[y] = _shade_row(src.cells[sy], level) if level else src.cells[sy]
    if line_w > 0:
        n, mid = max(1, round(line_w * src.w)), round(cy)
        out.cells[mid] = list(out.cells[mid])  # rows are shared with `src`: the line is on a copy
        out.put((src.w - n) // 2, mid, "\u2501" * n, fg=line_col)
    return out


def flash(w: int, h: int) -> Canvas:
    """The one frame at full fold: nothing but an eye-white crease across the screen."""
    out = Canvas(w, h)
    out.put(0, round((h - 1) / 2), "\u2501" * w, fg=EYE)
    return out


def fold_in(c_from: Canvas, p: float) -> Canvas:
    """`c_from` folding shut: p 0 is untouched, p 1 is the eye-white flash."""
    if p >= 1:
        return flash(c_from.w, c_from.h)
    q = ease_io(p)
    return _squash(c_from, q, q, VERM)


def unfold(c_to: Canvas, p: float) -> Canvas:
    """`c_to` opening from the crease: p 0 is the flat crease, p 1 is `c_to` itself."""
    if p >= 1:
        return c_to
    q = 1 - ease_io(p)  # 1 flat, 0 open
    line = mix(VERM, CREASE, clamp((0.9 - q) / 0.5))
    return _squash(c_to, q, 1.0 if q > 0.12 else 0.0, line)


def out(
    screen,
    canvas_fn: Callable[[], Canvas],
    mode: str,
    *,
    clock: Callable[[], float] = time.perf_counter,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """The quit fold: the screen as `canvas_fn()` draws it now folds shut in 0.25 s (half that
    for `reduced`, a cut for `off`). The caller restores the terminal afterwards."""
    scale = SCALE.get(mode)
    if not scale:
        return
    old, t0 = canvas_fn(), clock()
    while (p := (clock() - t0) / (FOLD_IN_S * scale)) < 1:
        screen.show(fold_in(old, p))
        sleep(FRAME_S)
