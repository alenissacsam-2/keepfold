"""The study controller's tail rule: which few minutes protect a test's worst case.

A test's score is the weighted share of its concepts answered right. Each concept is right with
its forecast recall on the test day (levels.recall_at), so the score is a distribution, and the
mean hides the bad days. `tail` is the CVaR of that distribution: the mean of its worst `alpha`
share of simulated sittings. `choose` spends a minute budget on the refreshes that lift that
tail most per minute, so "4 minutes now protects Thursday's quiz" names the concepts that do.

A pure fold over the states it is given: nothing is stored, and a forecast is a prediction from
default FSRS parameters, never a score. The simulation is seeded and uses the same draws for every
candidate, so the choice is repeatable and a gain is never sampling noise.
"""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import UTC, datetime, time
from functools import lru_cache

from keepfold import levels, render
from keepfold.planner.assessments import _day, _tested
from keepfold.planner.practice import MINUTES

ALPHA = 0.25  # the worst quarter of sittings (the kill bar's lowest quartile)
DRAWS = 1000
SEED = 0
BUDGET = 4  # minutes: the morning prompt's "4 minutes now"


@lru_cache(maxsize=8)
def _draws(n: int, seed: int = SEED) -> list[list[float]]:
    """`DRAWS` rows of `n` uniform numbers: a concept is right in a sitting when its draw is below
    its recall, so two recall maps compared on these rows differ only by their recalls."""
    rng = random.Random(seed)
    return [[rng.random() for _ in range(n)] for _ in range(DRAWS)]


def tail(
    recalls: list[float], weights: list[float], alpha: float = ALPHA, seed: int = SEED
) -> float:
    """CVaR of the weighted score (0..1) over simulated sittings: the mean of the worst `alpha`
    share. `recalls` and `weights` run in step; no weight (or none positive) scores 0. `seed`:
    another set of sittings, for scoring a plan on draws it was not chosen on."""
    total = sum(weights)
    if not total:
        return 0.0
    scores = sorted(
        sum(w for u, r, w in zip(row, recalls, weights, strict=True) if u < r) / total
        for row in _draws(len(recalls), seed)
    )
    worst = scores[: max(1, int(len(scores) * alpha))]
    return sum(worst) / len(worst)


def choose(
    recalls: dict[str, float],
    refreshed: dict[str, float],
    weights: dict[str, float],
    budget: int = BUDGET,
    cost: int = MINUTES["refresh"],
) -> dict:
    """Spend `budget` minutes (`cost` each) on the concepts whose refresh lifts the tail most:
    {"concepts": [ids, best first], "minutes", "before", "after"} (the tail before and after).
    `refreshed`: a concept's recall on the test day if it is refreshed now (a concept missing
    from it cannot be protected); a refresh that lifts nothing is not chosen."""
    ids = sorted(weights)
    w = [weights[c] for c in ids]
    now = {c: recalls.get(c, 0.0) for c in ids}
    base = tail([now[c] for c in ids], w)
    best, taken = base, []
    for _ in range(budget // cost if cost > 0 else 0):
        gains = {}
        for c in ids:
            if c in taken or c not in refreshed or refreshed[c] <= now[c]:
                continue
            gains[c] = tail([refreshed[x] if x == c else now[x] for x in ids], w)
        pick = max(gains, key=lambda c: (gains[c], c), default=None)
        if pick is None or gains[pick] <= best:
            break
        taken.append(pick)
        now[pick], best = refreshed[pick], gains[pick]
    return {"concepts": taken, "minutes": len(taken) * cost, "before": base, "after": best}


def line(vault, catalog, states, assessment, now: datetime, *, budget: int = BUDGET) -> str | None:
    """The morning line, `4 minutes now protects Thursday's quiz: refresh A, B.`, or None when no
    refresh lifts the worst case (nothing graded to refresh, no date). Titles are note text and
    pass through render.plain."""
    a, weights, total = _tested(vault, catalog, assessment)
    day = _day(a.get("date") or "")
    if not total or day is None:
        return None
    at_now = now if now.tzinfo else now.replace(tzinfo=UTC)
    when = max(
        datetime.combine(day, time(12)).astimezone(UTC), at_now
    )  # local noon, as recall_on_day
    recalls = {c: levels.recall_at(states.get(c), when) for c in weights}
    refreshed = {
        c: levels.recall_at(replace(states[c], last_review=at_now), when)
        for c in weights
        if getattr(states.get(c), "stability", None) is not None
    }
    got = choose(recalls, refreshed, weights, budget)
    if not got["concepts"]:
        return None
    names = ", ".join(render.plain(catalog.entries[c].title, 80) for c in got["concepts"])
    title = render.plain(a.get("title") or a["id"], 80)
    return f"{got['minutes']} minutes now protects {day:%A}'s {title}: refresh {names}."
