"""The search index every tool reads: a client's view over the persistent store
`.keepfold/index.db` (keepfold.index_store), which holds each page's text once for every
process and client of the vault.

Backs `keepfold_find` and `keepfold_read` (docs/tools.md). Notes with `private: true`, and catalog
entries under a private domain or area (`planner.hidden`), are markers in the store, never text,
so no tool can return them; what a client's profile withholds is filtered out of every read.

The package: `consts` (the numbers and SQL fragments), `fts_match` (user text to a MATCH string),
`untrusted` (the `<untrusted_note>` wrapper), `reading` (text helpers), `snapshot`, `rows`, and the
`Index` methods in mixins by concern: `view`, `ranking`, `graph`, `find`, `read`. Callers and tests
keep using `keepfold.index.X`: reading X gives the owner module's value, and setting or deleting X
changes the owner module, so a patch on `keepfold.index` reaches the code that reads it.
"""

from __future__ import annotations

import itertools
import sqlite3
import sys
import threading
import types
import weakref
from collections.abc import Mapping
from typing import Any

from keepfold.index_cols import (  # noqa: F401  (the names other modules import from here)
    EDGE_KEYS,
    FENCE_RE,
    FTS_TOKENIZE,
    LINK_RE,
    PHON_TOKENIZE,
    PHW_TOKENIZE,
    WIKILINK_RE,
    aliases,
    link_targets,
)
from keepfold.index_cols import edge_targets as _edge_targets  # noqa: F401
from keepfold.index_cols import plain as _plain  # noqa: F401
from keepfold.index_cols import target as _target  # noqa: F401
from keepfold.index_store import _FTS_COLS, _VIEW_COLS, IndexStore  # noqa: F401
from keepfold.vault import Vault

from . import consts, fts_match, reading, rows, snapshot, untrusted
from .find import _FindMixin
from .graph import _GraphMixin
from .ranking import _RankingMixin
from .read import _ReadMixin
from .rows import _drop_temp, _Rows
from .view import _ViewMixin

_VIEWS = itertools.count(1)


class Index(_ViewMixin, _RankingMixin, _GraphMixin, _FindMixin, _ReadMixin):
    """The search index of a vault, as one client sees it: a view over the persistent store
    (`keepfold.index_store`, `.keepfold/index.db`). Pages, text and graph live once per vault in
    the store and are shared by every view; a view adds what it must not show (`withhold`) as a
    filter on every read, the states and the day. `save=False`: a view that never writes: it
    has a store of its own, in memory."""

    def __init__(
        self,
        vault: Vault,
        catalog,
        states: Mapping[str, Any] | None = None,
        withhold=None,
        *,
        save: bool = True,
        scan: bool = True,
    ):
        self.vault = vault
        self.save = save
        # (this index) -> ids this view never shows, like private ones: a non-owner server's me/
        # pages not shared with work, a profile's out-of-scope playbooks, every page for a core-only
        # client (tools.keepfold.Keepfold._index_withheld). A filter at read time, not a missing row
        self.withhold = withhold
        self.catalog = catalog
        self.states: Mapping[str, Any] = states or {}
        self.day: str | None = None  # local day `states` are as of, for find(kind="due")
        self._store = IndexStore.open(vault, shared=save)
        self._own_store = not save  # a store of this view alone
        self._withheld: frozenset[str] = frozenset()
        self._withheld_version = 0  # moves with `_withheld`: part of `gen` and of every cache below
        self._withheld_table = f"w{next(_VIEWS)}"  # this view's temp table of withheld ids
        self._withheld_built = -1
        self._snippet_db: sqlite3.Connection | None = None  # `_cut`'s one in-memory FTS5 table
        self._snippet_lock = threading.Lock()
        weakref.finalize(self, _drop_temp, self._store, self._withheld_table)
        self._over: dict[str, Any] = {}  # `_notes`, `_ids`, `_stats` as a copy sets them
        self._opened_gen = -1  # the store's gen once opened: later changes make the snapshot stale
        self._view = _Rows(self)
        self._saved_gen: int | None = None  # the store's gen when this view last wrote the snapshot
        self._private_cache: tuple[tuple[int, int], frozenset[str]] | None = None
        self._memo: dict[str, tuple[int, Any]] = {}
        n = self.refresh(scan)  # scan=False: the caller knows the store was scanned a moment ago
        if self._ok() and not n:  # nothing changed since the store was opened: as saved
            self._store.rows()
            self._opened_gen = self._store.gen

    # ---- the store ------------------------------------------------------------


_MODULES = (consts, untrusted, reading, fts_match, snapshot, rows)
_OWNER: dict[str, types.ModuleType] = {}
for _m in _MODULES:
    for _name in _m.__all__:
        assert _name not in _OWNER, f"{_name} is defined in two index modules"
        _OWNER[_name] = _m
        globals()[_name] = getattr(_m, _name)


class _Package(types.ModuleType):
    """The package's module class: a write or delete of a name goes to its owner too."""

    def __setattr__(self, name: str, value) -> None:
        owner = _OWNER.get(name)
        if owner is not None:
            setattr(owner, name, value)
        super().__setattr__(name, value)

    def __delattr__(self, name: str) -> None:  # mock.patch's exit deletes, then sets the old value
        owner = _OWNER.get(name)
        if owner is not None:
            delattr(owner, name)
        super().__delattr__(name)


sys.modules[__name__].__class__ = _Package
