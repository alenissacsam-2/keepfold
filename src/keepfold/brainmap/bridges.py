"""Bridges between lobes: each lobe pair's closest page pair, ranked by CSLS.

Also holds the numbers for similar fibres, tracts and the fibres' control points that the
build uses."""

from __future__ import annotations

import numpy as np

from . import neighbours

__all__ = [
    "N_NEAR",
    "N_TRACTS",
    "N_BEACONS",
    "N_SIMILAR",
    "SIMILAR_Q",
    "BRIDGE_MIN",
    "N_BRIDGES",
    "CSLS_K",
    "MAX_AUTO",
    "RECENT",
    "PULL",
    "JITTER",
    "_bridge_hits",
    "_bridge_hits_kept",
    "_bridges",
]

N_NEAR, N_TRACTS, N_BEACONS, N_SIMILAR = 8, 150, 3, 5

SIMILAR_Q = 0.6  # similar fibres: mutual N_SIMILAR nearest, at least this quantile of their cosines

# bridges: each lobe pair's closest page pair, at least BRIDGE_MIN in cosine, the best N_BRIDGES
# (3 Dec, the owner's 1,431 lobe pairs: 45 bridges at 0.86, 60 at 0.85, 9 at 0.9)
BRIDGE_MIN, N_BRIDGES = 0.86, 60

# CSLS (2 cos - r(a) - r(b), r a page's mean cosine to its CSLS_K nearest) ranks similar pairs and
# bridges, so a generic page is not in every list (3 Dec, the owner's vault: k-occurrence skew
# 1.62 by cosine, 0.98 by CSLS); a page draws at most MAX_AUTO of them, the strongest
CSLS_K, MAX_AUTO = 10, 3

RECENT = 30  # days: a node's weight for recency falls by e for each RECENT days older

PULL, JITTER = 0.35, 0.02  # fibre control points: toward the regions' centres, seeded jitter


def _bridge_hits(x: np.ndarray, seg: np.ndarray, ends: np.ndarray, d: float):
    """Every pair of rows (i, j) of `x` in different lobes, i in the earlier one, with a dot
    product of at least BRIDGE_MIN - d: the later lobes' rows against each lobe's, in blocks."""
    hits = [(np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0, np.float32))]
    for a in range(len(seg)):
        for c in range(seg[a], ends[a], 1024):
            for s in range(ends[a], len(x), 8192):
                m = x[s : s + 8192] @ x[c : min(c + 1024, ends[a])].T
                f = np.flatnonzero(m >= BRIDGE_MIN - d)  # (a 2-D nonzero was 8 times slower)
                j, i = np.divmod(f, m.shape[1])
                hits.append((i + c, j + s, m.ravel()[f]))
    return tuple(np.concatenate(h) for h in zip(*hits, strict=True))


def _bridge_hits_kept(
    memo: dict | None,
    keys: list[str],
    lobes: np.ndarray,
    x: np.ndarray,
    lab: np.ndarray,
    seg: np.ndarray,
    ends: np.ndarray,
    d: float,
):
    """`_bridge_hits`, from the pairs of the last call (`memo["bhits"]`) when few rows came,
    went, changed vector or changed lobe: a pair between two rows that stayed is kept, and only
    the changed rows are searched again, each against every row."""
    nr = len(keys)
    dig = neighbours._digests(x) if nr else np.zeros((0, 16), np.uint8)
    old = memo.get("bhits") if memo is not None else None
    got = None
    if old is not None:
        if old[0] == keys:
            com = np.arange(nr)
        else:
            oi = {key: i for i, key in enumerate(old[0])}
            com = np.array([oi.get(key, -1) for key in keys], np.int64)
        same = com >= 0
        same[same] = (old[1][com[same]] == dig[same]).all(1) & (old[2][com[same]] == lobes[same])
        fresh = np.flatnonzero(~same)
        if old[0] == keys and not len(fresh):
            got = old[3:6]  # nothing came, went, changed vector or lobe
        elif len(fresh) + len(old[0]) - int(same.sum()) <= max(8, nr // 50):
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
            got = i, j, v
    if got is None:
        got = _bridge_hits(x, seg, ends, d)
    if memo is not None:
        memo["bhits"] = (list(keys), dig, lobes, *got)
    return got


def _bridges(
    vec: np.ndarray,
    rows: np.ndarray,
    pl: np.ndarray,
    links: np.ndarray,
    n: int,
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
    x, nr, rr = vec[rows], len(rows), r10[rows].astype(np.float32)
    new = np.r_[True, np.diff(pl[rows]) != 0] if nr else np.zeros(0, bool)
    seg, lab = np.flatnonzero(new), np.cumsum(new) - 1  # each lobe's first row; each row's lobe
    ends, ns = np.r_[seg[1:], nr], len(seg)
    at = np.full(n, -1, np.int64)
    at[rows] = np.arange(nr)
    la, lb = at[links[:, 0]], at[links[:, 1]]
    ok = (la >= 0) & (lb >= 0)
    la, lb = np.concatenate([la[ok], lb[ok]]), np.concatenate([lb[ok], la[ok]])
    # a float32 cosine of unit rows moves by less than `d` with the matmul's shape (its sum order),
    # a CSLS by less than `big`: a lobe pair whose best row could move with it is settled by the
    # dense 1024-row blocks' own cosines, as before (tests/test_brain_groups.py's _old_bridges)
    d = 4 * x.shape[1] * 2.0**-24
    big = 2 * d + 1e-6
    i, j, v = (
        _bridge_hits(x, seg, ends, d)
        if names is None
        else _bridge_hits_kept(memo, names, lobes, x, lab, seg, ends, d)
    )
    keep = ~np.isin(i * max(nr, 1) + j, la * max(nr, 1) + lb)
    i, j, v = i[keep], j[keep], v[keep]
    pair, score = lab[i] * ns + lab[j], 2 * v - rr[i] - rr[j]
    o = np.lexsort((i, -score, pair))  # each pair's entries, best first
    pair, i, v, score = pair[o], i[o], v[o], score[o]
    first = np.r_[True, pair[1:] != pair[:-1]] if len(o) else np.zeros(0, bool)
    top, g = np.flatnonzero(first), np.cumsum(first) - 1  # each pair's best entry; each entry's
    near = (i != i[top][g]) & (score >= score[top][g] - big)  # another row as good, give or take
    sure = v[top] >= BRIDGE_MIN + d
    if len(top):
        sure &= ~np.logical_or.reduceat(near, top)
    best = dict(zip(pair[top][sure].tolist(), i[top][sure].tolist(), strict=True))
    u, alt, s = ~sure[g], {}, -1
    for r, p in sorted(set(zip(i[u].tolist(), pair[u].tolist(), strict=True))):
        if r // 1024 * 1024 != s:
            s = r // 1024 * 1024
            m = x[s : s + 1024] @ x.T
            hit = (la >= s) & (la < s + len(m))
            m[la[hit] - s, lb[hit]] = -np.inf
        c = m[r - s, seg[p % ns] : ends[p % ns]]
        c = np.where(c >= BRIDGE_MIN, 2 * c - rr[r] - rr[seg[p % ns] : ends[p % ns]], -np.inf)
        if c.max() > alt.get(p, (-np.inf,))[0]:  # rows in order: ties, the first row
            alt[p] = (c.max(), r)
    best.update((p, r) for p, (_, r) in alt.items())
    out = []
    for p, r in sorted(best.items()):
        b = p % ns
        c = x[seg[b] : ends[b]] @ x[r]
        c = np.where(c >= BRIDGE_MIN, 2 * c - rr[r] - rr[seg[b] : ends[b]], -np.inf)
        mine = lb[la == r]
        c[mine[(mine >= seg[b]) & (mine < ends[b])] - seg[b]] = -np.inf
        j = int(np.argmax(c))
        out.append((-float(c[j]), int(rows[r]), int(rows[seg[b] + j])))
    out = sorted(out)[:N_BRIDGES]
    return (
        np.array([a for _, a, _ in out], np.int64),
        np.array([b for _, _, b in out], np.int64),
        np.array([-c for c, _, _ in out]),
    )
