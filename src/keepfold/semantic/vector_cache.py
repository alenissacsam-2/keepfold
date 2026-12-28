"""The vector store on disk and the one matrix of it in memory.

The store is the SQLite file `.keepfold/vectors.db` (one per model, `keepfold.vecstore`); each
process reads it once into `_MEM` and then only the rows other processes saved. Every write goes
through `keepfold.vecstore`, and a damaged store is moved aside and started again. `release`
drops the memory copy so the mapped files close."""

from __future__ import annotations

import gc
import importlib.metadata
import json
import logging
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from keepfold import cachedir, callgate, seams, vecmap, vecstore
from keepfold._lazynp import lazy_np
from keepfold.index import Index

from . import chunking, presets

np = lazy_np(globals())  # numpy loads on first use
log = logging.getLogger(__name__)

__all__ = [
    "_MEM",
    "_unit",
    "_pages",
    "same",
    "_want",
    "_mem_key",
    "_npz_read",
    "_connect",
    "_code_heads_once",
    "_sync",
    "_save",
    "_read",
    "stamp",
    "heads",
    "stores",
    "prune",
    "_stack",
    "release",
    "_DONE",
    "_FAST",
    "_ROWS",
    "_row_of",
]

# vault root -> (the store's stamp as last seen, cache, stacked rows or None)
_MEM: dict[Path | tuple[Path, str], tuple] = {}


def _unit(v: np.ndarray) -> np.ndarray:
    return v / (np.linalg.norm(v) or 1.0)


def same(page: tuple | None, stored: tuple | None) -> bool:
    """True when a stored manifest is of the page as it is: the same (mtime_ns, size), wherever
    the file sits (a moved folder re-embeds nothing). Old manifests hold (relpath, mtime, size) and
    the stored path is never read back, so it is left as it was."""
    return page is not None and stored is not None and tuple(page)[-2:] == tuple(stored)[-2:]


def _pages(index: Index) -> dict[str, tuple]:
    """Page id -> its manifest (relpath, mtime_ns, size), kept while no page changes (callers
    must not change it)."""
    return index.memo(
        "pages",
        lambda: {
            id: (index._rel(p), *index._stats[p])  # not relative_to: most of a warm query
            for p, id in callgate.paced(index._ids.items())
            if id in index._notes
        },
    )


# The cache: page id -> (manifest (path, mtime_ns, size), full (every chunk built), chunk
# starts int32 (k,), unit vectors (k, dim)); chunk 0 is always the first row. In memory the
# vectors are views of the mapped float16 file (`vecmap`), or of one float32 matrix
# (`vecstore.stack`) when there is none; on disk, the rows of CACHE.


def _runtime() -> str:
    """onnxruntime's major.minor: another one may round a vector differently."""
    try:
        return ".".join(importlib.metadata.version("onnxruntime").split(".")[:2])
    except importlib.metadata.PackageNotFoundError:
        return ""


def _legacy(dim: int, model: str) -> dict:
    """The stamp before it held the prefixes, the pooling and the runtime."""
    return {"model": model, "text": chunking.TEXT_VERSION, "chunk": chunking.CHUNKING, "dim": dim}


def _want(dim: int, model: str = presets.MODEL) -> dict:
    """What a store's vectors were made with: other values empty it, so two devices that chose
    different models, prefixes or runtimes never mix vectors in one store."""
    s = next((s for s in presets.PRESETS.values() if s["model"] == model), {})
    return {
        **_legacy(dim, model),
        "query": s.get("query", ""),
        "passage": s.get("passage", ""),
        "pool": s.get("pool", ""),
        "runtime": _runtime(),
    }


def _stamp_ok(conn, dim: int, model: str, adopt: bool) -> bool:
    """The store's stamp matches `_want` in everything but the runtime (kept for diagnostics: an
    onnxruntime minor gives practically the same vectors, and a re-embed of a big vault takes
    hours). A legacy stamp (the four old values) counts too: those vectors were made with the
    same prefixes. With `adopt`, a stamp that differs only so is rewritten in place."""
    got, want = vecstore.get_meta(conn, "settings"), _want(dim, model)
    if got == want:
        return True
    same = isinstance(got, dict) and (
        {k: v for k, v in got.items() if k != "runtime"}
        == {k: v for k, v in want.items() if k != "runtime"}
        or got == _legacy(dim, model)
    )
    if same and adopt:
        with vecstore.tx(conn):
            vecstore.set_meta(conn, "settings", want)
    return same


def _mem_key(root: Path, model: str) -> Path | tuple[Path, str]:
    """`_MEM`'s key of `root`'s store of `model` (the fast one's is the root alone, as before)."""
    return root if model == presets.MODEL else (root, model)


def _npz_read(root: Path) -> dict:
    """The .npz cache from before the store, or {} when it is missing, unreadable or built
    with other settings."""
    try:
        with np.load(root / presets.NPZ, allow_pickle=False) as z:
            meta = json.loads(z["meta"].item())
            if [meta.get("model"), meta.get("text"), meta.get("chunk")] == [
                presets.MODEL,
                chunking.TEXT_VERSION,
                chunking.CHUNKING,
            ]:
                ids, full, page = [str(i) for i in z["ids"]], z["full"], z["page"]
                start, vecs = z["start"], z["vecs"].astype(np.float32)
                cut = np.searchsorted(page, np.arange(len(ids) + 1))
                return {
                    i: (
                        tuple(meta["pages"][i]),
                        bool(full[k]),
                        start[cut[k] : cut[k + 1]],
                        vecs[cut[k] : cut[k + 1]],
                    )
                    for k, i in enumerate(ids)
                }
    except (OSError, ValueError, KeyError) as e:
        if not isinstance(e, FileNotFoundError):
            log.warning("the old vector cache is unreadable: %s", e)
    return {}


def _connect(root: Path, dim: int, write: bool = True, vault=None, model: str = presets.MODEL):
    """The store of `model`, its settings checked (other ones empty it; a damaged one is moved
    aside through `vault` and made again) and, the fast one's, the .npz read into it once (never
    written again: `prune` deletes it). With `write` False (a dry run) nothing is made, moved or
    changed: None when there is no store or it holds other settings."""
    p = cachedir.at(root, presets.store_rel(presets.CACHE, model))
    if not write:
        if not p.is_file():
            return None
        conn = vecstore.connect(p, create=False)
        if not _stamp_ok(conn, dim, model, adopt=False):
            conn.close()
            return None
        return conn
    conn = vecstore.connect(p, vault=vault)
    try:
        if not _stamp_ok(conn, dim, model, adopt=True):
            vecstore.prepare(conn, _want(dim, model))
        # idempotent: a rerun upserts the same rows; the .npz was made by the fast model
        if model == presets.MODEL and not vecstore.get_meta(conn, "migrated"):
            vecstore.put(
                conn,
                {
                    i: (json.dumps(list(entry[0])), entry[1], entry[2], entry[3])
                    for i, entry in _npz_read(root).items()
                    if entry[3].shape[1] == dim
                },
            )
            with vecstore.tx(conn):
                vecstore.set_meta(conn, "migrated", True)
    except BaseException:
        conn.close()
        raise
    return conn


def _code_heads_once(conn, index: Index) -> None:
    """Once per store: delete the rows of pages with a "# line" in a fenced code block, whose
    head chunks changed (the manifest key would keep their old vectors until an edit);
    the refresh re-embeds just those. The "c13" meta flag makes it run once; the deletes bump
    the store's stamp, so every process's `_sync` drops the rows from memory too."""
    if vecstore.get_meta(conn, "c13"):
        return
    vecstore.delete(
        conn,
        [
            i
            for i in vecstore.manifests(conn)
            if i in index._notes
            and next(
                chunking._heads(chunking._filled(index._notes[i]["body"].strip()), code=True), None
            )
        ],
    )
    with vecstore.tx(conn):
        vecstore.set_meta(conn, "c13", True)


def _sync(conn, dim: int, store_stamp, cache: dict) -> tuple[tuple, bool]:
    return vecstore.sync(conn, dim, store_stamp, cache, lambda m: tuple(json.loads(m)))


def _save(conn, cache: dict, changed: set, gone, alive=None) -> None:
    """Upsert the `changed` pages and delete the `gone` ones; a disposable cache, so a failure
    is a warning (a later call embeds what is missing). `alive(id)` says whether the page's file
    is still there: a row whose page was forgotten while it was embedding is not stored."""
    if alive is not None:
        changed = {i for i in changed if alive(i)}
    try:
        vecstore.delete(conn, [i for i in gone if i not in cache])  # a changed page: upserted
        # id order, not the set's (PYTHONHASHSEED): rows land in the mapped file in this order,
        # and a BLAS cosine moves a float32 bit with its row's place
        vecstore.put(
            conn,
            {
                i: (json.dumps(list(cache[i][0])), *cache[i][1:])
                for i in sorted(changed)
                if i in cache
            },
        )
    except sqlite3.Error as e:
        log.warning("vector cache not saved: %s", e)


def _read(root: Path, model: str = presets.MODEL) -> dict:
    """Every stored row of `model`'s store: {id: (manifest, full, starts, float32 vectors)}; {}
    without a store."""
    p = cachedir.at(root, presets.store_rel(presets.CACHE, model))
    if not p.is_file():
        return {}
    with closing(vecstore.connect(p, create=False)) as conn:
        dim = (vecstore.get_meta(conn, "settings") or {}).get("dim")
        return (
            {
                i: (tuple(json.loads(m)), full, s, v.astype(np.float32))
                for i, m, full, s, v in vecstore.rows(conn, dim)
            }
            if dim
            else {}
        )


def stamp(root: Path, model: str | None = None) -> tuple | None:
    """The change stamp of the store of `model` (None: the one search uses, `active_model`),
    None when there is none or it is unreadable (the brain map's cache key)."""
    p = cachedir.at(root, presets.store_rel(presets.CACHE, model or presets.active_model(root)))
    if not p.is_file():
        return None
    try:
        with closing(vecstore.connect(p, create=False)) as conn:
            return vecstore.stamp(conn)
    except sqlite3.Error:
        return None


def heads(root: Path, model: str | None = None) -> tuple[list[str], np.ndarray]:
    """(ids, float32 chunk-0 vectors) of every page in the store of `model` (None: the one
    search uses), read now (the brain map's input: one row per page, not the whole matrix).
    FileNotFoundError without a store."""
    if not seams.allowed(root, "read"):
        return [], np.zeros((0, 0), np.float32)
    p = cachedir.at(root, presets.store_rel(presets.CACHE, model or presets.active_model(root)))
    if not p.is_file():
        raise FileNotFoundError(p)
    with closing(vecstore.connect(p, create=False)) as conn:
        dim = (vecstore.get_meta(conn, "settings") or {}).get("dim")
        return vecstore.heads(conn, dim) if dim else ([], np.zeros((0, 0), np.float32))


def stores(root: Path, rel: str = presets.CACHE) -> list[Path]:
    """The stores `rel` of every preset's model that exist under `root`."""
    return [
        p
        for s in presets.PRESETS.values()
        if (p := cachedir.at(root, presets.store_rel(rel, s["model"]))).is_file()
    ]


def prune(vault) -> int:
    """Delete the rows of pages that went or changed from every model's store, with no model
    needed (a forget or a settings change must not leave a page's vectors behind; a changed
    page is embedded again later). The old .npz is deleted when it holds such a row: the store
    read it in, so it only kept forgotten pages. Rows deleted from the stores."""
    from keepfold.catalog import Catalog

    root = vault.root
    have = stores(root)
    if not (have or (root / presets.NPZ).is_file()):
        return 0
    pages = _pages(Index(vault, Catalog.load(vault)))
    n = 0
    for p in have:
        with closing(vecstore.connect(p, vault=vault)) as conn:
            n += vecstore.delete(
                conn,
                [
                    i
                    for i, m in vecstore.manifests(conn).items()
                    if not same(pages.get(i), tuple(json.loads(m)))
                ],
            )
    if any(not same(pages.get(i), entry[0]) for i, entry in _npz_read(root).items()):
        vault.remove(root / presets.NPZ)
    return n


def _stack(root: Path, model: str, dim: int, cache: dict, conn) -> tuple:
    """`vecstore.stack(cache, dim)`, with the rows in the mapped float16 file (`vecmap`) when
    the store is saved and the file holds the cache's pages as they are: no float32 copy per
    process. A dry run (nothing saved, `conn` falsy), a file that does not match, or
    KEEPFOLD_VECMAP=0 (an escape hatch: a store on a network drive, a bench comparison) keeps
    the float32 stack."""
    if conn and os.environ.get("KEEPFOLD_VECMAP") != "0":
        try:
            mx = vecmap.Matrix.open(cachedir.at(root, presets.store_rel(presets.CACHE, model)), dim)
            mx.sync()
            if (got := mx.stack(cache)) is not None:
                return got
        except (sqlite3.Error, OSError, ValueError) as e:  # a disposable cache
            log.warning("vector file not used: %s", type(e).__name__)
    return vecstore.stack(cache, dim)


def release(root: Path | None = None) -> None:
    """Drop this process's copy of `root`'s vectors (None: every vault's), so the mapped
    float16 files (`vecmap`) close: Windows cannot delete or move a vault folder while one is
    mapped. The next search reads the store again."""
    global _ROWS
    _ROWS = (None, {})
    for d in (_MEM, _FAST, _DONE):
        for k in [k for k in d if root is None or (k[0] if isinstance(k, tuple) else k) == root]:
            del d[k]
    if (t := sys.modules.get("keepfold.topics")) is not None:
        # topics forwards `_PRIMED` live (pkgforward), which a module's attributes do not show
        t._PRIMED = (None, None, None)  # ty: ignore[missing-attribute]  # the hub prompt's copy
    gc.collect()


# _MEM key -> (weakref to the Index, its gen, weakref to the stack's rows) of the last full pass
# that found nothing missing (`vectors`) and of the last search (`search_vectors`); weak, so a
# cleared _MEM lets the mapped file go
_DONE: dict = {}
_FAST: dict = {}

# reach the top; tests set it False to prove the pruned rank returns what the full pass does

_ROWS: tuple = (None, {})  # the last stack's ids list and its id -> row


def _row_of(ids: list) -> dict[str, int]:
    """id -> row of a stack's page list, built when the list is a new one (`search_vectors`
    hands out the same list until its cache changes, `release` drops it)."""
    global _ROWS
    got = _ROWS
    if got[0] is not ids:
        got = _ROWS = (ids, {i: r for r, i in enumerate(ids)})
    return got[1]
