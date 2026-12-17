"""Keep a loaded model only while it is used, and cap the copy that background work uses.

`_Held` makes a model on first use and drops it after `IDLE_UNLOAD` seconds unused. `background()`
routes embedding in this thread to a second copy capped at `BG_THREADS` threads at below-normal
priority, so a query in another thread never waits on it. Only a person's use keeps a model:
background work never restarts a model's idle clock."""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from contextlib import contextmanager

from . import model_load, presets, win_threads

log = logging.getLogger(__name__)

__all__ = [
    "IDLE_UNLOAD",
    "IDLE_CHECK",
    "HOLD",
    "TRIM",
    "_Held",
    "drop_idle",
    "_others",
    "idle_pass",
    "_trim_if_none",
    "_WATCH_LOCK",
    "_watching",
    "_watch",
    "BG_THREADS",
    "_bg",
    "background",
    "_capped_load",
    "_cpu_capped",
    "_main",
    "_capped",
    "_OTHER",
    "_held",
]

# ---- idle unload: a model unused for IDLE_UNLOAD seconds is dropped ---------------------------

IDLE_UNLOAD = 600.0  # seconds unused before a model is dropped; its next use loads it again
IDLE_CHECK = 60.0  # seconds between the idle thread's checks
# the Keepfold app's window is open (app.desktop sets it): the idle thread drops nothing, so a
# search there never waits on a reload; the headless MCP server never sets it
HOLD = False

# Windows: once the last model is dropped, the idle process empties its working set (`_trim`)
TRIM = True


class _Held:
    """A model made by `load()` on first use and dropped by `drop_idle` once unused for
    IDLE_UNLOAD seconds; never while a call holds it (`use`). A load that returned a falsy
    model (the capped copy that failed) stays as it is: never dropped, never tried again.
    A use with `touch=False` (background work) leaves the idle clock where a person's last use
    set it: background work never keeps a model, and one no person used goes at the next
    check."""

    def __init__(self, load):
        self.load, self.lock = load, threading.Lock()
        self.model, self.used, self.busy = None, 0.0, 0

    def put(self, model) -> None:
        with self.lock:
            self.model, self.used = model, time.monotonic()
        _watch()

    @contextmanager
    def use(self, touch: bool = True):
        with self.lock:  # one load, not two: a racing call waits for it
            if self.model is None:
                self.model = self.load()
                _watch()
            self.busy += 1
            m = self.model
        try:
            yield m
        finally:
            with self.lock:
                self.busy -= 1
                if touch:
                    self.used = time.monotonic()

    def drop(self, now: float) -> bool:
        with self.lock:
            if not self.model or self.busy or now - self.used < IDLE_UNLOAD:
                return False
            m, self.model = self.model, None
        if close := getattr(m, "close", None):  # the GPU embedder ends its child
            close()
        return True


def drop_idle(now: float | None = None) -> list[str]:
    """Drop every model unused for IDLE_UNLOAD seconds (`_watch`'s thread calls it every
    IDLE_CHECK); the names of those dropped."""
    now = time.monotonic() if now is None else now
    return [
        name
        for name, h in (("embedder", _main), ("background copy", _capped), *_others())
        if h.drop(now)
    ]


def _others() -> list[tuple[str, _Held]]:
    """The other presets' models made so far, named for `drop_idle`."""
    return [
        x
        for p, (m, c) in list(_OTHER.items())
        for x in ((f"{p} embedder", m), (f"{p} background copy", c))
    ]


def idle_pass(now: float | None = None) -> list[str]:
    """One check of the idle thread: `drop_idle` (none while HOLD), then, when that dropped the
    last model held, `_trim`. The names of the models dropped."""
    if HOLD:
        return []
    dropped = drop_idle(now)
    if dropped:
        _trim_if_none()
    return dropped


def _trim_if_none() -> None:
    """`_trim` once no model is held (TRIM): after an idle drop or a background run's end."""
    if TRIM and not any(h.model for h in (_main, _capped, *(h for _, h in _others()))):
        win_threads._trim()


_WATCH_LOCK = threading.Lock()
_watching = False


def _watch() -> None:
    """Start the idle thread (once per process, on the first model load)."""
    global _watching
    with _WATCH_LOCK:
        if _watching:
            return
        _watching = True

    def loop():
        while True:
            time.sleep(IDLE_CHECK)
            idle_pass()

    threading.Thread(target=loop, name="keepfold-model-idle", daemon=True).start()


# ---- background embedding: half the cores, below-normal priority -----------------------------

BG_THREADS = max(1, (os.cpu_count() or 2) // 2)  # a background build leaves the rest to the owner
_bg = threading.local()


@contextmanager
def background():
    """Embedding in this thread is background work while inside: the real model's calls go to
    a second copy capped at BG_THREADS threads, all at below-normal priority (Windows), so the
    PC stays quick. A query in another thread keeps the full model. Nests. The outermost exit
    drops the copy (unless another thread's background work holds it): it served only this.
    When that leaves no model, the working set is emptied too (`_trim_if_none`)."""
    if getattr(_bg, "on", False):
        yield
        return
    _bg.on = True
    old = win_threads._priority(win_threads._BELOW_NORMAL)
    try:
        yield
    finally:
        _bg.on = False
        # drop() closes the model: every element must run, so no early stop
        if any([h.drop(math.inf) for h in (_capped, *(c for _, c in list(_OTHER.values())))]):  # noqa: C419
            _trim_if_none()
        if old is not None:
            win_threads._priority(old)


def _capped_load(preset: str = presets.DEFAULT):
    """The capped copy of `preset`'s model (made on first background use, again after an idle
    drop), or False when it cannot be loaded: the full model does background work then. A
    preset on the GPU allow list gets the sidecar when `gpu.client.open` returns one (every GPU
    check lives there), wrapped so a GPU failure goes on with today's copy."""
    if presets.PRESETS[preset].get("gpu"):
        try:
            from keepfold.gpu import client  # lazy: no GPU code at import

            if (c := client.open(preset)) is not None:
                return client.Embedder(
                    c, lambda: _cpu_capped(preset) or model_load._load_model(preset)
                )
        except Exception as e:  # silent: the type name only
            log.warning("GPU embedding not used: %s", type(e).__name__)
    return _cpu_capped(preset)


def _cpu_capped(preset: str):
    before = win_threads._threads()
    try:
        m = model_load._load_model(preset, threads=BG_THREADS)
        list(m.embed(["keepfold"]))  # onnxruntime has made its threads by now
    except Exception as e:
        log.warning("background embedding uses the full model: %s", type(e).__name__)
        return False
    # shortcut: a thread another part of the process made in this second is lowered
    # too; harmless, as background work is all this process does then
    win_threads._lower(win_threads._threads() - before)
    return m


# the lambdas look the loaders up at load time, so tests can replace them
_main = _Held(lambda: model_load._text_embedding())
_capped = _Held(lambda: _capped_load())
_OTHER: dict[str, tuple[_Held, _Held]] = {}  # another preset -> (its model, its capped copy)


def _held(preset: str) -> tuple[_Held, _Held]:
    """(the model, the capped copy) of `preset`; the fast one's are `_main` and `_capped`."""
    if preset == presets.DEFAULT:
        return _main, _capped
    if preset not in _OTHER:
        _OTHER.setdefault(
            preset,
            (_Held(lambda: model_load._load_model(preset)), _Held(lambda: _capped_load(preset))),
        )
    return _OTHER[preset]
