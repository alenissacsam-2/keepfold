"""The memory-holdout instrument: off changes nothing; on, held concepts leave the plan."""

import shutil

import pytest
from test_planner import FIXTURES, NOW, due

from keepfold import home
from keepfold.catalog import Catalog
from keepfold.events import EventLog, kind_key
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


def _marker(day):
    return {
        "id": "m0001",
        "ts": f"{day}T00:00:00+00:00",
        "day": day,
        "kind": "log",
        "payload": {"kind": holdout.MARKER},
    }


def test_readout_floor_and_rates():
    start = _marker("2026-01-01")
    few = holdout.readout([start, *_graded(_pool(True, 3) + _pool(False, 3), lambda c: "correct")])
    assert few["rates"] is None and (few["n_held"], few["n_scheduled"]) == (3, 3)
    assert holdout.readout_line(few) == "not enough data yet (3 held, 3 scheduled)"
    held, sched = _pool(True, 20), _pool(False, 20)
    evs = _graded(held + sched, lambda c: "correct" if c in held[:10] or c in sched else "wrong")
    res = holdout.readout([start, *evs])
    assert res["rates"] == {"held": 0.5, "scheduled": 1.0}
    assert "held 50%" in holdout.readout_line(res)


def test_readout_counts_only_grades_after_the_start():
    held, sched = _pool(True, 20), _pool(False, 20)
    evs = _graded(held + sched, lambda c: "correct")
    assert holdout.readout(evs)["rates"] is None  # no marker yet: not enough data
    assert holdout.readout(evs)["n_held"] == 0
    late = holdout.readout([_marker("2099-01-01"), *evs])  # every grade is before the start
    assert (late["n_held"], late["n_scheduled"]) == (0, 0)


def test_first_run_with_the_switch_on_logs_one_marker(v, monkeypatch):
    catalog, _, states = _setup(v)
    log = EventLog(v)
    _plan(v, catalog, states)
    assert not list(log.iter_events())  # switch off: nothing is written
    monkeypatch.setattr(holdout, "enabled", lambda: True)
    for _ in range(2):
        today(v, catalog, states, now=NOW, cap=200)
    marks = [e for e in log.iter_events() if kind_key(e) == "log:" + holdout.MARKER]
    assert len(marks) == 1 and holdout.started_day(marks) == marks[0]["day"]


def test_cold_check_never_offers_held_concepts(v, monkeypatch):
    catalog, ids, states = _setup(v)
    assert set(ids) <= set(home.cold_due(states, catalog, set(), "2026-11-15"))
    monkeypatch.setattr(holdout, "enabled", lambda: True)
    offered = set(home.cold_due(states, catalog, set(), "2026-11-15"))
    assert offered == {i for i in ids if not is_held(i)}
