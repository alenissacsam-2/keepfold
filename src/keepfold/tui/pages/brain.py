"""Brain: the topic map as soft nebulae (a bright core, a faint rim, dotted links between the
topics that share pages), with a side panel for the selected topic.

The facts come from `tui.data.brain()`, read off the draw thread each time the page opens. Titles
are note text: `render.plain` (in data) and `Canvas.put` strip control characters. Left, Right
and Tab move the selection; the largest topic is selected at first.
"""

from __future__ import annotations

import math
from functools import lru_cache

from keepfold.tui.canvas import (
    CREASE,
    DIM,
    EYE,
    FAINT,
    GHOST,
    PAPER,
    VERM,
    Canvas,
    clamp,
    frac,
    mix,
)
from keepfold.tui.cells import pad, text_width, truncate
from keepfold.tui.messages import say
from keepfold.tui.pages.base import Page
from keepfold.tui.widgets import spark

# where the topics sit on the map, largest first, as fractions of the map's width and height
SLOTS = ((0.10, 0.04), (0.50, 0.00), (0.90, 0.06), (0.16, 0.92), (0.52, 0.80), (0.90, 0.96))
BITS = {(0, 0): 1, (0, 1): 2, (0, 2): 4, (1, 0): 8, (1, 1): 16, (1, 2): 32, (0, 3): 64, (1, 3): 128}
PANEL_W, PANEL_NARROW_W = 38, 30  # the side panel's width at 96 columns and more, and below
KIND_BAR = 14  # cells in a kind's bar at the largest kind
TOPIC_LIST = 3  # strongest and weakest concepts listed


class Brain(Page):
    name, label, fkey = "brain", "Brain", "F4"

    def head(self, shell, now: float) -> tuple[str, str]:
        if shell.joined:
            return self.title(), say("scope.hub")
        facts = shell.brain or {}
        topics = len(facts.get("lobes") or [])
        return self.title(), say("brain.summary", topics=topics, pages=f"{facts.get('pages', 0):,}")

    def hints(self, shell) -> list[tuple[str, str]]:
        return [("\u2190\u2192", say("brain.hint.select")), ("/search", say("brain.hint.find"))]

    def placeholder(self, shell) -> str:
        return say("brain.placeholder")

    def keys(self, shell, key: str, now: float) -> bool:
        topics = (shell.brain or {}).get("lobes") or []
        if shell.text or key not in ("LEFT", "RIGHT", "TAB") or not topics:
            return False
        step = -1 if key == "LEFT" else 1
        shell.brain_sel = (shell.brain_sel + step) % len(topics)
        return True

    def draw(self, canvas: Canvas, shell, grid, now: float) -> None:
        if shell.joined:  # the map is a view cache on the hub; it is not sent over ssh
            canvas.put(grid.x, grid.top, say("brain.hub"), fg=DIM)
            return
        facts = shell.brain
        if facts is None:
            return  # the facts are on their way
        topics = facts["lobes"]
        if not facts["mapped"]:
            canvas.put(grid.x, grid.top, say("brain.none"), fg=DIM)
            return
        if not topics:
            canvas.put(grid.x, grid.top, say("brain.empty"), fg=DIM)
            return
        sel = shell.brain_sel % len(topics)
        sw = PANEL_W if grid.w >= 96 else PANEL_NARROW_W
        sx = grid.x + grid.w - sw
        draw_map(
            canvas,
            topics,
            facts["links"],
            sel,
            (grid.x, grid.top, sx - grid.x - 4, grid.bot - grid.top + 1),
        )
        for y in range(grid.top, grid.bot + 1):
            canvas.put(sx - 3, y, "\u2502", fg=GHOST)
        draw_panel(canvas, facts, sel, (sx, grid.top, sw, grid.bot))


# ---------- the nebulae ----------


def centres(px, py, scale, lab, spec):
    """[((title, count, colour), cx, cy, radius)] in dot units, the slots spread over the map and
    scaled to fit. The radius follows the count against the largest topic."""
    rmax = 15 * scale
    top = max((count for _title, count, _colour in spec), default=1) or 1
    out = []
    for (title, count, colour), (fx, fy) in zip(spec, SLOTS, strict=False):
        r = (4 + 9 * (count / top) ** 0.7) * scale
        cx = rmax + fx * (px - 2 * rmax)
        cy = rmax + fy * max(1, py - 2 * rmax - lab)
        out.append(((title, count, colour), cx, cy, r))
    return out


def plot(dots: dict, x: int, y: int, owner: int, shade: float) -> None:
    """Set one dot; the brighter owner wins a cell."""
    if x >= 0 and y >= 0:
        cell = (x // 2, y // 4)
        bits, o, sh = dots.get(cell, (0, -1, -1.0))
        dots[cell] = (bits | BITS[(x % 2, y % 4)], owner if shade >= sh else o, max(shade, sh))


def arc(dots: dict, a, b, flip: int) -> None:
    """A faint dotted arc between two topics (a quadratic curve bowed to one side)."""
    (_, ax, ay, _r), (_, bx, by, _r2) = a, b
    mx = (ax + bx) / 2 + (by - ay) * 0.18 * flip
    my = (ay + by) / 2 - (bx - ax) * 0.18 * flip
    steps = int(math.hypot(bx - ax, by - ay) / 2.5) or 1
    for i in range(0, steps + 1, 2):
        s = i / steps
        x = (1 - s) ** 2 * ax + 2 * s * (1 - s) * mx + s * s * bx
        y = (1 - s) ** 2 * ay + 2 * s * (1 - s) * my + s * s * by
        plot(dots, int(x), int(y), -1, 0.0)


def _density(d: float) -> float:
    """A dense core, a thinning rim, then a faint halo."""
    if d < 1:
        return (1 - d) ** 0.9 * 1.4
    if d < 1.4:
        return (1.4 - d) ** 2 * 0.5
    return 0.0


def _cell(dots: dict, idx: int, col: int, row: int, *, cx, cy, r) -> None:
    d_cell = math.hypot(col * 2 + 1 - cx, row * 4 + 2 - cy) / r
    for dx, dy in BITS:
        d = math.hypot(col * 2 + dx - cx, row * 4 + dy - cy) / r
        if frac(col, row, dx * 4 + dy, idx) < _density(d):
            plot(dots, col * 2 + dx, row * 4 + dy, idx, 1 - min(1.2, d_cell))


def _nebula(dots: dict, idx: int, cx, cy, r) -> None:
    for row in range(max(0, int((cy - 1.4 * r) // 4)), int((cy + 1.4 * r) // 4) + 1):
        for col in range(max(0, int((cx - 1.4 * r) // 2)), int((cx + 1.4 * r) // 2) + 1):
            _cell(dots, idx, col, row, cx=cx, cy=cy, r=r)


@lru_cache(maxsize=8)
def build(px, py, scale, lab, *, spec, links):
    """{(col, row): (braille bits, owner, brightness)} and the centres: links under the nebulae."""
    dots: dict = {}
    cs = centres(px, py, scale, lab, spec)
    for n, (a, b) in enumerate(links):
        arc(dots, cs[a], cs[b], 1 if n % 2 else -1)
    for idx, (_topic, cx, cy, r) in enumerate(cs):
        _nebula(dots, idx, cx, cy, r)
    return dots, cs


@lru_cache(maxsize=4096)
def cell_colour(hue, step: int, selected: bool):
    """Core: the hue lightened; rim: sunk toward the ground. `step` is 1/20ths of brightness."""
    bright = step / 20
    core = mix(hue, EYE, 0.55 if selected else 0.42)
    rim = mix(hue, GHOST, 0.72)
    return mix(rim, core, clamp(bright) ** 1.2)


@lru_cache(maxsize=16)
def nebula_cells(geom, spec, links, selected: int):
    """[(col, row, braille char, colour)] ready to draw; the colours depend on the selection."""
    px, py, scale, lab, mw, mh = geom
    dots, cs = build(px, py, scale, lab, spec=spec, links=links)
    out = []
    for (col, row), (bits, owner, bright) in dots.items():
        if col >= mw or row >= mh:
            continue
        if owner < 0:
            colour = FAINT
        else:
            step = round(clamp(bright) * 20)
            colour = cell_colour(cs[owner][0][2], step, owner == selected)
        out.append((col, row, chr(0x2800 + bits), colour))
    return out


def draw_map(canvas: Canvas, topics: list, links, sel: int, rect) -> None:
    x0, y0, mw, mh = rect
    if mw < 1 or mh < 1:
        return
    px, py = mw * 2, mh * 4
    narrow = mw < 56  # short names over their counts, so three labels fit in a row
    scale = max(0.45, min(1.8, py / 70, px / 90)) * (0.55 if narrow else 1.0)
    lab = 18 if narrow else 9
    spec = tuple((t["title"], t["count"], t["colour"]) for t in topics)
    links = tuple(links)
    _dots, cs = build(px, py, scale, lab, spec=spec, links=links)
    geom = (px, py, scale, lab, mw, mh)
    for col, row, ch, colour in nebula_cells(geom, spec, links, sel):
        canvas.put(x0 + col, y0 + row, ch, fg=colour)
    for idx, (topic, cx, cy, r) in enumerate(cs):
        _label(canvas, (x0, y0, mw, mh), narrow=narrow, on=idx == sel, topic=topic, geo=(cx, cy, r))


def _label(canvas: Canvas, box, *, narrow: bool, on: bool, topic, geo) -> None:
    """A topic's name and count under its nebula; the selected one gets a vermilion arrow."""
    x0, y0, mw, mh = box
    name, count, hue = topic
    cx, cy, r = geo
    text = name.split(" ")[0] if narrow else name
    pad = 2 if on else 0
    width = text_width(text) + (0 if narrow else 2 + len(str(count))) + pad
    lx = max(0, min(mw - width, int(cx / 2) - width // 2))
    ly = min(mh - 1 - narrow, int((cy + r) / 4) + 1)
    if on:
        canvas.put(x0 + lx, y0 + ly, "\u25b8", fg=VERM, bold=True)
    canvas.put(x0 + lx + pad, y0 + ly, text, fg=PAPER if on else hue, bold=on)
    count_x = x0 + lx + pad + (0 if narrow else text_width(text) + 2)
    canvas.put(count_x, y0 + ly + narrow, str(count), fg=DIM)


# ---------- the side panel ----------


def panel_lines(facts: dict, sel: int) -> list[tuple[str, object]]:
    """The right column as (kind, payload) lines, most important first."""
    topic = facts["lobes"][sel]
    lines: list[tuple[str, object]] = [
        ("title", (topic["title"], topic["colour"])),
        ("meta", say("brain.meta", n=f"{topic['count']:,}")),
        ("gap", None),
        ("head", say("brain.kinds")),
    ]
    top = max((n for _kind, n in facts["kinds"]), default=1) or 1
    lines += [("kind", (name, n, top)) for name, n in facts["kinds"]]
    lines += [("gap", None), ("head", say("brain.growth")), ("spark", topic["colour"])]
    lines.append(("meta", say("brain.growth.total", n=f"{sum(facts['growth']):,}")))
    lines += _level_lines(say("brain.strong"), facts["strong"])
    lines += _level_lines(say("brain.weak"), facts["weak"])
    return lines


def _level_lines(heading: str, rows: list[dict]) -> list[tuple[str, object]]:
    lines: list[tuple[str, object]] = [("gap", None), ("head", heading)]
    if not rows:
        return [*lines, ("meta", say("brain.levels.none"))]
    return [*lines, *[("level", row) for row in rows[:TOPIC_LIST]]]


def draw_panel(canvas: Canvas, facts: dict, sel: int, rect) -> None:
    x, y, sw, bot = rect
    hue = facts["lobes"][sel]["colour"]
    for kind, payload in panel_lines(facts, sel):
        if y > bot:
            return
        _panel_row(canvas, (x, y, sw), kind, payload, hue=hue, growth=facts["growth"])
        y += 1


def _panel_row(canvas: Canvas, at, kind: str, payload, *, hue, growth) -> None:
    x, y, sw = at
    if kind == "title":
        canvas.put(x, y, "\u25cf", fg=payload[1])
        canvas.put(x + 2, y, truncate(payload[0], sw - 2), fg=PAPER, bold=True)
    elif kind == "meta":
        canvas.put(x, y, payload, fg=DIM)
    elif kind == "head":
        canvas.put(x, y, payload, fg=CREASE, bold=True)
    elif kind == "kind":
        _kind_row(canvas, (x, y, sw), payload)
    elif kind == "spark":
        canvas.put(x, y, spark(growth), fg=hue)
    elif kind == "level":
        _level_row(canvas, (x, y, sw), payload)


def _kind_row(canvas: Canvas, at, payload) -> None:
    x, y, sw = at
    name, n, top = payload
    k = round(n / top * KIND_BAR)
    canvas.put(x, y, pad(truncate(name, 9), 10), fg=DIM)
    canvas.put(x + 10, y, "\u2501" * k, fg=CREASE)
    canvas.put(x + 10 + k, y, "\u2500" * (KIND_BAR - k), fg=GHOST)
    canvas.put(x + sw - len(str(n)), y, str(n), fg=DIM)


def _level_row(canvas: Canvas, at, row: dict) -> None:
    x, y, sw = at
    label = row["label"]
    canvas.put(x, y, row["glyph"], fg=CREASE)
    canvas.put(x + 2, y, truncate(row["title"], sw - text_width(label) - 3), fg=PAPER)
    canvas.put(x + sw - text_width(label), y, label, fg=DIM)
