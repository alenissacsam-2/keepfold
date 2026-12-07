"""The lifecycle bench's permission stratum (scripts/bench_lifecycle.py, world w8): the grading
must see a leak. With the access filter and the View both opened wide (gate_kit's mutation), the
paired askers who may not read a page are served it, and the bench counts that as leaks and fails
the questions; so a 0 on the real server means something."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from gate_kit import allow_everything

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "bench_lifecycle.py"


def _bench():
    spec = importlib.util.spec_from_file_location("bench_lifecycle", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_bench_counts_leaks_when_the_filter_is_open(tmp_path, monkeypatch):
    b = _bench()
    w = next(w for w in b.load(["w8"]))
    allow_everything(monkeypatch)
    rows = b.run_team_world(w, "bm25", None, tmp_path, runs=1)
    assert sum(r["leaks"] for r in rows) >= 10, [(r["id"], r["leaks"]) for r in rows]
    assert sum(r["leaks"] > 0 for r in rows) >= 5  # a leak fails its question
    assert all(r["passes"] < r["runs"] for r in rows if r["leaks"])
    assert b.summarise(rows)["stratum permission"]["pass^5"] < 1
