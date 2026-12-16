"""Small SQLite and file helpers the connection and the sync share."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path


def _corrupt(e: sqlite3.Error) -> bool:
    return isinstance(e, sqlite3.DatabaseError) and any(
        s in str(e).lower() for s in ("malformed", "not a database", "disk image")
    )


def _busy(e: sqlite3.Error) -> bool:
    return isinstance(e, sqlite3.OperationalError) and any(
        s in str(e).lower() for s in ("locked", "busy")
    )


def _retry(fn, *args) -> bool:
    """`fn(*args)` retried on PermissionError (Windows: antivirus, the search indexer or a
    reader holds the file for a moment); False when it never went through."""
    for i in range(6):
        try:
            fn(*args)
            return True
        except FileNotFoundError:
            return True
        except PermissionError:
            time.sleep(0.05 * 2**i)
    return False


def _unlink(path: Path) -> bool:
    return _retry(path.unlink)


def _now_ns() -> int:
    return time.time_ns()


__all__ = (
    "_corrupt",
    "_busy",
    "_retry",
    "_unlink",
    "_now_ns",
)
