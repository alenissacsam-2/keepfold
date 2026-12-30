"""Today: the plan in sections with a 7-day chart, and Study mode (one card at a time) inside it.

All facts come from `tui.study` (read in a worker); this module only draws them and passes keys
on. Plan titles, reasons and card text are note text: they reach the canvas through `Canvas.put`,
which strips control and bidi characters (the worker has already made them plain one-liners).
"""

from __future__ import annotations

from datetime import date

from keepfold.tui import study
from keepfold.tui.canvas import (
    AMBER,
    CREASE,
    DIM,
    FAINT,
    GHOST,
    GREEN,
    HUES,
    INK,
    PAPER,
    SEL,
    VERM,
    Canvas,
    mix,
)
from keepfold.tui.cells import text_width, truncate
from keepfold.tui.messages import say
from keepfold.tui.pages.base import Page
from keepfold.tui.widgets import meter, spinner

WIDE_MIN_W = 120  # the 7-day chart sits beside the list from here
CHART_ROWS, CHART_NEED = 8, 14
GRADES = [
    ("1", "again", VERM),
    ("2", "hard", AMBER),
    ("3", "good", GREEN),
    ("4", "easy", HUES["slate"]),
]
STATE_DOT = {"solid": GREEN, "learning": AMBER, "needs_refresh": VERM}
BLOCKS = " \u2581\u2582\u2583\u2584\u2585\u2586\u2587"


def strength_colour(p: float) -> tuple[int, int, int]:
    return GREEN if p > 0.7 else AMBER if p > 0.45 else VERM


def wrap(text: str, width: int) -> list[str]:
    """`text` as lines of at most `width` columns, at spaces; a word wider than a line is cut."""
    out: list[str] = []
    for paragraph in text.split("\n") or [""]:
        line = ""
        for word in paragraph.split():
            joined = f"{line} {word}" if line else word
            if text_width(joined) <= width:
                line = joined
                continue
            if line:
                out.append(line)
            line = truncate(word, width)
        out.append(line)
    return out or [""]


def fit_lines(text: str, width: int, rows: int) -> list[str]:
    """`wrap` cut to `rows` lines; when it was cut the last line ends in an ellipsis."""
    lines = wrap(text, width)
    if len(lines) > rows:
        lines = [*lines[: rows - 1], truncate(" ".join(lines[rows - 1 :]), width)]
    return lines


class Today(Page):
    name, label, fkey = "today", "Today", "F2"
    summary_key = "page.today"

    def head(self, shell, now: float) -> tuple[str, str]:
        state = shell.today
        if state.study:
            return self.title(), _study_head(state.study)
        plan = state.plan
        if plan is None or shell.joined:
            return self.title(), say(self.summary_key)
        n, minutes, due = len(plan.items), plan.minutes, plan.due
        return self.title(), say("today.summary", n=n, minutes=minutes, due=due)

    def hints(self, shell) -> list[tuple[str, str]]:
        study_ = shell.today.study
        if study_ is None:
            return [
                ("\u2191\u2193", say("today.hint.move")),
                ("enter", say("today.hint.study")),
                ("/study", say("today.hint.start")),
            ]
        if study_.finished:
            return [("enter", say("today.hint.back"))]
        if study_.revealed:
            return [("1-4", say("today.hint.grade"))]
        return [("space", say("today.hint.reveal")), ("esc", say("today.hint.leave"))]

    def placeholder(self, shell) -> str:
        if shell.today.study:
            return say("today.study.placeholder")
        return super().placeholder(shell)

    def keys(self, shell, key: str, now: float) -> bool:
        if shell.joined or shell.root is None:
            return False
        return study.keys(shell, key)

    def draw(self, canvas: Canvas, shell, grid, now: float) -> None:
        if shell.joined:
            canvas.put(grid.x, grid.top, say("today.joined"), fg=DIM)
        elif shell.root is None:
            canvas.put(grid.x, grid.top, say("home.no_vault"), fg=PAPER, bold=True)
            canvas.segs(grid.x, grid.top + 1, [("/setup", VERM), (say("home.no_vault.hint"), DIM)])
        elif shell.today.study:
            _draw_study(canvas, shell.today.study, grid)
        else:
            _draw_list(canvas, shell.today, grid, now)


def _study_head(current: study.Study) -> str:
    if current.finished:
        return say("today.study.done")
    return say("today.study.head", done=current.pos, left=len(current.cards) - current.pos)


# ---------- the list ----------


def _lines(items: list[dict]) -> list[tuple[str, str, int]]:
    """[(kind, section, n)]: a label per section (n = its items), the items (n = the item's
    index) and a gap between sections."""
    lines: list[tuple[str, str, int]] = []
    last = ""
    for i, item in enumerate(items):
        if item["section"] != last:
            last = item["section"]
            if lines:
                lines.append(("gap", "", 0))
            lines.append(("sec", last, sum(1 for other in items if other["section"] == last)))
        lines.append(("item", last, i))
    return lines


def _dot(item: dict) -> tuple[int, int, int]:
    p = item["p"]
    return strength_colour(p) if p is not None else STATE_DOT.get(item["state"], FAINT)


def _row(canvas: Canvas, x: int, y: int, width: int, item: dict, *, on: bool) -> None:
    bg = SEL if on else None
    canvas.put(x, y, " " * width, bg=bg)
    if on:
        canvas.put(x, y, "\u258c", fg=VERM, bg=bg)
    canvas.put(x + 2, y, "\u25cf", fg=_dot(item), bg=bg)
    avail = max(8, width - 4 - 12)
    title_w = min(26, avail * 5 // 9)
    canvas.put(x + 4, y, truncate(item["title"], title_w), fg=PAPER, bg=bg, bold=on)
    canvas.put(x + 4 + title_w + 2, y, truncate(item["why"], avail - title_w - 2), fg=DIM, bg=bg)
    if item["p"] is not None:
        canvas.put(x + width - 11, y, meter(item["p"]), fg=_dot(item), bg=bg)
        canvas.put(x + width - 4, y, f"{int(item['p'] * 100):>3}%", fg=DIM, bg=bg)


def _draw_list(canvas: Canvas, state: study.TodayState, grid, now: float) -> None:
    plan = state.plan
    if plan is None:
        if state.failed:
            canvas.put(grid.x + 2, grid.top, say("today.error"), fg=AMBER)
        else:
            canvas.put(grid.x + 2, grid.top, f"{spinner(now)} {say('today.reading')}", fg=DIM)
        return
    list_w = min(grid.w - 44, 100) if canvas.w >= WIDE_MIN_W else grid.w
    if not plan.items:
        canvas.put(grid.x + 2, grid.top, say("today.none"), fg=DIM)
    else:
        _draw_rows(canvas, plan.items, state.sel, grid, list_w)
    if canvas.w >= WIDE_MIN_W and grid.bot - grid.top + 1 >= CHART_NEED:
        _forecast(canvas, grid.x + list_w + 6, grid.top, plan)
    if state.notice:
        canvas.put(grid.x + 2, grid.bot - 1, state.notice, fg=AMBER)


def _draw_rows(canvas: Canvas, items: list[dict], sel: int, grid, list_w: int) -> None:
    lines = _lines(items)
    rows = grid.bot - grid.top + 1
    sel_line = next((n for n, (kind, _s, i) in enumerate(lines) if kind == "item" and i == sel), 0)
    first = max(0, min(sel_line - rows // 2, len(lines) - rows)) if len(lines) > rows else 0
    for n, (kind, section, index) in enumerate(lines[first : first + rows]):
        y = grid.top + n
        if kind == "sec":
            label = [(say(f"today.sec.{section}"), CREASE, True), (f"  {index}", DIM)]
            canvas.segs(grid.x + 2, y, label)
        elif kind == "item":
            _row(canvas, grid.x, y, list_w, items[index], on=index == sel)


def _forecast(canvas: Canvas, x: int, y: int, plan: study.Plan) -> None:
    """The next 7 days as vertical bars, 8 rows tall; today's is vermilion."""
    canvas.put(x, y, say("today.forecast"), fg=PAPER, bold=True)
    top = max(plan.forecast)
    if top == 0:
        canvas.put(x, y + 2, say("today.forecast.none"), fg=DIM)
        return
    heights = [max(1, round(n / top * 64)) if n else 0 for n in plan.forecast]
    _bars(canvas, x + 1, y + 2, heights)
    weekday = date.fromisoformat(plan.day).weekday()
    for i, n in enumerate(plan.forecast):
        name = say("today.now") if i == 0 else say(f"today.day.{(weekday + i) % 7}")
        cx = x + 1 + i * 5
        canvas.put(
            cx + 1 - text_width(name) // 2, y + 2 + CHART_ROWS, name, fg=PAPER if i == 0 else DIM
        )
        canvas.put(cx + 2 - len(str(n)) // 2, y + 3 + CHART_ROWS, str(n), fg=DIM)
    canvas.put(x + 1, y + 5 + CHART_ROWS, say("today.minutes", minutes=plan.minutes), fg=DIM)


def _bars(canvas: Canvas, x: int, y: int, heights: list[int]) -> None:
    """Bars 3 cells wide, 2 apart, growing up from row y + 7; a height is in eighths of a row."""
    for i, eighths in enumerate(heights):
        colour = VERM if i == 0 else mix(CREASE, GHOST, 0.3)
        for row in range(CHART_ROWS):
            level = eighths - row * 8
            if level <= 0:
                break
            ch = "\u2588" if level >= 8 else BLOCKS[level]
            canvas.put(x + i * 5, y + CHART_ROWS - 1 - row, ch * 3, fg=colour)


# ---------- study ----------


def _card_box(canvas: Canvas, grid) -> tuple[int, int, int, int]:
    room = grid.bot - grid.top + 1
    width, height = min(68, canvas.w - 6), min(16, room - (2 if room >= 17 else 0))
    bx, by = (canvas.w - width) // 2, grid.top + max(0, (room - height - 2) // 3)
    canvas.box(bx, by, width, height, CREASE)
    return bx + 3, by, width - 6, height


def _keycaps(canvas: Canvas, x: int, y: int, width: int, current: study.Study) -> None:
    """` 1 ` on a keycap then its label in the grade's colour; the one being written lights up."""
    labels = [(key, say(f"today.{name}"), colour) for key, name, colour in GRADES]
    total = sum(4 + text_width(label) for _k, label, _c in labels) + 3 * (len(labels) - 1)
    x += max(0, (width - total) // 2)
    live = current.revealed
    for key, label, colour in labels:
        on = current.grading == int(key)
        cap_fg = INK if on else PAPER if live else DIM
        canvas.put(x, y, f" {key} ", fg=cap_fg, bg=colour if on else SEL, bold=True)
        x = canvas.put(x + 4, y, label, fg=colour if live else DIM, bold=on) + 3


def _draw_study(canvas: Canvas, current: study.Study, grid) -> None:
    if current.finished:
        _draw_done(canvas, current, grid)
        return
    x, y, width, height = _card_box(canvas, grid)
    card, total = current.cards[current.pos], len(current.cards)
    canvas.put(x, y + 1, truncate(card["title"], width - 16), fg=CREASE)
    label = say("today.card", n=current.pos + 1, total=total)
    canvas.put(x + width - text_width(label), y + 1, label, fg=DIM)
    filled = round(width * current.pos / total)
    canvas.put(x, y + 2, "\u2501" * filled, fg=VERM)
    canvas.put(x + filled, y + 2, "\u2500" * (width - filled), fg=FAINT)
    gap = 0 if height < 14 else 1  # a short window drops the spare blank rows
    rows = min(3, max(1, (height - 7 - 3 * gap) // 2))  # rows for the question, and for the answer
    for i, line in enumerate(fit_lines(card["question"], width, rows)):
        canvas.put(x, y + 3 + gap + i, line, fg=PAPER, bold=True)
    answer_y = y + 3 + 2 * gap + rows
    if current.revealed:
        canvas.put(x, answer_y, "\u2500" * width, fg=GHOST)
        canvas.put(x + width // 2, answer_y, "\u25c6", fg=VERM, bold=True)
        for i, line in enumerate(fit_lines(card["answer"], width, rows)):
            canvas.put(x, answer_y + 1 + i, line, fg=CREASE)
    else:
        canvas.put(x, answer_y, say("today.reveal"), fg=DIM)
    _keycaps(canvas, x, y + height - 2 - gap, width, current)
    # the done · left count is in the page head; under the card only a notice (if any)
    if current.notice and y + height + 1 <= grid.bot:
        shown = truncate(current.notice, canvas.w - 4)
        canvas.put((canvas.w - text_width(shown)) // 2, y + height + 1, shown, fg=AMBER)


def _draw_done(canvas: Canvas, current: study.Study, grid) -> None:
    width, height = min(52, canvas.w - 6), 10
    room = grid.bot - grid.top + 1
    bx, by = (canvas.w - width) // 2, grid.top + max(0, (room - height) // 3)
    canvas.box(bx, by, width, height, CREASE)
    canvas.put(bx + 3, by + 2, say("today.reviewed", n=len(current.grades)), fg=PAPER, bold=True)
    left = say("today.still_due", n=current.due) if current.due else say("today.nothing")
    canvas.put(bx + 3, by + 3, left, fg=DIM)
    x = bx + 3
    for key, name, colour in GRADES:
        count = current.grades.count(int(key))
        x = canvas.put(x, by + 5, f"{count} {say(f'today.{name}')}", fg=colour) + 3
    canvas.segs(bx + 3, by + 7, [("enter", CREASE), (f" {say('today.hint.back')}", DIM)])
