"""The lifecycle bench's permission stratum (scripts/bench_lifecycle.py, world w8): the grading
must see a leak. With the access filter and the View both opened wide (gate_kit's mutation), the
paired askers who may not read a page are served it, and the bench counts that as leaks and fails
the questions; so a 0 on the real server means something."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from gate_kit import allow_everything

from keepfold import graph, semantic

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "bench_lifecycle.py"


def _bench(monkeypatch):
    # bench_lifecycle imports bench_search, which pins graph.FILL_LATER and semantic.FILL_LATER
    # off at import (the bench fills inline). Left alone, the pin outlives this test on its xdist
    # worker and every later test there searches with production's switch turned off.
    monkeypatch.setattr(graph, "FILL_LATER", graph.FILL_LATER)
    monkeypatch.setattr(semantic, "FILL_LATER", semantic.FILL_LATER)
    monkeypatch.delitem(sys.modules, "bench_search", raising=False)  # so the import runs again
    spec = importlib.util.spec_from_file_location("bench_lifecycle", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_bench_counts_leaks_when_the_filter_is_open(tmp_path, monkeypatch):
    b = _bench(monkeypatch)
    w = next(w for w in b.load(["w8"]))
    allow_everything(monkeypatch)
    rows = b.run_team_world(w, "bm25", None, tmp_path, runs=1)
    assert sum(r["leaks"] for r in rows) >= 10, [(r["id"], r["leaks"]) for r in rows]
    assert sum(r["leaks"] > 0 for r in rows) >= 5  # a leak fails its question
    assert all(r["passes"] < r["runs"] for r in rows if r["leaks"])
    assert b.summarise(rows)["stratum permission"]["pass^5"] < 1


def test_importing_the_bench_leaves_the_fill_switches_as_they_were():
    before = graph.FILL_LATER, semantic.FILL_LATER
    with pytest.MonkeyPatch.context() as mp:
        _bench(mp)
        assert not semantic.FILL_LATER  # the script's pin is there while the test runs
    assert (graph.FILL_LATER, semantic.FILL_LATER) == before
