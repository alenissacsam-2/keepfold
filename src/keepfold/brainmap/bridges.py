"""Fibres between pages: bridges between lobes, similar-meaning pairs and each page's nearest.

A bridge is a lobe pair's closest page pair; a similar pair is two pages each among the
other's best by CSLS (2 cos - r(a) - r(b), r a page's mean cosine to its nearest). At most
MAX_AUTO of them are drawn at a page, the strongest first.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import neighbours, prune

__all__ = [
    "N_NEAR",
    "N_SIMILAR",
    "SIMILAR_Q",
    "BRIDGE_MIN",
    "N_BRIDGES",
    "CSLS_K",
    "MAX_AUTO",
    "_bridge_hits",
    "_bridge_hits_kept",
    "_bridges",
    "NearTable",
    "near_table",
    "similar_pairs",
    "cached_bridges",
    "pick_fibres",
]

N_NEAR, N_SIMILAR = 8, 5

SIMILAR_Q = 0.6  # similar fibres: mutual N_SIMILAR nearest, at least this quantile of their cosines

# bridges: each lobe pair's closest page pair, at least BRIDGE_MIN in cosine, the best N_BRIDGES
# (3 Dec, the owner's 1,431 lobe pairs: 45 bridges at 0.86, 60 at 0.85, 9 at 0.9)
BRIDGE_MIN, N_BRIDGES = 0.86, 60

# CSLS (2 cos - r(a) - r(b), r a page's mean cosine to its CSLS_K nearest) ranks similar pairs and
# bridges, so a generic page is not in every list (3 Dec, the owner's vault: k-occurrence skew
# 1.62 by cosine, 0.98 by CSLS); a page draws at most MAX_AUTO of them, the strongest
CSLS_K, MAX_AUTO = 10, 3


def _bridge_hits(x: np.ndarray, seg: np.ndarray, ends: np.ndarray, d: float):
    """Every pair of rows (i, j) of `x` in different lobes, i in the earlier one, with a dot
    product of at least BRIDGE_MIN - d. Over many rows, the cells of `prune` skip what cannot
    reach that (the pairs are the dense search's, ordered the same, their dot products from
    smaller matrix products)."""
    if len(x) >= neighbours.PRUNE_MIN and prune.usable(x):
        cells = prune.make_cells(x, neighbours._cell_count(len(x)))
        live = _live_cells(x, seg, ends, cells, BRIDGE_MIN - d)
        if _worth_pruning(live, ends, cells, len(x)):
            return _hits(x, seg, ends, d, (cells, live))
    return _hits(x, seg, ends, d, None)


BLOCK = 1024  # rows of a lobe searched against the later rows at once


def _live_cells(x, seg, ends, cells, low: float) -> dict[int, np.ndarray]:
    """For each block of a lobe's rows (by its first row), the cells that hold a row that can
    have a dot product of at least `low` with one of the block's rows."""
    xh, norm = prune.unit_rows(x)
    out = {}
    for a in range(len(seg)):
        for c in range(seg[a], ends[a], BLOCK):
            c2 = min(c + BLOCK, ends[a])
            out[c] = prune.upper(xh[c:c2], norm[c:c2], cells).max(0) >= low
    return out


def _worth_pruning(live: dict, ends, cells, n: int) -> bool:
    """Whether the cells skip enough rows to pay: the rows they keep, over all that the dense
    search takes, is at most `neighbours.PRUNE_GIVE_UP` (every live cell counted whole)."""
    kept = sum(int(cells.size[v].sum()) for v in live.values())
    return kept <= neighbours.PRUNE_GIVE_UP * len(live) * n


def _hits(x, seg, ends, d: float, pruned: tuple | None):
    """The pairs of `_bridge_hits`: the later lobes' rows against each lobe's, in blocks (`pruned`:
    the cells and the live ones of each block, which limit the later rows to the live cells')."""
    hits = [(np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0, np.float32))]
    for a in range(len(seg)):
        for c in range(seg[a], ends[a], BLOCK):
            c2 = min(c + BLOCK, ends[a])
            later = np.arange(ends[a], len(x))
            if pruned is not None:
                later = later[pruned[1][c][pruned[0].label[later]]]
            for s in range(0, len(later), 8192):
                rows = later[s : s + 8192]
                m = x[rows] @ x[c:c2].T
                f = np.flatnonzero(m >= BRIDGE_MIN - d)  # (a 2-D nonzero was 8 times slower)
                j, i = np.divmod(f, m.shape[1])
                hits.append((i + c, rows[j], m.ravel()[f]))
    return tuple(np.concatenate(h) for h in zip(*hits, strict=True))


def _bridge_hits_kept(
    memo: dict | None, keys: list[str], lobes: np.ndarray, x, lab, *, seg, ends, d
):
    """`_bridge_hits`, from the pairs of the last call (`memo["bhits"]`) when few rows came,
    went, changed vector or changed lobe: a pair between two rows that stayed is kept, and only
    the changed rows are searched again, each against every row."""
    dig = neighbours._digests(x) if len(keys) else np.zeros((0, 16), np.uint8)
    old = memo.get("bhits") if memo is not None else None
    got = _kept_hits(old, keys, dig, lobes, x, lab=lab, d=d) if old is not None else None
    if got is None:
        got = _bridge_hits(x, seg, ends, d)
    if memo is not None:
        memo["bhits"] = (list(keys), dig, lobes, *got)
    return got


def _kept_hits(old: tuple, keys: list[str], dig, lobes, x, *, lab, d: float):
    """The last call's pairs (`old`) brought up to date, or None when too many rows changed."""
    nr = len(keys)
    if old[0] == keys:
        com = np.arange(nr)
    else:
        oi = {key: i for i, key in enumerate(old[0])}
        com = np.array([oi.get(key, -1) for key in keys], np.int64)
    same = com >= 0
    same[same] = (old[1][com[same]] == dig[same]).all(1) & (old[2][com[same]] == lobes[same])
    fresh = np.flatnonzero(~same)
    if old[0] == keys and not len(fresh):
        return old[3:6]  # nothing came, went, changed vector or lobe
    if len(fresh) + len(old[0]) - int(same.sum()) > max(8, nr // 50):
        return None
    return _patched_hits(old, com, same, x, lab, d=d)


def _patched_hits(old: tuple, com: np.ndarray, same: np.ndarray, x, lab, *, d: float):
    """A pair between two rows that stayed is kept; only the changed rows are searched again,
    each against every row."""
    nr = len(x)
    fresh = np.flatnonzero(~same)
    to_new = np.full(len(old[0]), -1, np.int64)
    to_new[com[same]] = np.flatnonzero(same)
    i, j, v = to_new[old[3]], to_new[old[4]], old[5]
    ok = (i >= 0) & (j >= 0)
    i, j, v = i[ok], j[ok], v[ok]
    i, j = np.where(lab[i] < lab[j], i, j), np.where(lab[i] < lab[j], j, i)  # lobes moved
    if len(fresh):
        m = x[fresh] @ x.T
        r, c = np.nonzero(m >= BRIDGE_MIN - d)
        keep = (r_ := fresh[r]) != c
        keep &= lab[r_] != lab[c]
        r_, c, w = r_[keep], c[keep], m[r, c][keep]
        lo = np.where(lab[r_] < lab[c], r_, c)
        hi = np.where(lab[r_] < lab[c], c, r_)
        _, u = np.unique(lo * nr + hi, return_index=True)  # both ends changed: twice
        i, j, v = (
            np.concatenate([i, lo[u]]),
            np.concatenate([j, hi[u]]),
            np.concatenate([v, w[u]]),
        )
    return i, j, v


@dataclass
class _LobeRows:
    """The pages that may take part in a bridge, in lobe order, and what `_bridges` asks of
    them."""

    rows: np.ndarray  # page rows
    x: np.ndarray  # their vectors
    rr: np.ndarray  # their r10
    seg: np.ndarray  # each lobe's first row (in `x`)
    ends: np.ndarray  # and its end
    lab: np.ndarray  # each row's lobe
    la: np.ndarray  # linked row pairs (both ways), as rows of `x`
    lb: np.ndarray

    @property
    def ns(self) -> int:
        return len(self.seg)


def _lobe_rows(vec, rows, pl, links, n, *, r10) -> _LobeRows:
    x, nr, rr = vec[rows], len(rows), r10[rows].astype(np.float32)
    new = np.r_[True, np.diff(pl[rows]) != 0] if nr else np.zeros(0, bool)
    seg, lab = np.flatnonzero(new), np.cumsum(new) - 1  # each lobe's first row; each row's lobe
    at = np.full(n, -1, np.int64)
    at[rows] = np.arange(nr)
    la, lb = at[links[:, 0]], at[links[:, 1]]
    ok = (la >= 0) & (lb >= 0)
    la, lb = np.concatenate([la[ok], lb[ok]]), np.concatenate([lb[ok], la[ok]])
    return _LobeRows(rows, x, rr, seg, np.r_[seg[1:], nr], lab, la, lb)


def _bridges(
    vec: np.ndarray,
    rows: np.ndarray,
    pl: np.ndarray,
    links: np.ndarray,
    n: int,
    *,
    r10: np.ndarray,
    memo: dict | None = None,
    names: list[str] | None = None,
    lobes: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Each pair of lobes' best page pair by CSLS (2 cos - r10(a) - r10(b), `r10` by page)
    across them that is not a link (`rows`: the pages that may take part, in lobe order), among
    pairs of cosine BRIDGE_MIN or more; the N_BRIDGES best: (a, b, CSLS), best first. A matmul
    of the later lobes' rows against each lobe's (the upper triangle in wide blocks: one dense
    matmul of 1024-row blocks and a CSLS matrix was 3-4x slower at 20k pages), only the entries
    near BRIDGE_MIN or above scored; the result is the dense one's to the bit."""
    lr = _lobe_rows(vec, rows, pl, links, n, r10=r10)
    x = lr.x
    # a float32 cosine of unit rows moves by less than `d` with the matmul's shape (its sum order),
    # a CSLS by less than `big`: a lobe pair whose best row could move with it is settled by the
    # dense 1024-row blocks' own cosines, as before (tests/test_brain_groups.py's _old_bridges)
    d = 4 * x.shape[1] * 2.0**-24
    big = 2 * d + 1e-6
    i, j, v = (
        _bridge_hits(x, lr.seg, lr.ends, d)
        if names is None or lobes is None  # the kept pairs need both (cached_bridges passes both)
        else _bridge_hits_kept(memo, names, lobes, x, lr.lab, seg=lr.seg, ends=lr.ends, d=d)
    )
    best = _best_rows(lr, i, j, v, d=d, big=big)
    out = _best_partners(lr, best)
    return (
        np.array([a for _, a, _ in out], np.int64),
        np.array([b for _, _, b in out], np.int64),
        np.array([-c for c, _, _ in out]),
    )


def _best_rows(lr: _LobeRows, i, j, v, *, d: float, big: float) -> dict:
    """For each pair of lobes (numbered a * lobes + b), the row of the earlier lobe that holds
    its best bridge. A row sure to be best (no other within `big` in CSLS, cosine over
    BRIDGE_MIN + d) is taken as it is; the rest are measured again exactly."""
    nr, ns = len(lr.rows), lr.ns
    keep = ~np.isin(i * max(nr, 1) + j, lr.la * max(nr, 1) + lr.lb)
    i, j, v = i[keep], j[keep], v[keep]
    pair, score = lr.lab[i] * ns + lr.lab[j], 2 * v - lr.rr[i] - lr.rr[j]
    o = np.lexsort((i, -score, pair))  # each pair's entries, best first
    pair, i, v, score = pair[o], i[o], v[o], score[o]
    first = np.r_[True, pair[1:] != pair[:-1]] if len(o) else np.zeros(0, bool)
    top, g = np.flatnonzero(first), np.cumsum(first) - 1  # each pair's best entry; each entry's
    near = (i != i[top][g]) & (score >= score[top][g] - big)  # another row as good, give or take
    sure = v[top] >= BRIDGE_MIN + d
    if len(top):
        sure &= ~np.logical_or.reduceat(near, top)
    best = dict(zip(pair[top][sure].tolist(), i[top][sure].tolist(), strict=True))
    best.update(_measured_again(lr, i, pair, ~sure[g]))
    return best


def _measured_again(lr: _LobeRows, i, pair, unsure) -> dict:
    """The best row of each lobe pair that `_best_rows` was not sure of, from exact cosines of
    each row against the other lobe (1024-row blocks)."""
    x, rr, seg, ends, ns = lr.x, lr.rr, lr.seg, lr.ends, lr.ns
    alt, s = {}, -1
    for r, p in sorted(set(zip(i[unsure].tolist(), pair[unsure].tolist(), strict=True))):
        if r // 1024 * 1024 != s:
            s = r // 1024 * 1024
            m = x[s : s + 1024] @ x.T
            hit = (lr.la >= s) & (lr.la < s + len(m))
            m[lr.la[hit] - s, lr.lb[hit]] = -np.inf
        c = m[r - s, seg[p % ns] : ends[p % ns]]
        c = np.where(c >= BRIDGE_MIN, 2 * c - rr[r] - rr[seg[p % ns] : ends[p % ns]], -np.inf)
        if c.max() > alt.get(p, (-np.inf,))[0]:  # rows in order: ties, the first row
            alt[p] = (c.max(), r)
    return {p: r for p, (_, r) in alt.items()}


def _best_partners(lr: _LobeRows, best: dict) -> list[tuple]:
    """Each lobe pair's best bridge as (minus CSLS, page a, page b), the N_BRIDGES best: the
    partner of its best row in the other lobe, from exact cosines."""
    x, rr, seg, ends, ns = lr.x, lr.rr, lr.seg, lr.ends, lr.ns
    out = []
    for p, r in sorted(best.items()):
        b = p % ns
        c = x[seg[b] : ends[b]] @ x[r]
        c = np.where(c >= BRIDGE_MIN, 2 * c - rr[r] - rr[seg[b] : ends[b]], -np.inf)
        mine = lr.lb[lr.la == r]
        c[mine[(mine >= seg[b]) & (mine < ends[b])] - seg[b]] = -np.inf
        j = int(np.argmax(c))
        out.append((-float(c[j]), int(lr.rows[r]), int(lr.rows[seg[b] + j])))
    return sorted(out)[:N_BRIDGES]


@dataclass
class NearTable:
    """Each embedded page's nearest pages, and what the fibres rank them by."""

    near: np.ndarray  # (n, N_NEAR) rows of the nearest pages, `none` where a page has fewer
    wide: bool  # row numbers need 32 bits, not 16
    emb: np.ndarray  # the rows that have a vector
    nb: np.ndarray  # for each of them, its nearest as indices into `emb`
    ns: np.ndarray  # and their dot products
    r10: np.ndarray  # each page's mean cosine to its CSLS_K nearest


def near_table(t, memo: dict | None) -> NearTable:
    """The nearest-pages table of a build (`neighbours._near`, patched in `memo`)."""
    wide = t.n >= 65535
    none = 0xFFFFFFFF if wide else 65535
    near = np.full((t.n, N_NEAR), none, np.int64)
    emb = np.flatnonzero(t.has)
    nb, ns = neighbours._near(memo, [t.ids[r] for r in emb], t.vec[emb], max(N_NEAR, CSLS_K))
    near[emb, : min(N_NEAR, nb.shape[1])] = emb[nb[:, :N_NEAR]]
    r10 = np.zeros(t.n, np.float32)  # each page's mean cosine to its CSLS_K nearest
    if ns.shape[1]:
        r10[emb] = ns[:, :CSLS_K].mean(1)
    return NearTable(near, wide, emb, nb, ns, r10)


def similar_pairs(t, nt: NearTable):
    """Pairs of pages each among the other's N_SIMILAR best by CSLS of its N_NEAR nearest, not
    linked, the top 1 - SIMILAR_Q of them by CSLS: (row a, row b, CSLS score)."""
    n, emb, r10 = t.n, nt.emb, nt.r10
    sh = nt.nb[:, :N_NEAR]
    sc = 2 * nt.ns[:, :N_NEAR] - r10[emb][:, None] - r10[emb[sh]]
    top = np.take_along_axis(sh, np.argsort(-sc, axis=1, kind="stable")[:, :N_SIMILAR], 1)
    ra, rb = np.repeat(np.arange(len(emb)), top.shape[1]), top.ravel()
    m = (ra < rb) & (top[rb] == ra[:, None]).any(1) if len(ra) else np.zeros(0, bool)
    sa, sb = emb[ra[m]], emb[rb[m]]
    keep = ~np.isin(sa * max(n, 1) + sb, t.links[:, 0] * max(n, 1) + t.links[:, 1])
    sa, sb = sa[keep], sb[keep]
    ss = 2 * (t.vec[sa] * t.vec[sb]).sum(1) - r10[sa] - r10[sb]
    if len(ss):
        keep = ss >= np.quantile(ss, SIMILAR_Q)
        sa, sb, ss = sa[keep], sb[keep], ss[keep]
    return sa, sb, ss


def cached_bridges(t, ring: np.ndarray, nt: NearTable, memo: dict | None):
    """The bridges between lobes: (row a, row b, score).

    A full matmul, so `memo` keeps them while the vectors, their lobes and the links stay."""
    rows = nt.emb[~ring[t.pl[nt.emb]]]
    rows = rows[np.argsort(t.pl[rows], kind="stable")]
    key = (
        t.stamp,
        [t.ids[r] for r in rows],
        t.pl[rows].tobytes(),
        t.links.tobytes(),
        nt.r10.tobytes(),
    )
    hit = memo.get("bridges") if memo is not None else None
    if not t.stamp or hit is None or hit[0] != key:
        hit = (
            key,
            _bridges(
                t.vec,
                rows,
                t.pl,
                t.links,
                t.n,
                r10=nt.r10,
                memo=memo,
                names=[t.ids[r] for r in rows],
                lobes=np.array([t.lid[k] for k in t.pl[rows]]),
            ),
        )
        if memo is not None:
            memo["bridges"] = hit
    return hit[1]


def pick_fibres(n: int, bridge, similar):
    """Bridges and similar pairs together, at most MAX_AUTO at a page, the strongest first.

    Returns (row a, row b, kind) with kind 2 for a bridge, 1 for a similar pair; a pair both
    kinds chose stays a bridge."""
    (ba, bb, bs), (sa, sb, ss) = bridge, similar
    ca, cb = np.concatenate([ba, sa]), np.concatenate([bb, sb])
    cs, ck = np.concatenate([bs, ss]), np.r_[np.full(len(ba), 2), np.ones(len(sa))]
    _, first = np.unique(np.minimum(ca, cb) * max(n, 1) + np.maximum(ca, cb), return_index=True)
    cnt, pick = np.zeros(n, np.int64), []
    for i in sorted(first.tolist(), key=lambda i: (-cs[i], i)):
        if cnt[ca[i]] < MAX_AUTO and cnt[cb[i]] < MAX_AUTO:
            cnt[ca[i]] += 1
            cnt[cb[i]] += 1
            pick.append(i)
    return ca[pick].astype(np.int64), cb[pick].astype(np.int64), ck[pick].astype(np.int64)
