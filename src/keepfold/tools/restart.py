"""Tells a long-lived server that its code changed on disk."""

from __future__ import annotations

import time
from pathlib import Path

RESTART_NEEDED = (
    "Keepfold was updated after this server started; restart Claude to load the new tools."
)


RESTART_ERROR = {
    "error": "restart_needed",
    "message": RESTART_NEEDED,
    "next": "Tell the user to restart Claude; nothing was recorded.",
}


CODE_SCAN_EVERY = 5.0  # seconds between two mtime scans of the package


def _code_mtime() -> float:
    """Newest mtime of the keepfold package's .py files, subpackages included."""
    package = Path(__file__).parent.parent  # this file is keepfold/tools/restart.py
    return max((p.stat().st_mtime for p in package.rglob("*.py")), default=0.0)


CODE_MTIME = _code_mtime()  # the code this process loaded


_scan = [float("-inf"), 0.0]  # [monotonic time of the last scan, its result]


def _code_changed(fresh: bool = False) -> bool:
    """True when the package on disk is newer than the code this process loaded (an editable
    install updated under a running server: lazy imports would mix old and new modules)."""
    now = time.monotonic()
    if fresh or now - _scan[0] >= CODE_SCAN_EVERY:
        _scan[:] = [now, _code_mtime()]
    return _scan[1] > CODE_MTIME + 1
