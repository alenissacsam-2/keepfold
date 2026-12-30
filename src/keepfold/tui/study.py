"""Today's state and its work: the plan read off the draw loop, and Study mode (one card at a time).

`TodayState` lives on the `Shell` (`shell.today`). Reading is `read_plan(root, now)`, run in a
worker (it imports the planner): the plan the `today` command prints (never the command itself,
which rewrites Today.md), the review's cards and a 7-day count of what is due.

Grading is the app's Review path and nothing of the shell's own: `study_review.grade_kwargs`
decides whether the card is offered now and builds the arguments, `owner_call.call_as_owner` runs
`keepfold_grade` as the owner's click (client `keepfold-app`, closed session, `keepfold undo`
takes it back). The shell never computes a verdict and never passes a server-stamped field.
One lock per process serialises grades, as the app's `reviewing` lock does.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from keepfold.tui.cells import truncate
from keepfold.tui.messages import say

SUMMARY = "Review in the keepfold shell"  # the session summary history shows, not a screen text
RATINGS = ("1", "2", "3", "4")  # Again, Hard, Good, Easy: study_review.RATINGS' keys
FORECAST_DAYS = 7
TITLE_CHARS, WHY_CHARS = 80, 120
SECTIONS = (  # (section id, the plan item kinds in it); other kinds fall under "more"
    ("check", ("unchecked", "asked", "confident_miss")),
    ("refresh", ("warmup", "refresh")),
    ("learn", ("track", "new")),
)
_GRADE_LOCK = threading.Lock()


def _now() -> datetime:
    """The moment a read or a grade is for (a test replaces this)."""
    return datetime.now(UTC)


@dataclass
class Plan:
    """What the Today page shows: `items` in section order ({id, title, why, state, p, section}),
    the planner's minutes estimate, how many reviews fall due on each of the next 7 days (day 0
    holds what is due now or overdue), the review's cards, how many are due and that day."""

    items: list[dict]
    minutes: int
    forecast: list[int]
    cards: list[dict]
    due: int
    day: str  # the local day the forecast starts on, YYYY-MM-DD


@dataclass
class Study:
    cards: list[dict]
    pos: int = 0
    revealed: bool = False
    grading: int = 0  # the rating being written (0: none), so its keycap stays lit
    grades: list[int] = field(default_factory=list)
    notice: str = ""
    due: int | None = None  # cards still due after the last grade

    @property
    def finished(self) -> bool:
        return self.pos >= len(self.cards)


class TodayState:
    def __init__(self) -> None:
        self.plan: Plan | None = None
        self.failed = False
        self.sel = 0
        self.study: Study | None = None
        self.want_study = False  # `/study` while the plan is still being read
        self.notice = ""
        self.holder: Any = SimpleNamespace(core=None)  # `call_as_owner` keeps its core here


# ---------- reading (worker thread) ----------


def _section(kind: str) -> str:
    return next((name for name, kinds in SECTIONS if kind in kinds), "more")


def _forecast(states: dict, catalog, hidden: set, day: str) -> list[int]:
    """Reviews due on each of the next 7 days; what is due now or overdue counts on day 0."""
    counts = [0] * FORECAST_DAYS
    today = date.fromisoformat(day)
    for cid, st in states.items():
        if cid not in catalog.entries or cid in hidden or not st.next_due:
            continue
        try:
            gap = (date.fromisoformat(str(st.next_due)[:10]) - today).days
        except ValueError:
            continue
        if gap < FORECAST_DAYS:
            counts[max(0, gap)] += 1
    return counts


def read_plan(root: Path, now: datetime) -> Plan:
    """The plan, cards and forecast for `now`. Reads only; titles and reasons are note text, so
    each is cut to one plain line (`render.plain`) before it leaves here."""
    from keepfold import planner, study_review
    from keepfold.catalog import Catalog
    from keepfold.events import local_day
    from keepfold.render import plain
    from keepfold.vault import Vault

    v, day = Vault(root), local_day(now)
    catalog = Catalog.load(v)
    states, _ = planner.current_states(v, day, catalog)
    plan = planner.today(v, catalog, states, now=now)
    queue = study_review.queue(v, now)
    items = [
        {
            "id": it["id"],
            "title": plain(it["title"], TITLE_CHARS),
            "why": plain(it["why"], WHY_CHARS),
            "state": it["state"],
            "p": getattr(states.get(it["id"]), "retrievability", None),
            "section": _section(it["kind"]),
        }
        for it in plan
    ]
    order = [name for name, _ in SECTIONS] + ["more"]
    items.sort(key=lambda it: order.index(str(it["section"])))  # stable: the planner's order stays
    forecast = _forecast(states, catalog, planner.hidden(v, catalog), day)
    return Plan(items, planner.estimate(plan), forecast, queue["cards"], int(queue["due"]), day)


def grade_card(root: Path, holder: Any, cid: str, rating: int, now: datetime | None = None):
    """Grade one card the way the app's Review does. Returns the cards still due, or None when the
    review would not offer the card now. A refusal of the tool is a ValueError."""
    from keepfold import study_review
    from keepfold.levels import APP_CLIENT
    from keepfold.tools.owner_call import call_as_owner
    from keepfold.vault import Vault

    now = now or _now()
    with _GRADE_LOCK:
        v = Vault(root)
        kwargs = study_review.grade_kwargs(v, cid, rating, now)
        if kwargs is None:
            return None
        call_as_owner(holder, root, "keepfold_grade", kwargs, SUMMARY, client=APP_CLIENT)
        return int(study_review.queue(v, now)["due"])


# ---------- the page's actions (draw-loop thread) ----------


def visit(shell) -> None:
    """The Today page was opened: read the plan again (the old one stays on screen meanwhile)."""
    root = shell.root
    if root is None or shell.joined:
        return
    state = shell.today

    def work() -> Plan:
        return read_plan(root, _now())

    def done(result: Any) -> None:
        state.failed = isinstance(result, Exception)
        if state.failed:
            state.want_study = False
            return
        state.plan = result
        state.sel = min(state.sel, max(0, len(result.items) - 1))
        if state.want_study:
            state.want_study, state.study = False, None
            _start(state, None)

    shell.spawner.spawn(work, done)


def begin(shell, at: str | None = None) -> None:
    """Start Study (from the card of the plan item `at`, when it has one). While the plan is
    being read the start waits for it."""
    state = shell.today
    if shell.joined or shell.root is None:
        return
    if state.plan is None:
        state.want_study = True
    else:
        _start(state, at)


def _start(state: TodayState, at: str | None) -> None:
    cards = list(state.plan.cards) if state.plan else []
    if not cards:
        state.notice = say("today.nothing")
        return
    first = next((i for i, card in enumerate(cards) if card["id"] == at), 0)
    state.notice, state.study = "", Study(cards[first:] + cards[:first])


def leave(shell) -> None:
    """Back to the list; what was graded changes the plan and Home's counts, so read them again."""
    state = shell.today
    study = state.study
    state.study = None
    if study and study.grades:
        visit(shell)
        if not study.finished:  # a finished run already refreshed Home when its last grade landed
            shell.refresh_home()


def keys(shell, key: str) -> bool:
    """A key on the Today page. True when the page used it."""
    state = shell.today
    if state.study:
        return _study_key(shell, state, state.study, key)
    state.notice = ""
    if shell.text or state.plan is None:
        return False
    if key in ("UP", "DOWN") and state.plan.items:
        step = 1 if key == "DOWN" else -1
        state.sel = max(0, min(len(state.plan.items) - 1, state.sel + step))
        return True
    if key == "ENTER":
        items = state.plan.items
        begin(shell, items[state.sel]["id"] if items else None)
        return True
    return False


def _study_key(shell, state: TodayState, study: Study, key: str) -> bool:
    """Study takes every key but `/` and `?` (commands and the keys list stay reachable)."""
    if key in ("/", "?"):
        return False
    if study.grading:
        return True  # one write at a time
    if study.finished:
        if key in ("ESC", "ENTER", " "):
            leave(shell)
    elif key == "ESC":
        leave(shell)
    elif key in (" ", "ENTER") and not study.revealed:
        study.revealed, study.notice = True, ""
    elif key in RATINGS and study.revealed:
        _grade(shell, state, study, int(key))
    return True


def _grade(shell, state: TodayState, study: Study, rating: int) -> None:
    root, cid = shell.root, study.cards[study.pos]["id"]
    study.grading = rating

    def done(result: Any) -> None:
        study.grading = 0
        if isinstance(result, Exception):  # the card stays; the learner can press again
            text = str(result) if isinstance(result, ValueError) else type(result).__name__
            study.notice = say("today.grade_failed", problem=truncate(text, 60))
            return
        if result is None:
            study.notice = say("today.not_due")
        else:
            study.grades.append(rating)
            study.due = result
        study.pos, study.revealed = study.pos + 1, False
        if study.finished and study.grades:
            shell.refresh_home()

    shell.spawner.spawn(lambda: grade_card(root, state.holder, cid, rating), done, keep=True)
