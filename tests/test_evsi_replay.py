"""Acceptance replay for the planner's ask gate (IDEAS-MASTER X6.6, planner.evsi).

X6.6, EVSI ask gate: a replay of 100 prime-time asks. Kill bar, as the spec states it: the gate
"drops over 5 percent of asks that would change something".

Seeded and deterministic, made-up numbers only. Result: of 100 asks 71 would change something and
0 of them are dropped; the 29 that would not are all dropped. Its ground truth is the planner's
own exam clock, so it checks that the gate and the planner agree on which tests matter, not that
the planner is right to ignore the rest.

X6.4 CVaR protect: lowest-quartile recall -0.23 points vs daily plan (bar +2.0), not shipped.
"""

import random
import shutil
from pathlib import Path

from keepfold.catalog import Catalog
from keepfold.planner import daily, evsi
from keepfold.vault import Vault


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
