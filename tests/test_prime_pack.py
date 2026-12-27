"""Related packing (keepfold.prime.pack): the order MMR and DPP give, and caps passing through."""

from __future__ import annotations

import pytest

from keepfold.prime import pack


@pytest.fixture(autouse=True)
def _reset_mode():
    old = pack.MODE, pack.LAMBDA
    yield
    pack.MODE, pack.LAMBDA = old


def test_similarity_is_symmetric_with_unit_diagonal():
    sim = pack.similarity(["cat dog", "cat bird", "fish"])
    assert all(abs(sim[i][i] - 1.0) < 1e-9 for i in range(3))
    assert all(abs(sim[i][j] - sim[j][i]) < 1e-12 for i in range(3) for j in range(3))
    assert sim[0][1] > sim[0][2]


def test_caps_keeps_rank_order():
    pack.MODE = "caps"
    assert pack.order(["a", "b", "c"], ["x", "x", "y"]) == ["a", "b", "c"]


def test_mmr_moves_a_near_duplicate_behind_a_distinct_page():
    # rank 0 and rank 1 are near copies; with lambda 0.5 the distinct page at rank 2 comes second
    texts = ["solar panel roof install", "solar panel roof fitting", "guitar lesson tuesday"]
    rel = [1.0, 0.9, 0.8]
    assert pack.mmr(rel, pack.similarity(texts), 0.5) == [0, 2, 1]
    assert pack.mmr(rel, pack.similarity(texts), 1.0) == [0, 1, 2]


def test_dpp_puts_the_distinct_page_before_a_copy():
    texts = ["solar panel roof install", "solar panel roof fitting", "guitar lesson tuesday"]
    rel = [1.0, 0.95, 0.8]
    out = pack.dpp(rel, pack.similarity(texts))
    assert sorted(out) == [0, 1, 2]
    assert out[0] == 0 and out.index(2) < out.index(1)


def test_order_returns_every_id_once_in_mmr_mode():
    pack.MODE, pack.LAMBDA = "mmr", 0.7
    ids = ["p1", "p2", "p3", "p4"]
    got = pack.order(ids, ["a b", "a c", "d e", "a b c"])
    assert sorted(got) == sorted(ids)
