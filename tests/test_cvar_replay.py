"""Acceptance replays for the two study-planner ideas (IDEAS-MASTER X6.4 and X6.6).

X6.4, CVaR study controller: replay 20 simulated days of a fixture student. Kill bar, as the
spec states it: the CVaR plan "does not beat the current daily plan on expected lowest-quartile
recall by at least 2 points".

X6.6, EVSI ask gate: a replay of 100 prime-time asks. Kill bar, as the spec states it: the gate
"drops over 5 percent of asks that would change something".

Both are seeded and deterministic, made-up numbers only. The parameters below were fixed before
the first run and are not tuned.

X6.4 set-up. 24 concepts, each with a test weight (0.2 to 1.0, used raw as the exam clock does),
a stability (1 to 8 days) and a last review (1 to 12 days ago). One test, at noon on day 20. Each
day is 4 minutes: two refreshes (practice.MINUTES). A refreshed concept is reviewed that day and
its stability doubles (the same rule for both plans). Current daily plan: the concepts that are
due or pulled in by the exam clock (within planner.WINDOW days), ranked by `daily._risk` (the
chance forgotten, raised by the exam weight). CVaR plan: `protect.choose` on the recall each
concept would have on the test day. Both plans are scored the same way: the lowest-quartile mean
of the test score over 1,000 simulated sittings drawn with a seed that `choose` never saw.

Result (28 Dec 2026): X6.4 FAILS. Lowest-quartile score: daily plan 0.8706, CVaR plan 0.8682
(gain -0.23 points; bar +2.0). Two harder students tried afterwards, for information only, gave
+0.01 and +0.61 points. So the "## Protect" line stays behind `prime.protect` (off); the test is
a strict xfail that turns red if the CVaR plan ever clears the bar, which is the cue to review the
flag. X6.6 passes: of 100 asks 71 would change something and 0 of them are dropped; the 29 that
would not are all dropped. Its ground truth is the planner's own exam clock, so it checks that the
gate and the planner agree on which tests matter, not that the planner is right to ignore the rest.
"""

import random
import shutil
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from keepfold import levels
from keepfold.catalog import Catalog
from keepfold.levels import ConceptState
from keepfold.planner import WINDOW, daily, evsi, protect
from keepfold.planner.practice import MINUTES
from keepfold.vault import Vault

DAYS, CONCEPTS, EXAM_AT = 20, 24, 20
PER_DAY = protect.BUDGET // MINUTES["refresh"]
SCORING_SEED = 1  # `choose` and the tests above use protect.SEED
KILL_POINTS = 0.02  # "at least 2 points"
START = date(2026, 12, 1)


def _noon(day: int) -> datetime:
    return datetime.combine(START + timedelta(days=day), time(12), tzinfo=UTC)


def _student() -> tuple[dict[str, ConceptState], dict[str, float]]:
    rng = random.Random(7)
    states, weights = {}, {}
    for i in range(CONCEPTS):
        c = f"c{i:02d}"
        weights[c] = rng.uniform(0.2, 1.0)
        states[c] = ConceptState(
            c,
            state="learning",
            stability=rng.uniform(1, 8),
            last_review=_noon(0) - timedelta(days=rng.randint(1, 12)),
        )
    return states, weights


def _refresh(st: ConceptState, day: int) -> ConceptState:
    return replace(st, last_review=_noon(day), stability=st.stability * 2)


def _due(st: ConceptState, day: int) -> bool:
    return (st.last_review + timedelta(days=round(st.stability))).date() <= _noon(day).date()


def _current_plan_picks(states: dict, weights: dict, day: int) -> list[str]:
    now = _noon(day)
    for c, st in states.items():
        states[c] = replace(st, retrievability=levels.recall_at(st, now))
    pulled = EXAM_AT - day <= WINDOW
    plan = SimpleNamespace(states=states, day=now.date())
    pool = [c for c, st in states.items() if pulled or _due(st, day)]
    pool.sort(key=lambda c: (-daily._risk(plan, c, weights), c))
    return pool[:PER_DAY]


def _cvar_picks(states: dict, weights: dict, day: int) -> list[str]:
    exam = _noon(EXAM_AT)
    recalls = {c: levels.recall_at(st, exam) for c, st in states.items()}
    refreshed = {
        c: levels.recall_at(replace(st, last_review=_noon(day)), exam) for c, st in states.items()
    }
    return protect.choose(recalls, refreshed, weights, protect.BUDGET)["concepts"]


def _replay(pick) -> tuple[float, float]:
    """(lowest-quartile mean score, mean score) on the test day after 20 days of `pick`."""
    states, weights = _student()
    for day in range(DAYS):
        for c in pick(states, weights, day):
            states[c] = _refresh(states[c], day)
    ids = sorted(weights)
    recalls = [levels.recall_at(states[c], _noon(EXAM_AT)) for c in ids]
    w = [weights[c] for c in ids]
    return (
        protect.tail(recalls, w, seed=SCORING_SEED),
        sum(r * x for r, x in zip(recalls, w, strict=True)) / sum(w),
    )


@pytest.mark.xfail(strict=True, reason="X6.4 failed its 2-point bar: see the module docstring")
def test_x6_4_the_cvar_plan_beats_the_daily_plan_by_two_points_on_the_lowest_quartile():
    base_tail, base_mean = _replay(_current_plan_picks)
    cvar_tail, cvar_mean = _replay(_cvar_picks)
    print(
        f"X6.4 lowest-quartile: daily plan {base_tail:.4f}, CVaR plan {cvar_tail:.4f} "
        f"(gain {cvar_tail - base_tail:+.4f}); mean score {base_mean:.4f} vs {cvar_mean:.4f}"
    )
    assert cvar_tail - base_tail >= KILL_POINTS, (base_tail, cvar_tail)


def test_x6_6_the_ask_gate_drops_no_more_than_five_percent_of_changing_asks(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(Path(__file__).parent / "fixtures" / "vault_mini", root)
    catalog = Catalog.load(Vault(root))
    names = ["concept:two-pointers", "concept:arrays-basics", "concept:nope", "concept:also-nope"]
    rng = random.Random(11)
    changing = dropped_changing = unchanging = dropped_unchanging = 0
    for i in range(100):
        tests = {k: rng.uniform(0.2, 1.0) for k in rng.sample(names, rng.randint(0, 4))}
        # ground truth, from the planner: once the ask is answered with a date inside the window,
        # does the exam clock (what Today ranks refreshes by) differ from what it is now (none)?
        answered = {"days": 5, "private": False, "company": None, "id": f"t{i}", "tests": tests}
        changes = bool(daily._exam_clock(catalog, [answered]))
        asked = evsi.worth_asking(evsi.stake(catalog, tests))
        if changes:
            changing += 1
            dropped_changing += not asked
        else:
            unchanging += 1
            dropped_unchanging += not asked
    print(
        f"X6.6 of 100 asks: {changing} would change something, {dropped_changing} of them dropped; "
        f"{unchanging} would not, {dropped_unchanging} of them dropped"
    )
    assert changing and unchanging
    assert dropped_changing <= 0.05 * changing
