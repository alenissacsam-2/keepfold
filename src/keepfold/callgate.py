"""R71 B8: tool calls first. A call holds the gate while it runs (`running`); a background loop (the
index scan, the graph fill, the embedding fill) marks its thread (`background`) and calls
`paced` or `yield_now` between units of work, outside any lock. While a call runs, the loop
sleeps a few ms there, so the call does not wait for the GIL behind it. The wait is bounded:
after MAX_SLEEPS sleeps in a row the loop goes on for one slice of work, so a call that lasts
minutes never stops a loop. Nothing here takes a store's lock or blocks a call.

Low level: imports only the standard library."""

from __future__ import annotations

import contextlib
import threading
import time

SLEEP_S = 0.005  # one rest of a loop while a call runs
MAX_SLEEPS = 40  # rests in a row (0.2 s) before one slice of work goes ahead
EVERY = 200  # `paced`'s default slice: cheap items (a path, a stat) between two checks

_LOCK = threading.Lock()
_CALLS = 0  # calls running now: nested and concurrent ones each count
_TLS = threading.local()
sleep = time.sleep  # tests replace it


@contextlib.contextmanager
def running():
    """A tool call is in progress while inside. Counts: nested and concurrent calls hold the gate
    until the last one leaves, and a call that raises leaves it."""
    global _CALLS
    with _LOCK:
        _CALLS += 1
    try:
        yield
    finally:
        with _LOCK:
            _CALLS -= 1


def busy() -> bool:
    """Is a tool call running now?"""
    return _CALLS > 0


@contextlib.contextmanager
def background():
    """This thread is background work while inside: `paced` and `yield_now` rest for a call.
    Nests."""
    was = getattr(_TLS, "on", False)
    _TLS.on = True
    try:
        yield
    finally:
        _TLS.on = was


def is_background() -> bool:
    return getattr(_TLS, "on", False)


@contextlib.contextmanager
def no_rest():
    """No rest inside, on this thread: for code that holds a lock a call may need (a rest there
    would make the call wait for the lock, the very stall this module removes). Nests."""
    _TLS.hold = getattr(_TLS, "hold", 0) + 1
    try:
        yield
    finally:
        _TLS.hold -= 1


def yield_now() -> None:
    """Rest while a call runs, at most MAX_SLEEPS sleeps. A no-op off a `background` thread, and
    with no call running. Never call it with a lock held that a call may need."""
    if not getattr(_TLS, "on", False) or getattr(_TLS, "hold", 0):
        return
    n = 0
    while _CALLS > 0 and n < MAX_SLEEPS:
        sleep(SLEEP_S)
        n += 1


def paced(items, every: int | None = None):
    """`items`, resting (`yield_now`) before each `every`-th one. Off a `background` thread it
    is `items` itself: no wrapper, no cost. Pick `every` so a slice of work is about a
    millisecond: a heavy item (a page's keys) one, a path two hundred."""
    if not getattr(_TLS, "on", False):
        return items
    return _paced(items, every or EVERY)


def _paced(items, every: int):
    for i, x in enumerate(items):
        if i % every == 0:
            yield_now()
        yield x
