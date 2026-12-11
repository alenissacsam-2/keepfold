"""scripts/bench_cover.py (S12) on a made-up vault: the count cover is `semantic._cover` as it is,
the IDF cover weighs a term by its rarity, a variant patches `semantic` and puts it back, the
backfill fills only an empty hybrid, and the split is a fixed partition."""

import importlib.util
import sys
from pathlib import Path

import pytest
from conftest import FakeEmbed, note

from keepfold import semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "bench_cover.py"
pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture(scope="module")
def b():
    spec = importlib.util.spec_from_file_location("bench_cover", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bench_cover"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def idx(tmp_path):
    root = tmp_path / "vault"
    (root / "notes").mkdir(parents=True)
    note(root, "notes/trip.md", "title: Trip\n", "# Trip\n\nGraduation gift for my brother.")
    note(root, "notes/work.md", "title: Work\n", "# Work\n\nA gift card for the office party.")
    note(root, "notes/food.md", "title: Food\n", "# Food\n\nA party with pasta, a gift basket.")
    v = Vault(root)
    return Index(v, Catalog.load(v))


Q = "graduation gift brother party"


def test_count_cover_is_the_semantic_cover(b, idx):
    assert b.count_cover(idx, Q) == semantic._cover(idx, Q)
    assert b.count_cover(idx, Q, True) == semantic._cover(idx, Q, True)


def test_idf_cover_weighs_a_rare_word_above_a_common_one(b, idx):
    count, idf = b.count_cover(idx, Q), b.idf_cover(idx, Q)
    assert count["trip"] == 0.75 and count["work"] == 0.5  # 3 and 2 of 4 terms
    assert idf["trip"] > 0.75  # graduation and brother are in 1 page, gift in all 3
    assert idf["work"] < 0.5  # gift and party, the two common words
    assert max(idf.values()) <= 1.0 + 1e-9


def test_a_word_no_page_holds_lowers_every_idf_cover(b, idx):
    assert b.idf_cover(idx, Q + " zeppelin")["trip"] < b.idf_cover(idx, Q)["trip"]


def test_variant_patches_and_restores(b):
    old = semantic._cover, semantic.MIN_KW_COVER, semantic._rank
    with b.variant("B40"):
        assert semantic._cover is b.idf_cover and semantic.MIN_KW_COVER == 0.4
    with b.variant("A"):
        assert semantic._cover is b.count_cover and semantic.MIN_KW_COVER == old[1]
    with b.variant("D60"):
        assert semantic._cover is b.idf_cover and semantic._rank is not old[2]
    assert (semantic._cover, semantic.MIN_KW_COVER, semantic._rank) == old


def test_backfill_fills_only_an_empty_hybrid(b, idx):
    embed = FakeEmbed()
    # no cosine (the fake's is 0), 1 of 4 terms is under the floor: empty today
    q = "brother zeppelin quartz walrus"
    with b.variant("A"):
        assert semantic.recall(idx, q, embed, 10, hops=0) == []
    with b.variant("C"):
        assert [h["id"] for h in semantic.recall(idx, q, embed, 10, hops=0)] == ["trip"]
    # a hybrid with a hit is not touched
    with b.variant("A"):
        want = semantic.recall(idx, "graduation gift", embed, 10, hops=0)
    with b.variant("C"):
        assert semantic.recall(idx, "graduation gift", embed, 10, hops=0) == want


def test_the_split_is_a_fixed_partition(b):
    ids = [f"q{n}" for n in range(200)]
    held = [i for i in ids if b.held_out(i)]
    assert 70 < len(held) < 130
    assert held == [i for i in ids if b.held_out(i)]
    assert b.held_out("e47becba") == b.held_out("e47becba")


def test_bootstrap_ci_brackets_the_mean_and_pairs(b):
    rows = [{"id": f"q{n}", "kind": "q", "v": n % 2} for n in range(40)]
    boot = b.Boot([r["id"] for r in rows])
    m, lo, hi = boot.ci(rows, lambda r: r["v"])
    assert m == 0.5 and lo < 0.5 < hi
    assert boot.diff(rows, lambda r: r["v"], lambda r: r["v"]) == (0.0, 0.0, 0.0)
