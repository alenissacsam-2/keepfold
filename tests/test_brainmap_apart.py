"""R58 T8c: brainmap._apart searches only from the points still overlapping (and in tiers by
radius) and gives the points the search of every point at twice the largest radius gave."""

import hashlib
import json

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from test_brainmap import _brain, _note, _write_vectors, made  # noqa: F401

from keepfold import brainmap
from keepfold.brainmap import (
    APART_ROUNDS,
    APART_SLACK,
    EPOCHS,
    KNN,
    NEG,
    ROOM_ROUNDS,
    _knn,
    _pairs,
    _u,
    _unit,
)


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
            need = np.where(
                still[lo] & still[hi] if still is not None else False, need, np.maximum(need, h)
            )
        need = need + 2e-5
        m = dist < need
        if not m.any():
            break
        lo, hi, d, dist, need = lo[m], hi[m], d[m], dist[m], need[m]
        u = d / np.maximum(dist, 1e-12)[:, None]
        z = np.flatnonzero(dist < 1e-9)
        if len(z):
            u[z] = _unit(
                np.array([_u(f"room:{keys[i]}", 3) for i in lo[z]])
                - np.array([_u(f"room:{keys[i]}", 3) for i in hi[z]])
            )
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
@given(
    st.integers(2, 400),
    st.integers(0, 10**6),
    st.floats(0, 12),
    st.floats(0.15, 1),
    st.booleans(),
    st.sampled_from([0.0, 0.006, 0.02]),
)
def test_apart_matches_the_every_point_search(n, seed, tail, spread, with_still, h):
    p, rad, keys, rng = _crowd(n, seed, tail, spread)
    still = rng.random(n) < 0.5 if with_still else None
    want = _apart_every_point(p, rad, keys, _keep, still, h)
    got = brainmap._apart(p, rad, keys, _keep, still=still, h=h)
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
    a, b, d = _pairs(p, h, q, {}, cell=None if cell is None else cell * h, stable=stable)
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
    k1 = np.linalg.norm(q / rad**2, axis=1)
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
    want = np.stack(
        [
            _ellipsoid_before(p, np.multiply(hc, m), hr),
            _ellipsoid_before(p, hc, hr),
            _ellipsoid_before(p, np.multiply(tc, m), tr),
            _ellipsoid_before(p, tc, tr),
            _ellipsoid_before(p, cc, cr),
        ],
        1,
    )
    assert np.array_equal(brainmap._parts(p)[:, :5], want)
    a, b, r = *brainmap.STEM[:2], brainmap.STEM[2]
    a, ba = np.asarray(a), np.subtract(b, a)
    t = np.clip((p - a) @ ba / (ba @ ba), 0, 1)
    assert np.array_equal(
        brainmap._capsule(p, *brainmap.STEM), np.linalg.norm(p - a - t[:, None] * ba, axis=1) - r
    )
    c, x = rng.random((40, 3)), rng.random((3, 90))
    assert np.array_equal(brainmap._near2(c, x), ((c[:, None] - x.T[None]) ** 2).sum(2))


# ---- R58 T8i: the pushes of every region in one array --------------------------------------


def _segments(seed, nseg, size, with_dup=True):
    """Several point sets one after another: (p, seg, off, w, h, q, per-set q), points on
    different scales, a cell side 1 to 2.5 x the radius, queries in a random order."""
    rng = np.random.default_rng(seed)
    parts, sizes = [], []
    for _ in range(nseg):
        n = int(rng.integers(1, size + 1))
        x = rng.random((n, 3)) * rng.choice([0.05, 0.4, 3.0])
        k = n // 4
        if with_dup and k:  # some points on the same spot
            x[:k] = x[k : 2 * k]
        parts.append(x)
        sizes.append(n)
    off = np.r_[0, np.cumsum(sizes)]
    seg = np.repeat(np.arange(nseg), sizes)
    h = rng.choice([0.004, 0.02, 0.2, 0.6], nseg)
    w = h * rng.choice([1.0, 1.3, 2.5], nseg)
    qs = [rng.permutation(n)[: int(rng.integers(0, n + 1))] for n in sizes]
    return np.concatenate(parts), seg, off, w, h, qs


@settings(max_examples=40, deadline=None)
@given(st.integers(0, 10**6), st.integers(1, 6), st.integers(1, 60), st.booleans())
def test_pairs_seg_is_the_pairs_of_each_set(seed, nseg, size, stable):
    """R58 T8i: one `_pairs_seg` over several sets gives each set what `_pairs` gives it (same
    pairs, same differences, no pair across two sets): in the same order when `stable`."""
    p, seg, off, w, h, qs = _segments(seed, nseg, size)
    q = np.concatenate([off[j] + qs[j] for j in range(nseg)]).astype(np.int64)
    a, b, d = brainmap._pairs_seg(p, seg, w, h, q, stable=stable)
    assert np.array_equal(seg[a], seg[b]) and np.array_equal(d, p[a] - p[b])
    for j in range(nseg):
        s = seg[a] == j
        pj = p[off[j] : off[j + 1]]
        wa, wb, wd = _pairs(pj, h[j], qs[j].astype(np.int64), None, cell=w[j], stable=stable)
        ga, gb, gd = a[s] - off[j], b[s] - off[j], d[s]
        if stable:  # the same order: `_room` adds the pushes in it
            assert np.array_equal(ga, wa) and np.array_equal(gb, wb) and np.array_equal(gd, wd)
        else:
            assert sorted(zip(ga.tolist(), gb.tolist(), strict=True)) == sorted(
                zip(wa.tolist(), wb.tolist(), strict=True)
            )


def test_pairs_seg_takes_the_search_path_with_too_many_cells():
    """R58 T8i: with over 2^22 cells (a tiny cell side) the lookup is a search: the same pairs,
    in the same order."""
    rng = np.random.default_rng(4)
    p = np.concatenate([rng.random((40, 3)), rng.random((25, 3))])
    p[10:20] = p[0:10] + 1e-4  # pairs within 1e-3
    seg = np.repeat([0, 1], [40, 25])
    w = h = np.array([1e-3, 2e-3])
    q = np.arange(65)
    _, _, first, *_ = brainmap._hashed_seg(p, seg, w)
    assert first is None
    a, b, d = brainmap._pairs_seg(p, seg, w, h, q)
    assert len(a) >= 20
    for j, (s, e) in enumerate([(0, 40), (40, 65)]):
        m = seg[a] == j
        wa, wb, wd = _pairs(p[s:e], h[j], np.arange(e - s))
        assert np.array_equal(a[m] - s, wa) and np.array_equal(b[m] - s, wb)
        assert np.array_equal(d[m], wd)


# the T8h `_apart` (before T8i), verbatim, one set of points at a time
def _apart_t8h(
    p: np.ndarray,
    rad: np.ndarray,
    keys: list[str],
    keep,
    still: np.ndarray | None = None,
    h: float = 0.0,
    rounds: int = APART_ROUNDS,
) -> np.ndarray:
    """`p` (N x 3) pushed until no two points are closer than the sum of their radii `rad`,
    and none closer than `h` to a point not `still` (plus 2e-5, so 5-decimal rounding keeps
    them apart): each of a pair moves its share of the overlap and APART_SLACK more, the other's
    radius over both (a small page moves off a hub), except that a `still` point moves only off
    another still one;
    a zero distance takes a direction seeded by both page ids (`keys`). After each round
    `keep(pts, idx)` returns the pushed points put back where they may be; at most `rounds`
    rounds. Pairs come from grid searches: a point within twice the 90th-percentile radius
    (or `h`) of another (`t` the quantile or `h` / 2); a bigger page ("big", over `t`) out to
    its own radius plus `t`, in tiers of radius doubling, and among the bigs out to twice the
    largest. After the first round only the points in a pair that still overlapped are
    searched from (a pair that did not overlap and whose points did not move cannot now), and
    every big is searched from, since its partner may be a point that moved."""
    p = np.array(p, float)
    n = len(p)
    if n < 2 or rad.max() <= 0:
        return p
    t = max(float(np.quantile(rad, 0.9)), h / 2)
    big = np.flatnonzero(rad > t)
    tier = np.ceil(np.log2(rad[big] / t)).astype(int)
    tiers = [(big[tier == k], float(rad[big[tier == k]].max()) + t + 4e-5) for k in np.unique(tier)]
    ask = np.arange(n)

    def close(a, b, d):  # the pairs of a search that may overlap (a hair loose; exact test below)
        need = rad[a] + rad[b]
        if h:
            need = np.where(
                still[a] & still[b] if still is not None else False, need, np.maximum(need, h)
            )
        return (d * d).sum(1) < ((need + 2e-5) * (1 + 1e-9)) ** 2

    for _ in range(rounds):
        # the pairs go through `unique` below, so their order does not matter: an unstable
        # hash, and one for the few queries of every tier (cells of the largest tier's reach)
        found, hashes = [_pairs(p, 2 * t + 4e-5, ask, stable=False)], {}
        moving = np.zeros(n, bool)
        moving[ask] = True
        for mem, hk in tiers:
            if moving[mem].any():  # a big in `ask`: every page near it
                few = moving[mem].sum() <= 256
                found.append(
                    _pairs(
                        p,
                        hk,
                        mem[moving[mem]],
                        hashes,
                        cell=max(h for _, h in tiers) if few else None,
                        stable=False,
                    )
                )
            rest = mem[~moving[mem]]
            if len(rest):  # a big that did not move: the pages in `ask` near it
                s = np.concatenate([ask, rest])
                x, y, d = _pairs(p[s], hk, np.arange(len(ask), len(s)), stable=False)
                found.append((s[x], s[y], d))
        if moving[big].any():  # bigs next to bigs, out to twice the largest
            x, y, d = _pairs(
                p[big], 2 * float(rad.max()) + 4e-5, np.flatnonzero(moving[big]), stable=False
            )
            found.append((big[x], big[y], d))
        keep_pairs = [(x[m], y[m]) for x, y, d in found for m in [close(x, y, d)]]
        a, b = (np.concatenate(c) for c in zip(*keep_pairs, strict=True))
        lo, hi = np.divmod(np.unique(np.minimum(a, b) * n + np.maximum(a, b)), n)
        d = p[lo] - p[hi]
        dist = np.linalg.norm(d, axis=1)
        need = rad[lo] + rad[hi]
        if h:
            need = np.where(
                still[lo] & still[hi] if still is not None else False, need, np.maximum(need, h)
            )
        need = need + 2e-5
        m = dist < need
        if not m.any():
            break
        lo, hi, d, dist, need = lo[m], hi[m], d[m], dist[m], need[m]
        ask = np.unique(np.concatenate([lo, hi]))
        u = d / np.maximum(dist, 1e-12)[:, None]
        z = np.flatnonzero(dist < 1e-9)
        if len(z):
            u[z] = _unit(
                np.array([_u(f"room:{keys[i]}", 3) for i in lo[z]])
                - np.array([_u(f"room:{keys[i]}", 3) for i in hi[z]])
            )
        share = rad[hi] / np.maximum(rad[lo] + rad[hi], 1e-12)
        if still is not None:  # a still point stays put off a moving one
            share = np.where(still[lo] == still[hi], share, still[hi].astype(float))
        over = need * (1 + APART_SLACK) - dist  # past the contact: a size that grows a little
        dp = np.zeros_like(p)  # later moves nothing
        np.add.at(dp, lo, (over * share)[:, None] * u)
        np.add.at(dp, hi, -(over * (1 - share))[:, None] * u)
        mv = np.flatnonzero(dp.any(1))
        p[mv] = keep(p[mv] + dp[mv], mv)
    return p


def _sets(seed, nseg, size, with_still):
    """The points of `nseg` crowds one after another (sizes 2 to `size`, tails 0 to 12 so the tier
    sets differ, one already apart, one with every point on one spot), their `rad`, `keys`,
    `still` (or None) and a `h` each."""
    rng = np.random.default_rng(seed)
    ps, rads, sizes = [], [], []
    for j in range(nseg):
        n = int(rng.integers(2, size + 1))
        p, rad, _, g = _crowd(
            n,
            int(rng.integers(10**6)),
            float(rng.choice([0, 1, 4, 12])),
            float(rng.choice([0.15, 0.5, 1.0])),
        )
        if j == 1:  # already apart: stops in round 1 (a grid of under 2^53 cells, where the
            # float cell keys of `_hashed` are exact: 100 apart with radii 1e-4 overflowed int64)
            p, rad = np.round(g.random((n, 3)) * 10, 5), rad * 1e-2
        if j == 2:  # one spot: the zero-distance directions
            p = np.round(np.full((n, 3), 0.5) + 1e-6 * np.arange(n)[:, None] * (n % 2), 5)
        ps.append(p)
        rads.append(rad)
        sizes.append(n)
    off = np.r_[0, np.cumsum(sizes)]
    still = rng.random(off[-1]) < 0.5 if with_still else None
    h = rng.choice([0.0, 0.006, 0.02], nseg)
    keys = [f"k{i}" for i in range(off[-1])]
    return np.concatenate(ps), off, np.concatenate(rads), keys, still, h


@settings(max_examples=20, deadline=None)
@given(st.integers(0, 10**6), st.integers(1, 6), st.integers(2, 100), st.booleans())
def test_apart_many_is_each_set_alone(seed, nseg, size, with_still):
    """R58 T8i: the pushes of several sets in one array leave each set as the T8h `_apart` run on
    it alone leaves it, bit for bit, and `keep` gets each set the same rows and points in the same
    rounds."""
    p, off, rad, keys, still, h = _sets(seed, nseg, size, with_still)
    seg = np.repeat(np.arange(nseg), np.diff(off))
    got_calls = []

    def keep(pts, idx):
        got_calls.append((pts.copy(), idx.copy()))
        return _keep(pts, idx)

    got = brainmap._apart_many(p, off, rad, keys, keep, still=still, h=h)
    for j in range(nseg):
        lo, hi = off[j], off[j + 1]
        calls = []

        def keep_j(pts, idx, calls=calls):
            calls.append((pts.copy(), idx.copy()))
            return _keep(pts, idx)

        want = _apart_t8h(
            p[lo:hi],
            rad[lo:hi],
            keys[lo:hi],
            keep_j,
            None if still is None else still[lo:hi],
            float(h[j]),
        )
        assert np.array_equal(got[lo:hi], want)
        mine = [(pts[seg[idx] == j], idx[seg[idx] == j] - lo) for pts, idx in got_calls]
        mine = [c for c in mine if len(c[1])]
        assert len(mine) == len(calls)
        for (gp, gi), (wp, wi) in zip(mine, calls, strict=True):
            assert np.array_equal(gi, wi) and np.array_equal(gp, wp)


def test_batches_of_rows_give_the_rows_of_their_parts():
    """R58 T8i: `_field`, `_assign` and a row norm of several regions' points at once are the
    concatenation of each region's own (bit for bit): what lets `settle` run on all at once."""
    rng = np.random.default_rng(11)
    p = rng.uniform(-1.2, 1.2, (900, 3))
    cuts = np.r_[0, np.sort(rng.choice(np.arange(1, 900), 12, replace=False)), 900]
    s, w = rng.random((6, 3)), rng.random(6) * 0.1
    a_all, g_all = brainmap._assign(p, s, w)
    parts = [brainmap._assign(p[a:b], s, w) for a, b in zip(cuts[:-1], cuts[1:], strict=True)]
    assert np.array_equal(a_all, np.concatenate([x for x, _ in parts]))
    assert np.array_equal(g_all, np.concatenate([g for _, g in parts]))
    # `_field` of a batch and of a part may differ in the last bits (SIMD tails; macOS CI did),
    # so `settle` reads it through `_field_in`, whose edge decisions are each part's own
    f_parts = np.concatenate(
        [brainmap._field(p[a:b]) for a, b in zip(cuts[:-1], cuts[1:], strict=True)]
    )
    assert np.allclose(brainmap._field(p), f_parts, rtol=0, atol=1e-12)
    edge = -brainmap.MARGIN / 2
    assert np.array_equal(brainmap._field_in(p, cuts) > edge, f_parts > edge)
    assert np.array_equal(
        np.linalg.norm(p, axis=1),
        np.concatenate(
            [np.linalg.norm(p[a:b], axis=1) for a, b in zip(cuts[:-1], cuts[1:], strict=True)]
        ),
    )


def test_a_row_on_the_edge_of_the_margin_is_decided_by_its_own_batch(monkeypatch):
    """R58 T8i: `_field_in` re-evaluates a part with a row within 1e-9 of -MARGIN / 2 on its own;
    a part clear of the edge keeps the values of the whole batch."""
    m = brainmap.MARGIN

    def fake(p):  # in the band by the batch's size (a stand-in for last-bit differences)
        return -m / 2 + 1e-12 * len(p) + (p[:, 0] > 0.5) * 1.0

    monkeypatch.setattr(brainmap, "_field", fake)
    p = np.zeros((9, 3))
    p[4:, 0] = 0.9  # rows 4 to 8 are far from the edge
    got = brainmap._field_in(p, [0, 4, 9])
    assert np.array_equal(got[:4], fake(p[:4]))  # decided from its own batch of 4
    assert np.array_equal(got[4:], fake(p)[4:])  # clear of the edge: the whole batch's value


# the T8h `_room` (before T8i), verbatim, one set of points at a time
def _room_t8h(
    p: np.ndarray,
    move,
    h: float,
    keys: list[str],
    keep,
    rounds: int = ROOM_ROUNDS,
    group: np.ndarray | None = None,
    gap: float = 1.0,
) -> np.ndarray:
    """`p` (N x 3) with the points `move` pushed until none is within `h` of another: off a
    fixed point by the whole overlap, off another moving point by half (it moves the other
    half); a zero distance takes a direction seeded by both page ids (`keys`). After each round
    `keep(pts, idx)` returns the pushed points put back where they may be; at most `rounds`
    rounds. With `group` (one label a point, -1 for none), two points of different groups keep
    `gap` x `h` apart."""
    p = np.array(p, float)
    move = np.asarray(move, np.int64)
    moving = np.zeros(len(p), bool)
    moving[move] = True
    ask = move
    for _ in range(rounds):
        need = h
        if group is None:
            a, b, d = _pairs(p, h, ask)  # a new overlap has a point pushed last round in it
        else:
            a, b, d = _pairs(p, max(gap, 1) * h, ask)
            need = np.where((group[a] >= 0) & (group[b] >= 0) & (group[a] != group[b]), gap * h, h)
            m = (d * d).sum(1) < need * need
            a, b, d, need = a[m], b[m], d[m], need[m]
        if not len(a):
            break
        asked = np.zeros(len(p), bool)
        asked[ask] = True
        m = moving[b] & ~asked[b]  # the other half, for a moving point not asked this round
        a, b, d = np.concatenate([a, b[m]]), np.concatenate([b, a[m]]), np.concatenate([d, -d[m]])
        if group is not None:
            need = np.concatenate([need, need[m]])
        dist = np.linalg.norm(d, axis=1)
        u = d / np.maximum(dist, 1e-12)[:, None]
        z = np.flatnonzero(dist < 1e-9)
        if len(z):
            u[z] = _unit(
                np.array([_u(f"room:{keys[i]}", 3) for i in a[z]])
                - np.array([_u(f"room:{keys[i]}", 3) for i in b[z]])
            )
        dp = np.zeros_like(p)
        np.add.at(dp, a, ((need - dist) * np.where(moving[b], 0.5, 1.0))[:, None] * u)
        ask = np.unique(a)
        p[ask] = keep(p[ask] + dp[ask], ask)
    return p


@settings(max_examples=25, deadline=None)
@given(st.integers(0, 10**6), st.integers(1, 6), st.integers(1, 120), st.floats(1.0, 1.6))
def test_room_many_is_each_set_alone(seed, nseg, size, gap):
    """R58 T8i: the room pass of several sets in one array leaves each set as the T8h `_room` run
    on it alone leaves it, bit for bit (groups on some, some with nothing to move, copies of a
    point), and `keep` gets each set the same rows and points in the same rounds."""
    rng = np.random.default_rng(seed)
    sizes = rng.integers(1, size + 1, nseg)
    off = np.r_[0, np.cumsum(sizes)]
    n = int(off[-1])
    seg = np.repeat(np.arange(nseg), sizes)
    p = np.round(rng.random((n, 3)) * rng.choice([0.2, 0.5, 1.0], nseg)[seg][:, None], 5)
    if n > 3:
        p[: n // 5] = p[n // 5 : 2 * (n // 5)]  # points on the same spot
    h = rng.choice([0.01, 0.04, 0.1], nseg)
    grouped = rng.random(nseg) < 0.5
    label = np.where(grouped[seg], rng.integers(-1, 3, n), -1)
    moves = [np.flatnonzero(rng.random(s) < rng.choice([0.0, 0.3, 1.0])) for s in sizes]
    keys = [f"k{i}" for i in range(n)]
    calls = []

    def keep(pts, idx):
        calls.append((pts.copy(), idx.copy()))
        return _keep(pts, idx)

    got = brainmap._room_many(
        p,
        off,
        np.concatenate([off[j] + moves[j] for j in range(nseg)]),
        h,
        keys,
        keep=keep,
        rounds=10,
        group=label if grouped.any() else None,
        grouped=grouped,
        gap=gap,
    )
    for j in range(nseg):
        lo, hi = off[j], off[j + 1]
        mine = []

        def keep_j(pts, idx, mine=mine):
            mine.append((pts.copy(), idx.copy()))
            return _keep(pts, idx)

        want = _room_t8h(
            p[lo:hi],
            moves[j],
            float(h[j]),
            keys[lo:hi],
            keep_j,
            10,
            label[lo:hi] if grouped[j] else None,
            gap,
        )
        assert np.array_equal(got[lo:hi], want)
        part = [(pts[seg[idx] == j], idx[seg[idx] == j] - lo) for pts, idx in calls]
        part = [c for c in part if len(c[1])]
        assert len(part) == len(mine)
        for (gp, gi), (wp, wi) in zip(part, mine, strict=True):
            assert np.array_equal(gi, wi) and np.array_equal(gp, wp)
    one = brainmap._room(
        p[: off[1]],
        moves[0],
        float(h[0]),
        keys[: off[1]],
        _keep,
        rounds=10,
        group=label[: off[1]] if grouped[0] else None,
        gap=gap,
    )
    assert np.array_equal(
        one,
        _room_t8h(
            p[: off[1]],
            moves[0],
            float(h[0]),
            keys[: off[1]],
            _keep,
            10,
            label[: off[1]] if grouped[0] else None,
            gap,
        ),
    )


# the T8h `_embed` (before T8i), verbatim, one lobe at a time
def _embed_t8h(v: np.ndarray, key: str) -> np.ndarray:
    """A lobe's pages in 3-D: PCA of their vectors, then EPOCHS rounds of relaxation in which
    each page is pulled toward its KNN nearest by cosine (weighted by it) and pushed from NEG
    seeded random pages (UMAP-style)."""
    n = len(v)
    if n < 4:
        return np.eye(3)[:n]
    x = v - v.mean(0)
    if n < x.shape[1]:  # PCA scores from the smaller Gram matrix: eigh of 384 x 384 is slow
        val, vec = np.linalg.eigh(x @ x.T)
        y = vec[:, -3:] * np.sqrt(np.maximum(val[-3:], 0))
    else:
        y = x @ np.linalg.eigh(x.T @ x)[1][:, -3:]
    y = (y - y.mean(0)) / (y.std() or 1) * 3
    nb, sim = _knn(v, KNN)
    i, j = np.repeat(np.arange(n), nb.shape[1]), nb.ravel()
    w = np.maximum(sim.ravel(), 0)
    w = w / (w.max() or 1)
    ii = np.repeat(np.arange(n), NEG)
    rng = np.random.default_rng(
        int.from_bytes(hashlib.blake2b(key.encode(), digest_size=8).digest(), "little")
    )
    # a column a coordinate (the sums are the ones `.sum(1)` took, in its order; a length-3
    # axis sums slowly)
    y = [np.ascontiguousarray(y[:, c]) for c in range(3)]
    for e in range(EPOCHS):
        d = [c[i] - c[j] for c in y]
        f = -2 * w / (1 + (d[0] * d[0] + d[1] * d[1] + d[2] * d[2]))
        jj = rng.integers(0, n, len(ii))
        dn = [c[ii] - c[jj] for c in y]
        d2 = dn[0] * dn[0] + dn[1] * dn[1] + dn[2] * dn[2]
        f2 = 2 / ((0.001 + d2) * (1 + d2))
        diff = ii != jj
        for c in range(3):
            g = np.clip(f * d[c], -4, 4)
            dy = (
                np.bincount(i, g, n)
                - np.bincount(j, g, n)
                + np.bincount(ii, np.clip(f2 * dn[c], -4, 4) * diff, n)
            )
            y[c] = y[c] + (1 - e / EPOCHS) * dy / nb.shape[1]
    return np.stack(y, 1)


@settings(max_examples=15, deadline=None)
@given(
    st.integers(0, 10**6),
    st.lists(st.sampled_from([1, 3, 4, 5, 30, 60]), min_size=1, max_size=5),
    st.sampled_from([np.float32, np.float64]),
)
def test_embed_many_is_each_lobe_alone(seed, sizes, dtype):
    """R58 T8i: the relaxation of several lobes in one array gives each lobe the 3-D map the T8h
    `_embed` gave it alone, bit for bit (lobes of under 4 pages, the Gram-matrix PCA and the
    covariance one, both float widths)."""
    rng = np.random.default_rng(seed)
    vs = []
    for n in sizes:
        v = rng.normal(size=(n, 24)) + rng.normal(size=24)
        vs.append((v / np.linalg.norm(v, axis=1, keepdims=True)).astype(dtype))
    keys = [f"lobe-{seed}-{t}" for t in range(len(sizes))]
    got = brainmap._embed_many(vs, keys)
    for v, key, g in zip(vs, keys, got, strict=True):
        want = _embed_t8h(v, key)
        assert g.dtype == want.dtype and np.array_equal(g, want)
        assert np.array_equal(brainmap._embed(v, key), want)
