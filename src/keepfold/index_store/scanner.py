"""The background scan for edits made outside this process, and the stat listing it uses."""

from __future__ import annotations

import contextlib
import logging
import sqlite3
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from keepfold import callgate, seams
from keepfold.vault import ID_RE, PRIVATE_BROWSE_DIR, Vault

from . import consts
from .host import ScannerHost

log = logging.getLogger(__name__)


class _ScannerMixin(ScannerHost):
    """The scan thread and the page-file listing."""

    if TYPE_CHECKING:  # the sync mixin's method this one calls (host.py: calls the other way)

        def sync(
            self, catalog, paths: Iterable[Path] | None = None, outside: tuple | None = None
        ) -> set[str]: ...

    # ---- the background scan for outside edits ----------------------------------------

    def big(self) -> bool:
        """Does the store hold `BG_SCAN_PAGES` open pages or more (once seen, it stays so across
        a release)? Then a thread scans for outside edits and a tool call does not."""
        if self._rows is not None:
            self._was_big = len(self._rows) >= consts.BG_SCAN_PAGES
        elif self._db is not None and not self._was_big:  # rows not loaded yet: ask the file
            self._was_big = self.count() >= consts.BG_SCAN_PAGES
        return self._was_big

    def resumable_big(self) -> bool:
        """Is the file on disk a finished store of `BG_SCAN_PAGES` pages or more? A start-up
        then answers from it as it is and lets the thread scan, instead of scanning first."""
        if not seams.allowed(self.vault.root, "read"):
            return False
        with self.lock:
            if self._meta("complete") != "1" or self.count(open_only=False) < consts.BG_SCAN_PAGES:
                return False
            self._was_big = True
            return True

    def scanning(self) -> bool:
        """Is the background scan running?"""
        s = self._scanner
        return s is not None and s[0].is_alive()

    def start_scanner(self, min_s: float, context=None) -> None:
        """Start the one thread of this store that scans for outside edits (`scan_outside`),
        every `min_s` seconds at least and each time SCAN_IDLE_X times the last scan's time
        after it, so a slow scan never takes more than a tenth of the time. A call while it
        runs does nothing; `release` stops it. `context`: the thread's contextvars."""
        if self.scanning():  # without the lock: a tool call must not wait for the scan's holds
            return
        with self.lock:
            if self.scanning():
                return
            stop = threading.Event()
            th = threading.Thread(
                target=self._scan_loop,
                args=(stop, min_s),
                daemon=True,
                name="keepfold-index-scan",
                context=context,
            )
            self._scanner = (th, stop)
            th.start()

    def stop_scanner(self, join: bool = False) -> None:
        """Tell the scan thread to end. `join` waits for it: never with the lock held (the
        thread may be waiting for it)."""
        s, self._scanner = self._scanner, None
        if s is not None:
            s[1].set()
            if join:
                s[0].join(10)

    def _scan_loop(self, stop: threading.Event, min_s: float) -> None:
        with callgate.background():  # every step below rests while a tool call runs
            self._scan_steps(stop, min_s)

    def _scan_steps(self, stop: threading.Event, min_s: float) -> None:
        wait = 0.0
        while not stop.wait(wait):
            t = time.monotonic()
            try:
                callgate.yield_now()
                self.scan_outside(stop)
                self._idle_checkpoint()
            except Exception as e:  # noqa: BLE001  (a failed scan is tried again, never fatal)
                log.warning("index store: background scan failed (%s)", type(e).__name__)
            spent = time.monotonic() - t
            try:  # a folds rebuild gets SCAN_IDLE_X times the scan's time, then the next scan
                more = self._fold_step(stop, max(1.0, consts.SCAN_IDLE_X * spent))
            except Exception as e:  # noqa: BLE001  (tried again at the next step, never fatal)
                more = False
                log.warning("index store: folds rebuild step failed (%s)", type(e).__name__)
            try:  # the hot postings' step: one build or fold at a time, between scans
                end, hot_more = time.monotonic() + max(1.0, consts.SCAN_IDLE_X * spent), False
                callgate.yield_now()
                while self.hot.step(stop, seed=True):
                    callgate.yield_now()  # no lock is held here
                    if hot_more := time.monotonic() >= end:
                        break
            except Exception as e:  # noqa: BLE001  (tried again at the next step, never fatal)
                hot_more = False
                log.warning("index store: hot postings step failed (%s)", type(e).__name__)
            graph_more = self._graph_steps(stop, max(1.0, consts.SCAN_IDLE_X * spent))
            wait = max(
                min_s,
                consts.SCAN_FLOOR_S,
                0 if more or hot_more or graph_more else consts.SCAN_IDLE_X * spent,
            )

    def _graph_steps(self, stop: threading.Event, budget_s: float) -> bool:
        """The name keys' batches (the E-S18 pair reads them) for up to `budget_s`; True when
        pages are left. Tried again at the next step on an error, never fatal."""
        from keepfold import graph  # lazy: graph imports cascade

        end = time.monotonic() + budget_s
        try:
            callgate.yield_now()
            while graph.step(self, stop):
                callgate.yield_now()
                if time.monotonic() >= end:
                    return True
        except Exception as e:  # noqa: BLE001
            log.warning("index store: name keys step failed (%s)", type(e).__name__)
        return False

    def _unconfirmed(self, stop: threading.Event | None = None) -> set[str]:
        """The rels whose stat was taken in the racy window (their hash is yet to be checked),
        read on a read-only connection of its own (never creating the file, which a release,
        forget or rebuild may have just removed) so the store's lock is free meanwhile. Empty
        once `stop` is set; never opens a released store."""
        sql = "SELECT rel FROM pages WHERE confirmed = 0"
        if stop is not None and stop.is_set():
            return set()
        if self.path is not None:
            from keepfold.index_ro import _uri

            con = None
            try:
                con = sqlite3.connect(_uri(self.path), uri=True, timeout=5.0)
                return {r for (r,) in con.execute(sql)}
            except sqlite3.Error:
                pass  # busy, or the file is gone: read it through the store's own connection
            finally:
                if con is not None:
                    with contextlib.suppress(sqlite3.Error):
                        con.close()
        with self.lock:
            if (stop is not None and stop.is_set()) or self._db is None:
                return set()
            return {r for (r,) in self._db.execute(sql)}

    def scan_outside(self, stop: threading.Event | None = None) -> int:
        """Bring the store level with edits made outside this process (Obsidian, a sync): list
        and stat every page file with the lock free, find the files whose stat differs from
        `_stat_of_path` (and the unconfirmed rows), then read just those under the lock. Own writes
        go first (`mark_dirty`). Returns how many pages changed. shortcut: a listing with no
        page at all against a store with pages is a vanished folder, not a delete: skipped."""
        root = self.vault.root
        if not seams.allowed(root, "read"):
            return 0
        with self.lock:
            if (stop is not None and stop.is_set()) or self._db is None or self.catalog is None:
                return 0
            known = dict(self.files()[1])  # taken before the listing: a page made between the
            # two is new to `known`, never missing from the listing
        n = len(str(root)) + 1
        seen = self._scan()
        if (stop is not None and stop.is_set()) or (known and not seen):
            return 0  # released while listing, or a vanished folder
        # paced: a scan thread rests for a running tool call every few hundred paths
        have = {str(p): st for p, st in callgate.paced(known.items())}
        cand = {rel: v for rel, v in callgate.paced(seen.items()) if have.get(v[3]) != (v[1], v[2])}
        paths = {v[3] for v in callgate.paced(seen.values())}
        gone = [p[n:].replace("\\", "/") for p in callgate.paced(have) if p not in paths]
        unconf = self._unconfirmed(stop)
        cand |= {rel: seen[rel] for rel in unconf if rel in seen}
        with self.lock:
            if (stop is not None and stop.is_set()) or self._db is None:
                return 0
            catalog = self.catalog
            self.sync(catalog, ())  # own writes first: they are not in the listing's picture
            changed = self.sync(catalog, outside=(cand, gone, unconf))
            if changed:
                self.scan_gen += 1
            return len(changed)

    def _rel_kind(self, path: Path) -> tuple[str, str] | None:
        """(rel, kind) of a page file under the vault, or None for any other path."""
        try:
            rel = Path(path).relative_to(self.vault.root).as_posix()
        except ValueError:
            return None
        head, _, name = rel.rpartition("/")
        if not name.lower().endswith(".md") or not ID_RE.fullmatch(name[:-3]):
            return None
        if rel.startswith(PRIVATE_BROWSE_DIR + "/"):
            return None
        for d, kind in self._dirs:
            if head == d or (kind == "browse" and head.startswith(d + "/")):
                return rel, kind
        return None

    def _scan(self) -> dict[str, tuple[str, int, int, str]]:
        """rel -> (kind, mtime_ns, size, path) of every page file, from the directory listing
        (shortcut: on Windows a file open for writing may show its old stat; the racy-stat
        hash check and the next scan after it closes cover that)."""
        root = str(self.vault.root)
        n, out = len(root) + 1, {}
        for kind in Vault.KIND_DIRS:
            for e in callgate.paced(self.vault.note_entries(kind)):
                if not ID_RE.fullmatch(e.name[:-3]):
                    continue
                try:
                    st = e.stat()
                except OSError:
                    continue
                out[e.path[n:].replace("\\", "/")] = (kind, st.st_mtime_ns, st.st_size, e.path)
        return out
