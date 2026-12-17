"""Context cost section of the MemLife report."""

import pytest

from memlife import report, score

from .test_score import DEV, _oracle, _write_run

FULL = {
    "dates": True,
    "origin": True,
    "marks": True,
    "abstention": True,
    "export": True,
    "forget": True,
}


@pytest.fixture(scope="module")
def dataset():
    return score.load_dataset(DEV)


def _build(tmp_path, dataset, make, worlds=("en-1",), runs=2):
    p = tmp_path / "s.jsonl"
    _write_run(p, "sys", FULL, set(worlds), dataset, make=make, runs=runs)
    return p, report.build([p], DEV)


def test_cost_stats_percentiles_hand_computed():
    one = report.cost_stats([7], 1)
    assert (one["median"], one["p95"]) == (7, 7) and one["passes_per_1k"] == pytest.approx(1000 / 7)
    two = report.cost_stats([10, 4], 1)  # sorted [4, 10]: median 7, p95 index ceil(1.9) - 1 = 1
    assert (two["median"], two["p95"]) == (7, 10)
    xs = list(range(1, 21))  # n = 20: p95 index ceil(19) - 1 = 18, the value 19; median 10.5
    twenty = report.cost_stats(xs[::-1], 20)
    assert (twenty["median"], twenty["p95"]) == (10.5, 19)
    assert twenty["passes_per_1k"] == pytest.approx(1000 * 20 / 210)
    assert report.cost_stats([0, 0], 0)["passes_per_1k"] is None
    assert report.cost_stats([], 0) == {"median": None, "p95": None, "passes_per_1k": None}


def test_served_chars_cap_error_and_extra():
    items = [{"text": "ab"}] * 12
    assert report.served_chars({"items": items}) == 20  # first 10 only
    assert report.served_chars({"items": items, "error": "down"}) == 0
    extra = {"list": ["abc", "de"], "profile": [], "export": ["f"]}
    assert report.served_chars({"items": [{"text": "xy"}], "extra": extra}) == 8


def test_empty_system_costs_nothing_and_section_renders(tmp_path, dataset):
    _, (md, js) = _build(tmp_path, dataset, lambda q: {"items": []})
    all_ = js["context_cost"]["sys"]["all"]
    assert all_ == {"median": 0, "p95": 0, "passes_per_1k": None}
    assert "## Context cost" in md
    assert "| sys | 0 | 0 | n/a |" in md
    assert "| null (empty) | 0 | 0 | n/a |" in md


def test_one_item_system_matches_hand_computed(tmp_path, dataset):
    p, (md, js) = _build(tmp_path, dataset, lambda q: {"items": [{"text": "abcdefg"}]})
    recs, sup = score.read_results([p])
    sc = score.SystemScores("sys", recs, dataset[0], sup["sys"])
    n = len(recs)
    passed = sum(ok for runs in sc.passes[1].values() for ok in runs.values())
    all_ = js["context_cost"]["sys"]["all"]
    assert (all_["median"], all_["p95"]) == (7, 7)
    want = 1000 * passed / (7 * n)
    assert all_["passes_per_1k"] == pytest.approx(want)
    assert f"| sys | 7 | 7 | {want:.2f} |" in md


def test_oracle_passes_per_1k_is_every_run_over_characters(tmp_path, dataset):
    p, (_, js) = _build(tmp_path, dataset, _oracle)
    recs, _ = score.read_results([p])
    total = sum(report.served_chars(r) for r in recs)
    assert js["context_cost"]["sys"]["all"]["passes_per_1k"] == pytest.approx(
        1000 * len(recs) / total
    )


def test_form_without_results_is_na_and_others_are_not(tmp_path, dataset):
    _, (md, js) = _build(tmp_path, dataset, _oracle)
    assert js["context_cost"]["sys"]["hi-deva"] == {
        "median": None,
        "p95": None,
        "passes_per_1k": None,
    }
    assert "| hi-deva | n/a | n/a | n/a |" in md
    assert js["context_cost"]["sys"]["en"]["median"] > 0
    assert "| en | n/a" not in md


def test_report_is_byte_identical_across_builds(tmp_path, dataset):
    p, (md1, js1) = _build(tmp_path, dataset, _oracle, worlds=("en-1", "hi-deva-1"))
    md2, js2 = report.build([p], DEV)
    assert md1 == md2 and js1 == js2
