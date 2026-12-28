"""Each page's nearest pages by meaning (cosine), with an incremental patch of the table.

`_knn` is the full search; `_near` reuses a stored table and `_patch`es only the rows whose
vectors changed, so one saved page does not redo the whole search."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import overload

import numpy as np

from . import prune

__all__ = [
    "_knn_rows",
    "CHUNK",
    "PRUNE_MIN",
    "PRUNE_GIVE_UP",
    "PRUNE_MAX_CELL",
    "_best",
    "_knn",
    "_knn_pruned",
    "_cell_count",
    "_top",
    "_digests",
    "_canon",
    "_patch",
    "_near",
]


@overload  # no deadline, so never stopped: a full result
def _knn_rows(
    x: np.ndarray,
    rows: np.ndarray | None,
    k: int,
    *,
    block: int = 1024,
    until: None = None,
    part: dict | None = None,
) -> tuple[np.ndarray, np.ndarray]: ...
@overload
def _knn_rows(
    x: np.ndarray,
    rows: np.ndarray | None,
    k: int,
    *,
    block: int = 1024,
    until: float | None = None,
    part: dict | None = None,
) -> tuple[np.ndarray, np.ndarray] | None: ...
def _knn_rows(
    x: np.ndarray,
    rows: np.ndarray | None,
    k: int,
    *,
    block: int = 1024,
    until: float | None = None,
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
PRUNE_MIN = 16384  # rows from which the pruned searches (near table, bridges) are tried
PRUNE_MAX_CELL = 4096  # a pruned search with a bigger cell goes dense (a cell's product is cell^2)
# the entries of one matrix product of a pruned search (64 MB of float32): `_merge` takes a big
# cell, the stragglers' (5% of the rows), a block of rows at a time
MERGE_ENTRIES = 1 << 24
PRUNE_GIVE_UP = 0.6  # a pruned search that has to do more than this share of the dense one stops
SPARSE = 0.05  # a block with more than this share of its entries at or above its rows' k-th best
# is searched by k argmax passes, not entry by entry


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


@overload  # no deadline, so never stopped: a full result
def _knn(
    x: np.ndarray,
    k: int,
    block: int = 1024,
    until: None = None,
    part: dict | None = None,
    *,
    pruned: bool = False,
) -> tuple[np.ndarray, np.ndarray]: ...
@overload
def _knn(
    x: np.ndarray,
    k: int,
    block: int = 1024,
    until: float | None = None,
    part: dict | None = None,
    *,
    pruned: bool = False,
) -> tuple[np.ndarray, np.ndarray] | None: ...
def _knn(
    x: np.ndarray,
    k: int,
    block: int = 1024,
    until: float | None = None,
    part: dict | None = None,
    *,
    pruned: bool = False,
) -> tuple[np.ndarray, np.ndarray] | None:
    """Each row's k nearest other rows by dot product, best first (ties by index); `until` and
    `part` as `_knn_rows`. With `pruned`, a search of PRUNE_MIN rows or more, with no deadline,
    skips what the cells of `prune` rule out; its dot products differ from the dense ones in the
    last bit or so, so only the nearest-pages table asks for it, never a lobe's relaxation."""
    n = len(x)
    k = max(0, min(k, n - 1))
    if not k:
        return np.zeros((n, 0), np.int64), np.zeros((n, 0), np.float32)
    if pruned and n >= PRUNE_MIN and until is None and part is None:
        got = _knn_pruned(x, k)
        if got is not None:
            return got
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


def _canon(x: np.ndarray, idx: np.ndarray, sim: np.ndarray, rows: np.ndarray | None = None) -> None:
    """Make the neighbours of `rows` (None: all) the same on every machine, in place. A BLAS gives
    a dot product its last bits by the shape of the product and by the CPU (the dense, the pruned
    and the patch searches differ by up to ~3e-7 here, macOS Accelerate by more), so two near-equal
    neighbours swap places between machines. Each listed dot product is recomputed in float64
    (float32 products are exact there and the sum's rounding is 1e-16, far under the float32 step,
    so every machine rounds to the same float32), then the row is sorted by it, a tie by the lower
    index. A neighbour just outside the k-th still decides by its BLAS value."""
    rows = np.arange(len(x)) if rows is None else rows
    for s in range(0, len(rows), 2048):
        r = rows[s : s + 2048]
        c = np.einsum("nd,nkd->nk", x[r], x[idx[r]], dtype=np.float64).astype(np.float32)
        o = np.lexsort((idx[r], -c), axis=1)
        idx[r], sim[r] = np.take_along_axis(idx[r], o, 1), np.take_along_axis(c, o, 1)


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
    _canon(x, idx, sim, np.concatenate([merge, redo]))
    return idx, sim


@overload  # no deadline, so never stopped: a full result
def _near(
    memo: dict | None,
    keys: list[str],
    x: np.ndarray,
    k: int,
    *,
    until: None = None,
    part: dict | None = None,
) -> tuple[np.ndarray, np.ndarray]: ...
@overload
def _near(
    memo: dict | None,
    keys: list[str],
    x: np.ndarray,
    k: int,
    *,
    until: float | None = None,
    part: dict | None = None,
) -> tuple[np.ndarray, np.ndarray] | None: ...
def _near(
    memo: dict | None,
    keys: list[str],
    x: np.ndarray,
    k: int,
    *,
    until: float | None = None,
    part: dict | None = None,
) -> tuple[np.ndarray, np.ndarray] | None:
    """_knn's indices and dot products for rows named `keys`. With `memo` (`memo["knn"]`: k,
    keys, each row's digest, indices, dot products), when only a few rows came, went or changed
    vector since the last call, only those and the rows that lost a neighbour are searched
    again (`_patch`); a row is the same while its key and digest are. The dot products are
    `_canon`'s (float64, rounded), so the patch, the dense and the pruned search, and every
    machine, give the same table; a tie is by index. `until` and `part` as `_knn_rows`: None
    when a full search ran out of time."""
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
        got = _knn(x, k, until=until, part=part, pruned=True)
        if got is None:
            return None
        _canon(x, *got)
    if memo is not None:
        memo["knn"] = (k, list(keys), dig, *got)
    return got


def _cell_count(n: int) -> int:
    return int(np.clip(round(n / prune.PER_CELL), prune.MIN_CELLS, prune.MAX_CELLS))


def _knn_pruned(x: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray] | None:
    """`_knn(x, k)` with whole cells of rows skipped for a row whose k-th best so far is above
    all that a cell can hold (`prune`): the same neighbours (ties by index), their dot products
    from smaller matrix products, so equal to the dense ones only to the last bit or so. None
    when the cells prune too little to pay (a vault whose vectors do not cluster)."""
    n = len(x)
    if not prune.usable(x):
        return None
    cells = prune.make_cells(x, _cell_count(n))
    # a crowd of equal rows: one product would be cell^2. The last cell holds the stragglers, 5%
    # of the rows at any size of vault: it does not count, `_merge` splits its products
    if cells.size[:-1].max(initial=0) > PRUNE_MAX_CELL:
        return None
    xh, norm = prune.unit_rows(x)
    job = _Pruned(x[cells.order], xh, norm, cells, k)  # the rows by cell: a cell is a slice
    idx, sim = np.zeros((n, k), np.int64), np.zeros((n, k), np.float32)
    work, rows = 0, 0
    for q in range(len(cells.size)):
        if not cells.size[q]:
            continue
        work += _search_cell(job, q, (idx, sim))
        rows += cells.size[q]
        if q == len(cells.size) // 8 and work > PRUNE_GIVE_UP * rows * n:
            return None
    return idx, sim


@dataclass
class _Pruned:
    """What a pruned search reads: the rows by cell, the unit rows and norms by row, the cells
    and k."""

    xs: np.ndarray
    xh: np.ndarray
    norm: np.ndarray
    cells: prune.Cells
    k: int


def _search_cell(job: _Pruned, q: int, out: tuple) -> int:
    """The k nearest rows of every row of cell `q`, written into `out`; the matrix-product work
    done (rows x columns)."""
    cells, k = job.cells, job.k
    own = cells.rows(q)
    a, z = cells.start[q], cells.start[q] + cells.size[q]
    ub = prune.upper(job.xh[own], job.norm[own], cells)
    reach = ub.max(0)
    best_i = np.full((len(own), k), -1, np.int64)
    best_s = np.full((len(own), k), -np.inf, np.float32)
    work = 0
    for g in [q, *(g for g in np.argsort(-reach, kind="stable") if g != q)]:
        if g == q:
            at = np.arange(len(own))
        elif reach[g] < best_s[:, -1].min():
            break  # the cells after this one reach less still
        else:
            at = np.flatnonzero(ub[:, g] >= best_s[:, -1])
        if len(at):
            cols = slice(cells.start[g], cells.start[g] + cells.size[g])
            work += len(at) * cells.size[g]
            _merge(
                job.xs[a:z][at], job.xs[cols], cells.rows(g), at, (best_i, best_s), same=g == q, k=k
            )
    out[0][own], out[1][own] = best_i, best_s
    return work


def _by_row_best(row: np.ndarray, score: np.ndarray, idx: np.ndarray, rows: int) -> np.ndarray:
    """`np.lexsort((idx, -score, row))`: entries by row, then best score, then lower index. For
    float32 scores (no NaN) and indices from -1 it is one sort of an int64 key (row, the score
    flipped to sort descending, index + 1), 3 to 4 times faster; else the lexsort."""
    ibits = (int(idx.max()) + 1).bit_length() if len(idx) else 0
    if (
        score.dtype != np.float32
        or 32 + ibits + max(rows - 1, 0).bit_length() > 63
        or np.isnan(score).any()
    ):
        return np.lexsort((idx, -score, row))
    u = (score + np.float32(0)).view(np.uint32)  # + 0 turns -0.0 into 0.0: lexsort ties them
    asc = np.where(u >> np.uint32(31), ~u, u | np.uint32(0x80000000))
    key = (row.astype(np.int64) << (32 + ibits)) | ((~asc).astype(np.int64) << ibits) | (idx + 1)
    return np.argsort(key)


def _merge(a, b, cols, at, best: tuple, *, same: bool, k: int) -> None:
    """Fold the best of `a @ b.T` (columns named `cols`, ascending) into the running best of the
    rows `at`; in the cell's own, a row is not its own neighbour. Of a block, a row can only take
    entries at or above its k-th best, so a block that has few is searched by entry."""
    step = max(1, MERGE_ENTRIES // max(1, len(b)))
    if len(a) > step:  # rows are independent: the same result a block at a time
        for s in range(0, len(a), step):
            _merge(a[s : s + step], b, cols, at[s : s + step], best, same=same, k=k)
        return
    m = a @ b.T
    if same:
        m[np.arange(len(at)), at] = -np.inf
    reach = np.flatnonzero(m >= best[1][at][:, -1:])
    if len(reach) > SPARSE * m.size:
        top, val = _best(m, min(k, m.shape[1]))
        row, col, val = np.repeat(np.arange(len(at)), top.shape[1]), top.ravel(), val.ravel()
    else:
        row, col = np.divmod(reach, m.shape[1])
        val = m.ravel()[reach]
    n = len(at)
    row = np.concatenate([np.repeat(np.arange(n), k), row])
    got_i = np.concatenate([best[0][at].ravel(), cols[col]])
    got_s = np.concatenate([best[1][at].ravel(), val])
    o = _by_row_best(row, got_s, got_i, n)
    first = np.cumsum(np.bincount(row, minlength=n)) - np.bincount(row, minlength=n)
    keep = o[first[:, None] + np.arange(k)]
    best[0][at], best[1][at] = got_i[keep], got_s[keep]
