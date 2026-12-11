"""R58 T8b: brainmap._nearest (a grid) gives the nearest sample the dense distance matrix gave."""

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
    assert (brainmap._nearest(q, p) == dense).all()
