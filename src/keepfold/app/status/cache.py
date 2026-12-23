"""The Status board's slow-probe cache: an answer kept for `KEEP_S` seconds, refreshed in
the background once stale, and dropped by `forget`. Nothing here reads the vault."""

from __future__ import annotations

import contextlib
import logging
import threading
import time

log = logging.getLogger(__name__)

__all__ = [
    "KEEP_S",
    "Checking",
    "peeking",
    "_kept",
    "_kept_lock",
    "kept",
    "_refresh",
    "forget",
]


# The Status board's slow probes (HTTP to Ollama and LM Studio, `lms`: seconds together on
# Windows, where a refused loopback connect waits) are kept for KEEP_S: the first
# read waits, later ones answer at once and refresh a stale answer in the background. `forget`
# drops them all (any action, and Check again), so the next read waits for fresh answers.
KEEP_S = 30.0
_kept: dict = {}  # key -> [monotonic time, answer, refreshing]
_kept_lock = threading.Lock()
_peek = threading.local()


class Checking(Exception):  # noqa: N818  (a state, not an error)
    """A slow probe has no kept answer yet and this read is not allowed to wait for one."""


@contextlib.contextmanager
def peeking():
    """For the block, on this thread, `kept(..., slow=True)` raises `Checking` instead of running
    a probe that has no kept answer: the first Status read made while the start-up warm-up is
    still asking them answers at once, with "Checking" rows, and the warm-up fills the answers."""
    _peek.on = True
    try:
        yield
    finally:
        _peek.on = False


def kept(key, fn, *, slow: bool = False):
    """`fn()`'s answer kept under `key` (see KEEP_S). `slow` probes defer to `peeking`."""
    with _kept_lock:
        hit = _kept.get(key)
        if hit is not None:
            if time.monotonic() - hit[0] > KEEP_S and not hit[2]:
                hit[2] = True
                threading.Thread(target=_refresh, args=(key, fn, hit), daemon=True).start()
            return hit[1]
    if slow and getattr(_peek, "on", False):
        raise Checking
    v = fn()
    with _kept_lock:
        _kept[key] = [time.monotonic(), v, False]
    return v


def _refresh(key, fn, hit: list) -> None:
    """Re-run a stale probe on its own thread and keep its answer unless `forget` ran meanwhile."""
    try:
        v = fn()
    except Exception:  # noqa: BLE001  (the probes catch their own; a bug keeps the old answer)
        log.exception("status probe refresh failed")
        hit[2] = False
        return
    with _kept_lock:
        if _kept.get(key) is hit:  # not forgotten meanwhile
            _kept[key] = [time.monotonic(), v, False]


def forget() -> None:
    """Drop every kept answer: the next read waits for fresh ones."""
    with _kept_lock:
        _kept.clear()
