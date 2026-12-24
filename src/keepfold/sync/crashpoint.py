"""Numbered stops in a sync round, for the crash matrix.

`point()` is called after each step that changes the vault, this device's state or the relay.
`KEEPFOLD_SYNC_CRASH_AFTER=k` ends the process (exit 86) at the k-th one of a round, counted from 1,
as `KEEPFOLD_MIGRATE_CRASH_AFTER` does for a migration. A test can set `hook` instead, to raise
at a point in its own process. `met` is how many a round passed.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable

CRASH_ENV = "KEEPFOLD_SYNC_CRASH_AFTER"
hook: Callable[[int], None] | None = None
met = 0


def reset() -> None:
    global met
    met = 0


def point() -> None:
    global met
    met += 1
    if hook is not None:
        hook(met)
    if os.environ.get(CRASH_ENV) == str(met):
        sys.stderr.write(f"CRASHPOINT {CRASH_ENV}={met}\n")
        sys.stderr.flush()
        os._exit(86)
