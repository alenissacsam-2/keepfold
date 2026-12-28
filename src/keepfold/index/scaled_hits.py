"""The keyword arm's hits as numpy arrays: each page's BM25 scaled to the best hit, built on demand.

`keyword_arm._scaled` used to turn every hit of a broad query (tens of thousands of pages at 50k)
into a Python dict before `_rank` looked at the few best. `ScaledHits` holds the exact hot-posting
scores (`keepfold.hot`: FTS5's own bm25, bit for bit) and reads like that dict, but makes a Python
object only for what is asked: `best_first` walks the hits best score first in batches, `[id]`
looks one page up. Anything that wants every hit (`keys`, `items`, `len`, a set operation) gets
the full dict, built once, with the same ids, values and order the old pass gave.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Any

from keepfold._lazynp import lazy_np

np: Any = lazy_np(globals())

FIRST_BATCH = 64  # hits `best_first` reads before it looks again; four times as many each time


class ScaledHits(Mapping):
    """{page id: -bm25 / the best visible hit's -bm25} of the visible hits, as the old dict."""

    def __init__(
        self,
        rows,
        bm25,
        ids_of: Callable[[list[int]], Mapping[int, str]],
        rowid_of: Callable[[], Mapping[str, int]],
        withheld: frozenset[str],
    ):
        """`rows` / `bm25`: the hits' rowids and scores in the order the old dict had them (a
        lower bm25 is better); `ids_of(rowids)` the store's rowid -> id map, current for those
        rows; `rowid_of()` its inverse; `withheld` the ids this view hides."""
        self._rows, self._b, self._ids_of, self._rowid_of, self._held = (
            rows,
            bm25,
            ids_of,
            rowid_of,
            withheld,
        )
        self._top: float | None = None  # -bm25 of the best visible hit; 0.0 when there is none
        self._full: dict[str, float] | None = None
        self._sorted_rows: np.ndarray | None = None  # the rows sorted, and where each came from
        self._at: np.ndarray | None = None

    # ---- the best hits first ---------------------------------------------------------------------

    def _prefix(self, take: int, done: int):
        """Positions of the `take` best hits and every hit tied with the last, best first (a prefix
        of the whole order), without the first `done` of them."""
        n = len(self._b)
        if take < n:
            cand = np.flatnonzero(self._b <= np.partition(self._b, take - 1)[take - 1])
        else:
            cand = np.arange(n)
        return cand[np.lexsort((cand, self._b[cand]))][done:]

    def _visible(self, cand) -> Iterator[tuple[str, float]]:
        """(id, bm25) of the hits at positions `cand` that this view shows."""
        rl = self._rows[cand].tolist()
        ids, held = self._ids_of(rl), self._held
        for r, b in zip(rl, self._b[cand].tolist(), strict=True):
            if (i := ids.get(r)) is not None and i not in held:
                yield i, b

    def best_first(self) -> Iterator[tuple[str, float]]:
        """(id, scaled score) of the visible hits, best score first, equal scores in the old dict's
        order, lazily: a walk that stops early reads a few batches, not every hit."""
        n, take, done = len(self._b), FIRST_BATCH, 0
        while done < n:
            cand = self._prefix(take, done)
            for i, b in self._visible(cand):
                if self._top is None:
                    self._top = -b if -b > 0 else 0.0
                if not self._top:
                    return
                yield i, -b / self._top
            done += len(cand)
            take *= 4
        if self._top is None:
            self._top = 0.0

    @property
    def top(self) -> float:
        """-bm25 of the best visible hit, 0.0 when no hit is visible."""
        if self._top is None:
            next(self.best_first(), None)
        return self._top or 0.0

    # ---- the Mapping the old pass built ----------------------------------------------------------

    def _dict(self) -> dict[str, float]:
        if self._full is None:
            top = self.top
            rl = self._rows.tolist()
            ids, held = self._ids_of(rl), self._held
            self._full = (
                {
                    i: -b / top
                    for r, b in zip(rl, self._b.tolist(), strict=True)
                    if (i := ids.get(r)) is not None and i not in held
                }
                if top > 0
                else {}
            )
        return self._full

    def _position(self, page_id: str) -> int | None:
        """Where `page_id` sits in the hit arrays, None when it is no hit."""
        if (r := self._rowid_of().get(page_id)) is None:
            return None
        if self._sorted_rows is None:
            order = np.argsort(self._rows, kind="stable")
            self._sorted_rows, self._at = self._rows[order], order
        assert self._sorted_rows is not None and self._at is not None  # set just above
        k = int(np.searchsorted(self._sorted_rows, r))
        return int(self._at[k]) if k < len(self._rows) and self._sorted_rows[k] == r else None

    def __getitem__(self, page_id: str) -> float:
        if self._full is not None:
            return self._full[page_id]
        if page_id in self._held or (k := self._position(page_id)) is None or not self.top:
            raise KeyError(page_id)
        return -float(self._b[k]) / self.top

    def __contains__(self, page_id: object) -> bool:
        if not isinstance(page_id, str):
            return False
        try:
            self[page_id]
        except KeyError:
            return False
        return True

    def __bool__(self) -> bool:
        return self.top > 0

    def __iter__(self) -> Iterator[str]:
        return iter(self._dict())

    def __len__(self) -> int:
        return len(self._dict())

    def keys(self):
        return self._dict().keys()

    def items(self):
        return self._dict().items()

    def values(self):
        return self._dict().values()
