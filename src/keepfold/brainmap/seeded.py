"""Seeded uniforms and unit vectors, the two numeric helpers every brainmap module shares.

`_u` turns a key into stable numbers in [0, 1), so a layout never depends on a random state."""

from __future__ import annotations

import hashlib
from functools import lru_cache

import numpy as np

__all__ = ["_u", "_unit"]


@lru_cache(maxsize=1 << 16)  # read-only arrays (frombuffer of bytes), so sharing them is safe
def _u(key: str, k: int = 4) -> np.ndarray:
    """k uniforms in [0, 1) from a stable hash of `key`."""
    d = hashlib.blake2b(key.encode(), digest_size=4 * k).digest()
    return np.frombuffer(d, "<u4") / 2.0**32


def _unit(x: np.ndarray) -> np.ndarray:
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-12)
