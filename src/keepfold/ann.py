"""The seam between a search and the tier that picks its candidate rows.

`semantic._rank` needs the best `k` pages of a query. Up to EXACT_LIMIT_ROWS chunk rows the
answer is the mapped float32 matrix, scored whole (`vecmap`): that is the only tier built. Above
the limit the seam asks for the approximate tier by name (APPROX, the USearch add-on). None is
installed yet, so it falls back to exact and records why (`why`, `status`, `keepfold doctor`).

The contract of an approximate tier: it returns candidate page ids, never scores. The caller
rescores the union of those and its keyword hits with exact cosines from the mapped matrix, and an
id that is not a live page of that matrix (a forgotten page, a file older than the matrix) is
dropped here. So a stale index can cost recall, never a forgotten page.

Index files live next to the vector files, `.keepfold/vectors/<store>-<tier>.ann`. They are
disposable (rebuildable from vectors.db) and hold page vectors, so a forget deletes them
(`drop`, and the `vectors/*.ann` entry of `forget.CACHES`); the next query finds no file and runs
exact.

There is no setting, and no environment variable, that picks a tier or turns recall down: the
row count and the constant below choose.
"""

from __future__ import annotations

import importlib.util
import logging
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from keepfold import cachedir, vecmap, vecstore
from keepfold._lazynp import lazy_np

np = lazy_np(globals())  # numpy loads on first use
log = logging.getLogger(__name__)

# Chunk rows the exact scan keeps up with. The bench sets the number (the largest row count
# whose vector part p95 stays at or under 15 ms with 4 BLAS threads on the owner's PC); the
# measured probes put it at 200k to 400k rows, so this is the ceiling and not a floor.
EXACT_LIMIT_ROWS = 200_000
APPROX = "usearch"  # the approximate tier asked for above the limit
SUFFIX = ".ann"
MISSING = "using exact search; the fast index is missing or out of date"
NOT_INSTALLED = "using exact search; the fast index add-on is not installed"


class Tier(Protocol):
    """An approximate tier (an add-on registers one with `register`)."""

    def ready(self, path: Path, stamp: tuple | None) -> bool:
        """The index file at `path` exists and was built from the matrix with this `stamp`."""

    def candidates(self, q: np.ndarray, k: int) -> Iterable[str]:
        """At least `k` page ids for the unit vector `q`, best first."""

    def drop(self, root: Path) -> None:
        """Forget what the process holds of the vault at `root` (a forget ran)."""


@dataclass(frozen=True)
class Choice:
    tier: Tier | None  # None: exact
    why: str = ""  # set when exact was chosen although the row count asked for more


_TIERS: dict[str, Tier] = {}
_WHY: dict[str, str] = {}  # store base -> why its last query ran exact above the limit
_AUTO = True  # register the USearch tier when its package is installed (tests turn it off)


def register(name: str, tier: Tier) -> None:
    _TIERS[name] = tier


def unregister(name: str) -> None:
    _TIERS.pop(name, None)


def _tier() -> Tier | None:
    """The approximate tier: a registered one, else the USearch add-on when its package is
    installed (checked only above the limit, so a small vault never imports it)."""
    if APPROX not in _TIERS and _AUTO and importlib.util.find_spec(APPROX) is not None:
        from keepfold import ann_usearch

        register(APPROX, ann_usearch.TIER)
    return _TIERS.get(APPROX)


def base(db: Path) -> Path:
    """The path an index file of the vector store `db` starts with (add `-<tier>.ann`)."""
    db = Path(db)
    return db.parent / vecmap.DIRNAME / db.stem


def stamp_of(rows) -> tuple | None:
    """The change stamp of the mapped matrix behind `rows` (None: not a mapped one).
    shortcut: reads `Matrix._st`, which has no public stamp; add one when a tier needs more."""
    st = getattr(getattr(rows, "owner", None), "_st", None)
    return st.stamp() if st is not None else None


def choose(n_rows: int, path: Path, stamp: tuple | None = None) -> Choice:
    """The tier for a store of `n_rows` chunk rows; `path` is `base(db)`."""
    key = str(path)
    if n_rows <= EXACT_LIMIT_ROWS:
        _WHY.pop(key, None)
        return Choice(None)
    tier = _tier()
    if tier is None:
        reason = NOT_INSTALLED
    elif not tier.ready(_file(path), stamp):
        reason = MISSING
    else:
        _WHY.pop(key, None)
        return Choice(tier)
    _WHY[key] = reason
    return Choice(None, reason)


def _file(path: Path) -> Path:
    return path.with_name(f"{path.name}-{APPROX}{SUFFIX}")


def why(path: Path) -> str:
    """Why the last query of the store at `path` ran exact above the limit ('' when it did not)."""
    return _WHY.get(str(path), "")


def top_rows(
    best: np.ndarray,
    k: int,
    extra: np.ndarray,
    choice: Choice,
    q: np.ndarray,
    rowof: dict[str, int],
) -> tuple[np.ndarray, np.floating]:
    """(rows, t) for `_rank`'s candidate set: the page rows of `best` (every page's exact best
    chunk cosine) to score, and `t`, the k-th best cosine, which any page outside the rows is
    taken to score at most. `extra` (keyword, phonetic and own-line hits) is always in.
    Exact: every row with `best >= t`. An approximate tier: its candidates that are live
    pages (`rowof`), when it gives at least `k`; else exact."""
    n = len(best)
    if choice.tier is not None:
        try:
            got = np.fromiter(
                (rowof[i] for i in choice.tier.candidates(q, k) if i in rowof), np.intp
            )
        except (OSError, ValueError, RuntimeError) as e:  # a disposable index: exact instead
            log.warning("fast index not used: %s", type(e).__name__)
            got = np.zeros(0, np.intp)
        got = np.unique(got)
        if len(got) >= k:
            t = np.partition(best[got], len(got) - k)[len(got) - k]
            return np.union1d(got, extra), t
    t = np.partition(best, n - k)[n - k]  # the k-th best cosine; every tie stays in
    return np.union1d(np.flatnonzero(best >= t), extra), t


def drop(root: Path) -> int:
    """A forget ran at `root`: tell the tiers, delete its index files; how many files went.
    Every step runs even when one fails (a forget never stops half way); the first error of a
    tier is raised after the rest."""
    first: Exception | None = None
    for tier in list(_TIERS.values()):  # first: a tier may hold a file mapped, which Windows keeps
        try:
            tier.drop(Path(root))
        except Exception as e:  # noqa: BLE001 - every drop runs, then the first error is raised
            log.warning("forget: a fast index tier failed to let go (%s)", type(e).__name__)
            first = first or e
    n = 0
    # the vault's own folder too: a move that did not finish leaves files there
    for p in (f for d in cachedir.dirs(root) for f in (d / vecmap.DIRNAME).glob(f"*{SUFFIX}")):
        try:
            p.unlink()
            n += 1
        except OSError as e:  # mapped on Windows: `ready` sees the stale stamp, `top_rows` the ids
            log.warning("forget: %s not deleted (%s)", p.name, type(e).__name__)
    if first is not None:
        raise first
    return n


def status(root: Path) -> str:
    """`keepfold doctor`'s line: why a store above the limit would run exact ('' when none)."""
    from keepfold import semantic  # not at import: semantic imports this module

    for p in semantic.stores(Path(root)):
        rows = _live_rows(p)
        if rows > EXACT_LIMIT_ROWS:
            tier = _tier()
            if tier is None:
                return NOT_INSTALLED
            if not tier.ready(_file(base(p)), None):
                return MISSING
    return ""


def _live_rows(db: Path) -> int:
    try:
        with closing(vecstore.connect(db, create=False)) as con:
            row = con.execute("SELECT rows FROM mat").fetchone()
    except sqlite3.Error, OSError:
        return 0
    return int(row[0]) if row else 0
