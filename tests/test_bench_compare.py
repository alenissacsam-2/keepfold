"""scripts/bench_compare.py: the paired bootstrap that says whether a benchmark change is more
than noise."""

import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "bench_compare.py"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "bench"


def _cmp():
    spec = importlib.util.spec_from_file_location("bench_compare", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_identical_scores_give_no_difference():
    c = _cmp().compare({"a": 0.2, "b": 0.9, "c": 1.0}, {"a": 0.2, "b": 0.9, "c": 1.0}, 200, 0)
    assert c["delta"] == 0 and c["lo"] <= 0 <= c["hi"]
    assert (c["wins"], c["losses"], c["ties"]) == (0, 0, 3)


def test_one_changed_question_is_one_win_and_not_proof():
    old = {f"q{i}": 0.5 for i in range(50)}
    c = _cmp().compare(old, old | {"q7": 1.0}, 500, 0)
    assert (c["wins"], c["losses"], c["ties"]) == (1, 0, 49)
    assert c["lo"] == 0 < c["hi"]  # many draws never pick q7: the interval still holds 0
    assert c["down"] == []


def test_a_consistent_gain_has_an_interval_above_zero_and_a_loss_is_listed():
    old = {f"q{i}": 0.4 + (i % 5) / 10 for i in range(40)}
    new = {k: min(1.0, v + 0.1) for k, v in old.items()} | {"q3": 0.0}
    c = _cmp().compare(old, new, 500, 0)
    assert c["lo"] > 0 and c["wins"] > 30 and c["losses"] == 1
    assert [q for q, _, _ in c["down"]] == ["q3"]


def test_the_seed_makes_it_repeatable():
    old = {f"q{i}": (i % 7) / 7 for i in range(30)}
    new = {f"q{i}": ((i * 3) % 7) / 7 for i in range(30)}
    m = _cmp()
    assert m.compare(old, new, 300, 5) == m.compare(old, new, 300, 5)
    assert m.compare(old, new, 300, 5)["delta"] == m.compare(old, new, 300, 6)["delta"]


def test_the_script_reads_two_result_files(tmp_path, capsys):
    qs = [json.loads(x) for x in (FIXTURE / "questions.jsonl").read_text("utf-8").splitlines()]
    q = next(q for q in qs if 2 in q["rel"].values())
    best = [i for i, g in q["rel"].items() if g == 2]

    def result(got):
        rows = [{"id": q["id"], "got": got, "ms": 1.0}]
        return [
            {
                "model": "bm25",
                "runs": [
                    {"rerank": "none", "mode": "weighted", "rows": rows, "heldout": {"rows": []}}
                ],
                "paths": [{"path": "recall", "rows": rows}],
            }
        ]

    for name, got in (("old", []), ("new", best)):
        (tmp_path / f"{name}.json").write_text(json.dumps(result(got)), "utf-8")
    assert _cmp().main([str(tmp_path / "old.json"), str(tmp_path / "new.json"), "--n", "50"]) == 0
    out = capsys.readouterr().out
    assert "bm25" in out and "search" in out and "recall" in out and "1/0/0" in out
    assert out.count("went down") == 0
