"""scripts/bench_stats.py: bootstrap intervals, provenance stamps, and README numbers that equal
the committed per-question ledgers."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _stats():
    spec = importlib.util.spec_from_file_location(
        "bench_stats", ROOT / "scripts" / "bench_stats.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_interval_is_seeded_and_brackets_the_mean():
    s = _stats()
    xs = [1.0] * 90 + [0.0] * 10
    assert s.bootstrap_ci(xs) == s.bootstrap_ci(xs)
    lo, hi = s.bootstrap_ci(xs)
    assert lo < 0.9 < hi and s.cell(xs).startswith("0.900 (")
    assert s.bootstrap_ci([1.0] * 20) == (1.0, 1.0)


def test_provenance_carries_commit_dirty_flag_and_fixture_hashes(tmp_path):
    f = tmp_path / "x.jsonl"
    f.write_bytes(b"a\n")
    p = _stats().provenance([f], ["bm25"])
    assert set(p) == {"commit", "dirty", "machine", "date", "models", "fixtures"}
    assert len(p["fixtures"]["x.jsonl"]) == 16 and p["models"] == ["bm25"]


def test_lme_ledger_scores_the_top_ten_against_the_answer_sessions():
    rows = [
        {"id": "a", "runs": {"m": {"recall": {"got": ["s1", "s2"]}}}},
        {"id": "b", "runs": {"m": {"recall": {"got": ["s9"]}}}},
        {"id": "c_abs", "runs": {"m": {"recall": {"got": []}}}},
    ]
    data = [{"question_id": i, "answer_session_ids": ["s2"]} for i in ("a", "b", "c_abs")]
    out = _stats().lme_ledger({"rows": rows, "models": ["m"]}, data)
    assert out["ids"] == ["a", "b"] and out["m"] == [1.0, 0.0]


def test_readme_numbers_equal_the_ledgers():
    readme = (ROOT / "README.md").read_text("utf-8")
    for key, text in _stats().readme_cells().items():
        assert text in readme, f"README does not show {key}: {text}"
    ledger = json.loads((ROOT / "docs/benchmarks/ledger/longmemeval.json").read_text("utf-8"))
    assert len(ledger["ids"]) == 470 == len(ledger["bm25"])
