"""A quality measure for a layout: how well 3-D neighbours match neighbours by meaning."""

from __future__ import annotations

import numpy as np

from . import seeded

__all__ = ["preservation"]


def preservation(
    xyz: np.ndarray,
    vec: np.ndarray,
    has: np.ndarray,
    lobe: np.ndarray,
    *,
    skip=(),
    sample: int = 50,
    k3: int = 5,
    kv: int = 20,
) -> float:
    """The in-lobe check: for `sample` pages (seeded), the share of their k3 nearest same-lobe
    points in 3D that are among their kv nearest same-lobe pages by vector."""
    rows = [
        r
        for r in range(len(xyz))
        if has[r] and lobe[r] not in skip and (has & (lobe == lobe[r])).sum() > kv
    ]
    rows = sorted(rows, key=lambda r: seeded._u(f"sample:{r}", 1)[0])[:sample]
    got = []
    for r in rows:
        m = np.flatnonzero(has & (lobe == lobe[r]))
        m = m[m != r]
        a = m[np.argsort(np.linalg.norm(xyz[m] - xyz[r], axis=1), kind="stable")[:k3]]
        b = m[np.argsort(-(vec[m] @ vec[r]), kind="stable")[:kv]]
        got.append(len(set(a) & set(b)) / k3)
    return float(np.mean(got)) if got else 1.0
