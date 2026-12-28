"""Reading pages: the parse cache, the search-store lookup and the read side of `Vault`."""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ruamel.yaml.comments import CommentedMap

from keepfold import index_ro, seams

from . import frontmatter
from .errors import VaultError, invalid
from .frontmatter import parse_error
from .host import VaultHost
from .note import Note
from .schema import ID_RE, PRIVATE_BROWSE_DIR

log = logging.getLogger(__package__)

__all__ = [
    "_PARSED",
    "_PARSED_MAX",
    "_SEEDS_HELD",
    "_remember",
    "_TIMESTAMP_RE",
    "_store_lookup",
    "_touch",
    "warm",
    "ReadMixin",
]


# path -> ((ino, mtime_ns, size), fields, body): in-process only, so re-reads skip the YAML parse.
# shortcut: a same-size in-place rewrite within one mtime tick is missed (FAT: 2 s ticks).
_PARSED: dict[Path, tuple[tuple[int, ...], CommentedMap, str]] = {}
# Oldest first (dict order; a hit moves its page to the end). Over the cap, an insert drops the
# oldest. Measured on gen_vault pages: ~11 KB a cached page (10,000 of them: +108 MB private), so
# 5,000 keeps the cache near 55 MB. Read-only walks do not fill it (they read the store).
_PARSED_MAX = 5_000
# the seed counts dashboard._snapshot_parses holds right now (one per build in flight): the cap
# grows by them, so a hit that re-files one seed never pushes out a seed the walk has not reached
# (Home parses page by page: a 6,049-page vault YAML-parsed ~1,000 evicted seeds, 25.8 s not 6.7)
_SEEDS_HELD: list[int] = []


def _remember(path: Path, hit: tuple) -> None:
    """`hit` as the newest entry of `_PARSED`; over `_PARSED_MAX` the oldest one leaves. One
    leaves, not down to the cap: dashboard._snapshot_parses seeds more, and takes them out."""
    _PARSED.pop(path, None)
    _PARSED[path] = hit
    if len(_PARSED) > _PARSED_MAX + sum(_SEEDS_HELD):
        try:  # noqa: SIM105  # hot loop
            del _PARSED[next(iter(_PARSED))]
        except StopIteration, KeyError, RuntimeError:  # another thread changed it: next time
            pass


# A stored `fields` holding a time of day: the YAML loader reads an unquoted one as a datetime,
# whose str() is not the ISO text JSON keeps, so that page is read from its file
_TIMESTAMP_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d")


def _store_lookup(root: Path, con):
    """An `iter_notes` `snap` over the read-only connection `con` to `.keepfold/index.db`: a
    page whose stat (mtime_ns, size) still equals its row's, a settled row (confirmed) that
    holds its text, and no time of day in its fields comes from the store, its values JSON
    (plain dicts and lists, a date its ISO text). Anything else gives None, and the file is
    read: a page edited outside Keepfold, a new one, a private marker, a racy stat.

    The rows of one kind come in one query (`index_ro.page_rows`), when the first page of that
    kind asks; a walk goes kind by kind, so only the latest kind's rows are held."""
    prefix = str(root) + os.sep
    held: dict[str, Any] = {"kind": None, "rows": {}}

    def look(path: Path, kind: str, stat) -> Note | None:
        try:
            if held["kind"] != kind:
                held["kind"], held["rows"] = kind, {}  # the old kind's rows go before the query
                held["rows"] = index_ro.page_rows(
                    con, kind, "browse/sites/" if kind == "browse" else None
                )
            s = str(path)
            rel = (
                s[len(prefix) :] if s.startswith(prefix) else path.relative_to(root).as_posix()
            ).replace(os.sep, "/")
            r = held["rows"].get(rel)
            if (
                r is None
                or (r[0], r[1]) != tuple(stat)
                or r[2] != path.stem
                or _TIMESTAMP_RE.search(r[3])
            ):
                return None
            fields = json.loads(r[3])
        except sqlite3.Error, ValueError, TypeError:  # a store being rebuilt, a thread clash
            return None
        return Note(path, kind, path.stem, fields, r[4] or "") if isinstance(fields, dict) else None

    return look


def _touch(path: Path) -> None:
    try:  # noqa: SIM105  # hot loop
        path.read_bytes()
    except OSError:
        pass


def warm(paths: list[Path]) -> None:
    """Read files once in parallel before a sequential parse: the first open of a newly
    written file waits for the antivirus scan (~9 ms each here), and scans overlap."""
    from concurrent.futures import ThreadPoolExecutor

    try:
        with ThreadPoolExecutor(16) as ex:
            list(ex.map(_touch, paths))
    except RuntimeError:  # an atexit flush: no new threads after interpreter shutdown; the
        pass  # warm-up is only a speed-up, the sequential parse that follows reads the files


def _read_page(path: Path) -> tuple[CommentedMap, str]:
    """The front matter fields and the body of the page file at `path`."""
    text = path.read_bytes().decode("utf-8")
    parts = frontmatter._split(text)
    fields = CommentedMap() if parts is None else frontmatter._load_fm(parts[1])
    return fields, text if parts is None else parts[3]


class ReadMixin(VaultHost):
    """Reading pages: parse one, walk a kind's folders, iterate notes."""

    def _parse(self, path: Path, kind: str, snap=None, entry: os.DirEntry | None = None) -> Note:
        """The note at `path`, from the parse cache, the search store (`snap`) or the file.
        `entry`: the walk's directory entry, which gives the stat for free."""
        seams.check(self.root, "read")  # before the cache: it may hold a page from before the mark
        hit = _PARSED.get(path)
        if (
            entry is not None
            and (hit is None or len(hit[0]) == 2)
            and (note := self._parse_by_listing(path, kind, snap, entry, hit))
        ):
            return note
        st = path.stat()  # before the read: a change after it misses the cache next time
        key = (st.st_ino, st.st_mtime_ns, st.st_size)  # an atomic replace gets a new file id
        hit = _PARSED.get(path)  # again: another thread may have changed it
        # key[1:]: dashboard._snapshot_parses seeds from the index snapshot, which has no inode
        if hit is None or hit[0] not in (key, key[1:]):
            # `snap` (iter_notes): a read-only walk's index snapshot; never cached, as its
            # values are JSON, not the round-trip form a write needs
            if snap is not None and (note := snap(path, kind, key[1:])) is not None:
                return note
            fields, body = _read_page(path)
            hit = (key, fields, body)
        _remember(path, hit)
        # shortcut: a shallow copy guards top-level edits only; nested lists are shared, and
        # no caller mutates them. Deep-copy here if one ever must.
        return Note(path, kind, path.stem, copy.copy(hit[1]), hit[2])

    def _parse_by_listing(
        self, path: Path, kind: str, snap, entry: os.DirEntry, hit
    ) -> Note | None:
        """A walk (iter_notes) takes the stat from the directory listing, which Windows gives
        free, for what needs no inode: the store's row, and a cache entry seeded from the store
        (a 2-tuple key). A page cached with its inode takes the path.stat in `_parse`. None: no
        answer from the listing's stat."""
        try:
            es = entry.stat()
        except OSError:
            return None
        k2 = (es.st_mtime_ns, es.st_size)
        if hit is not None and hit[0] == k2:
            _remember(path, hit)
            return Note(path, kind, path.stem, copy.copy(hit[1]), hit[2])
        if hit is None and snap is not None:
            return snap(path, kind, k2) or None
        return None

    def read(self, kind: str, id: str) -> Note:
        """The page `id` of `kind`. VaultError: unknown_id when it is missing, invalid_argument
        when its front matter cannot be parsed."""
        path = self.path_for(kind, id)
        if not path.is_file() or not seams.allowed(self.root, "read"):
            raise VaultError("unknown_id", f"No {kind} note '{id}'; check the id with find.")
        try:
            return self._parse(path, kind)
        except Exception as e:  # YAML, fence or encoding errors
            raise invalid(f"{path.name} cannot be parsed: {parse_error(e)}") from e

    def read_path(self, path: Path) -> Note:
        """Read a vault file, such as BRIEF.md, Today.md or inbox.md, or a page by its path: its
        kind is the one whose folder (either layout's) holds it. A page missing from the folder
        given is looked for in the kind's other folders."""
        p = self._contained(path)
        folders = {d: k for k in self.KIND_DIRS for d in self.dirs(k)}  # both layouts' folders
        kind = (
            "file"
            if p.parent == self.root
            else folders.get(p.parent.relative_to(self.root).as_posix())
        )
        if (
            not p.is_file() and kind in self.KIND_DIRS
        ):  # a path an AI app kept from the other layout
            p = next((q for d in self.dirs(kind) if (q := self.root / d / p.name).is_file()), p)
        if not p.is_file() or not seams.allowed(self.root, "read"):
            raise VaultError("unknown_id", f"{p.name} does not exist in the vault.")
        try:
            return self._parse(p, kind or "file")
        except Exception as e:
            raise invalid(f"{p.name} cannot be parsed: {parse_error(e)}") from e

    def note_paths(self, kind: str) -> list[Path]:
        """The .md files of a kind folder (note_entries)."""
        return [Path(e.path) for e in self.note_entries(kind)]

    def note_entries(self, kind: str) -> Iterator[os.DirEntry]:
        """The directory entries of a kind folder's .md files: the one folder rule of
        note_paths and the index's scan. browse/ is read recursively (the site pages sit in
        browse/sites/<category>/) except its private/ subfolder, which is never entered."""
        if not seams.allowed(self.root, "read"):
            return
        deep, normcase = kind == "browse", os.path.normcase
        hidden = normcase(self.root / PRIVATE_BROWSE_DIR)
        todo = [
            str(self.root / d)
            for d in reversed((self.KIND_DIRS[kind],) if deep else self.dirs(kind))
        ]
        while todo:
            try:
                with os.scandir(todo.pop()) as it:
                    entries = list(it)
            except OSError:  # no such folder (yet), or not a folder
                continue
            sub = []
            for e in entries:
                # as glob: any case on Windows; a plain ".md" skips normcase (50k files a scan)
                if e.name.endswith(".md") or normcase(e.name).endswith(".md"):
                    yield e
                if deep and e.is_dir(follow_symlinks=False) and os.path.normcase(e.path) != hidden:
                    sub.append(e.path)
            todo += reversed(sub)

    def iter_notes(
        self, kind: str | None = None, snap=None, readonly: bool = False
    ) -> Iterator[Note]:
        """Every note of `kind` (None: all kinds). `snap`: index.snapshot_lookup's, for a
        read-only walk; its notes hold JSON values. `readonly` (for a caller that never writes
        a note back, see `read_notes`): `snap` is the search store's, read through a read-only
        connection, so a page whose stat still matches its row costs a lookup, not a YAML parse,
        and none of it enters `_PARSED`. No store (a first run, memory-only, none yet) or a
        stale row: the file is read as ever."""
        kinds = [kind] if kind else list(self.KIND_DIRS)
        con = None
        if readonly and snap is None and (con := index_ro.connect(self.root)):
            snap = _store_lookup(self.root, con)
        try:
            for k in kinds:
                if k not in self.KIND_DIRS:
                    raise invalid(f"Unknown kind '{k}'.")
                yield from self._notes_of_kind(k, snap)
        finally:
            if con is not None:
                con.close()

    def _notes_of_kind(self, k: str, snap) -> Iterator[Note]:
        """The notes of one kind folder in path order; a page that cannot be read is skipped
        with a warning."""
        sites = self.root / self.KIND_DIRS["browse"] / "sites"
        # sorted as the Paths would be (their parts, case folded on Windows), without
        # building a Path per comparison
        sep, fold = os.sep, os.path.normcase
        for e in sorted(self.note_entries(k), key=lambda e: fold(e.path).split(sep)):
            path = Path(e.path)
            # browse site pages (browse/sites/<category>/, up to tens of thousands) are for
            # find and recall, which read note_paths; whole-vault walks skip them
            if k == "browse" and path.parent.parent == sites:  # only browse/ has sites/
                continue
            if not ID_RE.fullmatch(path.stem):
                log.warning("skipping %s: file name is not a valid id", path)
                continue
            try:
                yield self._parse(path, k, snap, e)
            except Exception as e:
                log.warning("skipping %s: %s", path, parse_error(e))
