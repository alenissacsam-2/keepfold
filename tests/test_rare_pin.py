"""E-RARE: the rare query term (keyword_arm.rare_terms) and arms B and C of semantic.RARE_ARM
(docs/benchmarks/prereg/E-RARE.md). A page that holds a rare term of the query passes the cosine
floor's cover rule, when it also holds another content term or the query is short; with the flag
off nothing moves."""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
from conftest import note

from keepfold import semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.semantic import keyword_arm, rank
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

WORDS = "alpha beta gamma delta".split()
FILLER = "alpha " * 10


def embed(texts):
    """One axis per WORDS word and a ninth for every other word: a page of `alpha`s and a query
    of other words are nearly orthogonal (a cosine under the floor)."""
    out = np.zeros((len(texts), 5), dtype=np.float32)
    for k, t in enumerate(texts):
        for w in t.lower().split():
            out[k, WORDS.index(w) if w in WORDS else 4] += 1
    return out


@pytest.fixture
def idx(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    root.mkdir()
    pages = {
        "inv": "Receipt INV-2231 " + FILLER,  # the code id, long query: cover 2 of 5 terms
        "zeph": "Zephyrine " + FILLER,  # a lone rare word and nothing else of the query
        "both": "Orchard shipment Zephyrine " + FILLER,  # a rare word and two other terms
    }
    for i in range(12):  # common words: orchard, shipment, amount, order each in several pages
        pages[f"c{i}"] = f"amount order {'orchard' if i % 2 else 'shipment'} " + FILLER
    for name, body in pages.items():
        note(root, f"notes/{name}.md", f"title: {name}\n", f"# {name}\n\n{body}")
    monkeypatch.setitem(semantic.FUSION, semantic.MODEL, semantic.fusion()._replace(floor=0.5))
    v = Vault(root)
    return Index(v, Catalog.load(v))


def ids(idx, q, arm, **kw):
    kw = {"limit": 20, "hops": 0} | kw
    old, rank.RARE_ARM = rank.RARE_ARM, arm
    try:
        return [h["id"] for h in semantic.recall(idx, q, embed, **kw)]
    finally:
        rank.RARE_ARM = old


def page(idx, name):
    return next(i for i in idx._notes if i.endswith(f"/{name}") or i == name)


LONG_CODE = "what was the amount on INV-2231 for the orchard shipment"


def test_a_code_id_under_the_floor_is_a_hit_with_the_flag(idx):
    inv = page(idx, "inv")
    assert inv not in ids(
        idx, LONG_CODE, "off"
    )  # 2 of 5 terms: under MIN_KW_COVER, under the floor
    assert inv in ids(idx, LONG_CODE, "B")
    assert inv in ids(idx, LONG_CODE, "C")


def test_a_short_query_of_the_code_alone_is_a_hit(idx):
    assert page(idx, "inv") in ids(idx, "INV-2231", "B")  # at most 2 content terms: no other needed


def test_a_lone_rare_word_on_a_long_query_does_not_pass(idx):
    q = "what was the amount for Zephyrine in the orchard shipment order"
    zeph, both = page(idx, "zeph"), page(idx, "both")
    got = ids(idx, q, "B")
    assert zeph not in got  # no other content term: not pinned
    assert both in got  # the rare word and two more terms: pinned
    assert zeph not in ids(idx, q, "C")


def test_a_query_with_no_rare_term_is_the_same_in_every_arm(idx):
    assert rank.RARE_ARM == "off"
    for q in ("alpha beta", "amount order", "what was the amount for the orchard shipment"):
        assert keyword_arm.rare_terms(idx, q) == []
        assert ids(idx, q, "off") == ids(idx, q, "B") == ids(idx, q, "C")


def test_the_rare_rule_is_deterministic(idx):
    got = keyword_arm.rare_terms(idx, LONG_CODE)
    assert got == ["2231"] and got == keyword_arm.rare_terms(idx, LONG_CODE)
    assert keyword_arm.rare_pages(idx, LONG_CODE, "", 0.5) == keyword_arm.rare_pages(
        idx, LONG_CODE, "", 0.5
    )
    # a rare term needs 4 letters or a digit, df 1 to the cut, and is no stopword
    assert keyword_arm.rare_terms(idx, "inv") == []  # 3 letters, no digit
    assert keyword_arm.rare_terms(idx, "amount order") == []  # df 12 each
    assert keyword_arm.rare_terms(idx, "nonexistentword") == []  # df 0
    assert keyword_arm.rare_df_cut(idx) == keyword_arm.RARE_DF_FLOOR  # a rare vault: the floor


def test_a_token_in_many_pages_is_not_rare(idx):
    assert "orchard" not in keyword_arm.rare_terms(idx, "orchard zephyrine")  # df 7 > cut 5
    assert keyword_arm.rare_terms(idx, "orchard zephyrine") == ["zephyrine"]  # df 2


def test_arm_c_gives_the_best_pinned_page_a_place_in_the_top(idx):
    inv = page(idx, "inv")
    q = LONG_CODE
    got = ids(idx, q, "B", limit=2)
    assert inv not in got or got.index(inv) < 2
    assert inv in ids(idx, q, "C", limit=2)  # the reserved place
    assert len(ids(idx, q, "C", limit=2)) == 2


def test_the_reserve_changes_only_a_page_outside_the_top():
    score = {"a": 0.9, "b": 0.8, "c": 0.7, "d": 0.1}
    rank._reserve_rare({"d": 1.0}, score, 3)
    assert 0.7 < score["d"] < 0.8 and score["c"] == 0.7  # d takes the third place, c drops out
    inside = {"a": 0.9, "b": 0.8, "c": 0.7}
    rank._reserve_rare({"a": 1.0}, inside, 3)
    assert inside == {"a": 0.9, "b": 0.8, "c": 0.7}
    ties = {"a": 0.5, "b": 0.5, "c": 0.5, "d": 0.1}
    rank._reserve_rare({"d": 1.0}, ties, 2)
    assert sorted(ties, key=lambda i: (-ties[i], i))[:2].count("d") == 1


def test_without_a_cosine_every_arm_is_the_keyword_rank(idx):
    for q in (LONG_CODE, "INV-2231"):
        old = rank.RARE_ARM
        try:
            got = {}
            for arm in ("off", "B", "C"):
                rank.RARE_ARM = arm
                got[arm] = semantic.recall(idx, q, None, limit=5, hops=0)
        finally:
            rank.RARE_ARM = old
        assert got["off"] == got["B"] == got["C"]


# ---- the bench fixture: only a query with a rare term can move --------------------------------

ROOT = Path(__file__).resolve().parent.parent
SLICE = ROOT / "docs" / "benchmarks" / "prereg" / "E-RARE-slice.json"


def _bench():
    spec = importlib.util.spec_from_file_location(
        "bench_search", ROOT / "scripts" / "bench_search.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.slow
def test_a_rank_dump_changes_only_for_queries_with_a_rare_term(tmp_path):
    """The fake embedder's rank over the bench fixture, arm B against off: every question whose
    list moves holds a rare term (the pre-registered slice)."""
    b = _bench()
    idx = b.make_vault(tmp_path / "vault", b.load("docs.jsonl"))
    tagged = set(json.loads(SLICE.read_text("utf-8"))["tagged"]["questions"])
    moved = []
    for q in b.load("questions.jsonl")[::6]:  # every 6th: 116 questions
        runs = []
        for arm in ("off", "B"):
            old, rank.RARE_ARM = rank.RARE_ARM, arm
            try:
                with b.patched("fake-hash", None):
                    runs.append(
                        [
                            (h["id"], h["score"])
                            for h in semantic._rank(
                                idx, q["q"], b.fake_embed, 50, 1, "weighted", False, near=True
                            )
                        ]
                    )
            finally:
                rank.RARE_ARM = old
        if runs[0] != runs[1]:
            moved.append(q["id"])
    assert set(moved) <= tagged, sorted(set(moved) - tagged)


def test_rare_pages_the_filters_drop_take_no_slot(tmp_path):
    """The rare term's RARE_PER_TERM slots go to pages the query's filters leave."""
    root = tmp_path / "vault"
    root.mkdir()
    for i in range(keyword_arm.RARE_PER_TERM):  # these rank first by BM25, and are refused
        note(root, f"notes/old{i}.md", f"title: old{i}\n", "# o\n\n" + "INV-2231 " * 4 + FILLER)
    note(root, "notes/new.md", "title: new\n", "# n\n\nINV-2231 " + FILLER)
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    assert "new" not in keyword_arm.rare_pages(idx, "INV-2231", "", 0.5)  # without a filter
    got = keyword_arm.rare_pages(idx, "INV-2231", "", 0.5, lambda i: not i.startswith("old"))
    assert set(got) == {"new"}
