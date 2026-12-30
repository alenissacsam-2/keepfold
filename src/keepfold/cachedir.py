"""Where the rebuildable caches live. Every path to one goes through `at`.

A vault in a sync client's folder (OneDrive, Dropbox, ...) must not hold a live SQLite file:
the client copies the database apart from its `-wal` and two devices overwrite each other's.
So `index.local_cache` in ~/.keepfold/config.yaml (`auto`, the default: on when the vault sits
in a sync folder; `on`; `off`) keeps the caches of this device in ~/.keepfold/cache/<hash of
the vault's path> instead of `<vault>/.keepfold/`. Owner state (events, intent, the forget
keys, the txn journal) is never a cache and stays in the vault.

The choice is made once per vault and process, so a running app never changes its mind. The
first open with it on moves the caches (`on_open`). Stdlib only at import: the vault module
imports this one."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
import shutil
import sqlite3
from contextlib import closing, suppress
from pathlib import Path

from keepfold import kfhome

log = logging.getLogger(__name__)

__all__ = ["MODES", "at", "dirs", "is_cache", "local_dir", "on_open", "reset", "vault_of", "where"]

MODES = ("auto", "on", "off")
PREFIX = ".keepfold/"
# what in `.keepfold/` is rebuildable, as paths below it: the search index and its old JSON
# snapshot, the vector stores (and their float32 and approximate-tier files), the brain map's
# view caches, the fold checkpoints, the brain's write marker, the corrections scan, the
# private browsing vector stores
_CACHE_RE = re.compile(
    r"(index\.db(-wal|-shm|\.bad-.*)?|index-snapshot\.json|vectors[^/]*\.db[^/]*|vectors|folds"
    r"|brain-(layout|blob|memo)\.json|writes|corrections\.json)(/.*)?"
    r"|browse/vectors-[^/]*\.db[^/]*"
)
# rebuilt from the pages (or from vectors.db) at the next open, so a move deletes them
_REBUILT_RE = re.compile(r"(index\.db.*|index-snapshot\.json|vectors|folds|writes)(/.*)?")

MARKER = "relocated"  # a file in `local_dir`: this device keeps the vault's caches there
_STATE: dict[str, Path | None] = {}  # vault root -> this device's cache folder, None: the vault's
_MOVED: set[str] = set()


def is_cache(rel: str) -> bool:
    """Whether `rel`, a path below `.keepfold/` (`/`-separated), is a rebuildable cache."""
    return _CACHE_RE.fullmatch(rel) is not None


def setting() -> str:
    """config.yaml's `index: {local_cache: auto|on|off}`; anything else is `auto`."""
    from keepfold import taint

    index = taint.config().get("index")
    mode = index.get("local_cache") if isinstance(index, dict) else None
    return mode if mode in MODES else "auto"


def local_dir(root: Path) -> Path:
    """~/.keepfold/cache/<16 hex of the vault's resolved path>: one folder a vault on this
    device. The hash is of the path, not the vault's stamped id: a copied vault keeps its id."""
    key = os.path.normcase(os.path.realpath(root))
    return kfhome.home() / "cache" / hashlib.sha256(key.encode()).hexdigest()[:16]


def _relocated(root: Path) -> Path | None:
    """This device's cache folder for `root` when the caches are kept outside it, else None.
    `on_open` decides; until a vault is opened in this process the answer is the marker file
    it left (a stat: the prime hook asks without opening a vault or reading the config)."""
    key = str(root)
    if key not in _STATE:
        d = local_dir(Path(root))
        _STATE[key] = d if (d / MARKER).is_file() else None
    return _STATE[key]


def _wanted(root: Path) -> bool:
    """Whether the setting says to keep this vault's caches outside it: `on`, or `auto` with the
    vault in a sync client's folder (the cheap checks: no walk of the vault for conflict copies)."""
    mode = setting()
    if mode == "auto":
        from keepfold import sync_copies

        return sync_copies.placed_in(root) is not None
    return mode == "on"


def at(root: Path, rel: str) -> Path:
    """`root / rel` (a vault-relative `/` path such as `.keepfold/index.db`), moved into this
    device's cache folder when `rel` is a cache and the vault's caches are kept outside it."""
    if rel.startswith(PREFIX) and is_cache(rel[len(PREFIX) :]) and (d := _relocated(root)):
        return d / rel[len(PREFIX) :]
    return Path(root) / rel


def dirs(root: Path) -> list[Path]:
    """Every folder that may hold caches of the vault: where they live now, the vault's
    `.keepfold/` (a copy from before, or a setting that changed), this device's cache folder.
    What a forget sweeps."""
    mine = local_dir(Path(root))
    return list(
        dict.fromkeys([at(root, PREFIX + "index.db").parent, Path(root) / ".keepfold", mine])
    )


def vault_of(path: Path) -> Path | None:
    """The vault whose caches kept in this device's cache folder hold `path`, else None."""
    for p in Path(path).parents:
        with suppress(OSError):
            return Path((p / MARKER).read_text(encoding="utf-8"))
    return None


def where(root: Path) -> tuple[str, Path]:
    """("local" or "vault", the folder the caches are in) for `keepfold doctor`."""
    d = _relocated(Path(root))
    return ("local", d) if d else ("vault", Path(root) / ".keepfold")


def reset() -> None:
    """Decide again on the next ask (the setting or the home folder changed: tests, a restart)."""
    _STATE.clear()
    _MOVED.clear()


# ---- the move ---------------------------------------------------------------------------------


def on_open(root: Path) -> None:
    """The first open of a vault in this process with its caches kept outside it: what is in
    `<vault>/.keepfold/` of them leaves. The index, its snapshot, the matrices and the fold
    checkpoints are deleted (made again from the pages and vectors.db); the vector stores and
    the brain map's JSON are copied over (a database through SQLite's backup, so its `-wal`
    comes too) and the old one deleted after. Crash-safe: a copy goes to a temp name and is
    replaced into place, the old one is deleted last; a half move is finished at the next open.
    A file another process holds stays (retried). Notes and events are never touched."""
    key = str(root)
    if key in _MOVED:
        return
    _MOVED.add(key)
    mine = local_dir(Path(root))
    if not _wanted(root):
        _STATE[key] = None
        (mine / MARKER).unlink(missing_ok=True)
        return
    mine.mkdir(parents=True, exist_ok=True)
    (mine / MARKER).write_text(str(root), encoding="utf-8")
    _STATE[key] = dest = mine
    src = Path(root) / ".keepfold"
    for p in sorted(src.rglob("*")) if src.is_dir() else []:
        rel = p.relative_to(src).as_posix()
        base = rel.removesuffix("-wal").removesuffix("-shm")
        if not (p.is_file() and is_cache(rel)) or (base != rel and (src / base).exists()):
            continue  # a database's -wal and -shm go with it
        try:
            _move(p, dest / rel, rel)
        except OSError, sqlite3.Error:
            log.warning("cache move: %s stays in the vault for now", rel, exc_info=True)


def _move(path: Path, to: Path, rel: str) -> None:
    """One cache file: deleted when it is rebuilt anyway or this device has its own already,
    else copied to `to` and deleted."""
    if not (_REBUILT_RE.fullmatch(rel) or to.exists()):
        to.parent.mkdir(parents=True, exist_ok=True)
        tmp = to.with_name(f".{to.name}.{secrets.token_hex(4)}.tmp")
        try:
            if path.name.endswith(".db"):
                with closing(sqlite3.connect(path)) as a, closing(sqlite3.connect(tmp)) as b:
                    a.backup(b)  # the -wal too
            else:
                shutil.copyfile(path, tmp)
            os.replace(tmp, to)
        finally:
            tmp.unlink(missing_ok=True)
    for ext in ("", "-wal", "-shm"):
        Path(f"{path}{ext}").unlink(missing_ok=True)
