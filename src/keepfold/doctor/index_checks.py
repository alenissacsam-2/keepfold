"""The search index checks: the index file's mode and health, old vector files, the fast
vector index and the fold checkpoints. They open a file only to read it."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from keepfold import cachedir, localstate
from keepfold.events import EventLog
from keepfold.vault import Vault

__all__ = (
    "STORE_FIX",
    "check_index_store",
    "_ann_status",
    "check_folds",
    "_vector_leftovers",
)


STORE_FIX = "Run `keepfold index rebuild` to build it again from your pages."
# this device's own state at its old place in the vault (keepfold.localstate; literals)
OLD_STATE = (
    "browse/store.db",
    "chat-import.sqlite",
    "night.sqlite",
    "recall-log.jsonl",
)


def _memory_row(name: str, store) -> tuple[str, str, str, str]:
    """The row for an index that runs from memory: a choice (KEEPFOLD_INDEX) or a fault."""
    chosen = os.environ.get("KEEPFOLD_INDEX", "").lower() == "memory"
    network = str(store.why_memory).startswith("the vault is on")  # index_store.network_reason
    return (
        "PASS" if chosen else "WARN",
        name,
        f"memory ({store.why_memory}): the index is built again at every start",
        ""
        if chosen
        else "Keep the vault on a local, unsynced folder to get the persistent index."
        if network
        else "Free disk space or give the folder write access to get the persistent index.",
    )


def _disk_rows(name: str, root: Path, file: Path) -> list[tuple[str, str, str, str]]:
    """The rows for an index on disk: its size and pages, and a warning when a sync tool
    holds its folder."""
    from keepfold import index_ro, sync_copies

    detail = "on disk, not built yet (made at first use)"
    if got := index_ro.summary(root):
        detail = f"on disk, {file.stat().st_size // 1024:,} KB, {got[0]} pages" + (
            "" if got[1] else " (first build not finished: it continues at the next start)"
        )
        rows = [("PASS", name, detail, "")]
    elif file.is_file():
        rows = [("WARN", name, "the index file cannot be read", STORE_FIX)]
    else:
        rows = [("PASS", name, detail, "")]
    if (service := sync_copies.sync_service(root)) and cachedir.where(root)[0] == "vault":
        rows.append(
            (
                "WARN",
                name,
                f"the index file sits in {service}'s folder",
                "A sync tool can copy the file apart from its -wal and corrupt it: move "
                "the vault out of the synced folder, set `index: {local_cache: on}` in "
                "config.yaml to keep the caches on this computer, or set KEEPFOLD_INDEX=memory.",
            )
        )
    return rows


def _where_row(root: Path) -> tuple[str, str, str, str]:
    """Where the rebuildable caches (index, vectors, brain map, fold checkpoints) live."""
    place, folder = cachedir.where(root)
    if place == "vault":
        return "PASS", "Cache location", f"in the vault's {folder.name} folder", ""
    detail = f"on this computer, in {folder} (not synced with the vault)"
    return "PASS", "Cache location", detail, ""


def _state_rows(root: Path) -> list[tuple[str, str, str, str]]:
    """Where this computer's own data (browsing store, local Chat history, chat-import state,
    night ledger, recall log) lives (keepfold.localstate), and what is wrong with it: still in
    a synced vault, a move that stopped, copies left at the old place, folders of no vault."""
    from keepfold import pids, sync_copies

    name = "Device data location"
    place, folder = localstate.where(root)
    ptr = localstate.read_ptr(root) or {}
    why = f" ({ptr['why']})" if ptr.get("why") else ""
    if place == "local":
        rows = [("PASS", name, f"on this computer, in {folder} (not synced with the vault)", "")]
        left = [
            rel
            for rel in (*OLD_STATE, "browse/chat")
            if (root / ".keepfold" / rel).exists()
            and (rel != "browse/chat" or any((root / ".keepfold" / rel).glob("*.jsonl")))
        ]
        if left:
            rows.append(
                (
                    "WARN",
                    name,
                    "copies are left in the vault: " + ", ".join(left),
                    "An older Keepfold wrote them; they are merged into this computer's data at "
                    "the next start.",
                )
            )
    elif place == "migrating":
        pid = ptr.get("mover_pid")
        if isinstance(pid, int) and pids.alive(pid):
            rows = [("PASS", name, "being moved out of the vault right now", "")]
        else:
            rows = [
                (
                    "WARN",
                    name,
                    "a move out of the vault stopped part way",
                    "Run `keepfold migrate`; the vault's own copies are untouched until it ends.",
                )
            ]
    elif service := sync_copies.sync_service(root):
        rows = [
            (
                "WARN",
                name,
                f"this computer's own data is in {service}'s folder, inside the vault{why}",
                "It holds browsing and chat text and live SQLite files a sync tool can corrupt. "
                "Run `keepfold migrate`, or move the vault out of the synced folder.",
            )
        ]
    else:  # in the vault, as before: no row (a PASS here would be noise on every vault)
        rows = []
    orphans = [d for d in localstate.dirs(root) if d != folder]
    if orphans:
        rows.append(
            (
                "WARN",
                name,
                "folders of this vault's data that nothing points to: "
                + ", ".join(d.name for d in orphans),
                f"They are in {localstate.base()}; `keepfold forget` sweeps them too. Delete "
                "one when you no longer need it.",
            )
        )
    return rows


def _leftover_rows(root: Path, file: Path) -> list[tuple[str, str, str, str]]:
    """Warnings for copies of a damaged index, old vector files and a failed fast index."""
    from keepfold import index_ro

    rows = []
    if bad := sorted(p.name for p in file.parent.glob(f"{index_ro.DB_FILE}.bad-*")):
        rows.append(
            (
                "WARN",
                "Copies of a damaged search index",
                ", ".join(bad),
                "They hold note text and are deleted at the next start; "
                "`keepfold index rebuild` deletes them now.",
            )
        )
    if left := _vector_leftovers(root):
        rows.append(
            (
                "WARN",
                "Old vector files",
                ", ".join(left),
                "A program kept an old generation mapped when it was replaced; it goes at "
                "the next search, or run `keepfold index rebuild --vectors`.",
            )
        )
    if msg := _ann_status(root):
        rows.append(
            (
                "WARN",
                "Fast vector index",
                msg,
                "Search still works and is exact; only a very large vault is slower.",
            )
        )
    return rows


def _integrity_row(store) -> tuple[str, str, str, str]:
    """SQLite's and FTS5's own checks of the index file; they read all of it."""
    try:
        ok = store.integrity()
    except sqlite3.Error:
        ok = False
    finally:
        store.release()
    if ok:
        return "PASS", "Search index integrity", "SQLite and full-text checks passed", ""
    return "FAIL", "Search index integrity", "the index file is damaged", STORE_FIX


def check_index_store(root: Path, deep: bool = False) -> list[tuple[str, str, str, str]]:
    """The search index file (.keepfold/index.db) in rows: its mode (on disk, or in memory
    and why), a WARN when the vault sits on a network share or in a synced folder (SQLite's WAL
    cannot be trusted there, so the store runs from memory and builds again at every start),
    leftover copies of a damaged file (they hold note text) and old generations of the vector
    files a program kept mapped; with `deep` the file's integrity (SQLite's check and FTS5's,
    which read it all). Opens no file but to read it, makes none."""
    from keepfold import index_ro
    from keepfold.index_store import IndexStore

    name, root = "Search index store", Path(root)
    store = IndexStore(Vault(root))  # decides the mode from the folder; opens no file
    file = cachedir.at(root, ".keepfold/" + index_ro.DB_FILE)
    rows = [_memory_row(name, store)] if store.mode == "memory" else _disk_rows(name, root, file)
    rows += [_where_row(root), *_state_rows(root), *_leftover_rows(root, file)]
    if deep and store.mode == "disk" and file.is_file():
        rows.append(_integrity_row(store))
    return rows


def _ann_status(root: Path) -> str:
    try:
        from keepfold import ann
    except ImportError:  # numpy is missing: no vectors
        return ""
    return ann.status(root)


def check_folds(root: Path) -> tuple[str, str, str, str]:
    """The fold checkpoints (.keepfold/folds). Read-only. Each slot is loaded as a new
    process would and the result resumed from it is compared with a full fold (a log over
    200,000 events is not refolded here). FAIL when they differ: that is a bug, and the fix is
    to delete the folder; WARN on a damaged file (it is deleted and refolded at the next use,
    never a wrong answer)."""
    from datetime import UTC, datetime

    from keepfold import foldcache, levels
    from keepfold.events import local_day

    name, vault = "Fold checkpoints", Vault(root)
    if not foldcache.slots(vault, levels.SPEC.name):
        return "PASS", name, "none yet (made by a long-running Keepfold)", ""
    view = EventLog(vault).view()
    ctx = levels._Ctx(view, levels.problem_concepts(vault), frozenset())
    rows = foldcache.audit(vault, levels.SPEC, ctx, local_day(datetime.now(UTC)))
    count = {
        v: sum(r[1] == v for r in rows) for v in ("ok", "stale", "corrupt", "differs", "skipped")
    }
    detail = ", ".join(f"{n} {v}" for v, n in count.items() if n) or "none"
    fix = "Delete the .keepfold/folds folder; the next run folds the log again."
    if count["differs"]:
        return "FAIL", name, f"a resumed fold differs from the full fold ({detail})", fix
    if count["corrupt"]:
        return "WARN", name, f"{detail}", "A damaged file is deleted and refolded at the next use."
    return "PASS", name, detail, ""


def _vector_leftovers(root: Path) -> list[str]:
    """Names of the vector files' generations the stores no longer use (`Matrix.leftovers`)."""
    try:
        from keepfold import semantic, vecmap
    except ImportError:  # numpy is missing: nothing was mapped
        return []
    out = []
    for p in semantic.stores(root):
        try:
            out += [f.name for f in vecmap.Matrix(p, 0).leftovers()]  # not `open`: no sweep
        except sqlite3.Error, OSError:
            continue
    return out
