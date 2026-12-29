"""One event-log view for the length of a call (`pinned_view`), read by `events.EventLog.view`."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterator

PIN = threading.local()  # the slot: [dir, events.appended() when taken, view] or None


@contextlib.contextmanager
def pinned_view() -> Iterator[None]:
    """For the length of one call (a prime), every EventLog.view() on this thread returns the
    first one it built, so the log's files are statted once, not once per block. An event this
    process appends drops it (`appended()` moves); a write by another process mid-call is not
    seen until the call ends."""
    outer = getattr(PIN, "slot", None)
    PIN.slot = outer or [None, 0, None]
    try:
        yield
    finally:
        PIN.slot = outer
