"""Reading and deriving the pages that changed, outside any transaction."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

from ruamel.yaml.comments import CommentedMap

from keepfold import index_cols
from keepfold import vault as vault_mod
from keepfold.index_cols import Derived
from keepfold.vault import Note, is_private, page_key

from . import consts
from .consts import HIDDEN, OPEN, PRIVATE
from .host import ConnectionHost

log = logging.getLogger(__name__)


class _Prep(NamedTuple):
    """A page read and derived, outside any transaction, ready for `_put_page`."""

    rel: str
    kind: str
    mtime_ns: int
    size: int
    note: Note
    derived: Derived
    confirmed: int
    hash: bytes | None


def _hash(data: bytes) -> bytes:
    return hashlib.blake2b(data, digest_size=16).digest()


class _PrepareMixin(ConnectionHost):
    """Read a page file and derive its search columns."""

    def _read(self, path: Path, kind: str, data: bytes | None) -> Note:
        """The page at `path`: from `data` when given (the bytes its hash covers), else through
        the vault's parse cache (the planner and levels then reuse the parse)."""
        if data is None:
            return self.vault._parse(self.vault._contained(path, listed=True), kind)
        self.vault._contained(path, listed=True)
        text = data.decode("utf-8")
        parts = vault_mod._split(text)
        return Note(
            path,
            kind,
            path.stem,
            CommentedMap() if parts is None else vault_mod._load_fm(parts[1]),
            text if parts is None else parts[3],
        )

    def _prepare(
        self,
        rel: str,
        kind: str,
        path: Path,
        stat: tuple[int, int],
        *,
        start: int,
        force: bool,
        snap: Mapping | None,
        errors: list[str],
    ) -> _Prep | None:
        """Read and derive one page outside any transaction; None when it does not parse (its
        error type goes to `errors`). `stat`: (mtime_ns, size) as listed."""
        mt, sz = stat
        racy = mt > start - consts.RACY_NS
        note = h = None
        try:
            if snap is not None and not racy and not force:
                from keepfold.index import _snap_note

                note = _snap_note(snap.get(page_key(path)), path, kind, (mt, sz))
            if note is None:
                data = path.read_bytes() if racy or force else None
                note = self._read(path, kind, data)
                h = _hash(data) if racy and data is not None else None
            return _Prep(rel, kind, mt, sz, note, index_cols.derive(note), 0 if racy else 1, h)
        except Exception as e:  # noqa: BLE001  (YAML, encoding, containment: skip the page)
            errors.append(type(e).__name__)
            # the page and the error's class and line: never the page's text
            log.warning("not indexing %s: %s", rel, vault_mod.parse_error(e))
            self._bad[rel] = (mt, sz)
            return None

    def _state_of(self, prep: _Prep, hidden: set[str]) -> int:
        """The state a prepared page is stored in: private, hidden by a parent, or open."""
        return PRIVATE if is_private(prep.note) else HIDDEN if prep.note.id in hidden else OPEN

    def _prepare_items(
        self, items, start: int, snap, errors: list[str]
    ) -> list[tuple[_Prep | None, tuple]]:
        """The pages among `items` that need writing, read and derived outside any
        transaction. A row whose stat still matches but was taken inside the racy window is
        re-read and its hash compared: only a different hash re-parses. A page that does not
        parse comes back as None (its stored row must go)."""
        return [
            (
                self._prepare(
                    *item[:3],
                    (item[3], item[4]),
                    start=start,
                    force=forced,
                    snap=snap,
                    errors=errors,
                ),
                item,
            )
            for item, forced in self._need_parse(items, start)
        ]

    def _need_parse(self, items, start: int) -> list[tuple[tuple, bool]]:
        """(item, forced) of the `items` that must be parsed: the racy-row hash check lives
        here, so the serial and the parallel build skip exactly the same pages."""
        out = []
        for item in items:
            rel, kind, path, mt, sz, forced = item
            row = self.db.execute(
                "SELECT rowid, mtime_ns, size, confirmed, hash FROM pages WHERE rel = ?", (rel,)
            ).fetchone()
            if row and (row[1], row[2]) == (mt, sz) and not forced and not row[3]:
                try:
                    h = _hash(path.read_bytes())
                except OSError:
                    continue
                if h == row[4]:
                    if mt <= start - consts.RACY_NS:
                        self.db.execute(
                            "UPDATE pages SET confirmed = 1, hash = NULL WHERE rowid = ?", (row[0],)
                        )
                    continue
                forced = True
            out.append((item, forced))
        return out


__all__ = (
    "_Prep",
    "_hash",
)
