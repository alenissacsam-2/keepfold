"""Layout of the pages inside one lobe: affinity between lobes and the UMAP-style relaxation.

`_embed_many` places a lobe's page vectors in 3-D (PCA, then repel-by-sampling), `_fit` and
`_fill` fit that map to the lobe's region and spread it evenly."""

from __future__ import annotations

import hashlib
from typing import NamedTuple

import numpy as np

from . import neighbours

__all__ = [
    "FIT",
    "FILL_OT",
    "KNN",
    "NEG",
    "EPOCHS",
    "_affinity",
    "_embed",
    "_embed_many",
    "_msqrt",
    "_fit",
    "_fill",
]

FIT = 0.9  # a lobe's layout fills this share of its region's spread

FILL_OT = 0.7  # then goes this share of the way to filling its region evenly

KNN, NEG, EPOCHS = 6, 5, 100  # in-lobe relaxation: attracting neighbours, repelling samples


def _affinity(cent, hasc, links: np.ndarray, pl: np.ndarray, clusters: list[dict]) -> np.ndarray:
    """A = 0.65 cos(centroids) + 0.25 cross-links / max + 0.10 shared parent (same lobe kind)."""
    n = len(clusters)
    cos = cent @ cent.T if cent.shape[1] else np.zeros((n, n))
    known = np.outer(hasc, hasc)
    off = known & ~np.eye(n, dtype=bool)
    cos = np.where(known, cos, cos[off].mean() if off.any() else 0.0)
    x = np.zeros((n, n))
    if len(links):
        la, lb = pl[links[:, 0]], pl[links[:, 1]]
        m = la != lb
        np.add.at(x, (la[m], lb[m]), 1)
        x = x + x.T
    x = x / x.max() if x.max(initial=0) else x
    fam = [
        {"topic": -1, "domain": -2, "group": -3}.get(c["kind"], k) for k, c in enumerate(clusters)
    ]  # unfiled and archive share no parent
    return 0.65 * cos + 0.25 * x + 0.10 * np.equal.outer(fam, fam)


def _embed(v: np.ndarray, key: str) -> np.ndarray:
    """`_embed_many` for one lobe."""
    return _embed_many([v], [key])[0]


class _Block(NamedTuple):
    """One lobe's share of the joint relaxation: its start in the page order `t`, its `n`
    pages' PCA layout `y`, the pulled pairs (`i`, `j`, weight `w`), the pages that push (`ii`),
    the lobe's own random generator and its neighbour count `k`."""

    t: int
    n: int
    y: np.ndarray
    i: np.ndarray
    j: np.ndarray
    w: np.ndarray
    ii: np.ndarray
    rng: np.random.Generator
    k: int


def _embed_many(vs: list[np.ndarray], keys: list[str]) -> list[np.ndarray]:
    """Each lobe's pages in 3-D: PCA of their vectors, then EPOCHS rounds of relaxation in which
    each page is pulled toward its KNN nearest by cosine (weighted by it) and pushed from NEG
    seeded random pages (UMAP-style). The lobes' relaxations run in one array: a lobe's pages
    and links are a block of it, its random pages come from a generator of its own seeded by
    its `key`, so each gets what it would alone."""
    out: list = [None] * len(vs)
    blocks = []
    for t, (v, key) in enumerate(zip(vs, keys, strict=True)):
        if len(v) < 4:
            out[t] = np.eye(3)[: len(v)]
        else:
            blocks.append(_block(t, v, key))
    if not blocks:
        return out
    for block, y in zip(blocks, _relax(blocks), strict=True):
        out[block.t] = y
    return out


def _pca3(v: np.ndarray) -> np.ndarray:
    """The first 3 principal scores of `v`, centred and scaled to a spread of 3."""
    n = len(v)
    x = v - v.mean(0)
    if n < x.shape[1]:  # PCA scores from the smaller Gram matrix: eigh of 384 x 384 is slow
        val, vec = np.linalg.eigh(x @ x.T)
        y = vec[:, -3:] * np.sqrt(np.maximum(val[-3:], 0))
    else:
        y = x @ np.linalg.eigh(x.T @ x)[1][:, -3:]
    return (y - y.mean(0)) / (y.std() or 1) * 3


def _block(t: int, v: np.ndarray, key: str) -> _Block:
    """A lobe's pages ready to relax: PCA layout, KNN pairs weighted by cosine, own generator."""
    n = len(v)
    y = _pca3(v)
    nb, sim = neighbours._knn(v, KNN)
    w = np.maximum(sim.ravel(), 0)
    w = w / (w.max() or 1)
    rng = np.random.default_rng(
        int.from_bytes(hashlib.blake2b(key.encode(), digest_size=8).digest(), "little")
    )
    return _Block(
        t,
        n,
        y,
        np.repeat(np.arange(n), nb.shape[1]),
        nb.ravel(),
        w,
        np.repeat(np.arange(n), NEG),
        rng,
        nb.shape[1],
    )


def _relax(blocks: list[_Block]) -> list[np.ndarray]:
    """EPOCHS rounds of relaxation of all the lobes in one array, a column a coordinate (the
    sums are the ones `.sum(1)` took, in its order; a length-3 axis sums slowly)."""
    size = np.array([b.n for b in blocks])
    at = np.cumsum(size) - size
    total = int(size.sum())
    i = np.concatenate([b.i + o for b, o in zip(blocks, at, strict=True)])
    j = np.concatenate([b.j + o for b, o in zip(blocks, at, strict=True)])
    w = np.concatenate([b.w for b in blocks])
    ii = np.concatenate([b.ii + o for b, o in zip(blocks, at, strict=True)])
    per = np.repeat([float(b.k) for b in blocks], size)  # a lobe's KNN, each of its pages
    y = [np.ascontiguousarray(np.concatenate([b.y[:, c] for b in blocks])) for c in range(3)]
    for e in range(EPOCHS):
        d = [c[i] - c[j] for c in y]
        f = -2 * w / (1 + (d[0] * d[0] + d[1] * d[1] + d[2] * d[2]))
        jj = np.concatenate(
            [b.rng.integers(0, b.n, len(b.ii)) + o for b, o in zip(blocks, at, strict=True)]
        )
        dn = [c[ii] - c[jj] for c in y]
        d2 = dn[0] * dn[0] + dn[1] * dn[1] + dn[2] * dn[2]
        f2 = 2 / ((0.001 + d2) * (1 + d2))
        diff = ii != jj
        for c in range(3):
            g = np.clip(f * d[c], -4, 4)
            dy = (
                np.bincount(i, g, total)
                - np.bincount(j, g, total)
                + np.bincount(ii, np.clip(f2 * dn[c], -4, 4) * diff, total)
            )
            y[c] = y[c] + (1 - e / EPOCHS) * dy / per
    return [np.stack([c[o : o + b.n] for c in y], 1) for b, o in zip(blocks, at, strict=True)]


def _msqrt(c: np.ndarray, p: float) -> np.ndarray:
    val, vec = np.linalg.eigh(c)
    return vec @ np.diag(np.maximum(val, 1e-12) ** p) @ vec.T


def _fit(y: np.ndarray, q: np.ndarray) -> np.ndarray:
    """Map a 3-D page layout into a region's samples `q` by matching FIT of their spread
    (mean and covariance): affine, so neighbours stay neighbours; settle() snaps the few
    pages left outside. (Filling the region by radius rank was measured on the real vault:
    0.65 of the 5 nearest kept, against 0.68 for this.)"""
    mq = q.mean(0)
    if len(y) < 4 or len(q) < 4:
        return mq + (y - y.mean(0)) * 1e-2
    yc = y - y.mean(0)
    return mq + FIT * yc @ _msqrt(np.cov(yc.T), -0.5) @ _msqrt(np.cov((q - mq).T), 0.5)


def _fill(y: np.ndarray, q: np.ndarray, key: str) -> np.ndarray:
    """Move a fitted layout FILL_OT of the way to its sliced optimal transport onto the
    region's samples `q` (seeded rotations; each axis matched by rank to q's quantiles): the
    gaps between the relaxation's clumps close and the lobe fills its round region, while
    neighbours mostly stay neighbours."""
    n = len(y)
    if n < 4 or len(q) < 4:
        return y
    rng = np.random.default_rng(
        int.from_bytes(hashlib.blake2b(f"fill:{key}".encode(), digest_size=8).digest(), "little")
    )
    at = ((np.arange(n) + 0.5) / n * len(q)).astype(int)
    z = y.copy()
    for _ in range(40):
        rot = np.linalg.qr(rng.normal(size=(3, 3)))[0]
        pz, pq = z @ rot, q @ rot
        o = np.argsort(pz, axis=0, kind="stable")
        dz = np.empty_like(pz)
        np.put_along_axis(dz, o, np.sort(pq, axis=0)[at] - np.take_along_axis(pz, o, 0), 0)
        z = z + dz @ rot.T
    return y + FILL_OT * (z - y)
