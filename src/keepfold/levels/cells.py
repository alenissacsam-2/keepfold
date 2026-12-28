"""One concept's graded days as the accumulator keeps them, and the memo of what they fold to.

A `_Cell` holds a concept's counters and the reduced items of its graded days; its `key` is a
chained digest of those items. `_record` memoises the day loop and the FSRS card per key, so a
new day or an exam date costs no refold and a new item costs one concept's."""

from __future__ import annotations

import hashlib
from datetime import date
from typing import Any

from . import rating
from .items import _Item
from .rating import _summarise

__all__ = (
    "_Cell",
    "_chain",
    "_item_of",
    "_MEMO",
    "_MEMO_MAX",
    "_per_day",
    "_record",
)


class _Cell:
    """One concept as the accumulator keeps it: counters and the reduced items of its graded
    days, plus `key`, a chained digest of those items in arrival order (what the day loop and
    the FSRS schedule depend on)."""

    __slots__ = ("last_seen", "attempts", "last_taught_day", "taught_n", "verdict_n", "days", "key")

    def __init__(self):
        self.last_seen: str | None = None
        self.attempts = 0
        self.last_taught_day: str | None = None
        self.taught_n: int | None = None  # item number of the latest `taught`
        self.verdict_n = -1  # item number of the latest verdict
        self.days: dict[str, list[tuple]] = {}  # day -> (credit, verdict, confidence, hints,
        self.key = ""  #                  item_type, warm, primed, verified, probe) per item


def _chain(key: str, day: str | None, t: tuple) -> str:
    return hashlib.blake2b(f"{key}|{day}|{t!r}".encode(), digest_size=12).hexdigest()


def _item_of(day: str, concept: str, t: tuple) -> _Item:
    """The `_Item` `_day_rating` and `_schedule` read, back from its reduced tuple."""
    return _Item(
        {"day": day},
        concept,
        verdict=t[1],
        hints=t[3],
        confidence=t[2],
        item_type=t[4],
        credit=t[0],
        warm=t[5],
        primed=t[6],
        verified=t[7],
        probe=t[8],
    )


# Per concept, by the chained digest of its day items: the day loop, and the FSRS card for each
# retention. A digest names the items, so a hit is exact for any vault, state or day; it makes a
# new day or an exam date cost no `_schedule`, and a new item cost one concept's.
_MEMO: dict[str, dict[str, Any]] = {}
_MEMO_MAX = 8192


def _per_day(c: str, cell: _Cell) -> dict[str, list[_Item]]:
    return {day: [_item_of(day, c, t) for t in ts] for day, ts in cell.days.items()}


def _record(c: str, cell: _Cell, retention: float) -> dict:
    rec = _MEMO.get(cell.key)
    if rec is None:
        if len(_MEMO) >= _MEMO_MAX:
            for k in list(_MEMO)[: _MEMO_MAX // 2]:
                _MEMO.pop(k, None)
        per_day = _per_day(c, cell)
        rec: dict[str, Any] = {"loop": _summarise(per_day), "last": max(per_day), "sched": {}}
        _MEMO[cell.key] = rec
    if retention not in rec["sched"]:
        scheduler, card, lapses = rating._schedule(_per_day(c, cell), retention)
        interval = (card.due.date() - date.fromisoformat(rec["last"])).days
        rec["sched"][retention] = (scheduler, card, lapses, interval)
    return rec
