"""One night tick when a session closes: `queue(root)` starts the registered passes
(night.passes.run_new, tier 0, CAP_S each) on a background thread and returns at once, so the tool
that closed the session answers first. Only the MCP server turns it on (mcp_server.serve sets
`SessionManager.after_close`); a tick that finds another running does nothing (passes.TICK)."""

from __future__ import annotations

import logging
import threading
import types
from pathlib import Path

from keepfold.night import passes

log = logging.getLogger("keepfold.night")
THREAD = "keepfold-app-night-tick"  # tests/conftest.py joins every `keepfold-app-*` thread


def _app(root: Path):
    """What run_new reads of the app, for a tick that has no app around it."""
    return types.SimpleNamespace(
        root=root,
        stop=threading.Event(),
        jobs=types.SimpleNamespace(running=lambda: False),
        read_only=lambda: "",
        echo=log.warning,
        reviewing=threading.Lock(),
    )


def queue(root: Path) -> bool:
    """Start a tick for the vault at `root` unless one runs; whether a thread was started. Never
    raises: a session's end must not fail on it."""
    from keepfold import flags

    try:
        if passes.TICK.locked() or not flags.night():
            return False
        threading.Thread(
            target=passes.run_new, args=(_app(Path(root)),), name=THREAD, daemon=True
        ).start()
    except Exception:  # noqa: BLE001
        log.exception("night tick not started")
        return False
    return True
