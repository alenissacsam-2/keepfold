"""Finishing a forget: the search index store scrubbed in place, the vectors of pages that went
deleted and their files compacted, fold checkpoints and approximate-tier files deleted, the
SQLite stores compacted and damaged copies deleted. A step that fails does not stop the
others."""

from __future__ import annotations

import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from keepfold import cachedir, localstate, prefetch, tombstone
from keepfold.vault import Vault

from . import applied, chat_stores

log = logging.getLogger(__package__)  # keepfold.forget, whichever submodule logs

__all__ = (
    "CACHES",
    "DBS",
    "BROWSE_DBS",
    "VECTOR_DBS",
    "_finish",
    "_brain_compact",
    "TRUNCATE_TRIES",
    "_truncate",
    "_scrub_store",
    "cache_files",
    "_stores",
    "_compact",
    "_compact_vectors",
)


# The cache registry: the disposable caches under .keepfold/ that hold text or vectors of
# pages, as patterns. `_finish` scrubs each in place (the store and its WAL through `_scrub_store`,
# a quarantined copy deleted, the float32 files zeroed by `semantic.prune` and compacted by
# `_compact_vectors`); `keepfold index rebuild` brings them back. A test reads the raw bytes of
# every file `cache_files` lists after a forget.
CACHES = (
    "index.db",
    "index.db-wal",
    "index.db-shm",
    "index.db.bad-*",
    "vectors/*.f32",
    "vectors/*.f16",  # .f16: the old layout, a file a crash left
    "vectors/*.ann",  # approximate-tier index files (`ann`): deleted, rebuilt on demand
    "folds/*",
)  # fold checkpoints: question and concept text; deleted, not scrubbed
DBS = (".keepfold/vectors.db", chat_stores.STATE, chat_stores.NIGHT)
BROWSE_DBS = (
    ".keepfold/browse/store.db",
    ".keepfold/browse/vectors-private.db",
    ".keepfold/browse/vectors-items.db",
)
# semantic.CACHE, browse vectors.CACHE and items.CACHE: each search model keeps its own copy
VECTOR_DBS = (
    ".keepfold/vectors.db",
    ".keepfold/browse/vectors-private.db",
    ".keepfold/browse/vectors-items.db",
)


def _finish(vault: Vault, mark: bool = True, full: bool = False, build: bool = True) -> dict:
    """The search index store (`.keepfold/index.db`) brought level with the pages and scrubbed in
    place, the vectors of pages that went or changed deleted, the SQLite stores compacted,
    damaged copies of them deleted. `mark`: the forget this process runs is applied now (a
    `reapply` is not that forget: it leaves the mark to the forget in flight). `full`: read
    every page's stat, for a vault that changed under the store (a restore); else only the
    files this forget wrote (`_flow` opened the store first, so each was marked). `build`: a
    vault with no store gets one now, for the receipt's list of pages that still mention the
    text; without it (a restore's re-apply, a browse forget) there is nothing to scrub."""
    from keepfold import ann, brainmap, foldcache, quarantine, semantic
    from keepfold.events import EventLog
    from keepfold.prime import preferences

    # approximate-tier index files hold page vectors: deleted. A tier that fails must not stop the
    # forget half way: every step below runs, then the first error is raised
    ann_error = None
    try:
        ann.drop(vault.root)
    except Exception as e:  # noqa: BLE001
        ann_error = e
    foldcache.drop(vault)  # the fold checkpoints hold question text: deleted, rebuilt by a refold
    preferences.drop(vault)  # the preference line vectors: rebuilt, line by line, by the next prime
    prefetch.clear(vault.root)  # the brain's kept prime selections hold page text, as the maps do
    # the files the sweep left clean are recorded so, so later reads (the prime hook's too) skip
    # them instead of redacting a big log again
    EventLog(vault).settle()
    _brain_compact(vault.root)  # a brain of another process lets go of the store and the maps
    if cachedir.at(
        vault.root, ".keepfold/vectors"
    ).is_dir():  # release collects garbage: not for nothing
        semantic.release(vault.root)  # this process's maps: a mapped file cannot be replaced
    store, left = _scrub_store(vault, full, build)
    if mark and (ids := tombstone.PENDING.pop(vault.root, None)):  # its sweep ended: applied
        applied.mark_applied(vault, ids)
    out = {
        "index_store": int(store is not None and left == 0),
        "vectors": semantic.prune(vault),
    }  # zeroes the float32 rows; VACUUM: its own DB lock
    out["vectors"] += _compact_vectors(vault)  # copied without the dead rows, the old file gone
    try:  # again: a build that read the rows before the prune and landed its files since is gone
        ann.drop(vault.root)  # (the prune changed the stamp, so a later build deletes its own)
    except Exception as e:  # noqa: BLE001
        ann_error = ann_error or e
    for rel in (brainmap.BLOB, brainmap.MEMO):  # the same for the brain map's view caches: their
        for d in cachedir.dirs(vault.root):  # writes check the stamp, which only the prune changed
            vault.remove(d / Path(rel).name)
    out["compacted"] = sum(_compact(p) for p in _stores(vault.root, DBS))
    out["damaged"] = sum(vault.remove(p) for p in quarantine.found(vault.root))
    if ann_error is not None:
        raise ann_error
    return {**out, "index": store, "index_left": left}


def _brain_compact(root: Path) -> None:
    """The brain of another process asked to let go of the store and the maps
    (`index_admin.brain_compact`), so the compaction below finds no reader that pins a WAL
    frame and no mapped file; `_truncate` asks again while a checkpoint stays busy."""
    from keepfold import index_admin

    index_admin.brain_compact(root)


TRUNCATE_TRIES = 6


def _truncate(con: sqlite3.Connection, root: Path | None = None) -> bool:
    """`PRAGMA wal_checkpoint(TRUNCATE)` until it reports busy = 0 (a reader pinned a frame:
    ask the brain to let go again, wait a little). False when it never did."""
    for i in range(TRUNCATE_TRIES):
        if con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0:
            return True
        if root is not None:
            _brain_compact(root)
        time.sleep(0.05 * 2**i)
    return False


def _scrub_store(vault: Vault, full: bool, build: bool = True):
    """(the vault's IndexStore, 0), or (store, 1) when text of a forgotten page may still sit in
    its files. The store is brought level with the pages (`full`: every stat; else only the
    files this process wrote), then `IndexStore.scrub`: the freed pages zeroed (secure_delete),
    the phonetic tables merged without the dropped rows, the WAL truncated, with the checkpoint
    asked again while a reader pins it. A store with no file (nothing was ever written) is built
    first, so the receipt can name the pages that still mention the text. If the file cannot be
    scrubbed it is deleted whole and built again; if even that fails the caller says so."""
    from keepfold.catalog import Catalog
    from keepfold.index_store import IndexStore, _unlink

    store = IndexStore.open(vault)
    # copies of a damaged file, and an old index-snapshot.json (no core code reads or writes one
    # now; one left by an older Keepfold or a downgrade holds page text this forget cannot sweep)
    left = sum(
        not _unlink(p)
        for d in cachedir.dirs(vault.root)  # where the caches are, and what an old move left
        for p in (*d.glob("index.db.bad-*"), d / "index-snapshot.json")
    )
    cat = Catalog.load(vault)
    store.catalog = cat
    try:
        fresh = not store.is_open() and not (store.path and store.path.is_file())
        if fresh and not build:
            return store, left
        store.sync(cat, None if full or fresh else ())
        if store.pending():  # busy: the files were not read, so their old text is still in it
            raise sqlite3.OperationalError("busy")
        store.scrub()
        if store.path is not None:
            with store.lock:
                if not _truncate(store.db, vault.root):
                    raise sqlite3.OperationalError("busy")
        # shortcut: the file is not VACUUMed (secure_delete zeroes what a page frees, and a
        # VACUUM of a 50k store costs seconds a forget); upgrade if the file's size matters
        return store, left
    except sqlite3.Error as e:
        log.warning(
            "forget: the index store could not be scrubbed (%s), deleting it", type(e).__name__
        )
    store.rebuild("full")  # the file and its WAL deleted, an empty one made
    try:  # a file another process holds open stays: then its old rows are still there
        left += store.count(open_only=False) > 0
    except sqlite3.Error:
        left += 1
    return store, left


def cache_files(root: Path) -> list[Path]:
    """The files of the cache registry (`CACHES`) that exist under the vault at `root`."""
    return sorted(
        p for d in cachedir.dirs(root) for pat in CACHES for p in d.glob(pat) if p.is_file()
    )


def _stores(root: Path, rels) -> list[Path]:
    """The stores `rels` under `root`, a vector store as every search model's copy of it
    (`semantic.stores`: the fast model's under its own name, another's with its tag)."""
    from keepfold import semantic

    return [
        p
        for r in rels
        for p in (semantic.stores(root, r) if r in VECTOR_DBS else localstate.all_at(root, r))
    ]


def _compact(path: Path) -> bool:
    """Deleted rows overwritten, the WAL emptied into the file, the file rebuilt (VACUUM), so no
    free page or WAL frame keeps a forgotten row. False when absent or busy."""
    if not path.is_file():
        return False
    try:
        with closing(chat_stores._db(path)) as con:
            _truncate(
                con,
                path.parents[1]
                if path.parent.name == ".keepfold"
                else localstate.vault_of(path) or cachedir.vault_of(path),
            )
            con.execute("VACUUM")
            return _truncate(con)
    except sqlite3.Error as e:
        log.warning("forget: %s not compacted: %s", path.name, e)
        return False


def _compact_vectors(vault: Vault) -> int:
    """Each vector store's float32 file copied without its dead rows (`prune` zeroed the rows
    of the pages that went), so the old generation, and with it every zeroed row, is deleted;
    the old file stays (`keepfold doctor` lists it) while a program of another process maps it.
    Dead rows that went."""
    from keepfold import semantic, vecmap, vecstore

    n = 0
    for p in semantic.stores(vault.root):
        try:
            with closing(vecstore.connect(p, create=False)) as con:
                row = (
                    con.execute("SELECT dim FROM mat").fetchone()
                    if con.execute("SELECT 1 FROM sqlite_master WHERE name = 'mat'").fetchone()
                    else None
                )
            if row:
                mx = vecmap.Matrix.open(p, row[0])
                n += mx.compact()
                mx.close()  # lets go of the mapping and tries the old generations once more
        except (sqlite3.Error, OSError, ValueError) as e:  # a disposable cache: `leftovers`
            log.warning("forget: %s not compacted (%s)", p.name, type(e).__name__)
    return n
