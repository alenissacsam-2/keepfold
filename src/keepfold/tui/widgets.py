"""Small drawing helpers shared by the chrome, the pages and the overlays."""

from __future__ import annotations

from keepfold.tui.canvas import CREASE, DIM, VERM, Canvas
from keepfold.tui.cells import clusters, text_width

SPIN = "\u280b\u2819\u2839\u2838\u283c\u2834\u2826\u2827\u2807\u280f"
SPIN_PER_SECOND = 12


def spinner(now: float) -> str:
    """The braille spinner glyph for this moment."""
    return SPIN[int(now * SPIN_PER_SECOND) % len(SPIN)]


def meter(share: float, cells: int = 5) -> str:
    """A bar of `cells` small blocks, `share` (0 to 1) of them filled."""
    filled = round(share * cells)
    return "\u25b0" * filled + "\u25b1" * (cells - filled)


def highlight(
    canvas: Canvas, x: int, y: int, text: str, hits: list[int], *, base, bg=None, bold=False
) -> None:
    """Draw text with the characters at `hits` (fuzzy-match positions) in vermilion."""
    i = 0
    for unit in clusters(text):  # a consonant and its marks are drawn together, hit if any is
        hit = any(j in hits for j in range(i, i + len(unit)))
        x = canvas.put(x, y, unit, fg=VERM if hit else base, bg=bg, bold=bold or hit)
        i += len(unit)


def hint_row(canvas: Canvas, x: int, y: int, hints: list[tuple[str, str]], limit: int) -> int:
    """Draw (key, label) pairs as 'key label'; pairs from the end are dropped to fit `limit`."""
    while hints and sum(text_width(key) + text_width(label) + 5 for key, label in hints) > limit:
        hints = hints[:-1]
    for key, label in hints:
        x = canvas.put(x, y, key, fg=CREASE)
        x = canvas.put(x, y, f" {label}   ", fg=DIM)
    return x


BLOCKS = "\u2581\u2582\u2583\u2584\u2585\u2586\u2587\u2588"


def spark(values, lo=None, hi=None) -> str:
    """One eighth-block glyph per value, its height scaled between `lo` and `hi` (default: the
    lowest and highest of `values`)."""
    if not values:
        return ""
    lo = min(values) if lo is None else lo
    hi = max(values) if hi is None else hi
    span = max(1e-9, hi - lo)
    return "".join(BLOCKS[min(7, int((v - lo) / span * 7.999))] for v in values)
