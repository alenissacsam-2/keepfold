"""scripts/bench_e1.py: the split-conformal quantile, the Holm rule, the arms it builds from the
calibration rows, and the training picks."""

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "bench_e1.py"


@pytest.fixture(scope="module")
def b():
    spec = importlib.util.spec_from_file_location("bench_e1", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bench_e1"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_quantile_is_the_conformal_order_statistic(b):
    s = [0.9, 0.5, 0.7, 0.6, 0.8, 0.4, 0.3, 0.2, 0.95]  # n = 9
    assert b.quantile(s, 0.2) == 0.3  # floor(0.2 x 10) = 2nd smallest
    assert b.quantile(s, 0.5) == 0.6  # 5th
    assert b.quantile(s, 0.05) < min(s)  # floor(0.5) = 0: covers every score


def test_holm_needs_every_p_under_its_step(b):
    assert b.holm_all_reject([0.001, 0.02, 0.04])  # 0.05/3, 0.05/2, 0.05
    assert not b.holm_all_reject([0.001, 0.03, 0.04])  # 0.03 >= 0.025
    assert b.holm_all_reject([])


def test_conformal_arms_cover_the_answering_pages(b):
    rows = [{"q": f"q{i}", "cos": 0.5 + i / 1000, "cover": 0.1 + i / 1000} for i in range(400)]
    arms = b.conformal_arms(rows, hand_low=0.56, hand_cover=0.5)
    assert len(arms) == len(b.ALPHAS) * len(b.VARIANTS)
    a = arms["F1(0.10)"]
    assert sum(r["cos"] >= a["floor"] for r in rows) >= 0.9 * len(rows)
    assert a["low"] == min(0.56, a["floor"]) and a["cover"] == 0.5
    f2 = arms["F2c(0.10)"]  # one cosine per question here: the gate and the page quantile agree
    assert f2["floor"] == a["floor"] and 0.1 <= f2["cover"] < 0.5


def test_the_pick_keeps_the_training_false_present(b):
    t = {
        "A": {"R@5": 0.5, "nDCG@10": 0.5, "false_present": 1},
        "F1(0.05)": {"R@5": 0.6, "nDCG@10": 0.5, "false_present": 2},
        "F2(0.30)": {"R@5": 0.55, "nDCG@10": 0.5, "false_present": 1},
        "F1(0.30)": {"R@5": 0.55, "nDCG@10": 0.5, "false_present": 1},
    }
    assert b.pick("conformal", t, True) == "F1(0.30)"  # a tie: the larger alpha, then F1
    assert b.pick("conformal", {"A": t["A"], "F1(0.05)": t["F1(0.05)"]}, True) is None
    h = {
        "A": t["A"],
        "H(0.25)": {"R@5": 0, "nDCG@10": 0.6, "false_present": 0},
        "H(0.75)": {"R@5": 0, "nDCG@10": 0.6, "false_present": 0},
    }
    assert b.pick("heat", h, False) == "H(0.25)"  # a tie: equally near 0.5, the first
