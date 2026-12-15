"""R61 T4 fast gate: on the DEV split of the contradiction fixture, every (rule kind, form) cell
that scripts/bench_contra.py pre-registered as go (GO_DEV) still meets the section 5 bar:
precision >= 0.90, Wilson 95% lower bound >= 0.80, hard-negative false-flag rate <= 2%. The test
split is never read here; its numbers are in docs/benchmarks/contra.md."""

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "bench_contra.py"


@pytest.fixture(scope="module")
def bench():
    spec = importlib.util.spec_from_file_location("bench_contra", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bench_contra"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def dev(bench):
    cs, _, n = bench.evaluate("dev")
    return {(c["kind"], c["form"]): c for c in cs}, n


def test_split_is_stable(bench):
    dev_ids = {r["id"] for r in bench.load("dev")}
    test_ids = {r["id"] for r in bench.load("test")}
    assert not dev_ids & test_ids and len(dev_ids) > 1000 and len(test_ids) > 1000
    assert all(bench.split_of(i) == "dev" for i in list(dev_ids)[:50])


def test_fresh_set_is_frozen(bench):
    """The held-out file is read once, at the end (R61 F1): its bytes never change."""
    import hashlib

    assert hashlib.sha256(bench.FRESH.read_bytes()).hexdigest() == bench.FRESH_SHA256


def test_forms_have_enough_test_pairs(bench):
    test = bench.load("test")
    for form in bench.FORMS:
        assert sum(1 for r in test if r["form"] == form) >= 150


def test_go_cells_hold_the_bar(bench, dev):
    cells, _ = dev
    bad = []
    for key in sorted(bench.GO_DEV):
        c = cells[key]
        if not (
            c["flagged"]
            and c["precision"] >= bench.BAR_P
            and c["wilson"] >= bench.BAR_LB
            and c["hard_rate"] <= bench.BAR_HN
        ):
            bad.append((key, c["flagged"], c["precision"], c["wilson"], c["hard_rate"]))
    assert not bad, bad


def test_no_new_false_flags_on_hard_negatives(bench, dev):
    """Over every form, a rule kind in GO_DEV flags no hard negative of its own kind."""
    cells, _ = dev
    assert all(cells[k]["hard_fp"] == 0 for k in bench.GO_DEV)
