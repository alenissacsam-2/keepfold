"""Undo the last change to one app: the timestamped backups the writers leave, and the restore
that rolls a connector's files back to them."""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path

from keepfold import atomic

from .files import _row, backup
from .registry import by_id

__all__ = (
    "_STAMP",
    "_app_files",
    "_backups",
    "_newest_backup",
    "first_backup_since",
    "undo_files",
    "_changed_since",
    "_undo_blocked",
    "undo_last",
)


# ---- Undo the last change -----------------------------------------------------------------
_STAMP = "%Y%m%d-%H%M%S"


def _app_files(t) -> list[Path]:
    """Every file Keepfold may have changed for app `t` (and so backed up)."""
    files = [*t.paths(), *(t.all_paths() if hasattr(t, "all_paths") else [])]
    files += t.json.paths() if hasattr(t, "json") else []  # Claude Code's ~/.claude.json route
    files += [f() for f in (getattr(t, a, None) for a in ("rule_path", "hook_path", "md")) if f]
    return list(dict.fromkeys(files))


def _backups(f: Path) -> list[tuple[str, int, str]]:
    """(stamp, number, file name) of each `<f>.keepfold-<stamp>.bak` (the file as it was) or
    `.new` (an empty marker: Keepfold created the file) beside `f`, oldest first."""
    pat = re.compile(re.escape(f.name) + r"\.keepfold-(\d{8}-\d{6})(?:-(\d+))?\.(?:bak|new)")
    try:
        names = os.listdir(f.parent)
    except OSError:
        return []
    found = ((m[1], int(m[2] or 0), n) for n in names if (m := pat.fullmatch(n)))
    return sorted(found, key=lambda b: (*b[:2], b[2].endswith(".bak")))  # a `.bak` after a `.new`


def _newest_backup(f: Path) -> tuple[str, int, str] | None:
    return (_backups(f) or [None])[-1]


def first_backup_since(f: Path, stamp: str) -> Path | None:
    """The first backup of `f` made at or after `stamp` (`datetime.now().strftime(_STAMP)`
    taken before a change): the file as it was before that change, even when the change wrote
    it twice (an MCP entry, then hooks, in one second)."""
    return next((f.parent / n for s, _, n in _backups(f) if s >= stamp), None)


def undo_files(t) -> list[tuple[Path, Path, str]]:
    """(file, its newest `<file>.keepfold-<stamp>.bak`, stamp) for the last change to app `t`:
    the files whose newest backup is within a minute of the newest backup of any of them (one
    Apply backs up each file it touches, a second or two apart). [] when there is none.
    A file a fresh Apply created has a `.new` marker, not a backup (`undo_last` deletes it)."""
    found = []
    for f in _app_files(t):
        if best := _newest_backup(f):
            found.append((f, f.parent / best[2], best[0]))
    if not found:
        return []
    cut = datetime.strptime(max(s for *_, s in found), _STAMP).timestamp() - 60
    return [x for x in found if datetime.strptime(x[2], _STAMP).timestamp() >= cut]


def _changed_since(f: Path, stamp: str) -> bool:
    """`f` was changed (or removed) more than a minute after its backup's stamp, taken right
    before Keepfold's write: Undo would roll that change back."""
    try:
        return f.stat().st_mtime > datetime.strptime(stamp, _STAMP).timestamp() + 60
    except OSError:
        return True  # gone: not recreated


def _undo_blocked(found: list[tuple[Path, Path, str]]) -> tuple[Path, str] | None:
    """The first (file, stamp) of `undo_files` that changed since its backup, else None."""
    return next(((f, s) for f, _, s in found if _changed_since(f, s)), None)


def undo_last(target_id: str) -> list[dict]:
    """Restore app `target_id`'s files from their newest backups (`undo_files`). The file as it
    is now is backed up first, so an Undo can itself be undone. Raises ValueError for an unknown
    app, when no backup exists, or (nothing restored) when any file changed after Keepfold's
    change: Undo would lose that. Only an id comes in: every path is one Keepfold's own writers
    made."""
    t = by_id().get(target_id)
    if t is None:
        raise ValueError("Keepfold does not know that app.")
    found = undo_files(t)
    if not found:
        raise ValueError("There is no backup to restore for that app.")
    if blocked := _undo_blocked(found):
        when = datetime.strptime(blocked[1], _STAMP).strftime("%Y-%m-%d %H:%M:%S")
        raise ValueError(
            f"{blocked[0]} changed after Keepfold's change on {when}, so Undo would "
            "lose those changes. Use Disconnect to take Keepfold out instead."
        )
    rows = []
    for f, bak, _ in found:
        if bak.suffix == ".new":  # Keepfold created it: Undo removes it, after a backup
            backup(f)
            f.unlink(missing_ok=True)
            rows.append(_row(f, "removed", bak.name))
            continue
        data = bak.read_bytes()
        backup(f)
        atomic.replace(f, data)
        rows.append(_row(f, "restored", bak.name))
    return rows
