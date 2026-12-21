"""What the event log says about study, per concept and per page: the one pass the learning
paths read (which concepts were studied on which days, what was touched, when a track ended).

A pure fold over events, never stored. Callers memoise it per event-log generation.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import NamedTuple

from keepfold import levels
from keepfold.planner.daily import _touched_ids
from keepfold.planner.states import _studied


class Activity(NamedTuple):
    """Read-only: callers share one instance."""

    days: dict[str, set[str]]  # concept id -> days with study evidence on it
    answers: dict[str, Counter]  # concept id -> day -> graded answers
    touched: dict[str, str]  # page id -> latest day a `touch` log named it
    status_days: dict[str, str]  # track id -> latest day its `status` was set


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
    for ev in events:
        if (track := _status_set(ev)) and (day := ev.get("day")):
            status_days[track] = max(day, status_days.get(track, ""))
    return Activity(days, answers, touched, status_days)
