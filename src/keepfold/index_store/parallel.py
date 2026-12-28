"""The first build in worker processes: parse ahead, write in this one."""

from __future__ import annotations

import logging
import multiprocessing
import os
import sqlite3
from concurrent.futures import ProcessPoolExecutor
from typing import TYPE_CHECKING

from keepfold import index_parse

from . import consts
from .host import PrepareHost
from .prepare import _Prep

log = logging.getLogger(__name__)


def _make_pool(workers: int):
    """Spawn, not fork: the parent holds sqlite connections and threads."""
    return ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn"))


class _ParallelMixin(PrepareHost):
    """Parse the pages of a big build in worker processes."""

    if TYPE_CHECKING:  # the sync mixin's method this one calls (host.py: calls the other way)

        def _write(self, preps, hidden: set[str], changed: set[str]) -> None: ...

    def _build_parallel(
        self, items, start: int, errors: list[str], hidden: set[str], changed: set[str]
    ) -> list:
        """Parse `items` in worker processes (`index_parse.parse_one`, one batch ahead of the
        writes); this process does every write, one transaction per batch of pages as the
        serial path does. Returns the items left for the serial path: all of them when no pool
        starts, those from the failed batch on when a worker dies."""
        n = min(4, (os.cpu_count() or 1) - 1)
        if n < 2:
            return items
        pool = None
        try:
            need = self._need_parse(items, start)
            pool = _make_pool(n)
            return self._write_parsed(
                pool, need, start, errors=errors, hidden=hidden, changed=changed
            )
        except Exception as e:  # noqa: BLE001  (no pool: processes, pickling, spawn)
            if isinstance(e, sqlite3.Error):
                raise
            log.warning(
                "parallel index build unavailable (%s); building serially", type(e).__name__
            )
            return items
        finally:
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)

    def _write_parsed(
        self,
        pool,
        need: list,
        start: int,
        *,
        errors: list[str],
        hidden: set[str],
        changed: set[str],
    ) -> list:
        """Parse `need` in `pool` one batch ahead and write each batch; the items left for the
        serial path ([] when all went through)."""
        root = str(self.vault.root)  # each worker checks containment, as vault._contained
        jobs = [
            (rel, kind, str(path), mt > start - consts.RACY_NS, root)
            for (rel, kind, path, mt, _sz, _f), _forced in need
        ]
        step = consts.BATCH
        ahead = pool.map(index_parse.parse_one, jobs[:step], chunksize=16)
        for i in range(0, len(need), step):
            cur = ahead
            ahead = (
                pool.map(index_parse.parse_one, jobs[i + step : i + 2 * step], chunksize=16)
                if i + step < len(need)
                else None
            )
            assert cur is not None  # `ahead` is None only after the last batch
            try:
                results = list(cur)
            except Exception as e:  # noqa: BLE001  (a dead worker, a pool that is gone)
                log.warning(
                    "parallel index build failed (%s) after %d of %d pages; finishing serially",
                    type(e).__name__,
                    i,
                    len(need),
                )
                return [it for it, _ in need[i:]]
            preps = self._parsed_preps(results, need[i : i + step], start, errors)
            self._write(preps, hidden, changed)
        return []

    def _parsed_preps(self, results: list, batch: list, start: int, errors: list[str]) -> list:
        """The (prep, item) pairs of one parsed batch; a page that failed to parse is (None,
        item), its error type noted in `errors`."""
        preps = []
        for res, (item, _forced) in zip(results, batch, strict=True):
            rel, kind, _p, mt, sz, _f = item
            if res[0] == "ok":
                racy = mt > start - consts.RACY_NS
                prep = _Prep(rel, kind, mt, sz, res[1], res[2], 0 if racy else 1, res[3])
                preps.append((prep, item))
                continue
            errors.append(res[1])
            log.warning("not indexing %s: %s", rel, res[2])  # class and line only
            self._bad[rel] = (mt, sz)
            preps.append((None, item))
        return preps


__all__ = ("_make_pool",)
