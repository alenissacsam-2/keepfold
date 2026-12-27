"""The vault's Latin words by phonetic skeleton, for `semantic.variants`: skeleton -> {word: pages
holding it}, derived in RAM from the main table's `fts5vocab` (term, doc count), never stored."""

from __future__ import annotations

import sqlite3
import threading
import time

from keepfold import translit

__all__ = ["SurfaceMap", "step"]


class SurfaceMap:
    """skeleton -> the vault's Latin words with it (4+ ASCII letters), as {word: pages holding it}.

    Read from the main table's `fts5vocab` (every term and its doc count), so a word no page holds
    any more is not in it (FTS5 drops a deleted page's terms; `IndexStore.scrub` merges them out
    and refreshes). `term -> skeleton` is kept across refreshes: only a term the last read had not
    seen is folded. Built by the first query that needs it, then kept level with `store.gen` by
    the scan thread (`step`); a query reads the last map and never waits for a rebuild."""

    def __init__(self, store) -> None:
        self.store = store
        self._skel: dict[str, str] = {}  # term -> skeleton ("" for a term with none that counts)
        self._by_skel: dict[str, dict[str, int]] = {}
        self._gen: int | None = None
        self._want = False  # a query met a store with a scan thread and no map: build it there
        self._lock = threading.Lock()
        self.stats = {"refreshes": 0, "folded": 0, "ms": 0.0, "terms": 0, "skeletons": 0}

    def clear(self) -> None:
        with self._lock:
            self._skel, self._by_skel, self._gen = {}, {}, None

    def surfaces(self, skeleton: str) -> dict[str, int]:
        """The words of `skeleton` and their page counts, from the last map (built now if there is
        none yet, or if no scan thread keeps it level; a store with a scan thread has it built
        there, and this query goes without)."""
        if self._gen is None and self.store.scanning():
            self._want = True
            return {}
        if self._gen is None or (self._gen != self.store.gen and not self.store.scanning()):
            self.refresh()
        return self._by_skel.get(skeleton, {})

    def step(self, stop: threading.Event) -> bool:
        """The scan thread's turn: bring the map level with `store.gen`. False: nothing more."""
        if stop.is_set() or self.store._db is None or (self._gen is None and not self._want):
            return False  # never built: no query has asked for it, so nothing to keep level
        if self._gen != self.store.gen:
            self.refresh()
        return False

    def refresh(self) -> None:
        """Read the vocabulary again and fold the terms new since the last read."""
        t0 = time.perf_counter()
        with self._lock:
            gen = self.store.gen  # first: a write during the read is a miss next time
            terms = self._read()
            skel, fold, new = self._skel, translit.fold, 0
            by: dict[str, dict[str, int]] = {}
            keep: dict[str, str] = {}
            for term, doc in terms:
                s = skel.get(term)
                if s is None:
                    s = fold(term)
                    s = s if len(s) >= translit.VARIANT_MIN else ""
                    new += 1
                keep[term] = s
                if s:
                    by.setdefault(s, {})[term] = doc
            self._skel, self._by_skel, self._gen, self._want = keep, by, gen, False
            self.stats["refreshes"] += 1
            self.stats["folded"] += new
            self.stats["ms"] = (time.perf_counter() - t0) * 1000
            self.stats["terms"], self.stats["skeletons"] = len(keep), len(by)

    def _read(self) -> list[tuple[str, int]]:
        """(term, doc count) of the 4+ ASCII-letter terms of `fts` that some page holds. A file
        store is read on a connection of its own (no lock held through the scan of the index); an
        in-memory one through its connection, under the lock."""
        sql = (
            "SELECT term, doc FROM temp.vocab WHERE doc > 0 AND length(term) >= 4 "
            "AND term NOT GLOB '*[^a-z]*'"
        )
        make = "CREATE VIRTUAL TABLE IF NOT EXISTS temp.vocab USING fts5vocab(main, fts, row)"
        store = self.store
        if store.path is not None:
            from keepfold.index_ro import _uri

            con = sqlite3.connect(_uri(store.path), uri=True, timeout=5.0, check_same_thread=False)
            try:
                con.execute(make)
                return con.execute(sql).fetchall()
            finally:
                con.close()
        with store.lock:
            store.db.execute(make)
            return store.db.execute(sql).fetchall()


def step(store, stop: threading.Event) -> None:
    """The scan thread's turn for `store`'s map (None until a query has asked for it)."""
    if store.variants is not None:
        store.variants.step(stop)
