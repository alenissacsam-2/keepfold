"""Decay as a ranking prior for pages FSRS does not schedule (a note, decision, resource,
project, track). A pure function of the days a page was last touched and today: nothing is
stored, and it orders "worth a look again" prompts only. It never touches search ranks, levels,
claim status, the cascade or forget, and it is never a fact's truth (PLAN-1.0)."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from datetime import date

# Half-life in days: an untouched page counts half as fresh after 30 days. A month is the span
# after which a project is called stale (lint.STALE_PROJECT_DAYS), so one scale serves both.
HALF_LIFE_DAYS = 30.0
# Concepts are scheduled by FSRS (levels.fold); the rest of these kinds are the unscheduled ones.
UNSCHEDULED = ("note", "decision", "resource", "project", "track")
# Events that mean a page was read or edited: a touch/access/resurfaced log lists page ids, a
# change names the page it wrote.
_READ_LOGS = ("touch", "access", "resurfaced")


def forgotten(last_day: str, today: str) -> float:
    """0 (touched today) rising toward 1 as the page sits untouched; the higher, the sooner
    it is worth a look again. A last day after today (clock skew) counts as today."""
    age = max(0, (date.fromisoformat(today) - date.fromisoformat(last_day)).days)
    return 1.0 - 0.5 ** (age / HALF_LIFE_DAYS)


def touches(events: Iterable[Mapping]) -> Iterator[tuple[str, str]]:
    """(page id, day) of every event that touched, read or edited a page."""
    for e in events:
        p, day = e.get("payload"), e.get("day")
        if not isinstance(p, Mapping) or not isinstance(day, str):
            continue
        ids = []
        if e.get("kind") == "log" and p.get("kind") in _READ_LOGS:
            ids = p.get("ids") if isinstance(p.get("ids"), list) else []
        elif e.get("kind") == "change" and isinstance(p.get("change"), Mapping):
            ids = [p["change"].get("id")]
        for i in ids:
            if isinstance(i, str):
                yield i, day


def last_touched(events: Iterable[Mapping]) -> dict[str, str]:
    """page id -> the newest `day` of an event that touched, read or edited it."""
    out: dict[str, str] = {}
    for i, day in touches(events):
        if day > out.get(i, ""):
            out[i] = day
    return out
