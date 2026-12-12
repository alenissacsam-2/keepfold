"""R58 T8g: the first layout of a crowd (CROWD_MIN pages in a region): snapped pages take their
spots together, from a grid of the region's samples; the pair search is the old one with lookups
for searches; below CROWD_MIN the layout is the old one."""

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st
from test_brainmap import _arr, _brain, _overlaps, made  # noqa: F401

from keepfold import brainmap
from keepfold.semantic import CACHE


def _pairs_before(p, h, q):
    """`_pairs` as it was before T8g: each cell's first index found by a search."""
    c = np.floor(p / h).astype(np.int64)
    c -= c.min(0) - 1
    dim = c.max(0) + 2
    key = (c[:, 0] * dim[1] + c[:, 1]) * dim[2] + c[:, 2]
    o = np.argsort(key, kind="stable")
    sk = key[o]
    off = np.array([(x * dim[1] + y) * dim[2] + z
                    for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1)])
    out = []
    for s in range(0, max(len(q), 1), 1024):
        qs = q[s:s + 1024]
        nk = key[qs][:, None] + off
        lo = np.searchsorted(sk, nk).ravel()
        cnt = np.searchsorted(sk, nk, "right").ravel() - lo
        a = np.repeat(np.repeat(qs, 27), cnt)
        b = o[np.repeat(lo - np.cumsum(cnt) + cnt, cnt) + np.arange(cnt.sum())]
        d = p[a] - p[b]
        m = (a != b) & ((d * d).sum(1) < h * h)
        out.append((a[m], b[m], d[m]))
    return tuple(np.concatenate(x) for x in zip(*out, strict=True))


@settings(max_examples=30, deadline=None)
@given(st.integers(2, 1500), st.integers(0, 10**6), st.sampled_from([1e-6, 0.01, 0.05, 0.3]))
def test_pairs_are_the_same_in_the_same_order_as_before(n, seed, h):
    rng = np.random.default_rng(seed)
    p = np.round(rng.random((n, 3)) * rng.choice([0.2, 1.0]), 5)
    q = np.sort(rng.choice(n, max(n // 2, 1), replace=False))
    for got, want in zip(brainmap._pairs(p, h, q), _pairs_before(p, h, q), strict=True):
        assert np.array_equal(got, want)


def test_spots_are_the_nearest_samples():
    rng = np.random.default_rng(2)
    q = rng.random((4000, 3)) * (1.3, 1, 1.9)
    x = rng.random((200, 3)) * (1.5, 1.2, 2.1) - 0.1  # some outside the samples' box
    got = brainmap._spots(q, brainmap._grid(q, 16), x)
    want = np.array([np.argsort(((q - r) ** 2).sum(1), kind="stable")[:24] for r in x])
    assert np.array_equal(got, want)


def test_spots_of_a_few_rows_are_the_nearest_samples_too():
    """R58 T8h: a few rows scan every sample (no grid walk); samples on one spot tie by index."""
    rng = np.random.default_rng(5)
    for m, s in ((500, 1), (2000, 6), (30, 3), (25, 2)):
        q = np.round(rng.random((m, 3)), 1)  # many equal samples
        x = rng.random((s, 3)) * 1.2
        got = brainmap._spots(q, brainmap._grid(q, 16), x)
        want = np.array([np.argsort(((q - r) ** 2).sum(1), kind="stable")[:24] for r in x])
        assert np.array_equal(got, want)


def test_clearest_takes_a_near_sample_far_from_the_pages_and_each_one_once():
    rng = np.random.default_rng(3)
    q = rng.random((4000, 3))
    cur = rng.random((3000, 3))
    x = np.repeat(rng.random((20, 3)), 3, axis=0)  # three pages pushed to one point: three spots
    got = brainmap._clearest(q, brainmap._grid(q, 16), cur, np.arange(60), x)
    near = brainmap._spots(q, brainmap._grid(q, 16), x)
    assert all((got[t] == q[near[t]]).all(1).any() for t in range(60))
    assert len(np.unique(got, axis=0)) == 60
    assert np.array_equal(got, brainmap._clearest(q, brainmap._grid(q, 16), cur, np.arange(60), x))
    mine = np.linalg.norm(got[:, None] - np.delete(cur, np.arange(60), 0)[None], axis=2).min(1)
    first = q[near[:, 0]]  # the nearest sample is never clearer than the pick
    base = np.linalg.norm(first[:, None] - np.delete(cur, np.arange(60), 0)[None], axis=2).min(1)
    assert (mine >= base - 1e-9).mean() > 0.9


def test_a_crowd_without_vectors_overlaps_nothing_and_is_deterministic(made, monkeypatch):  # noqa: F811
    root, _ = made
    (root / CACHE).unlink()  # no vector: every page is placed by its links or by chance
    old = _brain(root, relayout=True)["nodes"]["xyz"]  # a crowd is 20,000 pages: this is not one
    monkeypatch.setattr(brainmap, "CROWD_MIN", 20)
    b = _brain(root, relayout=True)
    assert np.isfinite(_arr(b["nodes"]["xyz"], "<f4")).all() and b["nodes"]["xyz"] != old
    assert _overlaps(b) == 0
    assert _brain(root, relayout=True)["nodes"] == b["nodes"]


def test_below_the_crowd_none_of_it_runs(made, monkeypatch):  # noqa: F811
    root, _ = made
    (root / CACHE).unlink()
    want = _brain(root, relayout=True)["nodes"]
    # (the one-at-a-time search of a snapped page takes its spots from `_spots` too, since T8h,
    # the same spots a scan of every sample gave; the clearest-spot search of a crowd stays out)
    monkeypatch.setattr(brainmap, "_clearest", lambda *a, **k: 1 / 0)
    assert _brain(root, relayout=True)["nodes"] == want
