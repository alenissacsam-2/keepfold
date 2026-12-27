"""The hourly tidy a sweep does: leftover temp files and a stale `.git/index.lock` that a crashed
commit left behind."""

from __future__ import annotations

import logging
import subprocess
import sys
import time
from pathlib import Path

from keepfold import pids
from keepfold.vault import Vault

__all__ = (
    "TMP_EVERY_S",
    "INDEX_LOCK_AGE_S",
    "_swept_tmp",
    "_process_names",
    "_git_running",
    "clear_index_lock",
    "housekeeping",
)


log = logging.getLogger("keepfold.session")  # one name for the whole package, as before the split

TMP_EVERY_S = 3600  # sweep_tmp runs at most this often per vault in a process
INDEX_LOCK_AGE_S = 600  # a younger .git/index.lock may be a commit running now
_swept_tmp: dict[Path, float] = {}


def _process_names() -> list[str]:
    """Image names of every process (keepfold.pids.snapshot). Raises OSError when the list
    cannot be read."""
    if sys.platform == "win32":
        return [text for _, _, text in pids.snapshot()]
    return [Path(text.split(None, 1)[0]).name for _, _, text in pids.snapshot() if text.strip()]


def _git_running() -> bool:
    """Whether a git process runs on this machine (git, git.exe, git-remote-https, ...). A
    process list that cannot be read counts as yes: the lock then stays."""
    try:
        names = _process_names()
    except OSError, subprocess.SubprocessError:
        return True
    return any(
        (stem := n.casefold().removesuffix(".exe")) == "git" or stem.startswith("git-")
        for n in names
    )


def clear_index_lock(root: Path, *, now: float | None = None) -> bool:
    """Delete `<root>/.git/index.lock` when it is older than INDEX_LOCK_AGE_S and no git process
    runs (a crashed commit leaves it, and every later commit then fails). True if deleted.
    shortcut: one process list for the whole machine, so a git working in another repo keeps
    the lock until it ends; that only delays the cleanup."""
    lock = Path(root) / ".git" / "index.lock"
    try:
        old = (time.time() if now is None else now) - lock.stat().st_mtime > INDEX_LOCK_AGE_S
    except OSError:
        return False
    if not old or _git_running():
        return False
    try:
        lock.unlink()
    except OSError:
        return False
    log.warning("removed a stale .git/index.lock")
    return True


def housekeeping(vault: Vault) -> None:
    """The hourly tidy a sweep does: leftover temp files and a stale git lock. At most once an
    hour per vault in this process; it never raises."""
    t = time.monotonic()
    if t - _swept_tmp.get(vault.root, -TMP_EVERY_S) < TMP_EVERY_S:
        return
    _swept_tmp[vault.root] = t
    try:
        vault.sweep_tmp()
        clear_index_lock(vault.root)
    except Exception:  # a view of the vault's health; it must never break a sweep
        log.exception("housekeeping failed")
