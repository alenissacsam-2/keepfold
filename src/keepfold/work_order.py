"""The order a background pass takes its candidates in: need times gain (PLAN-1.0 W3-8).

Need is the page's ACT-R base-level activation, B = ln(sum of t^-d) over its past touches, d =
0.3, t the days since each (a touch today has t = 1); a page's need is e^B, the sum itself, so
it is never negative and a gain can multiply it. The touches are the ones `decay.touches` lists
(a touch, access or resurfaced log, a change event). The research log's `cited` rows are left
out: they sit in monthly files with no day, a switch turns them off, and a cited page was read,
which already is a touch. A page with no touch has NEVER, below one touch a million days old.
Gain is what the pass already counts as work for a candidate (default 1: the defect that put it
in the queue). Pages tested by a pending assessment within the planner's window, and any page
the caller names, go first. The order is a pure function of the events and the pages: nothing is
stored, no pass does more or less work, only in this order. Ties keep the order the caller
gave, so a caller sorts by id (or its own newest-first key) before it asks."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from keepfold import decay, planner

D = 0.3  # ACT-R's decay of a touch's weight with its age
NEVER = 0.01  # the need of a page with no touch


@dataclass(frozen=True)
class Need:
    """Per-page need and the pages that go first."""

    base: Mapping[str, float] = field(default_factory=dict)
    pinned: frozenset[str] = frozenset()

    def order(
        self,
        items: Iterable,
        gain: Mapping[str, float] | None = None,
        first: Iterable[str] = (),
        of: Callable[[Any], str] = str,
    ) -> list:
        """`items` (`of` gives an item's page id): the `first` pages, then the pinned ones, then by
        need times gain, highest first (within each group too)."""
        named, g = frozenset(first), gain or {}

        def key(item):
            i = of(item)
            return i not in named, i not in self.pinned, -self.base.get(i, NEVER) * g.get(i, 1.0)

        return sorted(items, key=key)


def needs(events: Iterable[Mapping], today: str) -> dict[str, float]:
    """page id -> the sum of (days since + 1)^-D over its touches; a day after `today` counts as
    today."""
    now, weight, out = date.fromisoformat(today).toordinal(), {}, {}
    for i, day in decay.touches(events):
        if day not in weight:
            try:
                age = max(0, now - date.fromisoformat(day).toordinal())
            except ValueError:
                continue
            weight[day] = (age + 1) ** -D
        out[i] = out.get(i, 0.0) + weight[day]
    return out


def load(vault, catalog, events: Iterable[Mapping], today: str) -> Need:
    """The need of every touched page, and the concepts a pending test is near (the planner's
    `exam_concepts`) pinned first."""
    return Need(needs(events, today), frozenset(planner.exam_concepts(vault, catalog, today)))
