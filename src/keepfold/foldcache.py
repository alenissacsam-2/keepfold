"""Warm fold caches over the shared event view (R72 §3.2): `memo` (K: a result kept under the
digest of the kinds a fold reads) and `Resumable` + `get` (C: a fold state that takes only the
new events). In-process only; the disk tier is a later task. A cache is never a vault
mutation and never a source of truth: a wrong answer is a bug the self-checks below catch.

`KEEPFOLD_FOLDCACHE=0` turns every cache off (each call is a full fold). `KEEPFOLD_DEBUG=1`
turns the self-checks on: a sample of the view's events is digested and rechecked at the next
call (a fold that mutates the shared view), and every CHECK_EVERY-th call is compared with a
full fold (a wrong `Spec.kinds`, a resume that drifted). A mismatch drops every cache and raises
FoldMismatch."""

from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import inspect
import json
import logging
import os
import random
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cache
from typing import Any, Literal, Protocol

from keepfold import events, tombstone

log = logging.getLogger(__name__)

CKPT_EVERY = 5000  # events between in-memory checkpoints of a resumable fold's state
CKPT_KEEP = 4
CHECK_EVERY = 200  # debug: every n-th call is compared with a full fold
SAMPLE = 50  # debug: events digested to catch a mutated view


class FoldMismatch(AssertionError):
    """A debug self-check found a cache that differs from the full fold."""


@dataclass(frozen=True)
class Spec:
    name: str
    modules: tuple[str, ...]  # modules whose source is hashed into `code` (dotted names)
    kinds: frozenset[str]  # kind keys read (a superset is safe); include "void" if it uses live()
    clock: Literal["none", "day"]  # "day": `today` is in the K key or the finish step
    pages: bool  # True: ctx.index.gen is in the key


class Resumable(Protocol):
    def start(self, ctx) -> Any: ...
    def feed(self, s, ev: dict) -> None: ...  # events in view order, only those of spec.kinds
    def back_ref(self, s, ev: dict) -> bool: ...  # True: ev changes something already folded
    def finish(self, s, ctx, today: str) -> Any: ...  # pure; never mutates s
    def dump(self, s) -> dict: ...
    def load(self, d: dict) -> Any: ...
    def inputs(self, ctx) -> str: ...  # digest of the non-event inputs


def enabled() -> bool:
    return os.environ.get("KEEPFOLD_FOLDCACHE") != "0"


def _debug() -> bool:
    return os.environ.get("KEEPFOLD_DEBUG") == "1"


def kind_key(ev: dict) -> str:
    """The view's kind key: `kind`, but `log:<payload.kind>` for a log (`log:` with none)."""
    k = ev.get("kind")
    if k != "log":
        return k
    p = ev.get("payload")
    return "log:" + (p.get("kind") or "" if isinstance(p, dict) else "")


@cache
def code_hash(modules: tuple[str, ...]) -> str:
    """Hex digest of what a fold's output depends on besides the events: the source bytes of
    `modules`, the fsrs version, tombstone.REDACT_LOGIC and the events rename table."""
    h = hashlib.blake2b(digest_size=16)
    for m in sorted(modules):
        spec = importlib.util.find_spec(m)
        if spec is None or not spec.origin:
            raise ValueError(f"foldcache: no source for module {m!r}")
        h.update(m.encode() + b"\0")
        with open(spec.origin, "rb") as f:
            h.update(f.read())
    h.update(importlib.metadata.version("fsrs").encode())
    h.update(f"logic{tombstone.REDACT_LOGIC}".encode())
    h.update(inspect.getsource(events._renamed).encode())
    return h.hexdigest()


# ---- the debug self-checks (R72 §5.4) ----

_lock = threading.RLock()
_ticks = 0
_sample: tuple[list[dict], str] | None = None
_K: dict[str, tuple[tuple, Any]] = {}  # spec name -> (key, result): the newest only
_KFOLDS: dict[str, Callable] = {}  # spec name -> memo wrapper
_C: dict[str, _Slot] = {}  # spec name -> warm state
_IMPLS: dict[str, Resumable] = {}


def clear() -> None:
    """Drop every warm cache."""
    global _sample
    with _lock:
        _K.clear()
        _C.clear()
        _sample = None


def _digest(evs: Iterable[dict]) -> str:
    h = hashlib.blake2b(digest_size=16)
    for e in evs:
        h.update(json.dumps(e, sort_keys=True, default=str).encode())
    return h.hexdigest()


def _mismatch(what: str) -> None:
    log.error("foldcache: %s; every cache dropped", what)
    clear()
    raise FoldMismatch(what)


def _guard(view) -> bool:
    """Debug: recheck last call's sample (a caller mutated the shared view), take a new one.
    Returns True on every CHECK_EVERY-th call, when the caller compares with a full fold."""
    global _sample, _ticks
    if not _debug():
        return False
    if _sample is not None and _digest(_sample[0]) != _sample[1]:
        _mismatch("a caller mutated an event of the shared view")
    evs = view.events
    picked = [evs[i] for i in random.sample(range(view.n), min(SAMPLE, view.n))]
    _sample = (picked, _digest(picked))
    _ticks += 1
    return _ticks % CHECK_EVERY == 0


# ---- K: a result kept under the digest of the kinds it reads ----


def memo(spec: Spec, compute: Callable[[list[dict], Any], Any]) -> Callable:
    """`compute(events of spec.kinds, ctx)` kept while the key holds: code, ledger, the kinds
    digest, and `today` (clock "day"; read from ctx.today unless passed) and ctx.index.gen
    (pages). Only the newest result is kept. The returned function is `(view, ctx) -> R`."""

    def full(view, ctx):
        return compute(list(view.events), ctx)

    def run(view, ctx, today: str | None = None):
        if not enabled():
            return full(view, ctx)
        check = _guard(view)
        key = (code_hash(spec.modules), view.ledger, view.kinds(spec.kinds),
               (today or ctx.today) if spec.clock == "day" else None,
               ctx.index.gen if spec.pages else None)
        with _lock:
            hit = _K.get(spec.name)
            if hit is None or hit[0] != key:
                hit = _K[spec.name] = (key, compute(view.of_kinds(spec.kinds), ctx))
        if check and hit[1] != full(view, ctx):
            _mismatch(f"fold {spec.name}: the kind-keyed result differs from the full fold "
                      "(a kind missing from Spec.kinds?)")
        return hit[1]

    _KFOLDS[spec.name] = run
    return run


# ---- C: a fold state that takes the new events ----


class _Slot:
    """One fold's warm state after `n` events of `token`'s view (`prefix`: its id digest)."""
    __slots__ = ("code", "inputs", "token", "n", "prefix", "state", "ckpts", "result")

    def __init__(self, code, inputs):
        self.code, self.inputs, self.token, self.n, self.prefix = code, inputs, None, 0, ""
        self.state, self.result = None, None
        self.ckpts: list[tuple[int, str, str]] = []  # (n, prefix, json of dump), oldest first


def register(spec: Spec, impl: Resumable) -> None:
    """The Resumable that `get` uses for `spec.name`."""
    _IMPLS[spec.name] = impl


def _token(view):
    return view  # what view.stable() compares against: the snapshot this state was folded at


def _advance(view, spec, impl, slot, s, a: int, refold_on_back_ref: bool) -> bool:
    """Feed the events of spec.kinds in view.events[a:] to `s`, with a checkpoint at every
    CKPT_EVERY positions. False: a back_ref event asks for a full refold."""
    evs, n = view.events, view.n
    while a < n:
        b = min(n, a + CKPT_EVERY)
        for ev in evs[a:b]:
            if kind_key(ev) in spec.kinds:
                if refold_on_back_ref and impl.back_ref(s, ev):
                    return False
                impl.feed(s, ev)
        a = b
        if a - (slot.ckpts[-1][0] if slot.ckpts else 0) >= CKPT_EVERY:
            slot.ckpts = [*slot.ckpts, (a, view.digest(a), json.dumps(impl.dump(s)))][-CKPT_KEEP:]
    return True


def _full(view, spec, impl, slot, ctx):
    s = impl.start(ctx)
    slot.ckpts = []
    _advance(view, spec, impl, slot, s, 0, False)
    return s


def _resume(view, spec, impl, slot, ctx):
    """The state at view.n from the warm state, an older checkpoint or zero."""
    k = view.stable(slot.token) if slot.state is not None else 0
    if slot.state is not None and k >= slot.n and view.digest(slot.n) == slot.prefix:
        if _advance(view, spec, impl, slot, slot.state, slot.n, True):
            return slot.state
    elif slot.state is not None:
        for n, prefix, dumped in reversed(slot.ckpts):
            if n <= k and view.digest(n) == prefix:
                slot.ckpts = [c for c in slot.ckpts if c[0] <= n]
                s = impl.load(json.loads(dumped))
                if _advance(view, spec, impl, slot, s, n, True):
                    return s
                break
    return _full(view, spec, impl, slot, ctx)


def get(view, spec: Spec, ctx, today: str | None = None):
    """The fold's result over `view`: the K memo, or the resumable fold's warm state plus the
    new events, or a full fold (cache off, nothing valid)."""
    if spec.name in _KFOLDS:
        return _KFOLDS[spec.name](view, ctx, today)
    impl = _IMPLS[spec.name]
    if not enabled():
        slot = _Slot("", "")
        return impl.finish(_full(view, spec, impl, slot, ctx), ctx, today)
    check = _guard(view)
    code, inputs = code_hash(spec.modules), impl.inputs(ctx)
    with _lock:
        slot = _C.get(spec.name)
        if slot is None or slot.code != code or slot.inputs != inputs:
            slot = _C[spec.name] = _Slot(code, inputs)
        if slot.state is not None and slot.token is view and slot.result[0] == today:
            out = slot.result[1]
        else:
            s = _resume(view, spec, impl, slot, ctx)
            slot.state, slot.token, slot.n = s, _token(view), view.n
            slot.prefix = view.digest(view.n)
            out = impl.finish(s, ctx, today)
            slot.result = (today, out)
    if check:
        want = impl.finish(_full(view, spec, impl, _Slot("", ""), ctx), ctx, today)
        if out != want:
            _mismatch(f"fold {spec.name}: the resumed result differs from the full fold")
    return out
