"""The Index's own state: its store, refresh, withheld set and page tables."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from keepfold import cachedir, seams
from keepfold.vault import VaultError, logical, page_key

from . import consts

if TYPE_CHECKING:
    import sqlite3
    import threading

    from keepfold.catalog import Catalog
    from keepfold.index_store import IndexStore
    from keepfold.vault.handle import Vault

    from .rows import _Rows

log = logging.getLogger(__name__)


class _ViewMixin:
    """A view over the shared store: refresh, withhold, page tables, snapshot."""

    if TYPE_CHECKING:  # set by Index.__init__; declared here so every mixin sees the same types
        vault: Vault
        save: bool
        withhold: Callable[[Any], Iterable[str]] | None
        catalog: Catalog
        states: Mapping[str, Any]
        day: str | None
        _store: IndexStore
        _own_store: bool
        _withheld: frozenset[str]
        _withheld_version: int
        _withheld_table: str
        _withheld_built: int
        _snippet_db: sqlite3.Connection | None
        _snippet_lock: threading.Lock
        _over: dict[str, Any]
        _opened_gen: int
        _view: _Rows
        _saved_gen: int | None
        _private_cache: tuple[tuple[int, int], frozenset[str]] | None
        _memo: dict[str, tuple[int, Any]]

    @property
    def db(self):
        """The store's connection, shared by every view (use the methods, not raw SQL)."""
        return self._store.db

    def close(self) -> None:
        """Let go of what this view holds: a private store's memory (a view that never writes
        has no other use for it); a shared store stays for the other views."""
        if self._own_store:
            self._store.release()

    def refresh(self, scan: bool = True) -> int:
        """Bring the store level with the files, then read what other processes committed and
        apply `withhold`; returns how many pages changed. `scan=False`: only the files this
        process wrote since (no stat scan). Pages under a private domain or area count as
        private (planner.hidden, the views' rule)."""
        if not seams.allowed(self.vault.root, "read"):  # an empty listing would drop every page
            return 0
        st = self._store
        st.catalog = self.catalog
        # a store with a background scan (index_store.BG_SCAN_PAGES) is never scanned here
        n = len(st.sync(self.catalog, None if scan and not st.scanning() else ()))
        st.poll()
        self._settle_withhold()
        return n

    def _ok(self) -> bool:
        """May this view use the store? Not for a caller the business gate denies: it sees no
        page (a store that is open, or one in the registry from before the vault was marked,
        is not a way round), and a closed store is not opened or created for it."""
        # an unmarked vault skips the filter lookup (this runs once per row read in a loop)
        root = self.vault.root
        return not seams.business_mode(root) or seams.allowed(root, "read")

    def _scan(self) -> dict[Path, tuple[str, tuple[int, int]]]:
        """The page files on disk now: path -> (kind, (mtime_ns, size))."""
        return {Path(p): (k, (mt, sz)) for k, mt, sz, p in self._store._scan().values()}

    def _fresh(self) -> None:
        """Before a read: the files this process wrote, and other processes' commits."""
        st = self._store
        if st.pending():
            st.catalog = self.catalog
            st.sync(self.catalog, ())
        st.poll()

    def _settle_withhold(self) -> None:
        """Recompute the withheld set; a change drops the caches that depend on it."""
        w = frozenset(self.withhold(self)) if self.withhold else frozenset()
        if w != self._withheld:
            self._withheld, self._private_cache = w, None
            self._withheld_version += 1

    def _not_withheld(self, col: str) -> str:
        """` AND <col> NOT IN (<this view's withheld ids>)` for a query on the store's tables,
        or "" when nothing is withheld. Call with the store's lock held."""
        if not self._withheld:
            return ""
        db = self._store.db
        have = db.execute(
            "SELECT 1 FROM temp.sqlite_master WHERE name = ?", (self._withheld_table,)
        ).fetchone()
        if self._withheld_built != self._withheld_version or not have:
            table = self._withheld_table
            db.execute(
                f"CREATE TEMP TABLE IF NOT EXISTS {table}(id TEXT PRIMARY KEY) WITHOUT ROWID"
            )
            db.execute(f"DELETE FROM temp.{self._withheld_table}")
            # one JSON array, not a row per id: a core-only client withholds every page (50k
            # ids: executemany took 0.2-0.4 s, json_each about a tenth of that)
            db.execute(
                f"INSERT OR IGNORE INTO temp.{self._withheld_table} SELECT value FROM json_each(?)",
                (json.dumps(sorted(self._withheld)),),
            )  # sorted: appends
            self._withheld_built = self._withheld_version
        return f" AND {col} NOT IN (SELECT id FROM temp.{self._withheld_table})"

    def _q(self, sql: str, args: tuple = (), col: str = "", col1: str = "") -> list:
        """The rows of `sql`, with `{nw}` where the filter on column `col` goes (this view's
        withheld ids; `{nw1}`: on `col1`)."""
        with self._store.lock:
            return self._store.db.execute(
                sql.format(
                    nw=self._not_withheld(col) if col else "",
                    nw1=self._not_withheld(col1) if col1 else "",
                ),
                args,
            ).fetchall()

    def page_sigs(self) -> dict[str, str]:
        """id -> "mtime_ns:size" of every live page (the night ledger's sig), withheld ones too."""
        return {
            i: f"{mt}:{sz}"
            for i, mt, sz in self._q("SELECT id, mtime_ns, size FROM pages WHERE state = 0")
        }

    def page_fingerprint(self) -> tuple:
        """(count, newest mtime_ns, summed sizes, summed mtime_ns >> 20, a hash of the ids) of the
        live pages: two statements, for a "nothing changed" compare (a sum of full mtimes would
        overflow; the ids catch a rename, which keeps the size and the mtime)."""
        row = tuple(
            self._q(
                "SELECT count(*), max(mtime_ns), sum(size), sum(mtime_ns >> 20) "
                "FROM pages WHERE state = 0"
            )[0]
        )
        ids = (
            self._q(
                "SELECT group_concat(id, char(10)) FROM (SELECT id FROM pages "
                "WHERE state = 0 ORDER BY id)"
            )[0][0]
            or ""
        )
        return (*row, hashlib.sha1(ids.encode()).hexdigest()[:16])

    @property
    def gen(self) -> int:
        """A number that changes when a page is added, changed or dropped (by any process, once
        seen) or this view's withheld set changes: `memo` keeps a fold while it holds."""
        self._fresh()
        return (self._store.gen << 20) | (self._withheld_version & 0xFFFFF)

    @property
    def _notes(self) -> Mapping[str, dict]:
        return self._over.get("_notes", self._view)

    @_notes.setter
    def _notes(self, value) -> None:  # semantic.fill_later gives its copy page tables of its own
        self._over = {**self._over, "_notes": value}

    @property
    def _ids(self) -> Mapping[Path, str]:
        if "_ids" in self._over:
            return self._over["_ids"]
        return self._store.files()[0] if self._ok() else {}

    @_ids.setter
    def _ids(self, value) -> None:
        self._over = {**self._over, "_ids": value}

    @property
    def _stats(self) -> Mapping[Path, tuple[int, int]]:
        if "_stats" in self._over:
            return self._over["_stats"]
        return self._store.files()[1] if self._ok() else {}

    @_stats.setter
    def _stats(self, value) -> None:
        self._over = {**self._over, "_stats": value}

    @property
    def _flagged(self) -> frozenset[str]:
        """Domains, areas and concepts with their own `private: true`."""
        return self._store.flagged() if self._ok() else frozenset()

    @property
    def playbook_scopes(self) -> dict[str, object]:
        """Playbook id -> its own `scope:` (None: all), for hidden and withheld ones too, so
        `withhold` can keep out the ones a client's profile does not allow."""
        return self._store.playbook_scopes() if self._ok() else {}

    @property
    def space_marks(self) -> dict[str, tuple[str, str | None]]:
        """Page id -> (path, own `space:`), for `withhold` to keep out the pages outside the
        spaces an app is narrowed to (keepfold.spaces)."""
        return self._store.space_marks() if self._ok() else {}

    @property
    def _private(self) -> frozenset[str]:
        """Pages no result may name: own `private: true`, hidden by a private parent, and what
        this view withholds."""
        st = self._store
        if not self._ok():
            return frozenset()
        key = (st.gen, self._withheld_version)
        if self._private_cache is None or self._private_cache[0] != key:
            marks, rows = st.marked(), st.rows()
            held = frozenset(i for i in self._withheld if i in rows or i in marks)
            self._private_cache = (key, frozenset(marks) | held)
        return self._private_cache[1]

    @property
    def snapshot_path(self) -> Path:
        """Where the legacy snapshot file lives."""
        return cachedir.at(self.vault.root, consts.SNAPSHOT)

    @staticmethod
    def _rel(path) -> str:
        # page paths are always <root>/<kind folder>/<id>.md; pathlib.relative_to cost ~1 s
        return page_key(path)

    def _snapshot_data(self) -> dict:
        """The legacy snapshot (schema 1) of this view's pages: what the hooks and the dashboard
        still read until those readers move to the store. A page this view withholds is left out,
        as a hidden one always was (its own `private: true` is kept as a marker, but for a
        mistake, which `planner.hidden` hides)."""
        files = {}
        for rel, mt, sz, kind, id, state, fields, body, flags in self._q(
            "SELECT rel, mtime_ns, size, kind, id, state, fields, body, flags FROM pages "
            "WHERE state <> 2"
        ):
            key = logical(f"{rel.rpartition('/')[0].rpartition('/')[2]}/{rel.rpartition('/')[2]}")
            if state == 0 and id not in self._withheld:
                files[key] = [mt, sz, kind, id, json.loads(fields), body]
            elif state == 1 and kind != "mistake" and (id not in self._withheld or flags & 1):
                files[key] = [mt, sz, kind, id, {"private": True, "flagged": bool(flags & 1)}]
        return {"schema": consts.SNAPSHOT_SCHEMA, "files": files}

    @property
    def dirty(self) -> bool:
        """Compatibility, until the snapshot's readers (the prime hook, the delta, the
        dashboard) to the store: is the legacy snapshot file behind this view? Missing, or a
        page changed in the store since this view last wrote it (or opened)."""
        if not self.save or not self.snapshot_path.is_file():
            return self.save
        self._fresh()
        return self._store.gen != (self._opened_gen if self._saved_gen is None else self._saved_gen)

    def save_snapshot(self) -> None:
        """Compatibility, until the snapshot's readers move to the store: write the legacy
        file from the store's pages. Only callers that ask do (a server's exit, the team
        snapshot job); the index never writes it on its own. A failure only logs."""
        if not self.save:
            return
        try:
            self._fresh()
            gen = self._store.gen
            with self.vault.lock():  # the lock creates .keepfold/
                self.vault.write_text(
                    self.snapshot_path, json.dumps(self._snapshot_data(), ensure_ascii=False)
                )
            self._saved_gen = gen
        except (VaultError, OSError) as e:
            log.warning("index snapshot not saved: %s", e)

    def memo(self, name: str, make):
        """`make()`, computed once per generation (`gen`: every page added or dropped makes
        a new one), for folds over the pages that every call would otherwise redo."""
        gen = self.gen  # read first: a page changed while `make` runs is a miss next time
        hit = self._memo.get(name)
        if hit is None or hit[0] != gen:
            hit = self._memo[name] = (gen, make())
        return hit[1]

    @property
    def lazy_bodies(self) -> bool:
        """Do this view's rows read their body from the store when asked (a vault above
        `index_store.lazy_above()` pages)? `row["body"]` works either way."""
        return self._ok() and "_notes" not in self._over and self._store.is_lazy()

    def iter_notes(self, kinds=None):
        """(id, row) of the pages this view shows (of `kinds`; None: all), each row with its
        `body` in it, for a pass over many pages. Resident: `_notes.items()`, as it was. Lazy: the
        bodies stream from the store (`IndexStore.iter_bodies`) one batch at a time and the row is
        a copy that holds its body, so the pass never holds more than a batch of text."""
        if not self.lazy_bodies:
            return iter(
                [kv for kv in self._notes.items() if kinds is None or kv[1]["kind"] in kinds]
            )
        self._fresh()
        return self._stream(kinds)

    def folded(self, name: str, kind: str, parse) -> dict[str, Any]:
        """id -> `parse(title, body)` for this view's pages of `kind` where it is not None, a fold
        over the bodies of that kind. Kept per page in the store (`IndexStore.folded`): a page
        added, changed or forgotten costs one parse, not a walk over every body. A copy of the
        page tables (`semantic.fill_later`'s) or a closed view walks its own pages instead."""
        if self._ok() and "_notes" not in self._over:
            self._fresh()
            return {
                i: v for i, v in self._store.folded(name, kind, parse).items() if i in self._view
            }
        return {
            i: v
            for i, n in self.iter_notes((kind,))
            if (v := parse(n["title"], n["body"])) is not None
        }

    def _stream(self, kinds):
        rows = self._view
        for id, body in self._store.iter_bodies(kinds):
            if (n := rows.get(id)) is not None:  # not withheld, not dropped since the batch
                yield id, {**n, "body": body}

    def visible(self, id: str) -> bool:
        """Is `id` a page this view may show (open, not private, not hidden, not withheld)?"""
        return id in self._view
