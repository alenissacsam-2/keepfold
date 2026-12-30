"""scripts/abstain_fit.py on synthetic rows (no model, no dataset, no real bench rows): the cut at
a known separable feature, fixed seeds giving fixed intervals, a fold never seeing its own rows,
the logistic's choice of features, and a frozen gate scoring other rows the same way."""

import importlib.util
import json
import re
import sys
from pathlib import Path

import numpy as np
import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


@pytest.fixture(scope="module")
def fit():
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("abstain_fit", SCRIPTS / "abstain_fit.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["abstain_fit"] = mod
    spec.loader.exec_module(mod)
    return mod


def make_rows(
    n_abs=30, n_ans=470, seed=0, mode="bm25", noise=("top_cover", "top_score"), overlap=0
):
    """`ce_max` separates: `_abs` rows sit at -10 and below, answerable ones at 0 and above
    (`overlap` of them are pushed down into the `_abs` range); the other features are noise."""
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n_abs + n_ans):
        is_abs = i < n_abs
        ce = -10 - rng.random() if is_abs else rng.random() * 5
        if not is_abs and i < n_abs + overlap:
            ce = -10.5 - rng.random()
        rows.append(
            {
                "id": f"{'a' if is_abs else 'n'}{i:04d}",
                "dataset": "lme",
                "kind": "q",
                "mode": mode,
                "abs": is_abs,
                "has_hits": True,
                "weak0": bool(rng.random() < 0.2),
                "weak_now": False,
                "gold_rank": None if is_abs or rng.random() < 0.1 else 1,
                "ce_max": ce,
                "ce_drop": None,
                "d_emb": None,
                **{f: float(rng.random()) for f in noise},
            }
        )
    return rows


def test_a_separable_feature_gets_the_expected_cut(fit):
    D = fit.Data(make_rows())
    rule = fit.fit_rule(D, np.arange(len(D)), fit.TIERS["0"] + ("ce_max",), "threshold")
    assert rule["feature"] == "ce_max" and rule["sign"] == -1
    got = fit.fires(rule, D.X, np.arange(len(D)), D.has_hits)
    assert got[D.abs].all() and not got[~D.abs].any()
    # the cut sits at the largest answerable score under the budget: all 470 answerable rows stay
    # clear of it, the lowest answerable score of -0 or more, the `_abs` ones at -10 or less
    assert -rule["thr"] <= D.X["ce_max"][~D.abs].min() + 1e-9
    assert -rule["thr"] >= D.X["ce_max"][D.abs].max() - 1e-9


def from_scores(abs_ce, ans_ce, mode="bm25"):
    """Rows whose only feature is `ce_max` (the gate scores -ce_max, so a LOW ce_max is absent)."""
    rows = []
    for i, ce in enumerate([*abs_ce, *ans_ce]):
        rows.append(
            {
                "id": f"r{i:04d}",
                "dataset": "lme",
                "kind": "q",
                "mode": mode,
                "abs": i < len(abs_ce),
                "has_hits": True,
                "weak0": False,
                "weak_now": False,
                "gold_rank": 1,
                "ce_max": ce,
                "ce_drop": None,
                "d_emb": None,
            }
        )
    return rows


def fired(fit, rows, feats=("ce_max",)):
    D = fit.Data(rows)
    rule = fit.fit_rule(D, np.arange(len(D)), feats, "threshold")
    got = fit.fires(rule, D.X, np.arange(len(D)), D.has_hits)
    return int(got[D.abs].sum()), int(got[~D.abs].sum())


def test_the_cut_costs_no_false_absent_it_does_not_need(fit):
    # scores are -ce. Answerable at 15, 12.2, 12 (+ 497 far below); `_abs` at 20 (x20), 13 (x5),
    # 5 (x5). The budget (2 of 500) would fire 15 and 12.2, but the same 25 `_abs` fire with
    # only the 15 over the cut: 25 fired, 1 false-absent
    rows = from_scores([-20] * 20 + [-13] * 5 + [-5] * 5, [-15, -12.2, -12] + [3.0] * 497)
    assert fired(fit, rows) == (25, 1)


def test_the_budget_allows_exactly_its_false_absents(fit):
    # answerable at 15, 14, 12 and `_abs` at 20 and 13.5: to fire the 13.5 ones the cut must
    # pass 14 and 15, which the budget of 2 of 500 allows; a 3rd would not be allowed
    rows = from_scores([-20] * 20 + [-13.5] * 5, [-15, -14, -12] + [3.0] * 497)
    assert fired(fit, rows) == (25, 2)
    rows = from_scores([-20] * 20 + [-13.5] * 5, [-15, -14, -13.9, -12] + [3.0] * 496)
    assert fired(fit, rows) == (20, 0)  # 3 over 13.5 are too many: only the 20s


def test_finite_sample_reads_the_budget_against_n_plus_one(fit, monkeypatch):
    # A cut that lets k of n questions over it lets the next one over with probability
    # (k+1)/(n+1): the budget of 2 of 500 (floor(2.5) = 2 allowed) is really 3 of 501. On, the
    # 14 and 15 may no longer both sit over the cut, so the 13.5 `_abs` rows stay out.
    rows = from_scores([-20] * 20 + [-13.5] * 5, [-15, -14, -12] + [3.0] * 497)
    assert fired(fit, rows) == (25, 2)
    monkeypatch.setattr(fit, "FINITE_SAMPLE", True)
    assert fired(fit, rows) == (20, 0)


def test_finite_sample_allows_none_in_a_fold_of_470(fit, monkeypatch):
    # 376 training answerable questions (a fold of 470): 0.005 x 376 = 1.88 allows 1 over the cut,
    # a (1+1)/377 = 0.53% held-out rate; on, 0 are allowed (1/377 = 0.27%), whatever the feature
    rows = from_scores([-20] * 20 + [-14.5] * 5, [-15, -14, -12] + [3.0] * 373)
    assert fired(fit, rows) == (25, 1)
    monkeypatch.setattr(fit, "FINITE_SAMPLE", True)
    assert fired(fit, rows) == (20, 0)


def test_empty_answerable_questions_use_the_budget(fit):
    rows = from_scores([-20] * 20 + [-13.5] * 5, [-15, -14, -12] + [3.0] * 497)
    rows[40]["has_hits"] = False  # an answerable question with no hit is a false-absent already
    # budget 2 - 1 empty = 1: the 13.5s would need the cut under 14 and 15 (2 false-absents), so
    # they stay out and the cut sits over the 15: the one false-absent is the empty question
    assert fired(fit, rows) == (20, 1)


def test_without_counting_empty_the_budget_is_the_gates_own(fit):
    rows = from_scores([-20] * 20 + [-13.5] * 5, [-15, -14, -12] + [3.0] * 497)
    rows[40]["has_hits"] = False
    D = fit.Data(rows)
    rule = fit.fit_rule(D, np.arange(len(D)), ("ce_max",), "threshold", count_empty=False)
    got = fit.fires(rule, D.X, np.arange(len(D)), D.has_hits)
    # the 2 the gate adds (15 and 14) and the empty one; all 25 `_abs` rows fire
    assert int(got[D.abs].sum()) == 25 and int(got[~D.abs].sum()) == 3


def test_a_fold_never_sees_its_own_rows(fit, monkeypatch):
    D = fit.Data(make_rows(n_abs=20, n_ans=100))
    seen = []
    real = fit.fit_rule

    def spy(D_, train, feats, variant, *, fixed=None, count_empty=True):
        seen.append(set(train.tolist()))
        return real(D_, train, feats, variant, fixed=fixed, count_empty=count_empty)

    monkeypatch.setattr(fit, "fit_rule", spy)
    fit.cv(D, ("ce_max",), "threshold", seeds=2)
    assert len(seen) == 2 * fit.FOLDS
    for seed in range(2):
        tests = []
        for k in range(fit.FOLDS):
            fold = fit.folds(D.abs, seed)
            test = set(np.flatnonzero(fold == k).tolist())
            assert not test & seen[seed * fit.FOLDS + k]  # the training rows exclude the fold
            assert test | seen[seed * fit.FOLDS + k] == set(range(len(D)))
            tests.append(test)
        assert sum(len(t) for t in tests) == len(D) and set().union(*tests) == set(range(len(D)))
    fold = fit.folds(D.abs, 0)  # stratified: 4 `_abs` rows in each of the 5 folds
    assert [int(D.abs[fold == k].sum()) for k in range(fit.FOLDS)] == [4] * 5


def test_held_out_labels_never_reach_the_fit(fit):
    """Flip the label of each row in turn after the fit: the rule of its own training fold is
    the same, so the held-out verdict does not depend on it."""
    D = fit.Data(make_rows(n_abs=20, n_ans=100, overlap=1))
    fold = fit.folds(D.abs, 3)
    test, train = np.flatnonzero(fold == 0), np.flatnonzero(fold != 0)
    base = fit.fit_rule(D, train, ("ce_max", "top_cover"), "threshold")
    D.abs[test] = ~D.abs[test]
    assert fit.fit_rule(D, train, ("ce_max", "top_cover"), "threshold") == base


def test_a_fixed_seed_gives_fixed_intervals(fit):
    rows = make_rows(n_abs=20, n_ans=120, overlap=1)
    a = fit.run_mode(fit.dev(rows, "bm25"), None, seeds=2, boot=300)
    b = fit.run_mode(fit.dev(list(reversed(rows)), "bm25"), None, seeds=2, boot=300)
    for tier in a["tiers"]:
        for v in fit.VARIANTS:
            assert a["tiers"][tier][v]["metrics"] == b["tiers"][tier][v]["metrics"]
    m = a["tiers"]["0"]["threshold"]["metrics"]["abs_absent"]
    assert m[1] <= m[0] <= m[2] and m[1] >= 0.0 and m[2] <= 1.0
    other = fit.draws(20, 120, 300, seed=1)
    assert not np.array_equal(other[0], a["d"][0]) and np.array_equal(
        fit.draws(20, 120, 300)[0], a["d"][0]
    )


def test_the_logistic_finds_the_informative_features(fit):
    D = fit.Data(make_rows(overlap=1, noise=("top_cover", "top_score", "gap_idf_share")))
    rule = fit.fit_rule(D, np.arange(len(D)), fit.TIERS["0+1+2"], "logistic")
    assert rule["features"][0] == "ce_max" and len(rule["features"]) <= fit.MAX_FEATURES
    got = fit.fires(rule, D.X, np.arange(len(D)), D.has_hits)
    assert got[D.abs].mean() > 0.9 and got[~D.abs].sum() <= 2


def test_a_tier_without_the_embedder_is_left_out(fit):
    out = fit.run_mode(fit.dev(make_rows(n_abs=10, n_ans=100), "bm25"), None, seeds=1, boot=50)
    assert set(out["tiers"]) == {"0", "0+2"}  # no d_emb anywhere: no tier 1 row


def test_probes_are_scored_by_text(fit):
    rows = make_rows(n_abs=10, n_ans=100)
    pr = [
        {
            **rows[0],
            "id": f"x#p{i}",
            "kind": "probe",
            "abs": None,
            "q": f"probe {i % 4}",
            "probe_kind": "off" if i % 4 < 2 else "pers",
            "ce_max": -11.0 if i % 3 else 3.0,
        }
        for i in range(24)
    ]
    P = fit.Data(pr)
    D = fit.dev(rows, "bm25")
    rule = fit.fit_rule(D, np.arange(len(D)), ("ce_max",), "threshold")
    m = fit.probe_metrics(rule, P, boot=100)
    assert set(m) == {"all", "off", "pers"} and 0.0 <= m["all"]["absent"][0] <= 1.0
    assert m["all"]["flagged"][0] >= m["all"]["absent"][0]


def test_a_frozen_gate_scores_other_rows_the_same_way(fit, tmp_path):
    D = fit.dev(make_rows(n_abs=20, n_ans=100), "bm25")
    rule = fit.fit_rule(D, np.arange(len(D)), ("ce_max",), "threshold")
    path = tmp_path / "t.json"
    path.write_text(
        json.dumps(
            {"bm25": {"0+1+2": {"threshold": rule, "logistic": None, "choice": "threshold"}}}
        ),
        encoding="utf-8",
    )
    back = json.loads(path.read_text("utf-8"))["bm25"]["0+1+2"]["threshold"]
    other = make_rows(n_abs=15, n_ans=60, seed=5)
    for r in other:
        r["gold"] = r["gold_rank"] is not None
    got = fit.score_frozen(other, back, "bm25")
    assert got["n_abs"] == 15 and got["abs_absent"][0] == 1.0
    assert got["false_absent"][0] == 0.0 and got["r_delta"][0] == 0.0


def test_the_report_has_the_lists_and_the_caveat(fit):
    rows = make_rows(n_abs=10, n_ans=100)
    study = {
        "bm25": {
            sc: fit.run_mode(
                fit.dev(rows, "bm25"), None, seeds=1, boot=100, count_empty=sc == "total"
            )
            for sc in fit.SCOPES
        }
    }
    md = fit.report(study)
    assert "30 `_abs` questions" in md and "previous" in md and "monday" in md
    assert "| 0+1+2+3 | local 2B model | not run" in md and "pending" in md
    assert not re.search(r"\bD:[\\/]|[\w.+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}", md)
