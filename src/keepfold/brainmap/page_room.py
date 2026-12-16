"""Room between pages: no two points stack and no two drawn discs overlap at rest.

`_room_many` pushes new points off every other page by a hashed grid; `_apart_many` pushes
overlapping discs apart after each page's size is known (`_radii`). Both call back into
the build to snap pushed points into their region."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from . import seeded

__all__ = [
    "CROWD_MIN",
    "ROOM",
    "ROOM_ROUNDS",
    "RELAX",
    "RELAX_ROUNDS",
    "DOT",
    "HUB_SHARE",
    "DRAWN_PX",
    "TIGHT",
    "APART_ROUNDS",
    "APART_SLACK",
    "APART_SPOTS",
    "REPAIR",
    "_hashed",
    "_pairs",
    "_hashed_seg",
    "_NX",
    "_NY",
    "_pairs_seg",
    "_room",
    "_room_many",
    "_radii",
    "_apart",
    "_apart_many",
]

# a region's pages placed by their links or by chance (no vector): from CROWD_MIN of them they are
# spread over its samples rank for rank (`_level`). Placed by the mean of their neighbours they
# pile up, at 50k in 7% of the region, and the push rounds below cannot open them in time
CROWD_MIN = 20_000

ROOM, ROOM_ROUNDS = 0.35, 10  # new points keep ROOM x their region's spacing apart; push rounds

# a full layout pushes every page RELAX x its region's spacing from the rest: clumps open and
# gaps fill (3 Dec, the owner's 6,331 pages: median nearest page 0.38 -> 0.69 of the even
# spacing, the volume over 1.5 spacing from any page 4.1% -> 0.1%; with FILL_OT 0.7)
RELAX, RELAX_ROUNDS = 0.7, 30

# no two pages' discs overlap at rest (4 Dec, the owner's ask): a page's disc as brain3d.js draws
# it in the default style, DOT = node scale, base px, amplitude px (x the importance percentile
# ^ 20), a hub's scale (a hub: the top HUB_SHARE of its lobe by weight, 2+ links), smallest and
# largest px; DRAWN_PX layout units a CSS px at the home camera (an 800-px-tall stage framing
# the brain, a lobe drawn 1 - TIGHT of its layout size: 0.00347, rounded up; framing the stem's
# sites too it is 0.0059, which cost meaning kept 0.58 -> 0.52 on the owner's brain);
# APART_ROUNDS pushes at most, each APART_SLACK past the contact; a page pushed out of its
# region takes the clearest of its APART_SPOTS nearest region samples
DOT, HUB_SHARE, DRAWN_PX, TIGHT = (0.9, 3.0, 20.8, 1.5, 1.5, 36.0), 0.05, 0.0035, 0.3

APART_ROUNDS, APART_SLACK, APART_SPOTS = 60, 0.1, 24

REPAIR = 0.15  # once per stored layout (no "room" mark): its points this close to another move


def _hashed(p: np.ndarray, w: float, stable: bool = True):
    """A hash of the points `p` by cubic cells of side `w`: (key of each point's cell, the points
    sorted by it, each cell's first index in that order (None where there are too many cells for
    a lookup: then the sorted keys), the cell counts a side plus 2, the columns of `p`)."""
    cols = np.ascontiguousarray(p.T)  # by rows of coordinates, and in float (whole numbers
    c = np.floor(cols / w)  # below 2^53 are exact: the same keys as int64 sums, in a third
    c -= c.min(1)[:, None] - 1  # of the time)
    dim = c.max(1).astype(np.int64) + 2
    key = ((c[0] * dim[1] + c[1]) * dim[2] + c[2]).astype(np.int64)
    o = np.argsort(key, kind="stable" if stable else "quicksort")
    cells = int(dim.prod())
    first = sk = None
    if cells <= 1 << 22:  # where each cell's first index is a lookup, not a search
        first = np.zeros(cells + 1, np.int64)
        np.cumsum(np.bincount(key, minlength=cells), out=first[1:])
    else:
        sk = key[o]
    return key, o, first, sk, dim, cols


def _pairs(
    p: np.ndarray,
    h: float,
    q: np.ndarray,
    cache: dict | None = None,
    cell: float | None = None,
    stable: bool = True,
):
    """Pairs (a, b) of distinct points of `p` closer than `h`, a among the indices `q`, and
    p[a] - p[b]: a grid hash of cells h, each a searched in its 27 cells. With `cell` (h or
    more) the cells are that big (a few queries among many points: one hash serves several `h`),
    and with `cache` (a dict the caller keeps while `p` stays the same) a hash is made once a
    cell size. The same pairs either way; their order follows the cells, and a hash that is not
    `stable` orders a cell's points by chance."""
    w = h if cell is None else cell
    g = cache.get(w) if cache is not None else None
    if g is None:
        g = _hashed(p, w, stable)
        if cache is not None:
            cache[w] = g
    key, o, first, sk, dim, cols = g
    look = first is not None
    # a cell and its two neighbours along z are consecutive keys: nine ranges, not 27
    off = np.array([(x * dim[1] + y) * dim[2] for x in (-1, 0, 1) for y in (-1, 0, 1)])
    out = []
    # in blocks of queries: the candidates of a crowded cell grow as n^2 (GBs at 50k pages)
    for s in range(0, max(len(q), 1), 1024):
        qs = q[s : s + 1024]
        nk = key[qs][:, None] + off
        if look:
            lo, cnt = first[nk - 1].ravel(), (first[nk + 2] - first[nk - 1]).ravel()
        else:
            lo = np.searchsorted(sk, nk - 1).ravel()
            cnt = np.searchsorted(sk, nk + 2).ravel() - lo
        a = np.repeat(qs, cnt.reshape(-1, 9).sum(1))
        b = o[np.repeat(lo - np.cumsum(cnt) + cnt, cnt) + np.arange(cnt.sum())]
        d = [x[a] - x[b] for x in cols]  # the squares summed in the order `.sum(1)` took
        m = (a != b) & (d[0] * d[0] + d[1] * d[1] + d[2] * d[2] < h * h)
        out.append((a[m], b[m], np.stack([x[m] for x in d], 1)))
    return tuple(np.concatenate(x) for x in zip(*out, strict=True))


def _hashed_seg(p: np.ndarray, seg: np.ndarray, w: np.ndarray, stable: bool = True):
    """`_hashed` for several point sets at once: `seg` (non-decreasing, so each set is a run of
    rows) names each point's set and `w` is the cell side a set. A set's cells are a block of
    keys of its own (its own minimum, counts and base), so a cell never mixes two sets. Returns
    (key, order, first, sorted keys, each point's cell counts along y and z, columns of `p`)."""
    cols = np.ascontiguousarray(p.T)
    c = np.floor(cols / w[seg])  # the same quotient as the scalar divide of `_hashed`
    starts = np.r_[0, np.flatnonzero(seg[1:] != seg[:-1]) + 1]
    gid = np.repeat(np.arange(len(starts)), np.diff(np.r_[starts, len(seg)]))
    c -= (np.minimum.reduceat(c, starts, axis=1) - 1)[:, gid]
    dim = np.maximum.reduceat(c, starts, axis=1).astype(np.int64) + 2
    cells = dim.prod(0)
    base = np.cumsum(cells) - cells
    d1, d2 = dim[1][gid], dim[2][gid]
    key = ((c[0] * d1 + c[1]) * d2 + c[2]).astype(np.int64) + base[gid]
    o = np.argsort(key, kind="stable" if stable else "quicksort")
    total = int(cells.sum())
    first = sk = None
    if total <= 1 << 22:
        first = np.zeros(total + 1, np.int64)
        np.cumsum(np.bincount(key, minlength=total), out=first[1:])
    else:
        sk = key[o]
    return key, o, first, sk, d1, d2, cols


_NX, _NY = np.repeat([-1, 0, 1], 3), np.tile([-1, 0, 1], 3)


def _pairs_seg(
    p: np.ndarray, seg: np.ndarray, w: np.ndarray, h: np.ndarray, q: np.ndarray, stable: bool = True
):
    """`_pairs` over several point sets at once (`seg` as in `_hashed_seg`; `w` the cell side and
    `h` the search radius a set, `w >= h`): per set the pairs (a, b) of `_pairs(p of the set, h,
    its queries, cell=w)`, in `q` order (query by query, each one's 9 ranges in turn), and none
    across sets. `q` lists the sets' queries one set after another."""
    if not len(q):
        return np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros((0, 3))
    key, o, first, sk, d1, d2, cols = _hashed_seg(p, seg, w, stable)
    out = []
    for s in range(0, len(q), 1024):
        qs = q[s : s + 1024]
        nk = key[qs][:, None] + (_NX * d1[qs][:, None] + _NY) * d2[qs][:, None]
        if first is not None:
            lo, cnt = first[nk - 1].ravel(), (first[nk + 2] - first[nk - 1]).ravel()
        else:
            lo = np.searchsorted(sk, nk - 1).ravel()
            cnt = np.searchsorted(sk, nk + 2).ravel() - lo
        a = np.repeat(qs, cnt.reshape(-1, 9).sum(1))
        b = o[np.repeat(lo - np.cumsum(cnt) + cnt, cnt) + np.arange(cnt.sum())]
        d = [x[a] - x[b] for x in cols]
        hq = h[seg[a]]
        m = (a != b) & (d[0] * d[0] + d[1] * d[1] + d[2] * d[2] < hq * hq)
        out.append((a[m], b[m], np.stack([x[m] for x in d], 1)))
    return tuple(np.concatenate(x) for x in zip(*out, strict=True))


def _room(
    p: np.ndarray,
    move,
    h: float,
    keys: list[str],
    keep,
    rounds: int = ROOM_ROUNDS,
    group: np.ndarray | None = None,
    gap: float = 1.0,
) -> np.ndarray:
    """`_room_many` for one set of points."""
    return _room_many(
        p,
        np.array([0, len(p)]),
        move,
        np.array([h]),
        keys,
        keep,
        rounds,
        group,
        None if group is None else np.ones(1, bool),
        gap,
    )


def _room_many(
    p: np.ndarray,
    off: np.ndarray,
    move,
    h: np.ndarray,
    keys: list[str],
    keep,
    rounds: int = ROOM_ROUNDS,
    group: np.ndarray | None = None,
    grouped: np.ndarray | None = None,
    gap: float = 1.0,
) -> np.ndarray:
    """`p` (N x 3), the points of several sets one after another (set j is the rows
    `off[j]:off[j + 1]`; they never meet), with the points `move` (rows of `p`, set by set, each
    set's in the order `_room` takes them) pushed until none is within its set's `h[j]` of
    another: off a fixed point by the whole overlap, off another moving point by half (it moves
    the other half); a zero distance takes a direction seeded by both page ids (`keys`). After
    each round `keep(pts, idx)` returns the pushed points put back where they may be; at most
    `rounds` rounds. In a `grouped` set `group` (one label a point, -1 for none) keeps two
    points of different groups `gap` x `h` apart. A set with nothing left to push stops: every
    set goes as if it ran alone, and its pushes are added in the order `_room` adds them."""
    p = np.array(p, float)
    n, sets = len(p), len(off) - 1
    h = np.asarray(h, float)
    seg = np.repeat(np.arange(sets), np.diff(off))
    gs = np.zeros(sets, bool) if grouped is None else np.asarray(grouped, bool)
    w = np.where(gs, max(gap, 1) * h, h)  # the search radius, and the cell side
    move = np.asarray(move, np.int64)
    moving = np.zeros(n, bool)
    moving[move] = True
    ask = move
    live = np.zeros(sets, bool)
    live[seg[ask]] = True
    for _ in range(rounds):
        if not len(ask):
            break
        a, b, d, need = _overlaps(p, seg, ask, live, h=h, w=w, gs=gs, group=group, gap=gap)
        if not len(a):
            break
        live = np.zeros(sets, bool)
        live[seg[a]] = True
        asked = np.zeros(n, bool)
        asked[ask] = True
        m = moving[b] & ~asked[b]  # the other half, for a moving point not asked this round
        a, b, d = np.concatenate([a, b[m]]), np.concatenate([b, a[m]]), np.concatenate([d, -d[m]])
        need = np.concatenate([need, need[m]])
        dist = np.linalg.norm(d, axis=1)
        u = _directions(d, dist, a, b, keys)
        dp = np.zeros_like(p)
        np.add.at(dp, a, ((need - dist) * np.where(moving[b], 0.5, 1.0))[:, None] * u)
        ask = np.unique(a)
        p[ask] = keep(p[ask] + dp[ask], ask)
    return p


def _overlaps(p, seg, ask, live, *, h, w, gs, group, gap):
    """The pairs (a, b, their offset, the distance they need) that a round must push apart:
    points of `ask` and the live sets they meet. In a grouped set two points of different groups
    need `gap` x `h`."""
    act = np.flatnonzero(live[seg])  # a finished set is left out of the hash
    a, b, d = _pairs_seg(p[act], seg[act], w, w, np.searchsorted(act, ask))
    a, b = act[a], act[b]  # a new overlap has a point pushed last round in it
    need = h[seg[a]]
    if gs.any():
        need = np.where(
            gs[seg[a]] & (group[a] >= 0) & (group[b] >= 0) & (group[a] != group[b]),
            gap * h[seg[a]],
            need,
        )
        m = ~gs[seg[a]] | ((d * d).sum(1) < need * need)
        a, b, d, need = a[m], b[m], d[m], need[m]
    return a, b, d, need


def _directions(d, dist, a, b, keys) -> np.ndarray:
    """The unit push direction of each pair; a zero distance takes a direction seeded by both
    page ids (`keys`)."""
    u = d / np.maximum(dist, 1e-12)[:, None]
    z = np.flatnonzero(dist < 1e-9)
    if len(z):
        u[z] = seeded._unit(
            np.array([seeded._u(f"room:{keys[i]}", 3) for i in a[z]])
            - np.array([seeded._u(f"room:{keys[i]}", 3) for i in b[z]])
        )
    return u


def _radii(weight: np.ndarray, deg: np.ndarray, pl: np.ndarray) -> np.ndarray:
    """Each page's drawn radius in layout units, as brain3d.js's sizeOf draws it with DOT: its
    importance the percentile of its float32 `weight` (ties at their mean rank), a hub the top
    HUB_SHARE of its lobe by weight (ties by index) with 2+ links."""
    n = len(weight)
    w = np.clip(weight, 0, 1).astype(np.float32)
    o = np.lexsort((np.arange(n), w))
    _, first, cnt = np.unique(w[o], return_index=True, return_counts=True)
    q = np.empty(n)
    q[o] = np.repeat(first + (cnt - 1) / 2, cnt) / max(n - 1, 1)
    hub = np.zeros(n, bool)
    o = np.lexsort((np.arange(n), -w, pl))
    _, first, cnt = np.unique(pl[o], return_index=True, return_counts=True)
    for f, c in zip(first.tolist(), cnt.tolist(), strict=True):
        top = o[f : f + math.ceil(c * HUB_SHARE)]
        hub[top[deg[top] >= 2]] = True
    sc, base, amp, hk, lo, hi = DOT
    s = sc * (base + amp * q**20)
    s = np.where(hub, np.maximum(s, sc * base * (1.6 + 0.4 * q)) * hk, s)
    return np.clip(s, lo, hi) / 2 * DRAWN_PX


def _apart(
    p: np.ndarray,
    rad: np.ndarray,
    keys: list[str],
    keep,
    still: np.ndarray | None = None,
    h: float = 0.0,
    rounds: int = APART_ROUNDS,
) -> np.ndarray:
    """`_apart_many` for one set of points."""
    return _apart_many(p, np.array([0, len(p)]), rad, keys, keep, still, np.array([h]), rounds)


def _apart_many(
    p: np.ndarray,
    off: np.ndarray,
    rad: np.ndarray,
    keys: list[str],
    keep,
    still: np.ndarray | None = None,
    h: np.ndarray | None = None,
    rounds: int = APART_ROUNDS,
) -> np.ndarray:
    """`p` (N x 3), the points of several sets one after another (set j is the rows
    `off[j]:off[j + 1]`; they never meet), each pushed until no two points are closer than the
    sum of their radii `rad`, and none closer than its `h[j]` to a point not `still` (plus 2e-5,
    so 5-decimal rounding keeps them apart): each of a pair moves its share of the overlap and
    APART_SLACK more, the other's radius over both (a small page moves off a hub), except that
    a `still` point moves only off another still one; a zero distance takes a direction seeded
    by both page ids (`keys`). After each round `keep(pts, idx)` returns the pushed points
    (rows `idx` of `p`, the sets one after another) put back where they may be; at most
    `rounds` rounds. A set with no pair overlapping stops, and is never searched or pushed
    again: every set goes as if it ran alone. Pairs come from grid searches: a point within
    twice the 90th-percentile radius (or `h`) of another (`t` the quantile or `h` / 2); a
    bigger page ("big", over `t`) out to its own radius plus `t`, in tiers of radius doubling,
    and among the bigs out to twice the largest. After the first round only the points in a
    pair that still overlapped are searched from (a pair that did not overlap and whose points
    did not move cannot now), and every big is searched from, since its partner may be a point
    that moved."""
    p = np.array(p, float)
    n, sets = len(p), len(off) - 1
    h = np.zeros(sets) if h is None else np.asarray(h, float)
    seg = np.repeat(np.arange(sets), np.diff(off))
    still_ = np.zeros(n, bool) if still is None else still
    tiers = _big_tiers(rad, off, h)
    live = tiers.live
    ask = np.flatnonzero(live[seg])
    for _ in range(rounds):
        if not len(ask):
            break
        found = _candidate_pairs(p, seg, ask, live, tiers)
        lo, hi, d, dist, need = _overlapping(p, found, rad, still_, h, seg)
        live = np.zeros(sets, bool)
        live[seg[lo]] = True  # a set with no overlap stops, as `_apart` broke off
        if not len(lo):
            break
        ask = np.unique(np.concatenate([lo, hi]))
        u = _directions(d, dist, lo, hi, keys)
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


@dataclass
class _Tiers:
    """What `_apart_many` takes from each set alone: which sets are live, the cell side of the
    main search, the pages bigger than their set's 90th-percentile radius (`brow`) with the
    radius tier of each (`btier`), the cell side of each tier's search, and of the bigs' own."""

    live: np.ndarray
    main: np.ndarray
    r2: np.ndarray
    brow: np.ndarray
    btier: np.ndarray
    taus: dict


def _big_tiers(rad: np.ndarray, off: np.ndarray, h: np.ndarray) -> _Tiers:
    """The per-set numbers `_apart` took from the set alone."""
    sets = len(off) - 1
    live = np.zeros(sets, bool)
    t, r2, hk = np.zeros(sets), np.zeros(sets), {}
    brow, btier = [], []
    for j in range(sets):
        lo, hi = int(off[j]), int(off[j + 1])
        if hi - lo < 2 or rad[lo:hi].max() <= 0:
            continue
        live[j], rj = True, rad[lo:hi]
        t[j] = max(float(np.quantile(rj, 0.9)), h[j] / 2)
        big = np.flatnonzero(rj > t[j])
        tier = np.ceil(np.log2(rj[big] / t[j])).astype(int)
        for k in np.unique(tier):
            hk[j, k] = float(rj[big[tier == k]].max()) + t[j] + 4e-5
        brow.append(lo + big)
        btier.append(tier)
        r2[j] = 2 * float(rj.max()) + 4e-5
    brow = np.concatenate(brow) if brow else np.zeros(0, np.int64)
    btier = np.concatenate(btier) if btier else np.zeros(0, int)
    main = 2 * t + 4e-5
    taus = {}
    for tau in np.unique(btier).tolist():  # a set without the tier has a cell side of its own
        taus[tau] = main.copy()
    for (j, tau), v in hk.items():
        taus[tau][j] = v
    return _Tiers(live, main, np.where(live, r2, main), brow, btier, taus)


def _candidate_pairs(p, seg, ask, live, tiers: _Tiers) -> list:
    """Pairs (a, b, offset) that may overlap, from grid searches: points near another within the
    main cell side; each big out to its tier's reach; bigs among bigs out to twice the largest.
    After the first round only the points in a pair that still overlapped are searched from, and
    every big is, since its partner may be a point that moved."""
    act = np.flatnonzero(live[seg])  # a finished set is left out of every hash
    pa, sa = p[act], seg[act]
    x, y, d = _pairs_seg(pa, sa, tiers.main, tiers.main, np.searchsorted(act, ask), False)
    found = [(act[x], act[y], d)]
    moving = np.zeros(len(p), bool)
    moving[ask] = True
    bs = tiers.brow[live[seg[tiers.brow]]]
    for tau, hw in tiers.taus.items():
        mem = tiers.brow[(tiers.btier == tau) & live[seg[tiers.brow]]]
        mov = mem[moving[mem]]
        if len(mov):  # a big in `ask`: every page near it
            x, y, d = _pairs_seg(pa, sa, hw, hw, np.searchsorted(act, mov), False)
            found.append((act[x], act[y], d))
        rest = mem[~moving[mem]]
        if len(rest):  # a big that did not move: the pages in `ask` near it
            s = np.sort(np.concatenate([ask, rest]))
            x, y, d = _pairs_seg(p[s], seg[s], hw, hw, np.searchsorted(s, rest), False)
            found.append((s[x], s[y], d))
    if moving[bs].any():  # bigs next to bigs, out to twice the largest
        x, y, d = _pairs_seg(p[bs], seg[bs], tiers.r2, tiers.r2, np.flatnonzero(moving[bs]), False)
        found.append((bs[x], bs[y], d))
    return found


def _needed(x, y, rad, still_, h, seg) -> np.ndarray:
    """The distance each pair of pages `x`, `y` needs: the sum of radii, or their set's `h`
    unless both are still."""
    need = rad[x] + rad[y]
    if h.any():
        need = np.where(still_[x] & still_[y], need, np.maximum(need, h[seg[x]]))
    return need


def _overlapping(p, found: list, rad, still_, h, seg):
    """The pairs of `found` that overlap, once each: (a, b, their offset, its length, the
    distance they need, plus 2e-5 so 5-decimal rounding keeps them apart)."""
    n = len(p)
    keep_pairs = []
    for x, y, d in found:  # the pairs that may overlap (a hair loose; exact test below)
        need = _needed(x, y, rad, still_, h, seg)
        m = (d * d).sum(1) < ((need + 2e-5) * (1 + 1e-9)) ** 2
        keep_pairs.append((x[m], y[m]))
    a, b = (np.concatenate(c) for c in zip(*keep_pairs, strict=True))
    lo, hi = np.divmod(np.unique(np.minimum(a, b) * n + np.maximum(a, b)), n)
    d = p[lo] - p[hi]
    dist = np.linalg.norm(d, axis=1)
    need = _needed(lo, hi, rad, still_, h, seg) + 2e-5
    m = dist < need
    return lo[m], hi[m], d[m], dist[m], need[m]
