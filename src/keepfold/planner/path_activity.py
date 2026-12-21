"""What the event log says about study, per concept and per page: the one pass the learning
paths read (which concepts were studied on which days, what was touched, when a track ended).

A pure fold over events, never stored. Callers memoise it per event-log generation.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import NamedTuple

from keepfold import levels
from keepfold.events import parse_ts
from keepfold.planner.daily import _touched_ids
from keepfold.planner.states import _studied

GAP_MAX = 15 * 60  # seconds: a longer pause between two study events is a break, not study time
LONE = 2 * 60  # seconds a study event with no neighbour within GAP_MAX is worth (about a question)
_NONE: dict = {}  # the default `spent`: shared, never changed


class Activity(NamedTuple):
    """Read-only: callers share one instance."""

    days: dict[str, set[str]]  # concept id -> days with study evidence on it
    answers: dict[str, Counter]  # concept id -> day -> graded answers
    touched: dict[str, str]  # page id -> latest day a `touch` log named it
    status_days: dict[str, str]  # track id -> latest day its `status` was set
    # concept id -> day -> event key -> seconds that event is worth (see `_worth`)
    spent: dict[str, dict[str, dict[int, int]]] = _NONE


def _status_set(ev: dict) -> str | None:
    """The track id a `change` event records a `status` set_field on, else None. The event keeps
    no value, so the caller reads the track's current status."""
    payload = ev.get("payload")
    if ev.get("kind") != "change" or not isinstance(payload, dict):
        return None
    change = payload.get("change")
    if not isinstance(change, dict) or not isinstance(change.get("id"), str):
        return None
    what = (change.get("tool"), change.get("kind"), change.get("op"), change.get("target"))
    return change["id"] if what == ("patch", "track", "set_field", "status") else None


def study_activity(events: list[dict], pcs: dict) -> Activity:
    """Fold `events` (problem ids resolve through `pcs`, levels.problem_concepts)."""
    days: dict[str, set[str]] = defaultdict(set)
    answers: dict[str, Counter] = defaultdict(Counter)
    touched: dict[str, str] = {}
    status_days: dict[str, str] = {}
    clock = _Clock()
    for item in levels._items(events, pcs):
        ev = item.ev
        day = ev.get("day")
        if not day:
            continue
        if (ids := _touched_ids(ev)) is not None:
            touched.update((i, max(day, touched.get(i, ""))) for i in ids)
        elif item.concept and _studied(ev):
            days[item.concept].add(day)
            if ev.get("kind") == "grade":
                answers[item.concept][day] += 1
            clock.add(item, day)
    for ev in events:
        if (track := _status_set(ev)) and (day := ev.get("day")):
            status_days[track] = max(day, status_days.get(track, ""))
    return Activity(days, answers, touched, status_days, clock.spent())


class _Clock:
    """The study events' times, gathered while the one pass runs."""

    def __init__(self) -> None:
        self.seen: dict[str, dict[int, int]] = defaultdict(dict)  # day -> event key -> ts, seconds
        self.named: dict[tuple[str, str], set[int]] = defaultdict(set)  # (concept, day) -> keys

    def add(self, item, day: str) -> None:
        """Note a study event on its concept and on the `also` concepts it credits."""
        if (secs := _seconds(item.ev)) is None:
            return
        self.seen[day][key := id(item.ev)] = secs
        for concept in (item.concept, *item.also):
            self.named[concept, day].add(key)

    def spent(self) -> dict[str, dict[str, dict[int, int]]]:
        """Concept -> day -> event key -> seconds."""
        worth = {k: w for events in self.seen.values() for k, w in _worth(events).items()}
        out: dict[str, dict[str, dict[int, int]]] = defaultdict(dict)
        for (concept, day), keys in self.named.items():
            out[concept][day] = {k: worth[k] for k in keys}
        return out


def _seconds(ev: dict) -> int | None:
    """The event's time as epoch seconds, None when it has no readable `ts`."""
    try:
        return int(parse_ts(ev["ts"]).timestamp())
    except KeyError, TypeError, ValueError:
        return None


def _worth(day_events: dict[int, int]) -> dict[int, int]:
    """One day's study events (key -> ts) as the seconds each is worth: the wait until the next
    event when that is at most GAP_MAX, else LONE for an event with no close neighbour on either
    side. The last event of a run is worth 0: its time is the gap before it, counted once."""
    order = sorted(day_events.items(), key=lambda kv: kv[1])
    worth: dict[int, int] = {}
    for i, (key, ts) in enumerate(order):
        after = order[i + 1][1] - ts if i + 1 < len(order) else None
        before = ts - order[i - 1][1] if i else None
        if after is not None and after <= GAP_MAX:
            worth[key] = after
        else:
            worth[key] = 0 if before is not None and before <= GAP_MAX else LONE
    return worth


def path_minutes(concepts: list[str], activity: Activity, day: str) -> int:
    """Active minutes on `day` over `concepts`: an event naming several of them counts once."""
    mine: dict[int, int] = {}
    for c in concepts:
        mine.update(activity.spent.get(c, _NONE).get(day, _NONE))
    return round(sum(mine.values()) / 60)


def path_streak(concepts: list[str], activity: Activity, today: date) -> int:
    """Consecutive days with study evidence on `concepts`, ending today, or ending yesterday
    when today has none yet."""
    studied = set().union(*(activity.days.get(c, ()) for c in concepts))
    day = today if today.isoformat() in studied else today - timedelta(days=1)
    n = 0
    while day.isoformat() in studied:
        n, day = n + 1, day - timedelta(days=1)
    return n
