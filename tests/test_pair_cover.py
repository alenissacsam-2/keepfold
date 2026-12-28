"""E-S18: `semantic.rank.PAIR_ARM` (docs/benchmarks/prereg/E-S18.md). The two facts of a multi-hop
question each hold only some of its terms, so under the cosine floor neither passes the cover rule;
two keyword pages that jointly hold MIN_KW_COVER of the terms both pass it with the flag. With the
flag off nothing moves."""

import numpy as np
import pytest
from conftest import note

from keepfold import semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.semantic import keyword_arm, rank
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

WORDS = "alpha beta".split()
FILLER = "alpha " * 40
# 6 terms: a holds cousin and settled, b holds post and office (2 of 6 each, under MIN_KW_COVER);
# together 4 of 6. Both name Fenwick Bay, the bridge. d1 and d2 hold 2 terms each and share no name.
Q = "post office cousin settled harbour zebra"
PAGES = {
    "a": "My cousin settled in Fenwick Bay. ",
    "b": "The post office in Fenwick Bay moved to Rookfield Lane. ",
    "d1": "Mallory said the post office was closed. ",
    "d2": "Her cousin settled down quickly. ",
}


def embed(texts):
    """An axis per WORDS word and a third for every other word: the filler and a query of other
    words are orthogonal (a cosine under the floor)."""
    out = np.zeros((len(texts), 3), dtype=np.float32)
    for k, t in enumerate(texts):
        for w in t.lower().split():
            out[k, WORDS.index(w) if w in WORDS else 2] += 1
    return out


def make(tmp_path, monkeypatch, names):
    root = tmp_path / "vault"
    root.mkdir()
    for name in names:
        note(root, f"notes/{name}.md", f"title: {name}\n", f"# {name}\n\n{PAGES[name]}{FILLER}")
    for i in range(8):
        note(root, f"notes/g{i}.md", f"title: g{i}\n", f"# g{i}\n\nGadget {i} cables. {FILLER}")
    monkeypatch.setitem(semantic.FUSION, semantic.MODEL, semantic.fusion()._replace(floor=0.5))
    v = Vault(root)
    return Index(v, Catalog.load(v))


@pytest.fixture
def idx(tmp_path, monkeypatch):
    return make(tmp_path, monkeypatch, ["a", "b"])


def hits(idx, arm, q=Q, lift=False, top=4, emb=embed):
    old = rank.PAIR_ARM, rank.PAIR_LIFT, rank.PAIR_TOP
    rank.PAIR_ARM, rank.PAIR_LIFT, rank.PAIR_TOP = arm, lift, top
    try:
        return {h["id"].rsplit("/", 1)[-1]: h for h in semantic.recall(idx, q, emb, 20, 0)}
    finally:
        rank.PAIR_ARM, rank.PAIR_LIFT, rank.PAIR_TOP = old


def test_the_flags_default_to_the_entity_arm():
    assert (rank.PAIR_ARM, rank.PAIR_TOP, rank.PAIR_LIFT) == ("entity", 4, False)


def test_each_fact_alone_is_under_the_cover_rule(idx):
    got = hits(idx, "off")
    assert "a" not in got and "b" not in got


@pytest.mark.parametrize("arm", ["top", "entity"])
def test_a_pair_that_covers_the_query_passes(idx, arm):
    got = hits(idx, arm)
    assert {"a", "b"} <= got.keys()
    assert got["a"]["match"] == got["b"]["match"] == "keyword"


def test_the_entity_arm_wants_a_shared_name(tmp_path, monkeypatch):
    idx = make(tmp_path, monkeypatch, ["d1", "d2"])
    assert hits(idx, "off").keys().isdisjoint({"d1", "d2"})
    assert {"d1", "d2"} <= hits(idx, "top").keys()  # the top pages of the keyword arm
    assert hits(idx, "entity").keys().isdisjoint({"d1", "d2"})  # no name in common


def test_the_top_arm_reads_only_the_best_pages(tmp_path, monkeypatch):
    idx = make(tmp_path, monkeypatch, ["d1", "d2"])
    assert hits(idx, "top", top=1).keys().isdisjoint({"d1", "d2"})  # one page has no partner


def test_the_lift_ranks_the_pair_with_the_pages_that_reach_the_floor(idx):
    plain, lifted = hits(idx, "top"), hits(idx, "top", lift=True)
    assert plain["a"]["score"] <= 0.3  # w_kw x a keyword score of at most 1
    assert lifted["a"]["score"] >= 0.7 * 0.5  # w_cos x the floor, and the keyword share


def test_a_query_one_page_covers_is_the_same_in_every_arm(idx):
    q = "post office Fenwick"  # b holds all 3 terms, a only the third: no pair
    base = hits(idx, "off", q)
    assert "b" in base and "a" not in base
    for arm in ("top", "entity"):
        assert hits(idx, arm, q).keys() == base.keys()


def test_a_page_the_other_holds_no_term_beyond_is_no_pair(idx):
    best = [i for i in idx._notes if i in ("a", "b")]
    assert keyword_arm.pair_pages(idx, "post office Fenwick", best, 0.5) == set()


def test_without_a_cosine_every_arm_is_the_keyword_rank(idx):
    base = hits(idx, "off", emb=None)
    for arm in ("top", "entity"):
        assert hits(idx, arm, emb=None) == base


def test_pair_pages_unit(idx):
    best = [i for i in idx._notes if i.endswith(("/a", "/b")) or i in ("a", "b")]
    assert len(best) == 2
    assert keyword_arm.pair_pages(idx, Q, best, 0.5) == set(best)
    assert keyword_arm.pair_pages(idx, Q, best, 0.9) == set()  # 4 of 6 is under 0.9
    assert keyword_arm.pair_pages(idx, Q, best[:1], 0.5) == set()  # no partner
    assert keyword_arm.pair_pages(idx, "cousin", best, 0.5) == set()  # one term: no pair
    assert keyword_arm.pair_pages(idx, Q, best, 0.5, {best[0]: [], best[1]: []}) == set()


def test_term_sets_alternating_queries_each_get_their_own(idx):
    """The slot keeps one query's sets; a query never gets the other's (threads)."""
    q2 = "post office"
    own = {q: keyword_arm.term_sets(idx, q) for q in (Q, q2)}
    assert len(own[Q]) == 6 and len(own[q2]) == 2
    for q in (Q, q2, Q, q2, Q):
        got = keyword_arm.term_sets(idx, q)
        assert got == own[q] and len(got) == len(own[q])


@pytest.mark.parametrize("arm", ["top", "entity"])
def test_pages_the_filters_drop_take_no_pair_slot(tmp_path, monkeypatch, arm):
    """The pair pins read the best pages the filters leave (since, source, -word): two older pages
    that top the BM25 rank and are then refused must not use the slots of PAIR_TOP."""
    idx = make(tmp_path, monkeypatch, ["a", "b"])
    for name in ("x1", "x2"):
        note(
            idx.vault.root,
            f"notes/{name}.md",
            f"title: {name}\n",
            f"# {name}\n\n{(Q + '. ') * 3}{FILLER}",
        )
    idx = Index(idx.vault, Catalog.load(idx.vault))
    monkeypatch.setattr(rank, "PAIR_ARM", arm)
    monkeypatch.setattr(rank, "PAIR_TOP", 2)
    got = {h["id"].rsplit("/", 1)[-1] for h in semantic.recall(idx, Q, embed, 20, 0)}
    assert {"x1", "x2"} <= got  # the decoys outrank a and b by BM25 ...
    left = {
        h["id"].rsplit("/", 1)[-1]
        for h in semantic.recall(idx, Q, embed, 20, 0, keep=lambda i: not i.endswith(("x1", "x2")))
    }
    assert {"a", "b"} <= left  # ... and once refused they leave the slots to the pair
