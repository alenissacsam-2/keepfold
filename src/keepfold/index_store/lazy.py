"""`LazyRow`: a row of `IndexStore.rows()` in a store above the lazy-bodies threshold."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from . import consts

if TYPE_CHECKING:
    from . import IndexStore


def lazy_above() -> int:
    """The page count above which rows load without their body: config.yaml's
    `index: {lazy_bodies_above: N}`, else LAZY_ABOVE. Anything but a whole number >= 0 (a bool,
    a string, a negative) is the default, so a typo never turns it off or on by surprise."""
    from keepfold import taint

    index = taint.config().get("index")
    n = index.get("lazy_bodies_above") if isinstance(index, dict) else None
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else consts.LAZY_ABOVE


class LazyRow(dict):
    """A row of `IndexStore.rows()` above the lazy threshold: `kind` and `title` are held; the
    `body` is read from the store when asked for (`row["body"]`, `row.get("body")`), never kept,
    so a loop over every page holds one body at a time; `fields` arrives as the stored JSON text
    and is decoded on first use (a reopen decodes none of them). A page that is gone
    reads as "".

    `fields` is a key like `kind`: every read that would list or copy the keys (`{**row}`,
    `dict(row)`, `keys`, `items`, `len`, `json.dumps`, `==`) decodes it first and then answers
    as a plain dict. `body` is the one key such a copy leaves out, as before."""

    __slots__ = ("_store", "_id", "_ftxt")

    def __init__(self, store: IndexStore, id: str, kind, title, fields):
        super().__init__(kind=kind, title=title)
        self._store, self._id = store, id
        self._ftxt = None
        if isinstance(fields, str):
            self._ftxt = fields
        else:
            dict.__setitem__(self, "fields", fields)

    def _thaw(self) -> None:
        if (txt := self._ftxt) is not None:
            dict.setdefault(self, "fields", json.loads(txt))  # a racing thread keeps the first
            self._ftxt = None

    def __missing__(self, key):
        if key == "body":
            return self._store.body(self._id)
        if key == "fields":
            self._thaw()  # a no-op once decoded: another thread may have decoded it meanwhile
            if dict.__contains__(self, "fields"):
                return dict.__getitem__(self, "fields")
        raise KeyError(key)

    def get(self, key, default=None):
        """`dict.get` that reads a lazy body when asked for `body`."""
        if key == "fields":
            self._thaw()
        return self["body"] if key == "body" else super().get(key, default)

    def __contains__(self, key) -> bool:
        return (
            key == "body"
            or (key == "fields" and self._ftxt is not None)
            or super().__contains__(key)
        )


def _thawing(name: str):
    base = getattr(dict, name)

    def method(self, *a, **k):
        self._thaw()
        return base(self, *a, **k)

    method.__name__ = name
    return method


# every other way to read or change the keys decodes `fields` first, so none sees it missing
for _n in (
    "__iter__",
    "__len__",
    "__eq__",
    "__ne__",
    "__repr__",
    "__reversed__",
    "__or__",
    "__ror__",
    "__ior__",
    "__setitem__",
    "__delitem__",
    "__reduce_ex__",
    "keys",
    "items",
    "values",
    "copy",
    "pop",
    "popitem",
    "setdefault",
    "update",
    "clear",
):
    setattr(LazyRow, _n, _thawing(_n))
del _n


__all__ = (
    "lazy_above",
    "LazyRow",
    "_thawing",
)
