"""One night tick when a session closes: `queue(root)` starts the registered passes
(night.passes.run_new, tier 0, CAP_S each) on a background thread and returns at once, so the tool
that closed the session answers first. Only the MCP server turns it on (mcp_server.serve sets
`SessionManager.after_close`); a tick that finds another running does nothing (passes.TICK).
Like every background pass it waits for a PC that is idle and on mains power (a PC with no
battery counts, browse.titles.idle and plugged_in): a session closing right after the owner's
last keystroke starts none, and the app's own import step runs the passes later. A PC that cannot
report one of the two (mains outside Windows, idle with no source) is not held back by that one:
the tick's passes are tier 0, and Mac and Linux would otherwise never run one."""

from __future__ import annotations

import logging
import sys
import threading
import types
from pathlib import Path

from keepfold.night import passes
from keepfold.secret_rules import log_where

log = logging.getLogger("keepfold.night")
THREAD = "keepfold-app-night-tick"  # tests/conftest.py joins every `keepfold-app-*` thread
POWER_KNOWN = sys.platform == "win32"  # browse.titles.plugged_in reads mains on Windows only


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


def _calm() -> bool:
    """Idle and on mains, as far as this PC can tell (see the module doc)."""
    from keepfold.browse import titles

    away = titles.idle_seconds() is None or titles.idle()
    return away and (titles.plugged_in() if POWER_KNOWN else True)


def queue(root: Path) -> bool:
    """Start a tick for the vault at `root` unless one runs; whether a thread was started. Never
    raises: a session's end must not fail on it."""
    from keepfold import flags

    try:
        if passes.TICK.locked() or not flags.night() or not _calm():
            return False
        threading.Thread(
            target=passes.run_new, args=(_app(Path(root)),), name=THREAD, daemon=True
        ).start()
    except Exception as e:  # noqa: BLE001
        # no traceback: it quotes source lines and local paths
        log.error("night tick not started: %s", log_where(e))
        return False
    return True
