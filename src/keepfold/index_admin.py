"""The commands that act on the search index store and its sidecar caches as files:
`keepfold index rebuild` and the `compact` request a forget or a
rebuild sends to a brain running in another process.

The store (`.keepfold/index.db`) and the vector files (`.keepfold/vectors/*.f32`) are disposable
caches: Markdown pages and JSONL events are the truth, so deleting a cache loses nothing the next
build does not bring back. Nothing here writes a Markdown or JSONL file. Logs name exception
types and counts, never note text."""

from __future__ import annotations

import logging
from contextlib import closing
from pathlib import Path

from keepfold import cachedir
from keepfold.vault import Vault, VaultError

log = logging.getLogger(__name__)
SNAPSHOT = ".keepfold/index-snapshot.json"  # the old cache: nothing reads it, a rebuild drops it
VECTOR_DIR = ".keepfold/vectors"


def brain_compact(root: Path) -> None:
    """Ask the brain running on `root`, if any (a client of the vault in another process), to
    let go of the store's connection and the vector maps, so a compaction, a scrub or a rebuild
    finds no reader pinning a WAL frame and no mapped file. Quiet when none runs or it does not
    answer: callers go on and retry where it matters."""
    from keepfold import brain_client

    try:
        if (c := brain_client.connect(root)) is not None:
            with c:
                c.request({"op": "compact"}, timeout=10)
    except Exception as e:  # noqa: BLE001  (a caller finishes without the brain's help)
        log.info("the brain was not asked to compact (%s)", type(e).__name__)


def rebuild(vault: Vault, vectors: bool = False) -> dict:
    """The search index store deleted (the file, its -wal and -shm, quarantined copies, an old
    index-snapshot.json) and built again from the pages: {"pages": how many it holds, "graph":
    the pages whose name keys it filled}. With `vectors` the float32 vector files too, made again
    from vectors.db (no model is needed or downloaded): {"vectors": the files made again}.
    VaultError when a file stays because another program holds it open."""
    from keepfold import graph, semantic
    from keepfold.catalog import Catalog
    from keepfold.index_store import IndexStore, _unlink

    root = vault.root
    brain_compact(root)
    semantic.release(root)
    store = IndexStore.open(vault)
    for p in cachedir.at(root, ".keepfold/index.db").parent.glob("index.db.bad-*"):
        _unlink(p)
    _unlink(
        cachedir.at(root, SNAPSHOT)
    )  # a rebuild comes from the pages, never from an older cache
    store.rebuild("full")  # the file deleted, an empty one made
    if store.count(open_only=False):  # on Windows another process holding the file keeps it
        raise VaultError(
            "vault_locked",
            "Another program holds the search index open. Close "
            "Keepfold's other windows and your AI apps, then run this again.",
        )
    store.catalog = cat = Catalog.load(vault)
    store.sync(cat)
    out = {"pages": store.count(), "graph": graph.fill(store)}  # the name keys, filled whole
    if vectors:
        out["vectors"] = _rebuild_vectors(vault)
    return out


def _rebuild_vectors(vault: Vault) -> int:
    """Each vector store's float32 file deleted and made again from its vectors.db; how many."""
    from keepfold import semantic, vecmap, vecstore

    n = 0
    d = cachedir.at(vault.root, VECTOR_DIR)
    for p in semantic.stores(vault.root):
        with closing(vecstore.connect(p, create=False)) as con:
            row = (
                con.execute("SELECT dim FROM mat").fetchone()
                if con.execute("SELECT 1 FROM sqlite_master WHERE name = 'mat'").fetchone()
                else None
            )
        for f in [*d.glob(f"{p.stem}-*{vecmap.SUFFIX}"), *d.glob(f"{p.stem}-*.f16")]:
            vecmap._unlink(f)  # one a program maps stays (doctor lists it); sync copes
        if row:
            vecmap.Matrix.open(p, row[0]).sync()  # built whole, from vectors.db
            n += 1
    return n
