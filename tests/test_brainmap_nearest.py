"""R58 T8b: brainmap._nearest (a per-point scan or a grid) gives the nearest sample the dense
distance matrix gave."""

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold import brainmap


@settings(max_examples=30, deadline=None)
@given(st.integers(1, 400), st.integers(1, 60), st.integers(0, 10**6), st.booleans())
def test_nearest_matches_the_dense_matrix(n, m, seed, flat):
    rng = np.random.default_rng(seed)
    q = rng.random((n, 3)) * (1, 1, 0 if flat else 1)  # flat: a plane (a thin region)
    p = rng.random((m, 3)) * 2 - 0.5  # some well outside the samples
    dense = np.argmin(((p[:, None] - q[None]) ** 2).sum(2), axis=1)
    assert (brainmap._nearest(q, p) == dense).all()  # a few points: the per-point scan
    keep, brainmap.NEAR_DENSE = brainmap.NEAR_DENSE, 0  # the grid, as for many points
    try:
        assert (brainmap._nearest(q, p) == dense).all()
    finally:
        brainmap.NEAR_DENSE = keep


def test_pairs_in_blocks_match_brute_force():
    """_pairs reads its queries in blocks of 1,024: 2,500 points cross two block edges."""
    rng = np.random.default_rng(1)
    p, h = rng.random((2500, 3)), 0.05
    a, b, d = brainmap._pairs(p, h, np.arange(2500))
    dist = np.linalg.norm(p[:, None] - p[None], axis=2)
    want = {(i, j) for i, j in zip(*np.nonzero(dist < h), strict=True) if i != j}
    assert {(int(i), int(j)) for i, j in zip(a, b, strict=True)} == want
    assert len(a) == len(want) and np.allclose(d, p[a] - p[b])


@settings(max_examples=25, deadline=None)
@given(st.integers(0, 10**6), st.integers(1, 9), st.integers(0, 500), st.booleans())
def test_best_matches_k_argmax_passes_with_ties_and_a_short_last_chunk(seed, k, extra, ties):
    """R58: `_best` searches a wide row in the chunks with the k largest maxima; the k best,
    ties by the lower column, are the ones k argmax passes give."""
    m = np.random.default_rng(seed).normal(size=(6, 8 * k * brainmap.CHUNK + extra))
    m = np.round(m, 1 if ties else 6).astype(np.float32)
    q, want, ref = np.arange(6), [], m.copy()
    for _ in range(k):
        j = ref.argmax(1)
        want.append((j, ref[q, j]))
        ref[q, j] = -np.inf
    got = brainmap._best(m.copy(), k)
    assert (got[0] == np.stack([w[0] for w in want], 1)).all()
    assert (got[1] == np.stack([w[1] for w in want], 1)).all()
