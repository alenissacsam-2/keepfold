"""All-or-nothing changes to several pages: `Vault.transaction`.

Before the first write or removal of a file inside a transaction, its old bytes go to
`.keepfold/txn/<n>.bin` and one line naming it to `journal.jsonl` (fsynced). An error undoes the
files from that journal, newest first. A crash leaves the journal, and the next vault lock
(`Vault.lock` calls `_recover`) undoes it the same way. Deleting the journal is the commit.
Events are append-only and not part of a transaction: log them after it.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

from keepfold import atomic

from . import paths, reading
from .host import TxnHost

log = logging.getLogger(__package__)

__all__ = [
    "TXN_DIR",
    "TxnMixin",
    "set_aside",
]

TXN_DIR = ".keepfold/txn"
_JOURNAL = "journal.jsonl"


class _Txn:
    """The files one transaction saved so far."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.owner = threading.get_ident()  # only its thread's writes belong to it
        self.seen: set[Path] = set()


def _entries(folder: Path) -> list[dict]:
    """The journal's lines. A torn last one is dropped: its write never started."""
    try:
        text = (folder / _JOURNAL).read_bytes().decode("utf-8", "replace")
    except FileNotFoundError:
        return []
    out = []
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            break
    return out


def set_aside(root: Path, src: Path, *, keep: bool = False) -> None:
    """Rename `src` (copy it, with `keep`) to `.keepfold/<name>.damaged-<UTC stamp>`, a name
    `keepfold doctor` lists (`quarantine.found`): a journal or marker the vault came with that
    cannot be trusted. Best effort; a failure leaves `src` for the caller to drop."""
    dst = root / ".keepfold" / f"{src.name}.damaged-{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    with suppress(OSError):
        (shutil.copyfile if keep else os.replace)(src, dst)


# the bound on a saved date (ns): a page stamped before 1970 has a negative one, year 2116 is far
_M_LIMIT = 1 << 62


def _writable_shape(root: Path, rel: Path) -> bool:
    """Whether `rel` can name a file to restore or remove: not a folder, and no file for a parent
    (either one makes the undo fail on every lock)."""
    return not (root / rel).is_dir() and not any((root / a).is_file() for a in rel.parents)


def _sound(root: Path, e: object) -> bool:
    """Whether a journal line is one `_journal` writes: a path inside the vault that names a file
    (not a folder), and for a saved file its number (a copy in the folder, not a link) and its
    date, as integers in range (the journal travels with a synced vault, so every field
    `_roll_back` uses is checked)."""
    if not isinstance(e, dict) or "b" not in e:
        return False
    path = paths.relative_in(root, e.get("p"))
    if path is None or not _writable_shape(root, path.relative_to(root)):
        return False
    b, m = e["b"], e.get("m")
    if b is None:
        return True
    if not (type(b) is int and type(m) is int and 1 <= b < 1 << 31 and -_M_LIMIT < m < _M_LIMIT):
        return False
    saved = root / TXN_DIR / f"{b}.bin"
    return saved.is_file() and not saved.is_symlink()


class TxnMixin(TxnHost):
    """`transaction`, and the journal hooks `_atomic_write` and `_remove` call."""

    _txn: _Txn | None = None

    @contextmanager
    def transaction(self):
        """Every page written or removed inside lands, or none does: an error (or a crash,
        undone by the next lock) puts the files back as they were. Holds the vault lock; one
        inside another joins it."""
        with self.lock():
            if self._txn is not None:
                yield
                return
            folder = self.root / TXN_DIR
            self._txn = _Txn(folder)
            try:
                yield
                self._txn = None
                self._end_txn(folder)  # the commit point
            except BaseException:
                self._txn = None
                self._roll_back()
                raise

    def _journal(self, path: Path) -> None:
        """Save `path`'s bytes before its first change in the open transaction."""
        t = self._txn
        if t is None or t.owner != threading.get_ident() or path in t.seen:
            return
        t.seen.add(path)
        try:
            rel = path.relative_to(self.root).as_posix()
        except ValueError:
            rel = str(path)
        entry: dict = {"p": rel, "b": None}
        t.folder.mkdir(parents=True, exist_ok=True)
        try:
            data, st = path.read_bytes(), path.stat()
        except FileNotFoundError:  # a new file: undoing it deletes it
            pass
        else:
            entry |= {"b": len(t.seen), "m": st.st_mtime_ns}
            atomic.replace(t.folder / f"{entry['b']}.bin", data)
        with open(t.folder / _JOURNAL, "ab") as f:
            f.write(json.dumps(entry).encode() + b"\n")
            f.flush()
            os.fsync(f.fileno())

    def _recover(self) -> None:
        """Undo a transaction a crash left, then settle the claim write it may have cut short
        (keepfold.vault.pending); the caller holds the vault lock."""
        marker = self._claim_marker()  # read first: the roll back removes the folder it is in
        if (self.root / TXN_DIR).exists():
            self._roll_back()
        if marker is not None:
            self._settle_claim(marker)

    def _roll_back(self) -> None:
        folder = self.root / TXN_DIR
        entries = _entries(folder)
        sound = [e for e in entries if _sound(self.root, e)]
        if len(sound) != len(entries):  # kept for doctor; the sound lines are still undone
            log.warning("a transaction journal has lines that are not ours: set aside")
            set_aside(self.root, folder / _JOURNAL, keep=True)
        for e in reversed(sound):
            path = self.root / e["p"]
            reading._PARSED.pop(path, None)
            if e["b"] is None:
                self._remove(path)
                continue
            old = (folder / f"{e['b']}.bin").read_bytes()
            try:
                same = path.is_file() and path.read_bytes() == old
            except PermissionError:  # a just-killed writer can hold it a moment: restore it anyway
                same = False
            if same:
                continue
            atomic.replace(path, old)
            os.utime(path, ns=(e["m"], e["m"]))  # pages keep their dates
            self._track(path)
        self._end_txn(folder)

    @staticmethod
    def _end_txn(folder: Path) -> None:
        """Delete the journal (retrying a Windows sharing error), then the saved files."""
        for attempt in range(atomic.REPLACE_TRIES):
            try:
                (folder / _JOURNAL).unlink(missing_ok=True)
                break
            except PermissionError:
                if attempt == atomic.REPLACE_TRIES - 1:
                    raise
                time.sleep(0.05 * 2**attempt)
        for attempt in range(
            atomic.REPLACE_TRIES
        ):  # a just-killed writer's file can stay held a moment
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists() or attempt == atomic.REPLACE_TRIES - 1:
                break  # a leftover is cleaned by the next recovery
            time.sleep(0.05 * 2**attempt)
