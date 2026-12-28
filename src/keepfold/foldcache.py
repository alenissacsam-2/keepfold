"""Fold caches over the shared event view: `memo` (K: a result kept under the
digest of the kinds a fold reads) and `Resumable` + `get` (C: a fold state that takes only the
new events), warm in the process and, for a C fold, on disk: slots under
`.keepfold/folds/` that a new process loads and feeds the tail, `cold` doing so without
building the view. A cache is never a vault mutation and never a source of truth: a wrong
answer is a bug the self-checks below catch, and a bad slot file is deleted and refolded.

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
import time
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cache
from itertools import islice
from pathlib import Path
from typing import Any, Literal, Protocol

from keepfold import atomic, cachedir, events, tombstone

log = logging.getLogger(__name__)

# In-memory checkpoints of a resumable fold's state, compressed: at least CKPT_EVERY events apart
# and at least a quarter of the last one's position apart, so a refold of N events dumps about 5
# full states in all (a fixed spacing costs O(N^2 / CKPT_EVERY): minutes at a million events).
CKPT_EVERY = 5000
CKPT_KEEP = 4
FMT = 1  # the slot file layout
MAX_RAW = 256 << 20  # decompressed bytes a slot may hold: a planted file cannot exhaust memory
MAX_FILE = 64 << 20  # compressed bytes
HEAD_CHUNK = 1 << 16  # a header is inflated this much at a time
HEAD_MAX = 8 << 20  # and may not pass this (its manifest names every event file)
NL = b"\n"
TAIL_MIN = 2000  # events past the last slot that make a write due
WRITE_GAP_S = 60.0  # at most one write a minute
IDLE_S = 600.0  # a dirty state is written after this long without a call
MONTHS = 3  # month slots kept next to `latest`
CKPT_FILES = 6  # checkpoint slots kept next to `latest`: older states a late event restarts from
ZLEVEL = 1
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

    # Optional, for the disk tier (a fold without them is neither written nor read from disk):
    #   disk_inputs(ctx) -> str: `inputs` as any process computes it from ctx alone;
    #   cold_ok(tail: list[dict]) -> bool: False when a tail event reaches back over what a
    #   loaded state folded (a void, a remap, a regrade): the slot is then not used;
    #   carry(old: dict, new: dict) -> dict: the dump `old` of an older state with what of the
    #   newer dump `new` holds for any log (a memo keyed by its inputs), for a checkpoint slot.


def enabled() -> bool:
    return os.environ.get("KEEPFOLD_FOLDCACHE") != "0"


def _debug() -> bool:
    return os.environ.get("KEEPFOLD_DEBUG") == "1"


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


# ---- the debug self-checks ----

_lock = threading.RLock()
_ticks = 0
_sample: tuple[list[dict], str] | None = None
_K: dict[str, tuple[tuple, Any]] = {}  # spec name -> (key, result): the newest only
_KFOLDS: dict[str, Callable] = {}  # spec name -> memo wrapper
_C: dict[str, _Slot] = {}  # spec name -> warm state
_IMPLS: dict[str, Resumable] = {}
_SPECS: dict[str, Spec] = {}
_PERSIST = False  # the brain turns it on: only a long-lived process writes slots
_TIMER: threading.Timer | None = None
_WRITER: threading.Thread | None = None
_WRITE = threading.Lock()  # one slot write (or a forget's delete) at a time
_WARNED_WRITE = False


def clear() -> None:
    """Drop every warm cache."""
    global _sample, _TIMER
    with _lock:
        _K.clear()
        _C.clear()
        _sample = None
        if _TIMER is not None:
            _TIMER.cancel()
            _TIMER = None


def persist(on: bool = True) -> None:
    """Let this process write slots to disk (the brain does; a short-lived CLI only reads)."""
    global _PERSIST, _TIMER
    _PERSIST = on
    if not on and _TIMER is not None:
        _TIMER.cancel()
        _TIMER = None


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
        key = (
            code_hash(spec.modules),
            view.ledger,
            view.kinds(spec.kinds),
            (today or ctx.today) if spec.clock == "day" else None,
            ctx.index.gen if spec.pages else None,
        )
        with _lock:
            hit = _K.get(spec.name)
            if hit is None or hit[0] != key:
                hit = _K[spec.name] = (key, compute(view.of_kinds(spec.kinds), ctx))
        if check and hit[1] != full(view, ctx):
            _mismatch(
                f"fold {spec.name}: the kind-keyed result differs from the full fold "
                "(a kind missing from Spec.kinds?)"
            )
        return hit[1]

    _KFOLDS[spec.name] = run
    return run


# ---- C: a fold state that takes the new events ----


class _Slot:
    """One fold's warm state after `n` events of `token`'s view (`prefix`: its id digest).
    `snap` is what a disk slot of this state would record (None: it cannot be written now)."""

    __slots__ = (
        "code",
        "inputs",
        "token",
        "n",
        "prefix",
        "state",
        "ckpts",
        "result",
        "vault",
        "snap",
        "disk_in",
        "wrote_key",
        "wrote_n",
        "wrote_at",
        "touched",
    )

    def __init__(self, code, inputs):
        self.code, self.inputs, self.token, self.n, self.prefix = code, inputs, None, 0, ""
        self.state, self.result = None, None
        # (n, prefix, zlib of the json dump) oldest first; a None blob only marks a position
        self.ckpts: list[tuple[int, str, bytes | None]] = []
        self.vault, self.snap, self.disk_in = None, None, ""
        self.wrote_key, self.wrote_n, self.wrote_at, self.touched = None, 0, 0.0, 0.0


def register(spec: Spec, impl: Resumable) -> None:
    """The Resumable that `get` uses for `spec.name`."""
    _IMPLS[spec.name] = impl
    _SPECS[spec.name] = spec


def _advance(view, spec, impl, slot, s, a: int, refold_on_back_ref: bool) -> bool:
    """Feed the events of spec.kinds in view.events[a:] to `s`, with a checkpoint every
    CKPT_EVERY positions and a quarter of the last one's. False: a back_ref event asks for a
    full refold."""
    evs, n = view.events, view.n
    while a < n:
        b = min(n, a + CKPT_EVERY)
        for ev in evs[a:b]:
            if events.kind_key(ev) in spec.kinds:
                if refold_on_back_ref and impl.back_ref(s, ev):
                    return False
                impl.feed(s, ev)
        a = b
        last = slot.ckpts[-1][0] if slot.ckpts else 0
        if a - last >= max(CKPT_EVERY, last // 4):
            blob = zlib.compress(json.dumps(impl.dump(s)).encode(), ZLEVEL)
            slot.ckpts = [*slot.ckpts, (a, view.digest(a), blob)][-CKPT_KEEP:]
    return True


def _full(view, spec, impl, slot, ctx):
    s = impl.start(ctx)
    slot.ckpts = []
    _advance(view, spec, impl, slot, s, 0, False)
    return s


def _resume(view, spec, impl, slot, ctx, vault=None):
    """The state at view.n from the warm state, an older checkpoint, a disk slot or zero."""
    k = view.stable(slot.token) if slot.state is not None else 0
    if slot.state is not None and k >= slot.n and view.digest(slot.n) == slot.prefix:
        if _advance(view, spec, impl, slot, slot.state, slot.n, True):
            return slot.state
    elif slot.state is not None:
        for n, prefix, blob in reversed(slot.ckpts):
            if blob is not None and n <= k and view.digest(n) == prefix:
                slot.ckpts = [c for c in slot.ckpts if c[0] <= n]
                s = impl.load(json.loads(zlib.decompress(blob)))
                if _advance(view, spec, impl, slot, s, n, True):
                    return s
                break
    if vault is not None and (s := _from_disk(view, spec, impl, slot, ctx, vault)) is not None:
        return s
    return _full(view, spec, impl, slot, ctx)


def get(view, spec: Spec, ctx, today: str | None = None, vault=None):
    """The fold's result over `view`: the K memo, or the resumable fold's warm state plus the
    new events, or a disk slot plus the events after it (`vault` given), or a full fold (cache
    off, nothing valid). A process that `persist`s also writes slots for `vault`."""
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
        if (
            slot.state is not None
            and slot.token == view.token
            and slot.result is not None
            and slot.result[0] == today
        ):
            out = slot.result[1]
        else:
            try:
                s = _resume(view, spec, impl, slot, ctx, vault)
            except BaseException:
                slot.state = None  # `_advance` fed it in place: half-advanced, so rebuild it
                raise
            slot.state, slot.token, slot.n = s, view.token, view.n
            slot.prefix = view.digest(view.n)
            slot.result = None  # a finish that raises must not leave the last view's result
            out = impl.finish(s, ctx, today)
            slot.result = (today, out)
            if vault is not None and _PERSIST:
                _note(view, spec, impl, slot, ctx, vault)
        slot.touched = time.monotonic()
    if check:
        want = impl.finish(_full(view, spec, impl, _Slot("", ""), ctx), ctx, today)
        if out != want:
            _mismatch(f"fold {spec.name}: the resumed result differs from the full fold")
    return out


# ---- the disk tier ----
#
# A slot is one file, `.keepfold/folds/<fold>-<latest | YYYY-MM>.json.z`: zlib over
#   <header json> "\n" <state json>
# The header: fmt, fold, code, ledger, inputs, n, upto [ts, id], prefix (the chained id digest at
# n), files (the event files the log had when it was written: path under events/ -> [terminated
# bytes, mtime_ns, blake2b-64 of the last 64 of those bytes]), sum (blake2b-128 of the state's
# bytes) and written. A checkpoint slot (`<fold>-c<n>`: an older state of the same log, written
# next to the latest) also has `closed`, the files whose every event is before `upto`; the other
# files are read whole and their events after `upto` fed, so a late event that sorts after `upto`
# still resumes from it.
# The file is untrusted when read: every field is checked before the state is used, and a file
# that fails is deleted. JSON, never pickle.


class _Bad(Exception):
    """A slot file that cannot be used; the message is a fixed word (never note text)."""


@dataclass(frozen=True)
class _Snap:
    n: int
    upto: tuple[str, str]
    prefix: str
    ledger: str
    files: dict
    # the older states `_commit` also writes: (n, upto, prefix, the state's zlib json), and the
    # events each file held (the list and its count) to tell which files each of them closes
    ckpts: tuple = ()
    evs: dict = field(default_factory=dict)


def _dir(vault) -> Path:
    return cachedir.at(vault.root, ".keepfold/folds")


def _h8(b: bytes) -> str:
    return hashlib.blake2b(b, digest_size=8).hexdigest()


def slots(vault, name: str) -> list[Path]:
    """The slot files of fold `name`: latest first, then the month slots, newest first."""
    d = _dir(vault)
    try:
        found = [
            p for p in d.iterdir() if p.name.startswith(name + "-") and p.name.endswith(".json.z")
        ]
    except OSError:
        return []
    latest = d / f"{name}-latest.json.z"
    return ([latest] if latest in found else []) + sorted(
        (p for p in found if p != latest), key=lambda p: p.name, reverse=True
    )


def _ledger_now(vault) -> str:
    return events._ledger_hex(events._ledger(events.EventLog(vault)._files(tombstone.SESSION)))


def _manifest(view, vault) -> tuple[dict, dict] | None:
    """The event files `view` was built from, as the parse saw them, and the events of each; None
    when any file moved on since (another thread's append, an unterminated last line) or the view
    had conflict copies: a state is then not written, the next call tries again."""
    recs = getattr(view, "_files", None)
    if recs is None:
        return None
    base, out, evs = str(Path(vault.root) / "events"), {}, {}
    with events._PARSE_LOCK:
        for path, (p, n, last) in recs.items():
            if (
                p is None
                or p.key is None
                or len(p.view) != n
                or p.key[2] != p.length
                or (n and p.view[n - 1]["id"] != last)
            ):
                return None
            rel = os.path.relpath(path, base).replace(os.sep, "/")
            out[rel] = [p.length, p.key[1], _h8(p.tail)]
            evs[rel] = (p.view, n)
    return out, evs


def _snapshot(view, vault, ckpts=()) -> _Snap | None:
    """What a slot of the state at `view.n` records; `ckpts` (the state's in-memory checkpoints)
    are written with it as checkpoint slots."""
    if view.n == 0 or (got := _manifest(view, vault)) is None:
        return None
    last = view.events[view.n - 1]
    older = tuple(
        (n, _key(view.events[n - 1]), prefix, blob)
        for n, prefix, blob in ckpts
        if blob is not None and 0 < n < view.n
    )
    return _Snap(
        view.n, (last["ts"], last["id"]), view.digest(), view.ledger, got[0], older, got[1]
    )


def _encode(spec: Spec, snap: _Snap, code: str, inputs: str, body: bytes, *, closed=None) -> bytes:
    head = {
        "fmt": FMT,
        "fold": spec.name,
        "code": code,
        "ledger": snap.ledger,
        "inputs": inputs,
        "n": snap.n,
        "upto": list(snap.upto),
        "prefix": snap.prefix,
        "files": snap.files,
        "sum": hashlib.blake2b(body, digest_size=16).hexdigest(),
        "written": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if closed is not None:
        head["closed"] = closed
    return zlib.compress(json.dumps(head, separators=(",", ":")).encode() + b"\n" + body, ZLEVEL)


def _unpack(raw: bytes) -> tuple[dict, bytes]:
    d = zlib.decompressobj()
    try:
        out = d.decompress(raw, MAX_RAW + 1)
    except zlib.error:
        raise _Bad("zlib") from None
    if len(out) > MAX_RAW or d.unconsumed_tail:
        raise _Bad("size")
    if not d.eof:
        raise _Bad("torn")
    head, nl, body = out.partition(b"\n")
    if not nl:
        raise _Bad("shape")
    try:
        h = json.loads(head)
    except ValueError, RecursionError:
        raise _Bad("json") from None
    if not isinstance(h, dict):
        raise _Bad("shape")
    return h, body


def _header(raw: bytes) -> dict:
    """A slot's header alone, unchecked: the stream is inflated a chunk at a time up to the first
    newline, so a slot that fails a check costs the header and never the body. Raises _Bad."""
    d, buf, more = zlib.decompressobj(), b"", raw
    try:
        while NL not in buf:
            chunk = d.decompress(more, HEAD_CHUNK)
            buf, more = buf + chunk, d.unconsumed_tail
            if NL not in buf and (len(chunk) < HEAD_CHUNK or len(buf) > HEAD_MAX):
                raise _Bad("shape")
        h = json.loads(buf.partition(NL)[0])
    except zlib.error:
        raise _Bad("zlib") from None
    except ValueError, RecursionError:
        raise _Bad("json") from None
    if not isinstance(h, dict):
        raise _Bad("shape")
    return h


def _peek(raw: bytes) -> dict | None:
    """`_header`, None for a file that has none."""
    try:
        return _header(raw)
    except _Bad:
        return None


def _pair(v) -> bool:
    return isinstance(v, list) and len(v) == 2 and all(isinstance(x, str) for x in v)


def _check(h: dict, spec: Spec, code: str, ledger: str, inputs: str) -> None:
    if h.get("fmt") != FMT or h.get("fold") != spec.name:
        raise _Bad("fmt")
    if h.get("code") != code:
        raise _Bad("code")
    if h.get("ledger") != ledger:
        raise _Bad("ledger")
    if h.get("inputs") != inputs:
        raise _Bad("inputs")
    files, closed = h.get("files"), h.get("closed", [])
    if not isinstance(closed, list) or not all(isinstance(c, str) for c in closed):
        raise _Bad("shape")
    if (
        type(h.get("n")) is not int
        or h["n"] < 1
        or not _pair(h.get("upto"))
        or not isinstance(h.get("prefix"), str)
        or not isinstance(h.get("sum"), str)
        or not isinstance(files, dict)
        or not all(
            isinstance(k, str)
            and isinstance(v, list)
            and len(v) == 3
            and type(v[0]) is int
            and type(v[1]) is int
            and isinstance(v[2], str)
            for k, v in files.items()
        )
    ):
        raise _Bad("shape")


def _open(path: Path, spec: Spec, code: str, ledger: str, inputs: str):
    """(header, raw bytes) of a slot file whose header passes every check, the body not yet
    inflated; raises _Bad. None: the file is gone or cannot be read (not a bad file)."""
    try:
        if path.stat().st_size > MAX_FILE:
            raise _Bad("size")
        raw = path.read_bytes()
    except OSError:
        return None
    h = _header(raw)
    _check(h, spec, code, ledger, inputs)
    return h, raw


def _state(raw: bytes) -> dict:
    """The state of a slot file (`_open` passed it): inflated under the size cap, its sum
    checked; raises _Bad."""
    h, body = _unpack(raw)
    if hashlib.blake2b(body, digest_size=16).hexdigest() != h.get("sum"):
        raise _Bad("sum")
    try:
        state = json.loads(body)
    except ValueError, RecursionError:
        raise _Bad("json") from None
    if not isinstance(state, dict):
        raise _Bad("state")
    return state


def _load_raw(path: Path, spec: Spec, code: str, ledger: str, inputs: str):
    """(header, state dict) of a slot file that passes every check; raises _Bad. None: the file
    is gone or cannot be read (not a bad file)."""
    got = _open(path, spec, code, ledger, inputs)
    return None if got is None else (got[0], _state(got[1]))


def _drop(path: Path, why: str) -> None:
    log.warning("foldcache: dropped %s (%s)", path.name, why)
    try:  # noqa: SIM105  # hot loop
        path.unlink()
    except OSError:
        pass


def _read(path: Path, spec: Spec, code: str, ledger: str, inputs: str):
    """`_open`, with a bad file deleted."""
    try:
        return _open(path, spec, code, ledger, inputs)
    except _Bad as e:
        _drop(path, str(e))
        return None


def _body(path: Path, impl, raw: bytes):
    """The loaded state of a slot file that passed `_open` and the caller's checks: only now is
    the body inflated. None (and the file deleted) when it is bad."""
    try:
        state = _state(raw)
    except _Bad as e:
        _drop(path, str(e))
        return None
    return _loaded(impl, path, state)


def _loaded(impl, path: Path, state: dict):
    try:
        return impl.load(state)
    except Exception:  # noqa: BLE001  (a state that does not load is a bad file)
        _drop(path, "load")
        return None


def _from_disk(view, spec, impl, slot, ctx, vault):
    """The state at view.n from the newest disk slot that matches this view (code, ledger,
    inputs, the id chain at its n) and whose tail it can take; None when none does."""
    if not hasattr(impl, "disk_inputs"):
        return None
    code, inputs = code_hash(spec.modules), impl.disk_inputs(ctx)
    for path in slots(vault, spec.name):
        got = _read(path, spec, code, view.ledger, inputs)
        if got is None:
            continue
        h, raw = got
        n = h["n"]
        if n > view.n or view.digest(n) != h["prefix"]:
            continue
        if not impl.cold_ok([e for e in view.events[n:] if events.kind_key(e) in spec.kinds]):
            continue
        if (s := _body(path, impl, raw)) is None:
            continue
        slot.ckpts = [(n, h["prefix"], None)]  # no dump of a state the disk already holds
        if _advance(view, spec, impl, slot, s, n, True):
            slot.wrote_key, slot.wrote_n = (h["prefix"], view.ledger), n
            return s
    return None


# -- a new process, no view: the slot plus the event files' tails --


def _parse_tail(path: str, data: bytes, quiet: bool = False) -> list[dict]:
    """The events of `data`, bytes of a file from a line start: the terminated lines, and a valid
    last line without its newline (as the view reads it)."""
    end = data.rfind(b"\n") + 1
    out = events._parse_lines(Path(path), data[:end], quiet=quiet)
    if data[end:].strip():
        out += events._parse_lines(Path(path), data[end:], quiet=True)
    return out


def _key(e: dict) -> tuple[str, str]:
    return e["ts"], e["id"]


def _tail(vault, h: dict) -> tuple[list[dict], list[dict]] | None:
    """(the events written since the slot `h` was made, the events of its files that sort after
    its state), each sorted, read from the event files' manifest offsets; None when the files
    changed in any other way (a file gone, shrunk or rewritten at its end, a conflict copy, a new
    event at or before the state's last) or cannot be read: the slot is then not usable. The
    second list is empty for a slot with no `closed` list (the latest holds all its files); for
    a checkpoint slot it is the events of the files not closed that come after the state."""
    man, upto = h["files"], tuple(h["upto"])
    closed = set(h["closed"]) if "closed" in h else None
    base = Path(vault.root) / "events"
    seen, out, gap = set(), [], []
    months = sorted(
        m.path for y in events._scan(base) if y.is_dir() for m in events._scan(y.path) if m.is_dir()
    )
    try:
        for i, month in enumerate(months):
            hot = i >= len(months) - 2  # the newest two months are statted afresh, as _files does
            for f in events._scan(month):
                if not f.name.endswith(".jsonl"):
                    continue
                got = _file_tail(f, base, hot, man, seen, closed=closed, upto=upto)
                if got is None:
                    return None
                out += got[0]
                gap += got[1]
    except OSError:
        return None
    if seen != man.keys():
        return None
    if any(_key(e) <= upto for e in out):
        return None  # a late older event: it sorts inside what the state folded
    out.sort(key=_key)
    gap.sort(key=_key)
    return out, gap


def _file_tail(
    f, base: Path, hot: bool, man: dict, seen: set, *, closed: set | None, upto: tuple
) -> tuple[list[dict], list[dict]] | None:
    """(the events of one event file since the manifest `man` saw it (all of a new file; none when
    unchanged), and for a checkpoint slot's file not in `closed` its old part's events that sort
    after `upto`), marking it in `seen`; None when the file changed in a way a tail cannot take."""
    rel = os.path.relpath(f.path, base).replace(os.sep, "/")
    st = os.stat(f.path) if hot else f.stat()
    m = man.get(rel)
    if m is None:
        if not events.SESSION_RE.fullmatch(os.path.splitext(f.name)[0]):
            return None  # a sync tool's conflict copy: merged by id, not by tail
        with open(f.path, "rb") as fh:
            return _parse_tail(f.path, fh.read()), []
    seen.add(rel)
    length, mtime, th = m
    whole = closed is not None and rel not in closed
    if st.st_size == length and st.st_mtime_ns == mtime and not whole:
        return [], []
    if st.st_size < length:
        return None
    start = 0 if whole else max(0, length - 64)
    with open(f.path, "rb") as fh:
        fh.seek(start)
        data = fh.read()
    cut = length - start
    if len(data) < cut or _h8(data[max(0, cut - 64) : cut]) != th:
        return None
    # the old part of a file the checkpoint did not close: only what sorts after the state is news
    gap = [e for e in _parse_tail(f.path, data[:cut], True) if _key(e) > upto] if whole else []
    return _parse_tail(f.path, data[cut:]), gap


def cold(vault, spec: Spec, ctx, today: str | None = None):
    """The fold's result from a disk slot and the event files' tails, without building the view
    (a million-event log takes tens of seconds to parse); None when no slot is usable or this
    process already holds the state warm. `ctx` needs no view. The first full view this process
    builds checks the slot's id chain again (`_from_disk`)."""
    impl = _IMPLS.get(spec.name)
    if not enabled() or impl is None or not hasattr(impl, "disk_inputs"):
        return None
    with _lock:
        if (held := _C.get(spec.name)) is not None and held.state is not None:
            return None
    if not (found := slots(vault, spec.name)):
        return None
    tomb = events._ledger(events.EventLog(vault)._files(tombstone.SESSION))
    ledger, code, inputs = events._ledger_hex(tomb), code_hash(spec.modules), impl.disk_inputs(ctx)
    for path in found:
        got = _read(path, spec, code, ledger, inputs)
        if got is None:
            continue
        h, raw = got
        got = _tail(vault, h)
        if got is None:
            continue
        tail, gap = (
            [
                e
                for e in ([tomb.event(e) for e in evs] if tomb else evs)
                if events.kind_key(e) in spec.kinds
            ]
            for evs in got
        )
        # `cold_ok` reads the new events only: what a checkpoint's gap holds was in the log
        # (voids and regrades included) when its state was made
        if not impl.cold_ok(tail) or (s := _body(path, impl, raw)) is None:
            continue  # a miss costs the header, the tail and this check: never the body
        for e in sorted(gap + tail, key=_key) if gap else tail:
            if impl.back_ref(s, e):
                break
            impl.feed(s, e)
        else:
            return impl.finish(s, ctx, today)
    return None


# -- writing --


def _dirty(slot: _Slot) -> bool:
    return (
        slot.vault is not None
        and slot.snap is not None
        and (slot.snap.prefix, slot.snap.ledger) != slot.wrote_key
    )


def _note(view, spec, impl, slot, ctx, vault) -> None:
    """After the state advanced: record what a slot of it would hold, and write it when the
    policy says so (a tail of TAIL_MIN events or more, at most one write per WRITE_GAP_S), else
    leave it to the idle timer and `flush`. Never raises: a cache must not fail a call."""
    try:
        if not hasattr(impl, "disk_inputs"):
            return
        slot.vault, slot.disk_in = vault, impl.disk_inputs(ctx)
        slot.snap = _snapshot(view, vault, slot.ckpts)
        if not _dirty(slot):
            return
        if (
            slot.snap.n - slot.wrote_n >= TAIL_MIN
            and time.monotonic() - slot.wrote_at >= WRITE_GAP_S
        ):
            _write(spec, impl, slot, sync=False)
        else:
            _arm()
    except Exception as e:  # noqa: BLE001
        _warn_write(e)


def _warn_write(e: Exception) -> None:
    global _WARNED_WRITE
    if not _WARNED_WRITE:
        _WARNED_WRITE = True
        log.warning(
            "foldcache: a slot could not be written (%s); folds run in memory", type(e).__name__
        )


def _write(spec, impl, slot, sync: bool) -> None:
    """Dump the state now (the caller holds `_lock`: later calls change it), then compress and
    write on a thread, or here when `sync`."""
    global _WRITER
    if not sync and _WRITER is not None and _WRITER.is_alive():
        return
    slot.wrote_at = time.monotonic()
    job = (spec, slot.snap, slot.vault, slot.code, slot.disk_in, impl.dump(slot.state), slot)
    if sync:
        _commit(*job)
    else:
        _WRITER = threading.Thread(target=_commit, args=job, daemon=True, name="keepfold-folds")
        _WRITER.start()


def _commit(spec, snap, vault, code, inputs, state, slot) -> None:
    try:
        body = json.dumps(state, separators=(",", ":")).encode()
        blob = _encode(spec, snap, code, inputs, body)
        with _WRITE:
            d = _dir(vault)
            d.mkdir(parents=True, exist_ok=True)
            latest = d / f"{spec.name}-latest.json.z"
            _rotate(d, spec.name, latest, snap, code)

            def guard() -> bool:
                return _ledger_now(vault) == snap.ledger

            done = atomic.replace(latest, blob, fsync=False, guard=guard)
            _write_ckpts(spec, snap, d, (code, inputs), state, guard=guard)
            if _ledger_now(vault) != snap.ledger:
                # a forget in another process landed after the guard (its own `drop` ran before
                # our replace, or before the month copy of `_rotate`): what we left holds text it
                # forgot, so the folder goes now
                _purge(d)
            elif done:
                slot.wrote_key, slot.wrote_n = (snap.prefix, snap.ledger), snap.n
                _prune(d, spec.name)
    except Exception as e:  # noqa: BLE001
        _warn_write(e)


def _write_ckpts(spec, snap: _Snap, d: Path, stamp: tuple, state: dict, *, guard) -> None:
    """The state's older checkpoints as slots (`<fold>-c<n>`), each only once: one that is on
    disk for this log, code and ledger stays as it is, and its manifest with it (the files it
    does not close are read whole, and what was appended since is its tail). A fold's `carry`
    gives each the newer state's memo, so what a late event did not touch is not folded again."""
    impl, (code, inputs) = _IMPLS[spec.name], stamp
    top = None  # the newest ts each file holds, made when a checkpoint is written
    for n, upto, prefix, blob in snap.ckpts:
        path = d / f"{spec.name}-c{n:09d}.json.z"
        try:
            h = _header(path.read_bytes())
        except OSError, _Bad:
            h = {}
        if (h.get("prefix"), h.get("code"), h.get("ledger")) == (prefix, code, snap.ledger):
            continue
        if top is None:
            top = {
                rel: max((e["ts"] for e in islice(evs, k)), default="")
                for rel, (evs, k) in snap.evs.items()
            }
        head = _Snap(n, upto, prefix, snap.ledger, snap.files)
        closed = sorted(rel for rel, t in top.items() if t < upto[0])
        body = zlib.decompress(blob)
        if hasattr(impl, "carry"):
            body = json.dumps(impl.carry(json.loads(body), state), separators=(",", ":")).encode()
        atomic.replace(
            path, _encode(spec, head, code, inputs, body, closed=closed), fsync=False, guard=guard
        )


def _rotate(d: Path, name: str, latest: Path, snap: _Snap, code: str) -> None:
    """The old `latest`, when this write starts a later month, becomes its month's slot: the
    state a late event in this month can still restart from, at the cost of a file copy."""
    try:
        old = latest.read_bytes()
    except OSError:
        return
    h = _peek(old)
    if not h or h.get("code") != code or h.get("ledger") != snap.ledger or not _pair(h.get("upto")):
        return
    month = h["upto"][0][:7]
    if len(month) == 7 and month < snap.upto[0][:7] and month[:4].isdigit() and month[5:].isdigit():
        atomic.replace(d / f"{name}-{month}.json.z", old, fsync=False)


def _prune(d: Path, name: str) -> None:
    months = sorted(
        (p for p in d.glob(f"{name}-????-??.json.z")), key=lambda p: p.name, reverse=True
    )
    ckpts = sorted(d.glob(f"{name}-c?????????.json.z"), key=lambda p: p.name, reverse=True)
    for p in [*months[MONTHS:], *ckpts[CKPT_FILES:]]:
        try:  # noqa: SIM105  # hot loop
            p.unlink()
        except OSError:
            pass


def _arm() -> None:
    global _TIMER
    if _TIMER is not None and _TIMER.is_alive():
        return
    _TIMER = threading.Timer(IDLE_S, _tick)
    _TIMER.daemon = True
    _TIMER.start()


def _tick() -> None:
    """The idle timer: write each dirty state that nothing has called for IDLE_S; look again
    later at one that was called more recently."""
    global _TIMER
    again = False
    with _lock:
        _TIMER = None
        now = time.monotonic()
        for name, slot in list(_C.items()):
            if not _dirty(slot) or name not in _SPECS:
                continue
            if now - slot.touched >= IDLE_S:
                try:
                    _write(_SPECS[name], _IMPLS[name], slot, sync=True)
                except Exception as e:  # noqa: BLE001
                    _warn_write(e)
            else:
                again = True
    if again:
        _arm()


def flush() -> int:
    """Write every dirty state now (the brain's shutdown); the count written. Waits for a
    write that is running."""
    n = 0
    with _lock:
        for name, slot in list(_C.items()):
            if _dirty(slot) and name in _SPECS:
                try:
                    _write(_SPECS[name], _IMPLS[name], slot, sync=True)
                    n += 1
                except Exception as e:  # noqa: BLE001
                    _warn_write(e)
    if (w := _WRITER) is not None:
        w.join()
    return n


def _purge(d: Path) -> int:
    """Every file of the slot folder deleted (a temp file too); the caller holds `_WRITE`."""
    n = 0
    try:
        for p in d.iterdir():
            try:
                p.unlink()
                n += 1
            except OSError:
                pass
    except OSError:
        pass
    return n


def drop(vault) -> int:
    """A forget: every slot file of the vault deleted (a slot holds question and concept text,
    and is a cache, so it is not scrubbed), and the warm state dropped. The number of files. A
    write of another process that lands after this finds the ledger changed and deletes its own
    file (`_commit`)."""
    clear()
    with _WRITE:
        return _purge(_dir(vault))


def audit(vault, spec: Spec, ctx, today: str | None = None, limit: int = 200_000):
    """For `keepfold doctor`, read-only: (file, verdict, detail) per slot of the fold. Verdicts:
    ok (resumed from it, the result equals a full fold's), stale (not for this log, code or
    inputs: it is dropped at the next use), corrupt, differs (the resumed result is not the
    full fold's: a bug) and skipped (the log is over `limit` events: no full fold here)."""
    impl = _IMPLS[spec.name]
    view = ctx.view
    code, inputs = code_hash(spec.modules), impl.disk_inputs(ctx)
    out = []
    for path in slots(vault, spec.name):
        try:
            got = _load_raw(path, spec, code, view.ledger, inputs)
        except _Bad as e:
            out.append(
                (
                    path.name,
                    "stale" if str(e) in ("code", "ledger", "inputs") else "corrupt",
                    str(e),
                )
            )
            continue
        if got is None:
            continue
        h, state = got
        n = h["n"]
        tail = (
            [e for e in view.events[n:] if events.kind_key(e) in spec.kinds]
            if n <= view.n
            else None
        )
        if tail is None or view.digest(n) != h["prefix"] or not impl.cold_ok(tail):
            out.append((path.name, "stale", "log"))
        elif view.n > limit:
            out.append((path.name, "skipped", f"{view.n} events"))
        else:
            try:
                s = impl.load(state)
                ok = _advance(view, spec, impl, _Slot("", ""), s, n, True)
            except Exception:  # noqa: BLE001
                out.append((path.name, "corrupt", "load"))
                continue
            want = impl.finish(_full(view, spec, impl, _Slot("", ""), ctx), ctx, today)
            same = ok and impl.finish(s, ctx, today) == want
            out.append((path.name, "ok" if same else "differs", ""))
    return out
