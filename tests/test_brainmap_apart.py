"""R58 T8c: brainmap._apart searches only from the points still overlapping (and in tiers by
radius) and gives the points the search of every point at twice the largest radius gave."""

import json

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from test_brainmap import _brain, _note, _write_vectors, made  # noqa: F401

from keepfold import brainmap
from keepfold.brainmap import APART_ROUNDS, APART_SLACK, _pairs, _u, _unit


def _apart_every_point(p, rad, keys, keep, still=None, h=0.0, rounds=APART_ROUNDS):
    """`_apart` as it was before T8c: every round, every point is searched from."""
    p = np.array(p, float)
    n = len(p)
    if n < 2 or rad.max() <= 0:
        return p
    t = max(float(np.quantile(rad, 0.9)), h / 2)
    big = np.flatnonzero(rad > t)
    for _ in range(rounds):
        a, b, _d = _pairs(p, 2 * t + 4e-5, np.arange(n))
        if len(big):
            a2, b2, _d = _pairs(p, 2 * float(rad.max()) + 4e-5, big)
            a, b = np.concatenate([a, a2]), np.concatenate([b, b2])
        lo, hi = np.divmod(np.unique(np.minimum(a, b) * n + np.maximum(a, b)), n)
        d = p[lo] - p[hi]
        dist = np.linalg.norm(d, axis=1)
        need = rad[lo] + rad[hi]
        if h:
            need = np.where(still[lo] & still[hi] if still is not None else False, need,
                            np.maximum(need, h))
        need = need + 2e-5
        m = dist < need
        if not m.any():
            break
        lo, hi, d, dist, need = lo[m], hi[m], d[m], dist[m], need[m]
        u = d / np.maximum(dist, 1e-12)[:, None]
        z = np.flatnonzero(dist < 1e-9)
        if len(z):
            u[z] = _unit(np.array([_u(f"room:{keys[i]}", 3) for i in lo[z]])
                         - np.array([_u(f"room:{keys[i]}", 3) for i in hi[z]]))
        share = rad[hi] / np.maximum(rad[lo] + rad[hi], 1e-12)
        if still is not None:
            share = np.where(still[lo] == still[hi], share, still[hi].astype(float))
        over = need * (1 + APART_SLACK) - dist
        dp = np.zeros_like(p)
        np.add.at(dp, lo, (over * share)[:, None] * u)
        np.add.at(dp, hi, -(over * (1 - share))[:, None] * u)
        mv = np.flatnonzero(dp.any(1))
        p[mv] = keep(p[mv] + dp[mv], mv)
    return p


def _keep(pts, idx):
    return np.round(np.clip(pts, 0, 1), 5)


def _crowd(n, seed, tail, spread):
    rng = np.random.default_rng(seed)
    p = np.round(rng.random((n, 3)) * spread, 5)
    p[: n // 10] = np.round(p[: n // 10] * 0.2, 5)  # a clump; some points on the same spot
    rad = 0.004 * (1 + tail * rng.random(n) ** 8)
    return p, rad, [f"k{i}" for i in range(n)], rng


@settings(max_examples=25, deadline=None)
@given(st.integers(2, 400), st.integers(0, 10**6), st.floats(0, 12), st.floats(0.15, 1),
       st.booleans(), st.sampled_from([0.0, 0.006, 0.02]))
def test_apart_matches_the_every_point_search(n, seed, tail, spread, with_still, h):
    p, rad, keys, rng = _crowd(n, seed, tail, spread)
    still = rng.random(n) < 0.5 if with_still else None
    want = _apart_every_point(p, rad, keys, _keep, still, h)
    got = brainmap._apart(p, rad, keys, _keep, still, h)
    assert np.array_equal(got, want)


def test_apart_leaves_no_two_points_closer_than_their_radii():
    p, rad, keys, _ = _crowd(2000, 5, 8, 1.0)
    got = brainmap._apart(p, rad, keys, _keep)
    a, b, d = _pairs(got, 2 * float(rad.max()), np.arange(len(got)))
    dist = np.linalg.norm(d, axis=1)
    assert not (dist < rad[a] + rad[b]).any()


def test_a_rebuild_with_nothing_changed_skips_the_overlap_pass(made, monkeypatch):  # noqa: F811
    """A stored layout the last pass saw (same pages, same sizes) is not pushed again; a new
    page runs it, and the layout stores the sizes it saw."""
    root, vecs = made
    _brain(root)
    layout = root / brainmap.LAYOUT
    before = layout.read_text(encoding="utf-8")
    assert json.loads(before)["apart"]
    calls = []
    real = brainmap._apart
    monkeypatch.setattr(brainmap, "_apart", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    _brain(root)
    assert not calls and layout.read_text(encoding="utf-8") == before
    _note(root, "notes", "late", {"kind": "note", "related": '["[[hub-0]]"]'})
    vecs["late"] = vecs["p-0-05"]
    _write_vectors(root, vecs)
    _brain(root, auto_relayout=False)
    assert calls and json.loads(layout.read_text(encoding="utf-8"))["apart"]


def test_level_opens_a_pile_onto_the_samples():
    rng = np.random.default_rng(1)
    q = rng.random((6000, 3)) * (2, 1, 1)
    p = rng.normal(0.5, 0.02, (5000, 3))  # all in 32 cells of 0.05
    out = brainmap._level(p, q)
    assert len(out) == len(p) and np.isin(out[:, 0], q[:, 0]).all()
    cells = np.unique(np.floor(out / 0.05).astype(int), axis=0, return_counts=True)[1]
    assert len(cells) > 4000 and cells.max() < 10
    assert np.array_equal(out, brainmap._level(p, q))
    assert len(brainmap._level(p[:3], q)) == 3 and len(brainmap._level(p, q[:50])) == len(p)


@pytest.mark.parametrize("cell", [None, 1.0, 3.0])
@pytest.mark.parametrize("stable", [True, False])
def test_pairs_are_the_same_for_any_cell_size_and_sort(cell, stable):
    """R58 T8h: `_pairs` with bigger cells (one hash shared by several `h`), a cache, or an
    unstable sort finds the pairs a brute-force search does, with their differences."""
    rng = np.random.default_rng(2)
    p = rng.random((400, 3)) * 5
    q, h = np.sort(rng.choice(400, 25, replace=False)), 0.9
    a, b, d = _pairs(p, h, q, {}, None if cell is None else cell * h, stable)
    dist = np.linalg.norm(p[q][:, None] - p[None], axis=2)
    ra, rb = np.nonzero((dist < h) & (q[:, None] != np.arange(400)[None]))
    want = sorted(zip(q[ra].tolist(), rb.tolist(), strict=True))
    assert sorted(zip(a.tolist(), b.tolist(), strict=True)) == want
    assert np.array_equal(d, p[a] - p[b])


def _ellipsoid_before(p, c, r):  # the code before R58 T8h, one part at a time
    q = p - np.asarray(c)
    rad = np.empty_like(q)
    rad[:, 0], rad[:, 1], rad[:, 2] = r[0], np.where(q[:, 1] >= 0, r[1], r[2]), r[3]
    k0 = np.linalg.norm(q / rad, axis=1)
    k1 = np.linalg.norm(q / rad ** 2, axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(k1 > 1e-9, k0 * (k0 - 1) / k1, -min(r))


def test_volume_and_distance_kernels_give_the_floats_they_gave():
    """R58 T8h: the parts of the brain's field, a capsule and the squared distances of a snap
    are the numbers of the code before the vectorizing (bit for bit)."""
    rng = np.random.default_rng(7)
    p = rng.uniform(-1.2, 1.2, (700, 3))
    p[:5] = brainmap.HEMI[0]  # a point at a centre: the k1 == 0 branch
    m = np.array([-1.0, 1.0, 1.0])
    (hc, hr), (tc, tr), (cc, cr) = brainmap.HEMI, brainmap.TEMPORAL, brainmap.CEREBELLUM
    want = np.stack([_ellipsoid_before(p, np.multiply(hc, m), hr), _ellipsoid_before(p, hc, hr),
                     _ellipsoid_before(p, np.multiply(tc, m), tr), _ellipsoid_before(p, tc, tr),
                     _ellipsoid_before(p, cc, cr)], 1)
    assert np.array_equal(brainmap._parts(p)[:, :5], want)
    a, b, r = *brainmap.STEM[:2], brainmap.STEM[2]
    a, ba = np.asarray(a), np.subtract(b, a)
    t = np.clip((p - a) @ ba / (ba @ ba), 0, 1)
    assert np.array_equal(brainmap._capsule(p, *brainmap.STEM),
                          np.linalg.norm(p - a - t[:, None] * ba, axis=1) - r)
    c, x = rng.random((40, 3)), rng.random((3, 90))
    assert np.array_equal(brainmap._near2(c, x), ((c[:, None] - x.T[None]) ** 2).sum(2))
