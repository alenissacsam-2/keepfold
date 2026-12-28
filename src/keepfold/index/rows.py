"""`_Rows`: a view's id -> row map without the pages it withholds."""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Mapping
from typing import TYPE_CHECKING

from keepfold.index_store import IndexStore

if TYPE_CHECKING:
    from . import Index


class _Rows(Mapping):
    """`Index._notes`: the store's id -> {kind, title, fields, body} map of the open pages, one
    copy for every view in the process, without the pages this view withholds. A page `withhold`
    names is not in it, so no caller reaches its text by any key, item or value."""

    __slots__ = ("_ix",)

    def __init__(self, ix: Index):
        self._ix = ix

    def _data(self) -> Mapping[str, dict]:
        """The store's rows; none for a caller the business gate denies (it must not even
        open the folder's index.db)."""
        ix = self._ix
        if not ix._ok():
            return {}
        st = ix._store  # `_rows` is None only before a load or after a release: `rows()` locks
        return st._rows if st._rows is not None else st.rows()

    def __getitem__(self, id: str) -> dict:
        row = self._data()[id]
        if id in self._ix._withheld:
            raise KeyError(id)
        return row

    def get(self, id: object, default=None, /):
        """The row of `id`, or `default` when it is gone or withheld."""
        row = self._data().get(id)
        return default if row is None or id in self._ix._withheld else row

    def __contains__(self, id) -> bool:
        return id in self._data() and id not in self._ix._withheld

    def __iter__(self):
        return iter(self.keys_list())

    def __len__(self) -> int:
        rows = self._data()
        return len(rows) - sum(1 for i in self._ix._withheld if i in rows)

    # lists, copied first: another thread's commit may change the shared map during a loop
    def keys_list(self) -> list[str]:
        """The ids of the pages this view shows, copied."""
        w = self._ix._withheld
        rows = list(self._data())
        return [i for i in rows if i not in w] if w else rows

    def items(self):  # type: ignore[override]
        """(id, row) of the pages this view shows, copied."""
        w = self._ix._withheld
        rows = list(self._data().items())
        return [kv for kv in rows if kv[0] not in w] if w else rows

    def values(self):  # type: ignore[override]
        """The rows of the pages this view shows, copied."""
        return [r for _, r in self.items()]


def _drop_temp(store: IndexStore, name: str) -> None:
    """Drop a view's temp table of withheld ids (its connection is the store's)."""
    with contextlib.suppress(sqlite3.Error, RuntimeError):
        if store._db is not None and store.lock.acquire(timeout=0.5):
            try:
                store._db.execute(f"DROP TABLE IF EXISTS temp.{name}")
            finally:
                store.lock.release()


__all__ = (
    "_Rows",
    "_drop_temp",
)
