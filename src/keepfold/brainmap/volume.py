"""The brain volume: an implicit surface and everything meshed or sampled from it.

One smooth union of hemispheres, temporal lobes, cerebellum and brainstem stub, with a groove
and gentle folds. This module holds its shape numbers, the field and its gradient, the interior
samples that regions are cut from, and the surface mesh (surface nets)."""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

from . import seeded

__all__ = [
    "HEMI",
    "TEMPORAL",
    "CEREBELLUM",
    "STEM",
    "SMOOTH",
    "GROOVE",
    "FOLD",
    "BOX",
    "GRID",
    "SAMPLES",
    "MARGIN",
    "RING_Y",
    "RING_R",
    "RING_W",
    "PARTS",
    "_len3",
    "_ellipsoids",
    "_capsule",
    "_waves",
    "_parts",
    "_field",
    "_field_in",
    "_lower",
    "inside",
    "_grad",
    "_samples",
    "_pool",
    "_mesh",
]

# the volume: ellipsoids as (centre, radii x, y above the centre, y below it, z)
HEMI = ((0.24, 0.0, 0.0), (0.44, 0.55, 0.40, 0.86))  # the right one; the left is its mirror

TEMPORAL = ((0.40, -0.25, 0.12), (0.22, 0.18, 0.18, 0.42))  # likewise

CEREBELLUM = ((0.0, -0.38, -0.55), (0.40, 0.17, 0.17, 0.26))

STEM = ((0.0, -0.30, -0.25), (0.0, -0.74, -0.36), 0.085)  # a capsule: two ends, a radius

SMOOTH = 0.08  # polynomial smooth-min width

GROOVE = (0.04, 0.06)  # depth and half-width of the longitudinal groove on top

FOLD = (0.015, 12.0)  # fold amplitude and wave number

BOX = ((-0.78, -0.88, -0.98), (0.78, 0.68, 0.98))  # holds the volume with a margin

GRID = 64  # mesh cells along the longest side of BOX

SAMPLES, MARGIN = 60000, 0.02  # volume samples, each at least MARGIN inside the surface

RING_Y, RING_R, RING_W = -0.62, 0.75, 0.07  # the unsorted chats' band: height, radius, thickness

PARTS = ("cerebrum", "cerebellum")


def _len3(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """The length of the vectors (a, b, c), by columns: `np.linalg.norm(..., axis=1)`'s sums in
    its order, without a reduce over each row of three."""
    return np.sqrt(a * a + b * b + c * c)


def _ellipsoids(p: np.ndarray, c: np.ndarray, r: np.ndarray) -> np.ndarray:
    """About the signed distance (M x N) to each of M ellipsoids (centres `c`, M x 3; radii `r`,
    M x 4) whose lower half has its own height: all at once, a column a coordinate."""
    q = [p[:, a] - c[:, a, None] for a in range(3)]
    rad = [r[:, 0, None], np.where(q[1] >= 0, r[:, 1, None], r[:, 2, None]), r[:, 3, None]]
    k0 = _len3(*(q[a] / rad[a] for a in range(3)))
    k1 = _len3(*(q[a] / (rad[a] * rad[a]) for a in range(3)))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(k1 > 1e-9, k0 * (k0 - 1) / k1, -r.min(1)[:, None])


def _capsule(p: np.ndarray, a, b, r: float) -> np.ndarray:
    a, ba = np.asarray(a), np.subtract(b, a)
    t = np.clip((p - a) @ ba / (ba @ ba), 0, 1)
    v = p - a - t[:, None] * ba
    return _len3(v[:, 0], v[:, 1], v[:, 2]) - r


@lru_cache
def _waves() -> tuple[np.ndarray, np.ndarray]:
    u = np.array([seeded._u(f"fold:{k}", 3) for k in range(6)])
    z, a = 2 * u[:, 0] - 1, 2 * np.pi * u[:, 1]
    r = np.sqrt(1 - z * z)
    return np.stack([r * np.cos(a), r * np.sin(a), z], 1) * FOLD[1], 2 * np.pi * u[:, 2]


def _parts(p: np.ndarray) -> np.ndarray:
    """Distance to each part: hemispheres (left, right), temporal lobes (left, right),
    cerebellum, brainstem."""
    m = np.array([-1.0, 1.0, 1.0])
    (hc, hr), (tc, tr), (cc, cr) = HEMI, TEMPORAL, CEREBELLUM
    e = _ellipsoids(
        p,
        np.array([np.multiply(hc, m), hc, np.multiply(tc, m), tc, cc]),
        np.array([hr, hr, tr, tr, cr]),
    )
    return np.concatenate([e, _capsule(p, *STEM)[None]]).T


def _field(p: np.ndarray, d: np.ndarray | None = None) -> np.ndarray:
    """The brain's implicit function: negative inside, about the distance to the surface."""
    d = _parts(p) if d is None else d
    f = d[:, 0]
    for k in range(1, d.shape[1]):  # polynomial smooth min
        h = np.maximum(SMOOTH - np.abs(f - d[:, k]), 0) / SMOOTH
        f = np.minimum(f, d[:, k]) - h * h * SMOOTH / 4
    depth, width = GROOVE
    f = f + depth * np.exp(-((p[:, 0] / width) ** 2)) * np.clip(p[:, 1] / 0.25, 0, 1)
    k, ph = _waves()
    return f + FOLD[0] * np.sin(p @ k.T + ph).sum(1) / math.sqrt(3)


def _field_in(pts: np.ndarray, cuts) -> np.ndarray:
    """`_field(pts)` where `pts` is several parts one after another (part i is
    `pts[cuts[i]:cuts[i + 1]]`) and each part must get what `_field` of it alone gives: a batch
    and a smaller one may differ in the last bits, so a part with a row within 1e-9 of the edge
    of the margin (-MARGIN / 2) takes all its values from a call of its own."""
    fld = _field(pts)
    sg = np.repeat(np.arange(len(cuts) - 1), np.diff(cuts))
    for i in np.unique(sg[np.abs(fld + MARGIN / 2) < 1e-9]).tolist():
        fld[cuts[i] : cuts[i + 1]] = _field(pts[cuts[i] : cuts[i + 1]])
    return fld


def _lower(pts: np.ndarray) -> np.ndarray:
    """`pts` (N x 3) with each height lowered by MARGIN until the point is clear of the brain's
    field (`_field` at least MARGIN): a batch decides the points well clear, and the rest go one
    at a time (a batch and a single point may differ in the last bits)."""
    for t in np.flatnonzero(_field(pts) < MARGIN + 1e-9):
        while _field(pts[t : t + 1])[0] < MARGIN:
            pts[t, 1] -= MARGIN
    return pts


def inside(p) -> np.ndarray:
    """Whether each point (N x 3) is inside the brain volume."""
    return _field(np.atleast_2d(np.asarray(p, float))) < 0


def _grad(p: np.ndarray, h: float = 1e-4) -> np.ndarray:
    return np.stack([_field(p + e) - _field(p - e) for e in np.eye(3) * h], 1) / (2 * h)


@lru_cache(maxsize=1)
def _samples() -> tuple[np.ndarray, np.ndarray, float]:
    """SAMPLES seeded points at least MARGIN inside the volume (none in the brainstem), which
    of them are cerebellum, and the volume each stands for."""
    rng = np.random.default_rng(3)
    lo, hi = np.array(BOX[0]), np.array(BOX[1])
    pts, cb, drawn = [], [], 0
    while sum(map(len, pts)) < SAMPLES:
        p = lo + (hi - lo) * rng.random((1 << 16, 3))
        d = _parts(p)
        part = np.argmin(d, 1)
        ok = (_field(p, d) < -MARGIN) & (part != 5)
        pts.append(p[ok])
        cb.append(part[ok] == 4)
        drawn += len(p)
    kept = sum(map(len, pts))
    return (
        np.concatenate(pts)[:SAMPLES],
        np.concatenate(cb)[:SAMPLES],
        float(np.prod(hi - lo)) * kept / drawn / SAMPLES,
    )


def _pool(cb: np.ndarray, part: str, split: bool) -> np.ndarray:
    """Which of the points flagged cerebellum-or-not belong to `part`'s partition: the
    cerebellum is its own pool only when a lobe lives there."""
    return cb == (part == "cerebellum") if split else np.full(len(cb), part == "cerebrum")


@lru_cache(maxsize=1)
def _mesh() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Surface nets over a grid of GRID cells along BOX's longest side: one vertex per cell
    the surface crosses (the mean of its edge crossings, then projected onto the surface), one
    quad per crossed grid edge, counter-clockwise seen from outside; gradient normals."""
    lo, hi = np.array(BOX[0]), np.array(BOX[1])
    h = float((hi - lo).max()) / GRID
    n = np.ceil((hi - lo) / h).astype(int) + 1
    g = np.stack(np.meshgrid(*(lo[a] + h * np.arange(n[a]) for a in range(3)), indexing="ij"), -1)
    f = _field(g.reshape(-1, 3)).reshape(*n)
    ins = f < 0
    cs = tuple(int(x) for x in n - 1)
    acc, cnt, quads = np.zeros((*cs, 3)), np.zeros(cs), []
    for a in range(3):
        b, c = (a + 1) % 3, (a + 2) % 3
        s0, s1 = [slice(None)] * 3, [slice(None)] * 3
        s0[a], s1[a] = slice(0, -1), slice(1, None)
        f0, f1 = f[tuple(s0)], f[tuple(s1)]
        x = ins[tuple(s0)] != ins[tuple(s1)]
        t = np.where(x, f0 / np.where(x, f0 - f1, 1), 0)
        pt = (g[tuple(s0)] + (t * h)[..., None] * np.eye(3)[a]) * x[..., None]
        for db in (0, 1):  # an edge along a belongs to the 4 cells around it
            for dc in (0, 1):
                s = [slice(None)] * 3
                s[b], s[c] = slice(db, db + cs[b]), slice(dc, dc + cs[c])
                acc += pt[tuple(s)]
                cnt += x[tuple(s)]
        e = np.argwhere(x)
        e = e[(e[:, b] >= 1) & (e[:, b] < cs[b]) & (e[:, c] >= 1) & (e[:, c] < cs[c])]
        corners = []
        for ob, oc in ((0, 0), (1, 0), (1, 1), (0, 1)):  # counter-clockwise about +a
            k = e.copy()
            k[:, b] += ob - 1
            k[:, c] += oc - 1
            corners.append(np.ravel_multi_index(tuple(k.T), cs))
        q = np.stack(corners, 1)
        quads.append(np.where(ins[tuple(e.T)][:, None], q, q[:, ::-1]))  # inside below: faces +a
    act = cnt.ravel() > 0
    vid = np.cumsum(act) - 1
    v = acc.reshape(-1, 3)[act] / cnt.ravel()[act, None]
    for _ in range(2):  # onto the surface: Newton steps of at most half a cell
        gr = _grad(v)
        step = (_field(v) / np.maximum((gr * gr).sum(1), 1e-9))[:, None] * gr
        v = (
            v
            - step
            * np.minimum(1, 0.5 * h / np.maximum(np.linalg.norm(step, axis=1), 1e-12))[:, None]
        )
    q = vid[np.concatenate(quads)]
    return v, seeded._unit(_grad(v)), np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]]])
