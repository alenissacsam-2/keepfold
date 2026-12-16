"""The `Vault` handle: a vault folder, its kinds, its write counters and the change callbacks."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

from keepfold import prefetch

from .errors import VaultError, invalid
from .lockfile import LockMixin
from .note import Note
from .reading import ReadMixin
from .schema import CHAT_ARCHIVE, ID_RE
from .writing import WriteMixin

log = logging.getLogger(__package__)

__all__ = [
    "_CHANGES",
    "_bump",
    "read_notes",
    "on_track",
    "Vault",
]


_CHANGES: dict[Path, int] = {}  # vault root -> Vault.changes()


def _bump(root: Path) -> None:
    """Tell other processes a page (or an event: they are files outside `.keepfold/` too)
    was written or removed, for the brain's result cache (keepfold.prefetch.marker reads the
    file). Where `_CHANGES` is this process's own count, this one is every process's: a fixed
    8 bytes, so it never grows. A vault with no `.keepfold/` yet has no brain to tell."""
    try:
        fd = os.open(
            root / prefetch.WRITES, os.O_WRONLY | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600
        )
    except OSError:
        return
    try:
        os.write(fd, os.urandom(8))
    except OSError:
        pass
    finally:
        os.close(fd)


def read_notes(vault, kind: str | None = None) -> Iterator[Note]:
    """`vault.iter_notes(kind)` for a caller that only reads the notes it gets (never writes one
    back): from the search store while a page is unchanged, so a walk of a big vault parses
    nothing and fills no `_PARSED`. Another object with `iter_notes` (home's cache) serves its
    own."""
    if isinstance(vault, Vault):
        return vault.iter_notes(kind, readonly=True)
    return vault.iter_notes(kind)


# called with (root, path) after every write or removal `_track` sees; keepfold.index_store adds
# one, so a page written here is read again by the next `sync` without a stat scan
on_track: list[Callable[[Path, Path], None]] = []


class Vault(ReadMixin, WriteMixin, LockMixin):
    """A vault folder: its page kinds and folders, the write counters, and, from the mixins,
    reading, writing and locking. Every write goes through `lock` and `_atomic_write`."""

    KIND_DIRS = {
        "concept": "concepts",
        "area": "areas",
        "domain": "domains",
        "mistake": "mistakes",
        "problem": "problems",
        "assessment": "assessments",
        "application": "applications",
        "track": "tracks",
        "session": "sessions",
        "me": "me",
        "resource": "resources",
        "note": "notes",
        "project": "projects",
        "decision": "decisions",
        "journal": "journal",
        "loop": "loops",
        "person": "people",
        "browse": "browse",  # generated day pages; browse/private/ is not read
        "rollup": "rollups",  # keepfold.rollups: generated week, month and year pages
    }
    # more folders a kind's pages may sit in, read like its own; a new page goes to the main
    # folder unless create_note names one of these (keepfold.chat_archive)
    EXTRA_DIRS = {"resource": (CHAT_ARCHIVE,)}

    @classmethod
    def dirs(cls, kind: str) -> tuple[str, ...]:
        """A kind's folders, vault-relative: its own, then EXTRA_DIRS."""
        return (cls.KIND_DIRS[kind], *cls.EXTRA_DIRS.get(kind, ()))

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        # the move from Cortex (keepfold.migrate), before anything reads or writes .keepfold/:
        # a set lookup after the first Vault of this root, two stats with nothing to move
        from keepfold import migrate

        if why := migrate.on_open(self.root):
            raise VaultError("vault_locked", why)
        self._tlock = threading.RLock()
        self._depth = 0
        self._jobs: set[tuple[str, int]] = set()  # (job lock, thread) held, see job_lock
        # path -> write number of its last write or removal, so a session close or a CLI
        # command commits only the files this process wrote (see wrote_since)
        self.written: dict[Path, int] = {}
        self.writes = 0

    def _track(self, path: Path) -> None:
        self.writes += 1
        self.written[Path(path)] = self.writes
        try:
            page = Path(path).relative_to(self.root).parts[:1] != (".keepfold",)
        except ValueError:  # not in this vault
            page = False
        if page:
            _CHANGES[self.root] = _CHANGES.get(self.root, 0) + 1
            _bump(self.root)
        for callback in on_track:  # the index store marks the file; vault.py imports no index
            try:
                callback(self.root, Path(path))
            except Exception as e:  # noqa: BLE001  (a cache must never fail a write)
                log.warning("write callback failed (%s)", type(e).__name__)

    def changes(self) -> int:
        """Writes and removals of files outside `.keepfold/` made through any Vault of this root
        in this process (the server's cue that its index must rescan now)."""
        return _CHANGES.get(self.root, 0)

    def wrote_since(self, mark: int) -> set[Path]:
        """Files written or removed through this Vault after `self.writes` was `mark`."""
        return {p for p, n in list(self.written.items()) if n > mark}

    def path_for(self, kind: str, id: str) -> Path:
        """The file of page `id` of `kind`: in its folder, or in one of the kind's extra folders
        when the page is there. VaultError for an unknown kind, a bad id or a path outside."""
        if kind not in self.KIND_DIRS:
            raise invalid(
                f"Unknown kind '{kind}'; use one of {', '.join(self.KIND_DIRS)}.",
            )
        if not isinstance(id, str) or not ID_RE.fullmatch(id):
            raise VaultError("invalid_id", "IDs must match ^[a-z0-9][a-z0-9.-]{0,80}$.")
        path = self._contained(self.root / self.KIND_DIRS[kind] / f"{id}.md")
        if not path.is_file():  # an extra folder's page; else the main folder's path
            return next(
                (
                    p
                    for d in self.EXTRA_DIRS.get(kind, ())
                    if (p := self._contained(self.root / d / f"{id}.md")).is_file()
                ),
                path,
            )
        return path

    def _contained(self, path: Path) -> Path:
        p = Path(path)
        p = (p if p.is_absolute() else self.root / p).resolve()
        if not p.is_relative_to(self.root):
            raise VaultError("invalid_id", "The path must stay inside the vault.")
        return p
