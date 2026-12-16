"""Each page's nearest pages by meaning (cosine), with an incremental patch of the table.

`_knn` is the full search; `_near` reuses a stored table and `_patch`es only the rows whose
vectors changed, so one saved page does not redo the whole search."""

from __future__ import annotations

import time

import numpy as np

__all__ = ["_knn_rows", "CHUNK", "_best", "_knn", "_top", "_digests", "_patch", "_near"]


def _knn_rows(
    x: np.ndarray,
    rows: np.ndarray,
    k: int,
    *,
    block: int = 1024,
    until=None,
    part: dict | None = None,
) -> tuple[np.ndarray, np.ndarray] | None:
    """For each of `rows` (None: every row, read as slices of `x`, so the dot products are the
    ones a dense `x @ x.T` gives to the last bit), its k nearest other rows of `x` by dot
    product, best first, a tie by index (argmax takes the first of equals): one block matmul
    per `block` rows, then k argmax passes (4 times faster than argpartition for a small k).
    `k` is at most len(x) - 1. With `until` (a time.monotonic() deadline) and `part` (a dict the
    caller keeps), a search that
    runs out of time keeps its finished blocks in `part` and returns None; given the same
    `part` again it goes on from there."""
    nrows = len(x) if rows is None else len(rows)
    idx, sim, at = (
        (part["idx"], part["sim"], part["at"])
        if part
        else (np.zeros((nrows, k), np.int64), np.zeros((nrows, k), np.float32), 0)
    )
    for s in range(at, nrows, block):
        if until is not None and time.monotonic() >= until:
            if part is not None:
                part.update(idx=idx, sim=sim, at=s)
            return None
        r = np.arange(s, min(s + block, nrows)) if rows is None else rows[s : s + block]
        m = (x[s : s + block] if rows is None else x[r]) @ x.T
        q = np.arange(len(r))
        m[q, r] = -np.inf
        idx[s + q], sim[s + q] = _best(m, k)
    return idx, sim


CHUNK = 512  # columns a chunk of `_best`'s first pass


def _best(m: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    """Each row of `m`'s k largest entries, best first, a tie by the lower column: k argmax passes,
    each of them over the whole row. Over a wide row the k best are searched in the k chunks with
    the largest maxima (a tie of maxima to the lower chunk) and the short last one: an entry
    outside them has k chunks' best before it, whatever the tie. `m` is changed."""
    rows, wide = len(m), m.shape[1]
    q = np.arange(rows)
    if wide < 8 * k * CHUNK:
        got, val = np.zeros((rows, k), np.int64), np.zeros((rows, k), m.dtype)
        for t in range(k):
            j = m.argmax(1)
            got[:, t], val[:, t] = j, m[q, j]
            m[q, j] = -np.inf
        return got, val
    whole = wide // CHUNK  # the short chunk after the whole ones is always searched
    cut = m[:, : whole * CHUNK].reshape(rows, whole, CHUNK)
    top = cut.max(2)
    pick = np.zeros((rows, k), np.int64)
    for t in range(k):
        j = top.argmax(1)
        pick[:, t] = j
        top[q, j] = -np.inf
    pick.sort(1)  # the chunks in column order
    sub = np.concatenate([cut[q[:, None], pick].reshape(rows, -1), m[:, whole * CHUNK :]], 1)
    tail = np.arange(whole * CHUNK, wide)
    col = np.concatenate(
        [
            (pick[:, :, None] * CHUNK + np.arange(CHUNK)).reshape(rows, -1),
            np.broadcast_to(tail, (rows, len(tail))),
        ],
        1,
    )
    j, val = _best(sub, k)
    return col[q[:, None], j], val


def _knn(
    x: np.ndarray, k: int, block: int = 1024, until=None, part: dict | None = None
) -> tuple[np.ndarray, np.ndarray] | None:
    """Each row's k nearest other rows by dot product, best first (ties by index); `until` and
    `part` as `_knn_rows`."""
    n = len(x)
    k = max(0, min(k, n - 1))
    if not k:
        return np.zeros((n, 0), np.int64), np.zeros((n, 0), np.float32)
    return _knn_rows(x, None, k, block=block, until=until, part=part)


def _top(a: np.ndarray, b: np.ndarray, k: int, block: int = 1024) -> tuple[np.ndarray, np.ndarray]:
    """Each row of `a`'s k best rows of `b` by dot product, best first (ties by index), and
    those dot products: one block matmul per `block` rows, then k argmax passes (for a small k,
    4 times faster than argpartition, and argmax already breaks ties by index)."""
    k = min(k, len(b))
    idx, sim = np.zeros((len(a), k), np.int64), np.zeros((len(a), k), np.float32)
    for s in range(0, len(a), block):
        m = a[s : s + block] @ b.T
        r = np.arange(len(m))
        for t in range(k):
            j = m.argmax(1)
            idx[s + r, t], sim[s + r, t] = j, m[r, j]
            m[r, j] = -np.inf
    return idx, sim


def _digests(x: np.ndarray) -> np.ndarray:
    """Each row's 16-byte digest (N x 16 uint8): MEMO keeps these in place of the rows. Two
    sums of the row's 32-bit words times seeded odd numbers, modulo 2^64: a changed row keeps
    both with odds of about 2^-66 (a blake2b a row took 7 µs, this 0.5)."""
    w = np.ascontiguousarray(x).view(np.uint32).astype(np.uint64)
    mix = np.random.default_rng(7).integers(0, 1 << 63, (w.shape[1], 2), np.uint64) * 2 + 1
    return np.ascontiguousarray(w @ mix).astype("<u8").view(np.uint8).reshape(-1, 16)


def _patch(old: tuple, keys: list[str], x: np.ndarray, dig: np.ndarray, k: int):
    """`_knn(x, k)` from the table `old` (k, keys, row digests, indices, dot products) of an
    earlier call, when few rows came, went or changed vector: only those rows and the rows
    that lost a neighbour are searched again, every other row merges its old neighbours with
    the changed rows. None when so many changed that a full search is as cheap."""
    n = len(keys)
    oi = {key: i for i, key in enumerate(old[1])}
    com = np.array([oi.get(key, -1) for key in keys], np.int64)
    same = com >= 0
    same[same] = (old[2][com[same]] == dig[same]).all(1)
    fresh = np.flatnonzero(~same)
    if len(fresh) + len(old[1]) - int(same.sum()) > max(8, n // 50):
        return None
    to_new = np.full(len(old[1]), -1, np.int64)
    to_new[com[same]] = np.flatnonzero(same)
    oidx = to_new[old[3][com[same]]]  # the kept rows' old neighbours, renumbered
    lost = (oidx < 0).any(1)
    rows = np.flatnonzero(same)
    redo = np.concatenate([fresh, rows[lost]]).astype(np.int64)
    if len(redo) > max(8, n // 4):
        return None
    idx, sim = np.zeros((n, k), np.int64), np.zeros((n, k), np.float32)
    merge = rows[~lost]
    if len(merge):
        ci = np.concatenate([oidx[~lost], np.broadcast_to(fresh, (len(merge), len(fresh)))], 1)
        cs = np.concatenate([old[4][com[merge]], (x @ x[fresh].T)[merge]], 1)
        o = np.lexsort((ci, -cs), axis=1)[:, :k]
        idx[merge], sim[merge] = np.take_along_axis(ci, o, 1), np.take_along_axis(cs, o, 1)
    if len(redo):
        idx[redo], sim[redo] = _knn_rows(x, redo, k)
    return idx, sim


def _near(
    memo: dict | None,
    keys: list[str],
    x: np.ndarray,
    k: int,
    *,
    until=None,
    part: dict | None = None,
) -> tuple[np.ndarray, np.ndarray] | None:
    """_knn's indices and dot products for rows named `keys`. With `memo` (`memo["knn"]`: k,
    keys, each row's digest, indices, dot products), when only a few rows came, went or changed
    vector since the last call, only those and the rows that lost a neighbour are searched
    again (`_patch`); a row is the same while its key and digest are. Ties are by index in both,
    and a near-tie may order differently from a full search (the dot products come from a
    different matrix product, equal only to the last bit or so). `until` and `part` as
    `_knn_rows`: None when a full search ran out of time."""
    n = len(keys)
    k = max(0, min(k, n - 1))
    dig = _digests(x) if n else np.zeros((0, 16), np.uint8)
    old = memo.get("knn") if memo is not None else None
    got = None
    if old is not None and old[0] == k and k:
        if old[1] == keys and np.array_equal(old[2], dig):
            return old[3], old[4]  # nothing came, went or moved
        got = _patch(old, keys, x, dig, k)
    if got is None:
        got = _knn(x, k, until=until, part=part)
        if got is None:
            return None
    if memo is not None:
        memo["knn"] = (k, list(keys), dig, *got)
    return got
