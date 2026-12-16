"""The process-wide registry of open stores, and what a write or an exit tells them."""

from __future__ import annotations

import atexit
import logging
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from keepfold import vault as vault_mod

if TYPE_CHECKING:
    from . import IndexStore

log = logging.getLogger(__name__)

# ---- the store -------------------------------------------------------------------------

_REGISTRY: dict[Any, IndexStore] = {}
_REGISTRY_LOCK = threading.Lock()


def _identity(root: Path) -> Any:
    """The vault's identity: (st_dev, st_ino) of its root, so a junction or another letter case
    of one folder is one vault; the normalized real path when the inode is 0 (some network and
    FAT drives)."""
    try:
        st = os.stat(root)
        if st.st_ino:
            return (st.st_dev, st.st_ino)
    except OSError:
        pass
    return os.path.normcase(os.path.realpath(root))


# ---- what a write in this process tells the store ---------------------------------------


def _on_track(root: Path, path: Path) -> None:
    """`Vault._track`'s callback: a write or removal through any Vault of a root with a store
    in this process marks the file for the store's next `sync` (read your writes, no scan)."""
    store = _REGISTRY.get(_identity(root))
    if store is not None:
        store.mark_dirty(path)


def release_root(root: Path) -> None:
    """Close and forget every store at or under the folder `root` (vaults about to be deleted
    or moved: an open file keeps a Windows folder from going)."""
    root = Path(root).resolve()
    with _REGISTRY_LOCK:
        gone = [k for k, st in _REGISTRY.items() if st.vault.root.is_relative_to(root)]
        stores = [_REGISTRY.pop(k) for k in gone]
    for store in stores:
        store.release()


def let_go(root: Path) -> bool:
    """Close the connection of the store `root` has in this process, if any, but keep it in the
    registry (its views keep their object, which opens the file again on use): another process
    is about to compact or scrub the files and a held connection would pin a WAL frame (the
    `compact` op of forget and index rebuild). True when a store was open."""
    with _REGISTRY_LOCK:
        store = _REGISTRY.get(_identity(Path(root)))
    if store is None or not store.is_open():
        return False
    store.release()
    return True


def _flush_at_exit() -> None:
    """A process that wrote pages and ends (a one-shot CLI command) brings the store level, so
    the next process does not wait for a scan. Gives up after 2 s: never holds the exit."""
    for store in list(_REGISTRY.values()):
        _flush_store(store)


def _flush_store(store: IndexStore) -> None:
    """Sync one store's own writes (a store with nothing to sync only truncates its WAL)."""
    if not store._dirty or store.catalog is None or store._db is None:
        if store._rewrote and store._db is not None:  # the WAL still holds old frames
            store._checkpoint("TRUNCATE")
        return
    if not store.lock.acquire(timeout=2):
        return
    try:
        store.sync(store.catalog, paths=())
        if store._rewrote:
            store._checkpoint("TRUNCATE")
    except Exception as e:  # noqa: BLE001  (the stat scan finishes it next time)
        log.warning("index store: exit flush failed (%s)", type(e).__name__)
    finally:
        store.lock.release()


if _on_track not in vault_mod.on_track:
    vault_mod.on_track.append(_on_track)
atexit.register(_flush_at_exit)


__all__ = (
    "_REGISTRY",
    "_REGISTRY_LOCK",
    "_identity",
    "_on_track",
    "release_root",
    "let_go",
    "_flush_at_exit",
)
