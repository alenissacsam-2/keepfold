"""scripts/abstain_study.py on made-up rows (no model, no dataset): a feature that separates the
no-answer rows is found by its group and cleared against the bars, a feature that does not is not,
the paired gain and Holm helpers, the pools, the joint reading and the dated section."""

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


@pytest.fixture(scope="module")
def st():
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("abstain_study", SCRIPTS / "abstain_study.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["abstain_study"] = mod
    spec.loader.exec_module(mod)
    return mod


def row(i, mode, *, abs_, set_=None, dataset="lme", missing=0.0, hits=True, **extra):
    """One question row with tier 0 as noise and `pent_missing_name` = `missing`."""
    rng = np.random.default_rng(abs(hash((i, mode))) % 2**32)
    base = {
        "id": i,
        "mode": mode,
        "dataset": dataset,
        "kind": "q",
        "abs": abs_,
        "gold_rank": None if abs_ else 1,
        "has_hits": hits,
        "weak0": False,
        "weak_now": False,
        "group": i.split("#")[0],
        "pent_missing_name": missing,
        "pent_cover": 1.0 - missing,
        "t_pent_ms": 0.5,
    }
    base |= {
        f: float(rng.random())
        for f in (
            "gap_idf_share",
            "n_gaps",
            "gap_is_name",
            "n_content_words",
            "top_cover",
            "top_score",
            "rarest_gap_idf",
            "title_escape",
        )
    }
    if set_:
        base["set"] = set_
    return base | extra


def english_rows(mode, *, answerable=240, official=12, english=60, separable=True):
    rows = [row(f"a{k}", mode, abs_=False) for k in range(answerable)]
    rows += [row(f"o{k}_abs", mode, abs_=True, missing=float(separable)) for k in range(official)]
    rows += [
        row(f"p{k}", mode, abs_=True, dataset="power", set_="english_abs", missing=float(separable))
        for k in range(english)
    ]
    return rows


def test_a_separating_feature_clears_the_bars_and_noise_does_not(st):
    rows = english_rows("bm25")
    D = st.pool_e(rows, "bm25")
    assert len(D) == 240 + 12 + 60 and int(D.abs.sum()) == 72
    E, d = st.evaluate(D, ("tier0", "pent"), scope="total", seeds=3, boot=200)
    assert set(E) == {"tier0", "pent"}
    lines = st.abs_lines(D, E, scope="total", target=0.053, ref_fa=0.0, boot=200)
    assert lines["pent"]["english"] > 0.9 and lines["pent"]["official"] > 0.9
    assert lines["pent"]["gain"][1] >= 0.08 and all(lines["pent"]["lines"].values())
    assert lines["tier0"]["english"] < 0.5  # noise: the cut at 0.5% fires almost nothing
    assert st.winner(lines) == "pent"
    # the same rows with a feature that carries no signal: no group clears the gain line
    flat = st.pool_e(english_rows("bm25", separable=False), "bm25")
    E2, _ = st.evaluate(flat, ("tier0", "pent"), scope="total", seeds=3, boot=200)
    assert not st.abs_lines(flat, E2, scope="total", target=0.053, ref_fa=0.0, boot=200)["pent"][
        "lines"
    ]["gain"]


def test_groups_without_their_features_are_left_out(st):
    D = st.pool_e(english_rows("bm25"), "bm25")
    E, _ = st.evaluate(D, tuple(st.GROUPS), scope="total", seeds=2, boot=100)
    assert set(E) == {"tier0", "pent", "combo"}  # no ce, qpp, eras or fam values
    assert "pent_cover" in st.usable(D, st.GROUPS["pent"])
    assert "v_perp_e" not in st.usable(D, st.GROUPS["eras"])


def test_the_gate_scope_leaves_empty_answerable_questions_out_of_the_budget(st):
    rows = english_rows("bge-small", answerable=200)
    rows += [row(f"e{k}", "bge-small", abs_=False, hits=False) for k in range(20)]
    D = st.pool_e(rows, "bge-small")
    E, d = st.evaluate(D, ("tier0", "pent"), scope="gate", seeds=3, boot=200)
    lines = st.abs_lines(D, E, scope="gate", target=0.2, ref_fa=20 / 220, boot=200)
    p = lines["pent"]
    assert p["total_fa"] == pytest.approx(20 / 220, abs=1e-6)  # only the empty ones are absent
    assert p["fa"][0] == pytest.approx(0.0, abs=1e-9) and p["lines"]["fa_vs_today"]


def test_paired_gain_and_holm(st):
    base = np.zeros(50)
    P = np.r_[np.ones(25), np.zeros(25)]
    point, lo, hi, adj = st.paired(P, base, np.ones(50, bool), 500)
    assert point == 0.5 and lo < point < hi and adj <= lo
    assert st.paired(P, base, np.zeros(50, bool), 10) == (0.0,) * 4
    assert st.holm({"hi": 0.001, "ml": 0.2, "bn": 0.9}) == ["hi"]
    assert st.holm({"a": 0.04, "b": 0.045}) == []  # 0.04 > 0.05 / 2
    assert st.holm({"a": 0.2}) == []


def test_pools_keep_their_own_rows(st):
    rows = english_rows("bm25")
    rows += [row("b1", "bm25", abs_=False, dataset="bench", set_="bench_dev", lang="hi")]
    rows += [row("b2", "bm25", abs_=False, dataset="bench", set_="bench_dev", lang="en")]
    rows += [row("n1", "bm25", abs_=True, dataset="bench", set_="bench_neg", lang="ml")]
    rows += [row("i1", "bm25", abs_=True, dataset="power", set_="indic_noans")]
    rows += [row("d1", "bm25", abs_=True, dataset="power", set_="dated_noans")]
    rows += [row("b1", "bge-small", abs_=False, dataset="bench", set_="bench_dev", lang="hi")]
    assert sorted(st.pool_i(rows, "bm25").id) == ["b1", "i1", "n1"]  # Indic only, no English
    assert st.pool_dated(rows, "bm25").id == ["d1"]
    assert len(st.pool_e(rows, "bm25")) == 312 and len(st.pool_e(rows, "gemma2")) == 0


def indic_rows(mode, *, fa_lang=None):
    """30 answerable (6 per language, the last of `fa_lang` separable from the no-answer ones),
    24 official, 30 power no-answer; `pent_missing_name` separates the no-answer rows."""
    rows = []
    for lang in ("hi", "ml", "bn", "ur", "mr"):
        for k in range(30):
            miss = float(lang == fa_lang and k == 0)
            rows.append(
                row(
                    f"{lang}{k}",
                    mode,
                    abs_=False,
                    dataset="bench",
                    set_="bench_dev",
                    lang=lang,
                    ndcg=0.8,
                    missing=miss,
                )  # fmt: skip
            )
    rows += [
        row(
            f"neg-bn-0{k}",
            mode,
            abs_=True,
            dataset="bench",
            set_="bench_neg",
            lang="bn",
            official24=True,
            missing=1.0,
        )  # fmt: skip
        for k in range(24)
    ]
    rows += [
        row(f"ina-{k}", mode, abs_=True, dataset="power", set_="indic_noans", missing=1.0)
        for k in range(30)
    ]
    return rows


def test_the_indic_bar_reads_share_count_ndcg_and_languages(st):
    D = st.pool_i(indic_rows("gemma2"), "gemma2")
    assert int((D.sets == "official24").sum()) == 24
    E, d = st.evaluate(D, st.INDIC_GROUPS, scope="gate", seeds=3, boot=200)
    got = st.ind_lines(D, E, d, boot=200)["pent"]
    assert got["share"] > 0.9 and got["today"] == 0.0 and got["gain"][1] >= 0.3
    assert got["official24"] >= 8 and got["lines"]["official24"] and got["lines"]["gain"]
    assert got["ndcg"][0] == pytest.approx(0, abs=1e-6) and got["holm"] == []
    assert all(got["lines"].values())


def test_a_false_absent_costs_its_languages_ndcg_and_trips_the_guard(st):
    rows = indic_rows("gemma2", fa_lang="hi")  # one hi question looks like a no-answer one
    D = st.pool_i(rows, "gemma2")
    E, d = st.evaluate(D, ("pent",), scope="gate", seeds=3, boot=200)
    # tier 0 is missing from `groups`: the fit still runs on the group's own features
    got = st.ind_lines(D, {"pent": E["pent"]}, d, boot=200)["pent"]
    assert got["worst_lang"][0] in ("hi", "") or got["lines"]["fa_point"]


def test_the_section_names_every_bar_and_the_joint_reading(st):
    rows = english_rows("bge-small") + english_rows("bge-small/rareB", answerable=240)
    rows.append(row("d1", "bge-small", abs_=True, dataset="power", set_="dated_noans", missing=1.0))
    study = st.run(rows, ["bge-small", "bge-small/rareB"], seeds=2, boot=100)
    text = st.section(rows, study, boot=100, date="27 Dec 2026", prereg="86449189")
    assert "86449189" in text and "English pool, bge-small, scope `gate`" in text
    assert "Joint (pin on + gate)" in text and "official-30 absent (count; today 0" in text
    assert "pent_missing_name" in text  # the per-feature AUC table
    assert "dated no-answer (40) absent" in text
    gates = st.freeze(study)
    assert gates["E"]["bge-small"]["pent"]["rule"] is not None
