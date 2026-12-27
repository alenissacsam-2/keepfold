"""The `Vault` handle: a vault folder, its kinds, its write counters and the change callbacks."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

from keepfold import cachedir, localstate, prefetch, rooms, vault_format

from . import paths
from .errors import VaultError, invalid
from .lockfile import LockMixin
from .note import Note
from .pending import PendingMixin
from .reading import ReadMixin
from .schema import CHAT_ARCHIVE, ID_RE, ROOM_CHATS
from .txn import TxnMixin
from .writing import WriteMixin

log = logging.getLogger(__package__)

__all__ = [
    "_CHANGES",
    "_bump",
    "read_notes",
    "on_track",
    "logical",
    "page_key",
    "page_file",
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
            cachedir.at(root, prefetch.WRITES),
            os.O_WRONLY | os.O_CREAT | getattr(os, "O_BINARY", 0),
            0o600,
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


class Vault(ReadMixin, WriteMixin, TxnMixin, PendingMixin, LockMixin):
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
    # A kind's folder in the rooms layout (keepfold.rooms decides the rooms); browse has none.
    ROOM_DIRS = rooms.room_dirs(KIND_DIRS)
    ROOM_CHATS = ROOM_CHATS  # the chat pages' folder in the rooms layout
    # more folders a kind's pages may sit in, read like its own; a new page goes to the main
    # folder unless create_note names one of these (keepfold.chat_archive)
    EXTRA_DIRS = {"resource": (CHAT_ARCHIVE, ROOM_CHATS)}

    @classmethod
    def dirs(cls, kind: str) -> tuple[str, ...]:
        """A kind's folders, vault-relative, in both layouts so a half-moved vault reads whole:
        the room folder, the legacy one, then EXTRA_DIRS. A folder that is not there costs a
        reader one failed scandir."""
        room = cls.ROOM_DIRS.get(kind)
        return (*((room,) if room else ()), cls.KIND_DIRS[kind], *cls.EXTRA_DIRS.get(kind, ()))

    def home(self, kind: str) -> str:
        """The folder a new page of `kind` goes in: the room folder when the format stamp says
        layout `rooms-1`, else the legacy one (a vault with no stamp is legacy)."""
        if vault_format.layout(self.root) == vault_format.ROOMS_LAYOUT and kind in self.ROOM_DIRS:
            return self.ROOM_DIRS[kind]
        return self.KIND_DIRS[kind]

    @classmethod
    def main_dirs(cls, kind: str) -> tuple[str, ...]:
        """`dirs` without the extra folders (a resource's saved chats): where the kind's own
        pages sit, in both layouts."""
        return tuple(d for d in cls.dirs(kind) if d not in cls.EXTRA_DIRS.get(kind, ()))

    def chat_home(self) -> str:
        """The folder a new chat page goes in: the rooms layout's chat folder, else the legacy
        archive (a vault with no stamp is legacy). Both stay in `dirs("resource")`."""
        rooms_layout = vault_format.layout(self.root) == vault_format.ROOMS_LAYOUT
        return self.ROOM_CHATS if rooms_layout else CHAT_ARCHIVE

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        # the move from Cortex (keepfold.migrate), before anything reads or writes .keepfold/:
        # a set lookup after the first Vault of this root, two stats with nothing to move
        from keepfold import migrate

        if why := migrate.on_open(self.root):
            raise VaultError("vault_locked", why)
        cachedir.on_open(self.root)  # caches kept outside the vault move out of it
        self._tlock = threading.RLock()
        self._depth = 0
        self._jobs: set[tuple[str, int]] = set()  # (job lock, thread) held, see job_lock
        # path -> write number of its last write or removal, so a session close or a CLI
        # command commits only the files this process wrote (see wrote_since)
        self.written: dict[Path, int] = {}
        self.writes = 0

    def _track(self, path: Path) -> None:
        try:
            page = Path(path).relative_to(self.root).parts[:1] != (".keepfold",)
        except ValueError:  # a cache kept outside the vault (keepfold.cachedir): nothing to commit
            return
        self.writes += 1
        self.written[Path(path)] = self.writes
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
        """The file of page `id` of `kind`: in whichever of the kind's folders (`dirs`) holds it,
        else in its `home` folder, where a new page goes. VaultError for an unknown kind, a bad id
        or a path outside."""
        if kind not in self.KIND_DIRS:
            raise invalid(
                f"Unknown kind '{kind}'; use one of {', '.join(self.KIND_DIRS)}.",
            )
        if not isinstance(id, str) or not ID_RE.fullmatch(id):
            raise VaultError("invalid_id", "IDs must match ^[a-z0-9][a-z0-9.-]{0,80}$.")
        home = self.home(kind)
        for d in (home, *(d for d in self.dirs(kind) if d != home)):
            if (p := self.root / d / f"{id}.md").is_file():
                return self._contained(p)
        return self._contained(self.root / home / f"{id}.md")  # not there yet: where it goes

    def _contained(self, path: Path, *, listed: bool = False) -> Path:
        """`path` resolved, refused when it leaves the vault. `listed`: the path came from
        this vault's own listing (an index build asks it for every page), so one with no
        link on its way is returned as it is, without the resolve."""
        p = Path(path)
        p = p if p.is_absolute() else self.root / p
        if listed and paths.plainly_inside(self.root, p):
            return p
        p = p.resolve()
        if not (
            p.is_relative_to(self.root)
            or p.is_relative_to(self.cache_folder())
            or ((own := self.state_folder()) and p.is_relative_to(own))
        ):
            raise VaultError("invalid_id", "The path must stay inside the vault.")
        return p

    def cache_folder(self) -> Path:
        """This device's folder for the vault's caches (keepfold.cachedir), whether or not they
        are kept there: the one place besides the vault that a write may go to."""
        return cachedir.local_dir(self.root).resolve()

    def state_folder(self) -> Path | None:
        """This device's folder for the vault's own state (keepfold.localstate) once the stores
        were moved there, else None: the third place a write may go to."""
        own = localstate.state_dir(self.root)
        return own.resolve() if own else None


# (room folder, legacy folder) pairs for `logical`, chats included
_TO_LEGACY = (
    *((room, Vault.KIND_DIRS[kind]) for kind, room in Vault.ROOM_DIRS.items()),
    (ROOM_CHATS, CHAT_ARCHIVE),
)


def logical(rel: str) -> str:
    """A vault-relative path with a room folder mapped back to its legacy one (`4-knowledge/
    concepts/x.md` -> `concepts/x.md`, `1-me/core.md` -> `me/core.md`, `8-episodes/chats/c.md` ->
    `archive/chats/c.md`); any other path comes back as it is. Pure and forward-slash: the
    prefix checks and refs that name the legacy folders (`people/`, `me/`) wrap a path in it."""
    for room, legacy in _TO_LEGACY:
        if rel == room or rel.startswith(room + "/"):
            return legacy + rel[len(room) :]
    return rel


def page_key(path) -> str:
    """`<folder>/<file>` of a page file (the folder is the last one only), with a flat room's
    folder named as its legacy one: `concepts/x.md`, `me/core.md` in either layout. The index's
    snapshot and `Index._rel` are keyed by it, so a move into rooms keeps every key."""
    p = Path(path)
    return logical(f"{p.parent.name}/{p.name}")


def page_file(root, kind: str, id: str) -> Path:
    """The file of page `id` of `kind` under vault folder `root`, as `Vault.path_for` finds it
    (the kind's folder in the vault's layout, else the other layout's), for the readers that hold
    a vault-like object with only a `root` (the dashboard's parsed view). Unchecked: pass a known
    kind and a valid id."""
    rooms = vault_format.layout(root) == vault_format.ROOMS_LAYOUT and kind in Vault.ROOM_DIRS
    home = Vault.ROOM_DIRS[kind] if rooms else Vault.KIND_DIRS[kind]
    for d in (home, *(d for d in Vault.dirs(kind) if d != home)):
        if (p := Path(root) / d / f"{id}.md").is_file():
            return p
    return Path(root) / home / f"{id}.md"
