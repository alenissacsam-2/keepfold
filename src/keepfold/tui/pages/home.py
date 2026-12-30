"""Home: a welcome (mascot, counts, status, what is due, recent pages, commands) or, once a
command has been typed, the transcript of what the commands printed.

The facts come from `tui.data.home()` (read-only, started at boot): real page counts, the due
count and the last changed pages. Page titles in it are note text; `Canvas.put` strips their
control characters. The mascot belongs to `tui.mascot` (the intro's module); until that module
is present Home simply leaves the space empty.
"""

from __future__ import annotations

from datetime import datetime

from keepfold.tui import mascot, transcript
from keepfold.tui.canvas import AMBER, CREASE, DIM, FAINT, GHOST, GREEN, PAPER, VERM, Canvas
from keepfold.tui.cells import pad, text_width, truncate
from keepfold.tui.commands import CMDS
from keepfold.tui.hubcall import OLD_HUB
from keepfold.tui.messages import say
from keepfold.tui.pages.base import Page

WIDE_MIN_W, WIDE_ROOM = 100, 17
GROUPS = [
    ("group.memory", ["/search", "/recall", "/add"]),
    ("group.learn", ["/today", "/study", "/brain"]),
    ("group.system", ["/hub", "/settings", "/help"]),
]
BLINK_EVERY_S, BLINK_FOR_S = 4.7, 0.13
MINUTE, HOUR, DAY, WEEK = 60, 3600, 86400, 604800
DESC = {cmd.name: cmd.desc for cmd in CMDS}


def greeting(now: datetime) -> str:
    key = "morning" if now.hour < 12 else "afternoon" if now.hour < 18 else "evening"
    return say(f"home.{key}")


def ago(now: float, mtime_ns: int) -> str:
    """How long ago a page changed, in the shell's short form."""
    seconds = max(0, now - mtime_ns / 1e9)
    if seconds < MINUTE:
        return say("ago.now")
    for limit, key, unit in (
        (HOUR, "ago.min", MINUTE),
        (DAY, "ago.hour", HOUR),
        (WEEK, "ago.day", DAY),
    ):
        if seconds < limit:
            return say(key, n=int(seconds // unit))
    return say("ago.week", n=int(seconds // WEEK))


def count_text(value: int | None) -> str:
    return "\u2013" if value is None else f"{value:,}"


class Home(Page):
    name, label, fkey = "home", "Home", "F1"

    def head(self, shell, now: float) -> None:
        return None  # the welcome has its own greeting

    def draw(self, canvas: Canvas, shell, grid, now: float) -> None:
        top, bottom = 3, grid.bot
        room = bottom - top + 1
        if shell.log:
            transcript.draw(canvas, shell.log, top, bottom, now)
        elif canvas.w >= WIDE_MIN_W and room >= WIDE_ROOM:
            _wide(canvas, shell, top + max(0, (room - WIDE_ROOM) // 4), now)
        else:
            _narrow(canvas, shell, top + max(0, (room - 15) // 4), bottom, now)


def _draw_mascot(canvas: Canvas, x: int, y: int, now: float) -> None:
    """The finished pose on the terminal ground (it blinks now and then), with its shadow."""
    pose = mascot.BLINK if now % BLINK_EVERY_S < BLINK_FOR_S else mascot.OPEN
    for row, cells in enumerate(pose):
        for col, (top, bottom) in enumerate(cells):
            _put_pixels(canvas, x + col, y + row, top, bottom)
    canvas.put(x + 3, y + 9, "\u2580" * 14, fg=GHOST)


def _put_pixels(canvas: Canvas, x: int, y: int, top, bottom) -> None:
    """One mascot cell, two stacked pixels; None draws nothing so the ground shows through."""
    if top is None and bottom is None:
        return
    if bottom is None:
        canvas.put(x, y, "\u2580", fg=top)
    elif top is None:
        canvas.put(x, y, "\u2584", fg=bottom)
    else:
        canvas.put(x, y, "\u2580", fg=top, bg=bottom)


def _facts(shell) -> tuple[int | None, int | None, int | None]:
    """(pages, due today, changed since yesterday); None where the facts are not known."""
    home = shell.home
    if not home:
        return None, None, None
    return home["pages"], home["due"], home["changed_since_yesterday"]


def _stats(canvas: Canvas, shell, x: int, y: int, *, one_line: bool) -> None:
    if shell.root is None and not shell.joined:
        canvas.put(x, y, say("home.no_vault"), fg=PAPER, bold=True)
        canvas.segs(x, y + 1, [("/setup", VERM), (say("home.no_vault.hint"), DIM)])
        return
    pages, due, changed = _facts(shell)
    first = [(count_text(pages), PAPER, True), (say("home.pages"), DIM), ("  \u00b7  ", FAINT)]
    first += [(count_text(due), PAPER, True), (say("home.due"), DIM)]
    if one_line:
        short = [(count_text(changed), PAPER, True), (say("home.changed.short"), DIM)]
        canvas.segs(x, y, [*first, ("  \u00b7  ", FAINT), *short])
        return
    second = [(count_text(changed), PAPER, True), (say("home.changed"), DIM)]
    canvas.segs(x, y, first)
    canvas.segs(x, y + 1, second)


def _status_rows(shell) -> list[tuple[str, str, tuple | None]]:
    """[(name, detail, dot colour)]: a green dot is working, amber needs a look, None is off."""
    return [
        (say("status.hub"), *_hub_status(shell)),
        (say("status.search"), *_search_status(shell)),
        (say("status.ai"), *_ai_status(shell)),
    ]


def _hub_status(shell) -> tuple[str, tuple | None]:
    if not shell.joined:
        return say("status.hub.none"), None
    hub = shell.hub or {}
    if hub.get("error"):
        problem = hub["error"].get("class", "")
        return say("status.hub.error", host=shell.host, problem=problem), AMBER
    if problem := hub.get("home_problem"):
        key = "status.hub.old" if problem == OLD_HUB else "status.hub.nofacts"
        return say(key), AMBER
    return say("status.hub.ok", host=shell.host, ms=hub.get("ms", 0)), GREEN


def _search_status(shell) -> tuple[str, tuple | None]:
    if shell.joined:
        return say("scope.hub"), GREEN
    index = (shell.home or {}).get("status", {}).get("index", {"state": "absent"})
    if index["state"] == "building":
        return say("status.search.building"), AMBER
    if index["state"] != "ready":
        return say("status.search.absent"), None
    return say("status.search.both" if shell.model_ready else "status.search.words"), GREEN


def _ai_status(shell) -> tuple[str, tuple | None]:
    if (shell.home or {}).get("status", {}).get("ai_apps"):
        return say("status.ai.on"), GREEN
    return say("status.ai.off"), None


def _status_dots(canvas: Canvas, shell, x: int, y: int) -> None:
    rows = _status_rows(shell)
    label_w = max(
        9, *(text_width(name) + 2 for name, _detail, _colour in rows)
    )  # fits a long label
    for i, (name, detail, colour) in enumerate(rows):
        dot = [("\u25cf " if colour else "\u25cb ", colour or FAINT)]
        canvas.segs(x, y + i, [*dot, (pad(name, label_w), CREASE), (detail, DIM)])


def _due_list(canvas: Canvas, shell, x: int, y: int, width: int) -> None:
    _, due, _ = _facts(shell)
    canvas.put(x, y, say("home.due.title"), fg=PAPER, bold=True)
    count = "\u2013" if due is None else say("home.due.count", n=f"{due:,}")
    canvas.put(x + width - text_width(count), y, count, fg=DIM)
    if due is None:
        return
    if due == 0:
        canvas.put(x, y + 1, say("home.due.none"), fg=DIM)
        return
    titles = (shell.home or {}).get("due_titles") or []  # an older hub sends none
    if not titles:
        canvas.put(x, y + 1, say("home.due.some"), fg=CREASE)
    for i, title in enumerate(titles[:3]):
        canvas.put(x, y + 1 + i, "\u25cf", fg=AMBER)
        canvas.put(x + 2, y + 1 + i, truncate(title, width - 2), fg=PAPER)
    canvas.segs(x, y + 4, [("/study", VERM), (say("home.due.start"), DIM)])


def _recent_list(canvas: Canvas, shell, x: int, y: int, width: int, *, now: float) -> None:
    canvas.put(x, y, say("home.recent"), fg=PAPER, bold=True)
    recent = (shell.home or {}).get("recent", [])
    if shell.home and not recent:
        canvas.put(x, y + 1, say("home.recent.none"), fg=DIM)
    for i, page in enumerate(recent[:4]):
        when = ago(now, page["mtime_ns"])
        canvas.put(x, y + 1 + i, truncate(page["title"], width - text_width(when) - 2), fg=CREASE)
        canvas.put(x + width - text_width(when), y + 1 + i, when, fg=DIM)


def _groups(canvas: Canvas, x0: int, y: int, width: int) -> None:
    canvas.put(x0, y - 1, "\u2500" * width, fg=GHOST)
    col_w = width // 3
    for index, (title, names) in enumerate(GROUPS):
        gx = x0 + index * col_w
        canvas.put(gx, y, say(title), fg=CREASE, bold=True)
        for i, name in enumerate(names):
            canvas.segs(
                gx, y + 1 + i, [(pad(name, 11), VERM), (truncate(DESC[name], col_w - 13), DIM)]
            )


def _intro_lines(canvas: Canvas, now: float, x: int, y: int) -> None:
    canvas.put(x, y, greeting(datetime.fromtimestamp(now)), fg=PAPER, bold=True)
    canvas.put(x, y + 1, say("home.awake"), fg=CREASE)


def _wide(canvas: Canvas, shell, y0: int, now: float) -> None:
    box_w = min(canvas.w - 8, 112)
    x0, left_w = (canvas.w - box_w) // 2, 56
    right_x, right_w = x0 + left_w + 4, box_w - left_w - 4
    _draw_mascot(canvas, x0, y0, now)
    text_x = x0 + 23
    _intro_lines(canvas, now, text_x, y0)
    _stats(canvas, shell, text_x, y0 + 3, one_line=False)
    _status_dots(canvas, shell, text_x, y0 + 6)
    _due_list(canvas, shell, right_x, y0, right_w)
    _recent_list(canvas, shell, right_x, y0 + 6, right_w, now=now)
    _groups(canvas, x0, y0 + 13, box_w)


def _narrow(canvas: Canvas, shell, y0: int, bottom: int, now: float) -> None:
    with_mascot = canvas.w >= 70 and bottom - y0 >= 14
    x0 = max(2, (canvas.w - min(canvas.w - 4, 76)) // 2)
    text_x = x0 + 23 if with_mascot else x0
    if with_mascot:
        _draw_mascot(canvas, x0, y0, now)
    _intro_lines(canvas, now, text_x, y0)
    _stats(canvas, shell, text_x, y0 + 3, one_line=True)
    _status_dots(canvas, shell, text_x, y0 + 5)
    y = y0 + (11 if with_mascot else 9)
    for i, name in enumerate(["/today", "/search", "/add", "/help"]):
        if y + i <= bottom:
            canvas.segs(
                x0 if with_mascot else text_x, y + i, [(pad(name, 10), VERM), (DESC[name], DIM)]
            )
