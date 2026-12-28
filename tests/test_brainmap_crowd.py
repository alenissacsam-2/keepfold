"""T8g: the first layout of a crowd (CROWD_MIN pages in a region): snapped pages take their
spots together, from a grid of the region's samples; the pair search is the old one with lookups
for searches; below CROWD_MIN the layout is the old one."""

from types import SimpleNamespace

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st
from test_brainmap import _arr, _brain, _note, _overlaps, _write_vectors, _xyz, made  # noqa: F401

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
    off = np.array(
        [(x * dim[1] + y) * dim[2] + z for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1)]
    )
    out = []
    for s in range(0, max(len(q), 1), 1024):
        qs = q[s : s + 1024]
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
    """T8h: a few rows scan every sample (no grid walk); samples on one spot tie by index."""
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


def test_link_waves_cut_the_order_so_a_wave_never_reads_its_own_pages():
    """R58b: a page's wave is one after its latest earlier linked page's; waves keep the order."""

    class T:
        nbrs = [[1], [0, 2], [1], [5], [], [3]]  # a chain 0-1-2, a pair 3-5, a loner 4

    order = [0, 1, 2, 3, 4, 5]
    waves = brainmap.placement._link_waves(T, order)
    assert waves == [[0, 3, 4], [1, 5], [2]]
    assert sorted(r for w in waves for r in w) == order
    assert brainmap.placement._link_waves(T, [2, 1, 0]) == [[2], [1], [0]]  # the order rules
    assert brainmap.placement._link_waves(T, []) == []


def test_pages_without_vectors_land_where_one_at_a_time_puts_them(made, monkeypatch):  # noqa: F811
    """R58b: pages with no vector, linked in chains, are placed a wave at a time: the same
    positions as one page after another."""
    root, vecs = made
    for k in range(3):
        for i in range(1, 30):  # p-k-i links p-k-(i-1): chains of pages, two in three vectorless
            _note(
                root,
                "notes",
                f"p-{k}-{i:02d}",
                {"kind": "note", "related": f'["[[hub-{k}]]", "[[p-{k}-{i - 1:02d}]]"]'},
            )
    keep = {i: v for i, v in vecs.items() if not (i.startswith("p-") and int(i[-2:]) % 3)}
    (root / CACHE).unlink()
    _write_vectors(root, keep)
    waves = _xyz(_brain(root, relayout=True))
    monkeypatch.setattr(brainmap.placement, "_link_waves", lambda t, order: [[r] for r in order])
    alone = _xyz(_brain(root, relayout=True))
    assert waves == alone


def _snap_case(n_snapped):
    """A region of 400 samples, 40 pages in it, the first `n_snapped` pushed far off."""
    rng = np.random.default_rng(3)
    q = rng.uniform(0, 1, (400, 3))
    pos = q[rng.choice(400, 40, replace=False)].copy()
    pts = pos[:n_snapped] + 0.4
    placer = SimpleNamespace(
        pos=pos,
        regions={0: (0, 0, None, None, q)},
        grid=lambda k: brainmap._grid(q, 16),
        spacing=lambda k: 0.1,
    )
    return placer, q, pts


def test_r58c_a_few_snapped_pages_are_put_back_together_and_on_distinct_samples(monkeypatch):
    """R58c: from SNAP_BATCH snapped pages of a region, `snap_back` takes `_clearest` (all at once,
    no two on one sample); under it the one-at-a-time search runs and `_clearest` does not."""
    calls = []
    real = brainmap._clearest
    monkeypatch.setattr(brainmap, "_clearest", lambda *a: calls.append(1) or real(*a))
    n = brainmap.SNAP_BATCH
    placer, q, pts = _snap_case(n)
    brainmap.snap_back(placer, 0, pts, np.arange(n), np.arange(40))
    assert calls == [1]
    got = placer.pos[:n]
    on = [int(np.argmin(np.abs(q - g).max(1))) for g in got]  # (positions are rounded to 5 places)
    assert all(np.abs(q[o] - g).max() < 1e-5 for o, g in zip(on, got, strict=True))
    assert len(set(on)) == n
    placer, q, pts = _snap_case(n - 1)
    brainmap.snap_back(placer, 0, pts, np.arange(n - 1), np.arange(40))
    assert calls == [1]
    assert all(np.abs(q - g).max(1).min() < 1e-5 for g in placer.pos[: n - 1])
