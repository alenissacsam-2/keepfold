"""Nearest-sample search in 3-D, by a dense scan for few points and a hashed grid for many.

`_nearest` gives each point its closest region sample, `_spots` its `k` closest; `_clearest`
takes, for a page pushed out of its region, the near sample with the most room round it."""

from __future__ import annotations

import numpy as np

from . import page_room

__all__ = ["NEAR_DENSE", "_scan", "_nearest", "_grid", "_cells", "_near2", "_spots", "_clearest"]

NEAR_DENSE = 1 << 21  # points x samples below which _nearest scans each point against every sample


def _scan(q: np.ndarray, p: np.ndarray) -> np.ndarray:
    """`_nearest` by scanning every sample for each point: `((q - x) ** 2).sum(1).argmin()`, the
    same sums in the same order, by columns (numpy sums a length-3 axis slowly)."""
    q0, q1, q2 = (np.ascontiguousarray(q[:, i]) for i in range(3))
    out = np.empty(len(p), np.int64)
    for k, (x, y, z) in enumerate(p):
        d = q0 - x
        d *= d
        e = q1 - y
        e *= e
        d += e
        e = q2 - z
        e *= e
        d += e
        out[k] = d.argmin()
    return out


def _nearest(q: np.ndarray, p: np.ndarray) -> np.ndarray:
    """Index in `q` (M x 3) of the row nearest each row of `p` (a lower index on a tie). The
    samples are grouped by a coarse grid (about 64 a group, each with its bounding box): a point
    scans the group whose box is nearest, then only the groups whose box is nearer than what it
    found. (A dense `p x q` distance matrix was GBs, and most of the build's time, at 3k pages:
    a 60,000 sample region, with the points it snaps often far from it.)"""
    q, p = np.asarray(q, float), np.asarray(p, float)
    if len(p) * len(q) <= NEAR_DENSE:  # a few points (most settle calls snap one): the grid costs
        return _scan(q, p)  # more than a scan
    lo, ext = q.min(0), q.max(0) - q.min(0)
    side = max(float(np.prod(np.maximum(ext, 1e-9)) * 64 / len(q)) ** (1 / 3), 1e-9)
    dims = np.floor(ext / side).astype(np.int64) + 1
    c = np.floor((q - lo) / side).astype(np.int64)
    key = (c[:, 0] * dims[1] + c[:, 1]) * dims[2] + c[:, 2]
    order = np.argsort(key, kind="stable")  # a group's samples stay in index order
    start = np.unique(key[order], return_index=True)[1]
    end = np.append(start[1:], len(q))
    qs = q[order]
    gl, gh = np.minimum.reduceat(qs, start, axis=0), np.maximum.reduceat(qs, start, axis=0)
    best, arg = np.full(len(p), np.inf), np.zeros(len(p), np.int64)

    def scan(g: int, rows: np.ndarray) -> None:
        idx = order[start[g] : end[g]]
        d = ((qs[start[g] : end[g]][None] - p[rows][:, None]) ** 2).sum(2)
        k = d.argmin(1)
        dk, ik = d[np.arange(len(rows)), k], idx[k]
        win = (dk < best[rows]) | ((dk == best[rows]) & (ik < arg[rows]))
        best[rows[win]], arg[rows[win]] = dk[win], ik[win]

    for a in range(0, len(p), 256):
        rows = np.arange(a, min(a + 256, len(p)))
        gap = np.maximum(np.maximum(gl[None] - p[rows][:, None], p[rows][:, None] - gh[None]), 0)
        lb = (gap * gap).sum(2)  # squared distance from each point to each group's box
        first = lb.argmin(1)
        for g in np.unique(first):
            scan(g, rows[first == g])
        for g in range(len(start)):
            todo = np.flatnonzero((lb[:, g] <= best[rows]) & (first != g))
            if len(todo):
                scan(g, rows[todo])
    return arg


def _grid(x: np.ndarray, per: float):
    """A hash of the points `x` by cubic cells of about `per` points each, as (lo, side, dims,
    order, start): the points of cell c are `order[start[c]:start[c + 1]]`."""
    lo, ext = x.min(0), np.maximum(x.max(0) - x.min(0), 1e-9)
    side = max(float(np.prod(ext) * per / len(x)) ** (1 / 3), 1e-9)
    dims = np.floor(ext / side).astype(np.int64) + 1
    c = np.floor((x - lo) / side).astype(np.int64)
    key = (c[:, 0] * dims[1] + c[:, 1]) * dims[2] + c[:, 2]
    order = np.argsort(key, kind="stable")
    return lo, side, dims, order, np.searchsorted(key[order], np.arange(int(dims.prod()) + 1))


def _cells(g, y: np.ndarray, reach: int = 1):
    """The points of the grid `g` in the cell of each row of `y` and the cells within `reach` of
    it (the nearest cell of the grid, for a row outside it): (row, point) pairs, the rows
    ascending, and each row's count. Every point within `reach` cell sides of a row is among its
    row's."""
    lo, side, dims, order, start = g
    c = np.clip(np.floor((y - lo) / side).astype(np.int64), 0, dims - 1)
    r = range(-reach, reach + 1)
    off = np.array([(a, b, d) for a in r for b in r for d in r])
    cc = c[:, None] + off[None]  # S x cells x 3
    ok = ((cc >= 0) & (cc < dims)).all(2)
    cc = np.clip(cc, 0, dims - 1)
    key = (cc[..., 0] * dims[1] + cc[..., 1]) * dims[2] + cc[..., 2]
    cnt = np.where(ok, start[key + 1] - start[key], 0).ravel()
    at = np.repeat(np.arange(cnt.size), cnt)
    within = np.arange(cnt.sum()) - np.repeat(np.cumsum(cnt) - cnt, cnt)
    return (
        at // len(off),
        order[start[key.ravel()[at]] + within],
        cnt.reshape(-1, len(off)).sum(1),
    )


def _near2(c: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Squared distances from each row of `c` (S x 3) to each column of `x` (3 x M), S x M, the
    sum of squares in the order `.sum(2)` of the S x M x 3 differences took."""
    d = (c[:, 0, None] - x[0]) ** 2
    d += (c[:, 1, None] - x[1]) ** 2
    d += (c[:, 2, None] - x[2]) ** 2
    return d


def _spots(q: np.ndarray, gq, x: np.ndarray, k: int = page_room.APART_SPOTS) -> np.ndarray:
    """The `k` rows of `q` (`gq` its grid) nearest each row of `x`, as indices, nearest first:
    from the cells within 1, then 2, then 4 cell sides of a row while some of the `k` may lie
    farther, and then from all of `q`."""
    out = np.empty((len(x), k), np.int64)
    if len(q) > k and len(x) * (25 + 0.02 * len(q)) < 1000:  # a few rows: every sample for each
        qc = np.ascontiguousarray(q.T)  # (the grid below costs 0.4 ms to walk; the sums are
        for t in range(len(x)):  # `.sum(1)`'s, in its order)
            d2 = (qc[0] - x[t, 0]) ** 2
            d2 += (qc[1] - x[t, 1]) ** 2
            d2 += (qc[2] - x[t, 2]) ** 2
            cut = np.flatnonzero(d2 <= np.partition(d2, k - 1)[k - 1])
            out[t] = cut[np.argsort(d2[cut], kind="stable")][:k]
        return out
    todo = np.arange(len(x))
    for reach in (1, 2, 4, 0):
        if not len(todo):
            break
        if not reach:  # the few left: every sample
            for t in todo:
                out[t] = np.argsort(((q - x[t]) ** 2).sum(1), kind="stable")[:k]
            break
        r, i, cnt = _cells(gq, x[todo], reach)
        at = np.arange(len(r)) - (np.cumsum(cnt) - cnt)[r]  # a column in the row's
        d2 = np.full((len(todo), max(int(cnt.max(initial=0)), k)), np.inf)
        ids = np.full(d2.shape, -1)
        d2[r, at], ids[r, at] = ((q[i] - x[todo][r]) ** 2).sum(1), i
        top = np.argpartition(d2, k - 1, axis=1)[:, :k]
        top = np.take_along_axis(
            top, np.argsort(np.take_along_axis(d2, top, 1), axis=1, kind="stable"), 1
        )
        got = np.take_along_axis(d2, top, 1)
        sure = got[:, -1] <= (reach * gq[1]) ** 2
        out[todo[sure]] = np.take_along_axis(ids, top, 1)[sure]
        todo = todo[~sure]
    return out


def _clearest(q: np.ndarray, gq, cur: np.ndarray, own: np.ndarray, x: np.ndarray) -> np.ndarray:
    """For each row of `x` (a page pushed out of its region) the one of its APART_SPOTS nearest
    samples in `q` (`gq` its grid) farthest from the pages `cur` (all the rows but its own, `own`
    its index), up to one cell of a grid of `cur` (about a page's room) away, and no two on the
    same sample: all the pages at once, where a one at a time search measures every page."""
    nn = _spots(q, gq, x)  # S x k
    c = q[nn]  # S x k x 3
    gp = _grid(cur, 1.0)
    flat, who = c.reshape(-1, 3), np.repeat(own, c.shape[1])
    clear = np.full(len(flat), gp[1] ** 2)  # no page in its cells: this clear
    for a in range(0, len(flat), 4000):
        r, i, cnt = _cells(gp, flat[a : a + 4000])
        d2 = np.where(
            i == who[a : a + 4000][r], np.inf, ((cur[i] - flat[a : a + 4000][r]) ** 2).sum(1)
        )
        some = np.flatnonzero(cnt)
        clear[a + some] = np.minimum(
            np.minimum.reduceat(d2, (np.cumsum(cnt) - cnt)[some]), clear[a + some]
        )
    taken, out = set(), np.empty((len(x), 3))
    order = np.argsort(-clear.reshape(c.shape[:2]), axis=1, kind="stable")
    for t in range(len(order)):
        rank = order[t]
        j = next((j for j in rank if nn[t, j] not in taken), rank[0])  # no two on one sample
        taken.add(nn[t, j])
        out[t] = c[t, j]
    return out
