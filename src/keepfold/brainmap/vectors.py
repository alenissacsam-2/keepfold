"""Page vectors for the brain layout, read from the semantic vector cache.

It only reads: it never embeds and never downloads a model. `memo` keeps the loaded vectors
between builds while the vector store's stamp is unchanged."""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing

import numpy as np

from keepfold import cachedir, seams, semantic, vecmap, vecstore

__all__ = ["_stamp", "_heads", "_vectors"]

log = logging.getLogger(__name__)


def _stamp(path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _heads(root, key) -> tuple[list[str], np.ndarray]:
    """`semantic.heads(root)`: the mapped float32 file's first rows when it holds the store as
    of stamp `key` (no float16 blob is read or widened), else the store's."""
    if key is not None and seams.allowed(root, "read"):
        try:
            p = cachedir.at(root, semantic.store_rel(semantic.CACHE, semantic.active_model(root)))
            with closing(vecstore.connect(p, create=False)) as con:
                dim = (vecstore.get_meta(con, "settings") or {}).get("dim")
            got = vecmap.Matrix.open(p, dim).heads(key[1], key[2]) if dim else None
            if got is not None:
                return got
        except sqlite3.Error, OSError:
            pass  # the file is a cache: the store answers
    return semantic.heads(root)


def _vectors(root, ids: list[str], memo: dict | None = None) -> tuple[np.ndarray, np.ndarray, bool]:
    """Unit page vectors (each page's head chunk) from the semantic cache, a has-vector mask,
    and whether the cache was readable. `memo` keeps the loaded vectors while the store is
    unchanged."""
    n = len(ids)
    try:
        key = semantic.stamp(root)
        hit = memo.get("vectors") if memo is not None else None
        if hit is None or hit[0] != key or key is None:
            vid, unit = _heads(root, key)  # FileNotFoundError when there is none
            norm = np.linalg.norm(unit, axis=1)
            ok = np.isfinite(norm) & (norm > 0)
            unit[ok] /= norm[ok, None]
            unit[~ok] = 0
            hit = (key, {str(i): k for k, i in enumerate(vid)}, unit, ok)
            if memo is not None:
                memo["vectors"] = hit
        _, row, unit, ok = hit
        g = np.array([row.get(i, -1) for i in ids], dtype=np.int64)
        has = g >= 0
        has[has] = ok[g[has]]
        out = np.zeros((n, unit.shape[1]), np.float32)
        out[has] = unit[g[has]]
    except Exception as e:  # a disposable cache: lay the brain out by links instead
        if not isinstance(e, FileNotFoundError):
            log.warning("brain: vector cache unreadable, laying out by links: %s", e)
        return np.zeros((n, 0), np.float32), np.zeros(n, bool), False
    return out, has, True
