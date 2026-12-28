"""R58 T9: the exact pruning of the brain's all-pairs searches (`brainmap.prune`): the bound
holds for every pair, the cells are seeded and partition the rows, the pruned nearest-page and
bridge searches find what the dense ones find (ties by index, dot products to about 1e-6), and
a search that cannot prune gives the dense path back. Synthetic vectors only."""

import numpy as np
import pytest
from test_brainmap import _brain, made  # noqa: F401

from keepfold.brainmap import bridges, neighbours, prune

DIM = 24


def _clustered(n, clusters=12, noise=0.25, loose=0.04, seed=0, scale=False):
    """Unit vectors around `clusters` centres, a share of them random (outliers); with `scale`
    their norms differ and a few are zero."""
    rng = np.random.default_rng(seed)
    cent = rng.normal(size=(clusters, DIM))
    cent /= np.linalg.norm(cent, axis=1, keepdims=True)
    lab = np.sort(rng.integers(0, clusters, n))  # the rows by cluster, as the lobes of a vault
    x = cent[lab] + noise * rng.normal(size=(n, DIM)) / np.sqrt(DIM)
    out = rng.random(n) < loose
    x[out] = rng.normal(size=(out.sum(), DIM))
    x /= np.linalg.norm(x, axis=1, keepdims=True)
    if scale:
        x *= rng.uniform(0.3, 2.5, (n, 1))
        x[rng.integers(0, n, 3)] = 0
    return x.astype(np.float32)


def _dense(x, k):
    return neighbours._knn_rows(x, None, k)


def _same(got, want, x):
    """The same neighbours: a different id only where two dot products are within float32
    rounding of each other (the dense and the pruned matrix products differ in the last bit)."""
    assert np.allclose(got[1], want[1], atol=1e-6)
    rows, cols = np.nonzero(got[0] != want[0])
    for r, c in zip(rows, cols, strict=True):
        assert abs(float(x[r] @ x[got[0][r, c]]) - float(want[1][r, c])) < 1e-6
    assert all(len(set(row)) == len(row) for row in got[0].tolist())


def test_cells_partition_the_rows_and_are_seeded():
    x = _clustered(3000)
    a, b = prune.make_cells(x, 20), prune.make_cells(x, 20)
    assert np.array_equal(a.label, b.label) and np.array_equal(a.centre, b.centre)
    rows = np.concatenate([a.rows(c) for c in range(len(a.size))])
    assert sorted(rows) == list(range(len(x)))
    assert all((np.diff(a.rows(c)) > 0).all() for c in range(len(a.size)))
    assert (a.label[a.rows(len(a.size) - 1)] == len(a.size) - 1).all()  # the stragglers' cell


@pytest.mark.parametrize("scale", [False, True])
def test_the_bound_is_above_every_dot_product(scale):
    x = _clustered(2500, scale=scale, seed=3)
    cells = prune.make_cells(x, 24)
    xh, norm = prune.unit_rows(x)
    probe = np.random.default_rng(1).choice(len(x), 300, replace=False)
    ub = prune.upper(xh[probe], norm[probe], cells)
    dots = x[probe] @ x.T
    for c in range(len(cells.size)):
        if cells.size[c]:
            assert (dots[:, cells.rows(c)].max(1) <= ub[:, c]).all()


@pytest.mark.parametrize("scale", [False, True])
@pytest.mark.parametrize("seed", [0, 1, 2])
def test_pruned_search_finds_the_dense_neighbours(seed, scale):
    x = _clustered(2600, seed=seed, scale=scale)
    got = neighbours._knn_pruned(x, 6)
    assert got is not None
    _same(got, _dense(x, 6), x)


def test_pruned_search_skips_most_of_a_clustered_matrix(monkeypatch):
    x = _clustered(4000, clusters=30, noise=0.15, loose=0.02)
    work = []
    real = neighbours._merge
    monkeypatch.setattr(
        neighbours,
        "_merge",
        lambda a, b, *r, **kw: (work.append(a.shape[0] * b.shape[0]), real(a, b, *r, **kw))[1],
    )
    assert neighbours._knn_pruned(x, 5) is not None
    assert sum(work) < 0.5 * len(x) ** 2


def test_unclustered_vectors_give_the_dense_search_back(monkeypatch):
    x = np.random.default_rng(5).normal(size=(3000, DIM)).astype(np.float32)
    assert neighbours._knn_pruned(x, 5) is None
    monkeypatch.setattr(neighbours, "PRUNE_MIN", 100)
    _same(neighbours._knn(x, 5, pruned=True), _dense(x, 5), x)


def test_a_crowd_of_equal_rows_is_searched_dense(monkeypatch):
    """SECREV6 M1: equal rows all fall in one cell, whose product would be cell^2."""
    x = np.tile(np.eye(DIM, dtype=np.float32)[0], (1200, 1))
    monkeypatch.setattr(neighbours, "PRUNE_MAX_CELL", 500)
    products = []
    monkeypatch.setattr(neighbours, "_merge", lambda a, *r, **kw: products.append(a.shape))
    assert neighbours._knn_pruned(x, 4) is None
    assert products == []
    monkeypatch.setattr(neighbours, "PRUNE_MIN", 100)
    _same(neighbours._knn(x, 4, pruned=True), _dense(x, 4), x)


def test_a_big_stragglers_cell_does_not_turn_pruning_off(monkeypatch):
    """SECREV7 L3: the stragglers' cell is 5% of the rows, over the cap from 82k rows on, which
    sent every such vault to the dense path. It does not count, and `_merge` splits its
    products to MERGE_ENTRIES, with the same neighbours."""
    x = _clustered(6000, seed=2)
    monkeypatch.setattr(prune, "STRAGGLE", 0.5)  # a stragglers' cell of 3000 rows
    monkeypatch.setattr(neighbours, "PRUNE_MAX_CELL", 700)
    monkeypatch.setattr(neighbours, "MERGE_ENTRIES", 100_000)
    got = neighbours._knn_pruned(x, 4)
    assert got is not None
    _same(got, _dense(x, 4), x)


def test_a_matrix_with_a_non_finite_entry_is_searched_dense(monkeypatch):
    x = _clustered(2000, seed=8)
    x[17, 3] = np.nan
    assert not prune.usable(x)
    assert neighbours._knn_pruned(x, 4) is None
    seg, ends = _bridge_input(x, 4)
    monkeypatch.setattr(neighbours, "PRUNE_MIN", 100)
    seen = []
    monkeypatch.setattr(bridges, "_hits", lambda *a: seen.append(a[4]) or a[:3])
    bridges._bridge_hits(x, seg, ends, 0.05)
    assert seen == [None]


def test_knn_prunes_only_when_asked_from_prune_min_and_without_a_deadline(monkeypatch):
    x = _clustered(2200, seed=4)
    called = []
    real = neighbours._knn_pruned
    monkeypatch.setattr(neighbours, "_knn_pruned", lambda *a: (called.append(1), real(*a))[1])
    neighbours._knn(x, 5, pruned=True)
    assert not called  # under PRUNE_MIN
    monkeypatch.setattr(neighbours, "PRUNE_MIN", 100)
    neighbours._knn(x, 5)
    assert not called  # a lobe's relaxation takes the dense search
    neighbours._knn(x, 5, pruned=True)
    assert called
    called.clear()
    neighbours._knn(x, 5, until=1e18, part={}, pruned=True)
    assert not called  # a search with a deadline resumes dense blocks


def test_pruned_search_of_twin_rows_finds_the_twins():
    x = np.repeat(_clustered(400, seed=7), 5, axis=0)  # every row has 4 twins
    got = neighbours._knn_pruned(x, 3)
    assert got is not None
    assert (got[0] // 5 == (np.arange(len(x)) // 5)[:, None]).all()
    assert (got[0] != np.arange(len(x))[:, None]).all()
    assert np.allclose(got[1], 1.0, atol=1e-6)


def _bridge_input(x, lobes):
    """Each lobe's first row and end (what `_bridge_hits` takes) for `lobes` equal runs of `x`."""
    seg = np.arange(lobes) * (len(x) // lobes)
    return seg, np.r_[seg[1:], len(x)]


@pytest.mark.parametrize("low", [0.9, 0.5])
def test_pruned_bridge_pairs_are_the_dense_pairs_in_the_same_order(low):
    x = _clustered(3500, clusters=20, noise=0.2, seed=9)
    seg, ends = _bridge_input(x, 9)
    d = bridges.BRIDGE_MIN - low
    dense = bridges._hits(x, seg, ends, d, None)
    cells = prune.make_cells(x, 24)
    live = bridges._live_cells(x, seg, ends, cells, low)
    got = bridges._hits(x, seg, ends, d, (cells, live))
    assert len(dense[0]) > 0
    assert np.array_equal(got[0], dense[0]) and np.array_equal(got[1], dense[1])
    assert np.allclose(got[2], dense[2], atol=1e-6)


def test_bridge_hits_choose_by_size_and_by_how_much_pruning_skips(monkeypatch):
    x = _clustered(3000, clusters=12, noise=0.1, loose=0.02, seed=1)
    seg, ends = _bridge_input(x, 5)
    seen = []
    monkeypatch.setattr(bridges, "_hits", lambda *a: seen.append(a[4]) or a[:3])
    bridges._bridge_hits(x, seg, ends, 0.05)
    assert seen == [None]  # under PRUNE_MIN
    monkeypatch.setattr(neighbours, "PRUNE_MIN", 100)
    bridges._bridge_hits(x, seg, ends, 0.05)
    assert seen[1] is not None  # clustered: pruned
    seen.clear()
    flat = np.random.default_rng(3).normal(size=(1500, DIM)).astype(np.float32)
    bridges._bridge_hits(flat, *_bridge_input(flat, 5), 0.05)
    assert seen == [None]  # nothing to skip: dense


def test_whole_build_is_the_same_with_the_pruned_searches(made, monkeypatch):  # noqa: F811
    """A fixture vault built with PRUNE_MIN lowered, so both searches prune, equals the dense
    build: the layout never reads these searches, and the near table and the fibres equal."""
    root, _ = made
    dense = _brain(root, relayout=True)
    monkeypatch.setattr(neighbours, "PRUNE_MIN", 10)
    called = []
    real = neighbours._knn_pruned
    monkeypatch.setattr(neighbours, "_knn_pruned", lambda *a: (called.append(1), real(*a))[1])
    pruned = _brain(root, relayout=True)
    assert called
    assert dense["nodes"]["xyz"] == pruned["nodes"]["xyz"]
    assert dense["near"] == pruned["near"]
    assert dense["fibres"] == pruned["fibres"]


@pytest.mark.parametrize("seed", range(4))
def test_merge_sort_key_orders_like_the_lexsort(seed):
    """`_by_row_best` is `np.lexsort((idx, -score, row))` bit for bit: ties by index, -inf with
    index -1, -0.0 against 0.0, negative scores; the lexsort comes back for float64 or NaN."""
    rng = np.random.default_rng(seed)
    n = 3000
    row = rng.integers(0, 40, n)
    score = rng.choice(np.array([-np.inf, -0.0, 0.0, -1.5, 0.25, 0.5, 0.75, 1.0], np.float32), n)
    score[: n // 2] = rng.normal(size=n // 2).astype(np.float32)
    idx = rng.integers(-1, 70_000, n)
    idx[score == -np.inf] = -1
    want = np.lexsort((idx, -score, row))
    got = neighbours._by_row_best(row, score, idx, 40)
    assert (row[got] == row[want]).all() and (idx[got] == idx[want]).all()
    assert (score[got] == score[want]).all()
    s64 = score.astype(np.float64)
    assert (neighbours._by_row_best(row, s64, idx, 40) == np.lexsort((idx, -s64, row))).all()
    score[5] = np.nan
    assert (neighbours._by_row_best(row, score, idx, 40) == np.lexsort((idx, -score, row))).all()


def test_canon_orders_near_ties_the_same_whatever_the_last_bits_of_the_blas():
    """macOS CI: the dense and the pruned product give two near-equal neighbours different last
    bits, so they swapped. `_canon` rescores in float64: a row's order does not depend on the
    scores it came with (shuffled, 1 ulp up or down), a real tie goes to the lower index."""
    x = _clustered(60, seed=5)
    x[11] = x[10]  # a real tie
    x[12] = x[10] + np.float32(1e-7) * np.eye(DIM, dtype=np.float32)[0]  # a near-tie: ~1e-8 apart
    q, ids = 3, np.array([12, 11, 10, 20, 30])
    x[q] = x[10]
    ref = None
    for order in (ids, ids[::-1], np.roll(ids, 2)):
        for ulp in (-1, 0, 1):
            idx = np.tile(order, (len(x), 1))
            sim = np.nextafter(x[:, None, :] @ x[idx].transpose(0, 2, 1), np.float32(ulp * 9))
            sim = sim[:, 0, :].astype(np.float32)
            neighbours._canon(x, idx, sim, np.array([q]))
            got = (idx[q].tolist(), sim[q].tolist())
            ref = ref or got
            assert got == ref
    assert ref[0][:2] == [10, 11]  # the tie: lower index first


@pytest.mark.parametrize("block", [7, 100, 1024])
def test_near_table_is_the_same_for_the_dense_and_the_pruned_search_and_any_block(
    block, monkeypatch
):
    """`_near` ids and dot products equal to the bit, from products of other shapes."""
    x = _clustered(2600, seed=6)
    keys = [str(i) for i in range(len(x))]
    want = neighbours._near(None, keys, x, 6)
    monkeypatch.setattr(neighbours, "PRUNE_MIN", 100)
    pruned = neighbours._near(None, keys, x, 6)
    assert np.array_equal(pruned[0], want[0]) and np.array_equal(pruned[1], want[1])
    raw = neighbours._knn_rows(x, None, 6, block=block)
    neighbours._canon(x, *raw)
    assert np.array_equal(raw[0], want[0]) and np.array_equal(raw[1], want[1])
