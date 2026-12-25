"""The 12-week activity grid and the year card's numbers: pure folds over the event log, nothing
stored. A day's activity is the memories kept (live `change` events that added a page), the
reviews done (`grade` events) and the lessons logged (`taught` events) on its Keepfold day.
Only counts leave here: never a title, a topic or any note text."""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from keepfold.review.changes import _payload, live_changes

WEEKS = 12
LEVEL_FROM = (1, 3, 8)  # a day's total: 0 is level 0, 1-2 level 1, 3-7 level 2, 8 or more level 3
PARTS = ("kept", "reviews", "lessons")
_PART_OF = {"grade": "reviews", "taught": "lessons"}


def level(total: int) -> int:
    """The fixed step of a day's total, the same in every month."""
    return sum(total >= edge for edge in LEVEL_FROM)


def by_day(events: list[dict]) -> dict[str, Counter]:
    """Keepfold day -> a Counter over PARTS."""
    out: dict[str, Counter] = {}
    for e, _ in live_changes(events):
        if _payload(e).get("note") == "added":
            out.setdefault(str(e.get("day")), Counter())["kept"] += 1
    for e in events:
        if part := _PART_OF.get(e.get("kind")):
            out.setdefault(str(e.get("day")), Counter())[part] += 1
    return out


def _total(c: Counter | None) -> int:
    return sum(c[p] for p in PARTS) if c else 0


def grid(days: dict[str, Counter], today: date) -> list[dict]:
    """The days from the Monday 11 weeks before this week's Monday up to `today`, oldest first
    (the page lays them 7 to a column; the rest of this week has no cell yet)."""
    first = today - timedelta(days=today.weekday() + 7 * (WEEKS - 1))
    out = []
    for i in range((today - first).days + 1):
        d = (first + timedelta(days=i)).isoformat()
        c = days.get(d)
        out.append(
            {"day": d, **{p: int(c[p]) if c else 0 for p in PARTS}, "level": level(_total(c))}
        )
    return out


def activity(events: list[dict], today: date) -> dict:
    return {"today": today.isoformat(), "weeks": WEEKS, "days": grid(by_day(events), today)}


def year_card(events: list[dict], today: date, solid: int) -> dict:
    """The share card's allow-list: whole numbers and the grid's levels, nothing else."""
    days = by_day(events)
    in_year = [c for d, c in days.items() if d.startswith(f"{today.year}-")]
    return {
        "year": today.year,
        "kept": sum(c["kept"] for c in in_year),
        "solid": int(solid),
        "days_active": sum(_total(c) > 0 for c in in_year),
        "reviews": sum(c["reviews"] for c in in_year),
        "grid": [x["level"] for x in grid(days, today)],
    }
