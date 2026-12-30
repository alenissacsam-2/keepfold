"""Regions: the 3-D sites of the lobes and the power diagram that cuts the volume among them.

Sites come from classical MDS of the lobe affinity, then damped Lloyd moves with a capacity
constraint (volume ~ count^0.65); `_assign` gives a point its cell and `_level` spreads pages
over a region rank for rank. The routine lobes go to the cerebellum, the frontal ones to the
frontal pole and the archive ones to the ring, by their kinds."""

from __future__ import annotations

import math

import numpy as np

from . import nearest, seeded, volume

__all__ = [
    "GAP",
    "AREA_EXP",
    "SPREAD",
    "LLOYD",
    "LLOYD_STEP",
    "TIES",
    "TIE_PULL",
    "TOUCH",
    "FILL",
    "ROUTINES",
    "FRONTAL",
    "ARCHIVE",
    "_assign",
    "_level",
    "_capacity",
    "_lloyd",
    "_mds",
    "_spread",
    "_sites",
    "_regions",
    "_adjacent",
]

GAP = 0.02  # pages and region samples keep this far from a region border

AREA_EXP = 0.65

SPREAD = 0.3  # minimum site spacing, a share of the sum of two region radii

LLOYD, LLOYD_STEP = 10, 0.5  # site moves toward their cell's centroid, and how far each goes

TIES, TIE_PULL, TOUCH = 2, 1.0, 0.5  # each lobe's most affine lobes, pulled back toward

# TOUCH x the sum of the two regions' radii
FILL = 0.8  # sites stay inside this share of their pool's extent

ROUTINES = {"journal", "you", "sessions", "placements", "tracks", "browsing"}  # group lobes in the cerebellum

FRONTAL = {"projects", "people"}  # group lobes pinned to the frontal pole

ARCHIVE = {"chats"}  # group lobes on the basal ring (plus any lobe of kind "archive")


def _assign(p: np.ndarray, s: np.ndarray, w: np.ndarray):
    """Power-diagram cell of each point and its distance to the nearest border (inf with one
    site); cell -1 with no site."""
    n, k = len(p), len(s)
    if k < 2:
        return np.full(n, 0 if k else -1), np.full(n, np.inf)
    d = p[:, None, 0] - s[None, :, 0]  # ((p - s) ** 2).sum(2) bit for bit, no N x k x 3 temp
    cost = d * d
    for c in (1, 2):
        d = p[:, None, c] - s[None, :, c]
        cost += d * d
    cost -= w
    r = np.arange(n)
    a = np.argmin(cost, axis=1)
    c1 = cost[r, a]
    cost[r, a] = np.inf
    a2 = np.argmin(cost, axis=1)
    return a, (cost[r, a2] - c1) / (2 * np.linalg.norm(s[a] - s[a2], axis=1) + 1e-9)


def _level(p: np.ndarray, q: np.ndarray) -> np.ndarray:
    """The points `p` moved onto samples `q`, rank for rank in a walk of each along a Z-order
    curve: a pile of points opens to the density of the samples, and points near each other
    mostly stay so. About one sample a point (a sample twice if there are more points)."""
    lo, span = q.min(0), np.maximum(q.max(0) - q.min(0), 1e-12)

    def walk(x):
        c = np.clip((x - lo) / span * 1023, 0, 1023).astype(np.uint64)
        z = np.zeros(len(x), np.uint64)
        for b in range(10):
            for a in range(3):
                z |= ((c[:, a] >> np.uint64(b)) & np.uint64(1)) << np.uint64(3 * b + a)
        return np.argsort(z, kind="stable")

    out = np.empty((len(p), 3))
    out[walk(p)] = q[walk(q)][((np.arange(len(p)) + 0.5) * len(q) // len(p)).astype(np.int64)]
    return out


def _capacity(
    p: np.ndarray,
    s: np.ndarray,
    target: np.ndarray,
    r2: np.ndarray,
    *,
    wt: np.ndarray | None = None,
    rounds: int = 60,
) -> np.ndarray:
    """Power weights until each site's cell holds about its target count of samples."""
    wt, target = np.zeros(len(s)) if wt is None else wt, np.maximum(target, 1)
    d = nearest._near2(p, s.T)
    for _ in range(rounds):
        got = np.bincount(np.argmin(d - wt, axis=1), minlength=len(s))
        wt = wt + 0.5 * r2 * np.clip((target - got) / target, -1, 1)
    return wt


def _lloyd(
    q: np.ndarray, x: np.ndarray, share: np.ndarray, r: np.ndarray, aff: np.ndarray
) -> np.ndarray:
    """A centroidal capacity-constrained power diagram, on every k-th sample: LLOYD rounds of
    capacity weights, then each site LLOYD_STEP of the way to its cell's centroid (round cells
    instead of the slabs that fixed, crowded sites cut), and each lobe and its TIES most affine
    lobes pulled TIE_PULL of the way back to touching (r_i + r_j apart) when the moves part them
    (plain Lloyd spread the fixture's families of related lobes apart)."""
    sub = q[:: max(1, len(q) // 12000)]
    k = len(x)
    a = aff - 2 * np.eye(k)
    near = np.argsort(-a, axis=1, kind="stable")[:, : min(TIES, k - 1)]
    i, j = np.repeat(np.arange(k), near.shape[1]), near.ravel()
    wt = None
    for _ in range(LLOYD):
        wt = _capacity(sub, x, share * len(sub), r**2, wt=wt, rounds=20)
        cell = np.argmin(nearest._near2(sub, x.T) - wt, axis=1)
        cnt = np.bincount(cell, minlength=k)
        cen = np.stack([np.bincount(cell, sub[:, c], k) for c in range(3)], 1)
        x = np.where(cnt[:, None] > 0, x + LLOYD_STEP * (cen / np.maximum(cnt, 1)[:, None] - x), x)
        d = x[j] - x[i]
        dist = np.linalg.norm(d, axis=1)
        far = np.maximum(dist - TOUCH * (r[i] + r[j]), 0)
        mv = (TIE_PULL / 2 * far / np.maximum(dist, 1e-9))[:, None] * d
        dx = np.zeros_like(x)
        np.add.at(dx, i, mv)
        np.add.at(dx, j, -mv)
        x = x + dx / np.maximum(np.bincount(np.concatenate([i, j]), minlength=k), 1)[:, None]
    return x


def _mds(dist: np.ndarray, dim: int = 3) -> np.ndarray:
    k = len(dist)
    out = np.zeros((k, dim))
    if k < 2:
        return out
    j = np.eye(k) - 1 / k
    val, vec = np.linalg.eigh(-0.5 * j @ dist**2 @ j)
    top = np.argsort(val)[::-1][:dim]
    out[:, : len(top)] = vec[:, top] * np.sqrt(np.maximum(val[top], 0))
    return out


def _spread(
    x: np.ndarray, r: np.ndarray, pinned: list[int], c: np.ndarray, ext: np.ndarray
) -> np.ndarray:
    """Push sites apart toward SPREAD x the sum of their region radii, inside FILL of the
    pool's extent `ext` around its centre `c`."""
    free = np.ones(len(x), bool)
    free[pinned] = False
    need = SPREAD * (r[:, None] + r[None])
    np.fill_diagonal(need, 0)
    for _ in range(60):
        d = x[:, None] - x[None]
        dist = np.linalg.norm(d, axis=2)
        np.fill_diagonal(dist, 1)
        push = np.clip(need - dist, 0, None) / dist
        x = x + 0.25 * free[:, None] * (push[..., None] * d).sum(1)
        e = (x - c) / ext
        x = c + ext * e * np.minimum(1, FILL / np.maximum(np.linalg.norm(e, axis=1), 1e-9))[:, None]
    return x


def _sites(clusters: list[dict], base: list, ring: np.ndarray, aff: np.ndarray) -> dict:
    """A full relayout of the lobes: {id: {body, site, w}} ({body: "ring"} on the ring)."""
    ids, size = [c["id"] for c in clusters], [c["count"] for c in clusters]
    out: dict[str, dict] = {ids[k]: {"body": "ring"} for k in range(len(ids)) if ring[k]}
    rest = [k for k in range(len(ids)) if not ring[k]]
    groups = {
        "cerebrum": [k for k in rest if base[k] not in ROUTINES],
        "cerebellum": [k for k in rest if base[k] in ROUTINES],
    }
    p, cb, vol = volume._samples()
    for part, ks in groups.items():
        if not ks:
            continue
        q = p[volume._pool(cb, part, bool(groups["cerebellum"]))]
        ks = sorted(ks, key=lambda k: (-size[k], ids[k]))
        area = np.array([size[k] for k in ks], float) ** AREA_EXP
        share = area / area.sum()
        dist = 1 - aff[np.ix_(ks, ks)]
        np.fill_diagonal(dist, 0)
        x = _mds(dist)[:, [1, 2, 0]]  # the widest spread front to back, then across, then up
        x = x * np.where(x[0] < 0, -1, 1)  # the biggest lobe toward the front, top and right
        # whitened, then each lobe at its radius rank (uniform in the ball): MDS's few far
        # lobes would otherwise crowd the rest into the centre, and its main axis into slabs
        u = x - x.mean(0)
        u = u / np.maximum(u.std(0), 1e-9)
        rank = np.argsort(np.argsort(np.linalg.norm(u, axis=1), kind="stable"), kind="stable")
        x = seeded._unit(u) * np.cbrt((rank + 0.5) / len(x))[:, None]
        x = x + (np.array([seeded._u(f"site:{ids[k]}", 3) for k in ks]) - 0.5) * 1e-3  # exact ties
        pinned = [j for j, k in enumerate(ks) if base[k] in FRONTAL]
        for t, j in enumerate(pinned):
            x[j] = (0.35 * (t - (len(pinned) - 1) / 2), 0.1, 0.85)
        c, ext = q.mean(0), math.sqrt(5) * q.std(0)  # a uniform ellipsoid's semi-axes
        r = (3 * share * len(q) * vol / (4 * np.pi)) ** (1 / 3)
        x = _lloyd(q, _spread(c + x * ext * FILL, r, pinned, c, ext), share, r, aff[np.ix_(ks, ks)])
        wt = _capacity(q, x, share * len(q), r**2)
        for j, k in enumerate(ks):
            out[ids[k]] = {
                "body": part,
                "site": np.round(x[j], 5).tolist(),
                "w": round(float(wt[j]), 6),
            }
    return out


def _regions(lobes: dict, lid: list[str]):
    """Each pool's (samples, its sited lobe ids, sites, weights, cell of each sample, border
    distance) from the stored sites, and every sample's lobe index (-1 for none)."""
    p, cb, _ = volume._samples()
    split = any(e["body"] == "cerebellum" for e in lobes.values())
    li = {c: k for k, c in enumerate(lid)}
    geo, lab = {}, np.full(len(p), -1)
    for part in volume.PARTS:
        m = volume._pool(cb, part, split)
        own = sorted(i for i, e in lobes.items() if e["body"] == part and "site" in e)
        s = np.array([lobes[i]["site"] for i in own], float).reshape(-1, 3)
        wt = np.array([lobes[i]["w"] for i in own], float)
        cell, gap = _assign(p[m], s, wt)
        geo[part] = (p[m], own, s, wt, cell, gap)
        if own:
            lab[m] = np.array([li.get(i, -1) for i in own])[cell]
    return geo, lab


def _adjacent(lab: np.ndarray, nl: int) -> np.ndarray:
    """Lobe pairs whose regions touch: their samples share a voxel, or two face-adjacent
    voxels, of a 32-cube grid over BOX."""
    p = volume._samples()[0]
    lo, hi = np.array(volume.BOX[0]), np.array(volume.BOX[1])
    g = np.minimum(((p - lo) / (hi - lo) * 32).astype(int), 31)
    ok = lab >= 0
    m = np.zeros((32, 32, 32, nl), np.float32)
    m[g[ok, 0], g[ok, 1], g[ok, 2], lab[ok]] = 1
    a = m.reshape(-1, nl).T @ m.reshape(-1, nl)
    for ax in range(3):
        x = np.moveaxis(m, ax, 0)
        t = x[:-1].reshape(-1, nl).T @ x[1:].reshape(-1, nl)
        a += t + t.T
    np.fill_diagonal(a, 0)
    return a >= 2
