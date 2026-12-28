"""The memory-holdout instrument: off changes nothing; on, held concepts leave the plan."""

import shutil

import pytest
from test_planner import FIXTURES, NOW, due

from keepfold.catalog import Catalog
from keepfold.planner import holdout, today
from keepfold.planner.holdout import is_held
from keepfold.vault import Vault


@pytest.fixture
def v(tmp_path):
    shutil.copytree(FIXTURES / "vault_mini", tmp_path / "vault")
    return Vault(tmp_path / "vault")


def _setup(v):
    (v.root / "assessments/acme-oa-2026.md").unlink(missing_ok=True)
    catalog = Catalog.load(v)
    for n in range(80):
        catalog.add("concept", f"Quokka {n}", parent="dsa.arrays", force=True)
    catalog = Catalog.load(v)
    ids = [i for i in catalog.entries if i.startswith("quokka")]
    return catalog, ids, {i: due(i, 0.5) for i in ids}


def _plan(v, catalog, states):
    return {i["id"] for i in today(v, catalog, states, now=NOW, events=[], cap=200)}


def test_off_by_default_changes_nothing(v):
    catalog, ids, states = _setup(v)
    assert holdout.held(ids) == set()  # a clean config has the switch off
    assert {i for i in ids if is_held(i)} <= _plan(v, catalog, states)


def test_held_concepts_never_planned_when_on(v, monkeypatch):
    catalog, ids, states = _setup(v)
    off = _plan(v, catalog, states)
    monkeypatch.setattr(holdout, "enabled", lambda: True)
    on = _plan(v, catalog, states)
    held = {i for i in ids if is_held(i)}
    assert held and not held & on
    assert on == off - held  # nothing else moved
    assert _plan(v, catalog, states) == on  # stable across runs


def _graded(concepts, last):
    out, n = [], 0
    for c in concepts:
        for verdict in ("wrong", last(c)):
            n += 1
            out.append(
                {
                    "id": f"e{n:04}",
                    "ts": f"2026-{n // 28 + 1:02}-{n % 28 + 1:02}T10:00:00+00:00",
                    "day": f"2026-{n // 28 + 1:02}-{n % 28 + 1:02}",
                    "kind": "grade",
                    "source": "tutor",
                    "session": "cli",
                    "object": f"concept:{c}",
                    "verdict": verdict,
                }
            )
    return out


def _pool(want_held, n):
    out, i = [], 0
    while len(out) < n:
        i += 1
        if is_held(f"c{i}") is want_held:
            out.append(f"c{i}")
    return out


def test_readout_floor_and_rates():
    few = holdout.readout(_graded(_pool(True, 3) + _pool(False, 3), lambda c: "correct"))
    assert few["rates"] is None and (few["n_held"], few["n_scheduled"]) == (3, 3)
    assert holdout.readout_line(few) == "not enough data yet (3 held, 3 scheduled)"
    held, sched = _pool(True, 20), _pool(False, 20)
    res = holdout.readout(
        _graded(held + sched, lambda c: "correct" if c in held[:10] or c in sched else "wrong")
    )
    assert res["rates"] == {"held": 0.5, "scheduled": 1.0}
    assert "held 50%" in holdout.readout_line(res)
