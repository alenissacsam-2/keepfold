"""Append-only evidence log: events/YYYY/MM/<session>.jsonl (docs/tools.md "Event").

Server-stamped fields never come from `fields`; reads skip torn or invalid lines. Every read
honours the redaction ledger (keepfold.tombstone, the `redact` events): text a forget took is
served as "[forgotten]", also in events another device or a backup brought in before the forget.
"""

from __future__ import annotations

import bisect
import errno
import hashlib
import heapq
import itertools
import json
import logging
import math
import os
import re
import threading
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path

from keepfold import eventclock, seams, tombstone
from keepfold.atomic import sync_dir
from keepfold.vault import (
    ID_RE,
    MAX_EVENT_BYTES,
    Vault,
    VaultError,
    check_day,
    disk_full,
    invalid,
    is_private,
    scan_secrets,
)

log = logging.getLogger(__name__)

SOURCES = {"tutor", "self", "external", "imported", "run", "safety_net", "night"}
KINDS = {
    "ask",
    "grade",
    "log",
    "taught",
    "void",
    "remap",
    "resume",
    "close",
    "open",
    "change",
    "redact",
}  # redact: the forget ledger (keepfold.tombstone), never a client's
MODES = {
    "home",
    "learn",
    "short",
    "review",
    "log",
    "about",
    "week",
    "ambient",
    "capture",
    "reflect",
    "project",
    "save",
    "history",
    "sweep",
    "mock",
    "tidy",  # tidy: the app's sweep of about-me lines (Keepfold.tidy), never a study mode
    "harvest",
}  # harvest: facts from imported chats saved as guesses (fact_harvest)
STUDY_MODES = frozenset(
    {"home", "learn", "short", "review", "log", "reflect", "sweep"}
)  # not ambient

_ID = ID_RE.pattern[1:-1]
OBJECT_RE = re.compile(
    rf"^(concept|problem|assessment|application|mistake|inbox|area|domain):{_ID}$"
)
SESSION_RE = re.compile(r"^(s_[0-9A-HJKMNP-TV-Z]{26}|cli|import|redact)$")

SERVER_FIELDS = {
    "id",
    "key",
    "ts",
    "day",
    "session",
    "kind",
    "mode",
    "source",
    "predicted_p",
    "grader",
    "schema",
}
TEXT_LIMIT = 2000
TEXT_LIMITS = {
    "question": TEXT_LIMIT,
    "answer_key": TEXT_LIMIT,
    "learner_answer": TEXT_LIMIT,
    "ref": 300,
    "summary": 600,
}
FIELD_ENUMS = {
    "item_type": {"recall", "application", "transfer"},
    "verdict": {"correct", "partial", "wrong"},
    "model_verdict": {"correct", "partial", "wrong"},
}
INT_RANGES = {"confidence": (1, 4), "hints": (0, 3)}
ID_LISTS = {"mistakes", "targets_mistakes"}
CLIENT_FIELDS = (
    set(TEXT_LIMITS)
    | set(FIELD_ENUMS)
    | set(INT_RANGES)
    | ID_LISTS
    | {"object", "problem", "also", "payload"}
)
DAY_ROLLOVER = timedelta(hours=4)


def local_day(ts_utc: datetime, tz: tzinfo | None = None) -> str:
    """Local date of `ts_utc`, rolling over at 04:00. `tz` defaults to the system zone."""
    if ts_utc.tzinfo is None:
        ts_utc = ts_utc.replace(tzinfo=UTC)
    return (ts_utc.astimezone(tz) - DAY_ROLLOVER).date().isoformat()


def parse_ts(ts: str) -> datetime:
    """An event's `ts` (UTC, whole seconds) as an aware datetime."""
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


_BIG_O = re.compile(r"o\(([^)]*)\)")


def norm_answer(s: str) -> str:
    """Lowercase, no backticks or `$`, collapsed whitespace, Big-O spaces removed: the
    server's answer_key match."""
    s = " ".join(s.lower().replace("`", "").replace("$", "").split())
    return _BIG_O.sub(lambda m: "o(" + re.sub(r"\s+", "", m.group(1)) + ")", s)


def live(events) -> list[dict]:
    """The non-void events whose id no void references."""
    evs = list(events)
    voided = {e.get("ref") for e in evs if e.get("kind") == "void"}
    return [e for e in evs if e.get("kind") != "void" and e.get("id") not in voided]


def _strings(value) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(k)
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


def _check_text(name: str, value, limit: int) -> None:
    if not isinstance(value, str):
        raise invalid(f"{name} must be a string.")
    if len(value) > limit:
        raise invalid(f"{name} is {len(value)} characters; keep it to {limit} or fewer.")


def _what(event: dict) -> tuple:
    """What an event records, for telling a retry from a different call with the same key."""
    payload = event.get("payload")
    return (
        event.get("kind"),
        event.get("object"),
        payload.get("kind") if isinstance(payload, dict) else None,
    )


def _check_fields(fields: dict) -> None:
    if not isinstance(fields, dict):
        raise invalid("fields must be an object.")
    for name, value in fields.items():
        if name in SERVER_FIELDS:
            raise invalid(f"'{name}' is filled by the server; leave it out.")
        if name not in CLIENT_FIELDS:
            raise invalid(
                f"Unknown event field '{name}'; allowed: {', '.join(sorted(CLIENT_FIELDS))}."
            )
        if name in TEXT_LIMITS:
            _check_text(name, value, TEXT_LIMITS[name])
        elif name in FIELD_ENUMS:
            if not isinstance(value, str) or value not in FIELD_ENUMS[name]:
                raise invalid(f"{name} must be one of {', '.join(sorted(FIELD_ENUMS[name]))}.")
        elif name in INT_RANGES:
            lo, hi = INT_RANGES[name]
            if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
                raise invalid(f"{name} must be a whole number from {lo} to {hi}.")
        elif name in ("object", "problem"):
            if not isinstance(value, str) or not OBJECT_RE.fullmatch(value):
                raise invalid(f"{name} must look like concept:<id>, problem:<id> or inbox:<slug>.")
        elif name == "also":
            if not isinstance(value, list) or not all(
                isinstance(v, str) and OBJECT_RE.fullmatch(v) for v in value
            ):
                raise invalid('also must be a list like ["concept:<id>"].')
        elif name in ID_LISTS:
            if not isinstance(value, list) or not all(
                isinstance(v, str) and ID_RE.fullmatch(v) for v in value
            ):
                raise invalid(f"{name} must be a list of mistake ids.")
        elif name == "payload":
            if not isinstance(value, dict):
                raise invalid("payload must be an object.")
            try:  # NaN or Infinity would write a line that is not JSON
                json.dumps(value, allow_nan=False)
            except ValueError, TypeError:
                raise invalid("payload values must be plain JSON (no NaN or Infinity).") from None
            for s in _strings(value):
                _check_text("A payload value", s, TEXT_LIMIT)


_TAIL = 64  # bytes before the parsed end that must still match for an incremental read


class _Parsed:
    """One event file's parse, in-process only. `events` come from the newline-terminated
    bytes [0, length) (`lines` lines), whose last _TAIL bytes are `tail`; `view` adds a valid
    unterminated last line, if any. `key` is the (st_ino, mtime_ns, size) it was read at;
    `listed`, what the folder listing last showed for it when `key` was checked."""

    key: tuple[int, int, int] | None  # None only while a new file's first lines are read
    __slots__ = ("key", "events", "length", "lines", "tail", "view", "listed")

    def __init__(self):
        self.key, self.events, self.length, self.lines, self.tail = None, [], 0, 0, b""
        self.view, self.listed = self.events, None


# The log is append-only, so a file that only grew (same inode, its old tail unchanged) is
# read from where the last parse ended; anything else (undo's os.replace, a truncation, a
# same-size rewrite) is parsed again whole. Bad lines are logged once, when first parsed.
_PARSED: dict[str, _Parsed] = {}  # by path as os.scandir spells it
# events folder -> (signature, every event each id once, sorted by (ts, id)): the merged view
# iter_events() copies while no file changed. Shared: never mutate it. `_BUILDS` holds the View
# whose `events` that list is; a `_VIEWS` entry without its View (a test cleared it) starts over.
_VIEWS: dict[str, tuple[tuple, list[dict]]] = {}
_BUILDS: dict[str, View] = {}
_VIEW_LOCK = threading.RLock()  # one view build at a time: each builds on the one before
_UIDS = itertools.count(1)
# Windows' folder listing lags a file while another program holds it open for appending without
# a flush to disk (measured on NTFS: stale size and mtime until it closes or fsyncs; Keepfold's
# own writes fsync and close, so they show at once). So the newest two months' files are statted
# again at least every RESTAT_S per events folder (the last check's time.monotonic() in _CHECKED).
RESTAT_S = 2.0
_CHECKED: dict[str, float] = {}
_PARSE_LOCK = threading.Lock()  # app and MCP threads would otherwise extend one _Parsed twice
# per process, not per EventLog: the app server builds one EventLog per request
_LAST_ID: int = 0
_ID_LOCK = threading.Lock()


def appended() -> int:
    """A number that moves with every event this process appends (any log): a cheap cue that
    a kept fold of the log is out of date (`planner.current_states(keep=...)`)."""
    return _LAST_ID


def _stat_key(st: os.stat_result) -> tuple[int, int, int]:
    return st.st_ino, st.st_mtime_ns, st.st_size


def _renamed(ev: dict) -> dict:
    """Events written before the rename (Cortex 0.6.1 and older) stay as written on disk; every
    fold and filter reads them here under the new names: the app's own client `cortex-app` (a
    grade's grader.client, an open's payload.client) and a keyed change's tool `cortex_*`."""
    for d, k in ((ev.get("grader"), "client"), (ev.get("payload"), "client")):
        if isinstance(d, dict) and d.get(k) == "cortex-app":
            d[k] = "keepfold-app"
    p = ev.get("payload")
    if isinstance(p, dict) and isinstance(t := p.get("tool"), str) and t.startswith("cortex_"):
        p["tool"] = "keepfold_" + t.removeprefix("cortex_")
    return ev


def _parse_lines(path: Path, data: bytes, first: int = 0, quiet: bool = False) -> list[dict]:
    out = []
    for n, line in enumerate(data.split(b"\n"), first + 1):
        if not line.strip():
            continue
        try:
            ev = json.loads(line.decode("utf-8"))
            if not (
                isinstance(ev, dict)
                and isinstance(ev.get("ts"), str)
                and isinstance(ev.get("id"), str)
            ):
                raise ValueError("not an event object")
        except ValueError as e:  # JSON and Unicode errors subclass ValueError
            if not quiet:
                log.warning("skipping %s line %d: %s", path, n, e)
            continue
        out.append(_renamed(ev))
    return out


def _parse_file(path: Path, key: tuple[int, int, int], hit: _Parsed | None) -> _Parsed:
    """`path` parsed at `key`: only the bytes past `hit` when the file just grew."""
    with open(path, "rb") as f:
        if hit is not None and hit.key is not None and hit.key[0] == key[0] and key[2] > hit.key[2]:
            f.seek(hit.length - len(hit.tail))
            data = f.read()
            if data.startswith(hit.tail):
                return _extend(path, key, hit, data, len(hit.tail))
        f.seek(0)
        return _extend(path, key, _Parsed(), f.read(), 0)


def _extend(path: Path, key, p: _Parsed, data: bytes, skip: int) -> _Parsed:
    """Add to `p` the lines of `data[skip:]`, which starts at file offset p.length; `data[:skip]`
    is p.tail. An unterminated last line goes only to `view`, silently: it may be mid-write, and
    it is parsed (and logged if bad) once a newline completes it."""
    end = max(data.rfind(b"\n") + 1, skip)
    if end > skip:
        done = data[skip:end]
        p.events.extend(_parse_lines(path, done, p.lines))
        p.lines += done.count(b"\n")
        p.length += end - skip
        p.tail = data[max(0, end - _TAIL) : end]
    rest = data[end:]
    pending = _parse_lines(path, rest, p.lines, quiet=True) if rest.strip() else []
    p.view = p.events + pending if pending else p.events
    p.key = key
    return p


_WARNED: set[str] = set()  # conflict copies already warned about: once per file
# event file -> (tombstone, {id(event): (event, its redaction)}): each event is redacted once
# per ledger in a process, not on every read
_RED: dict[str, tuple[tombstone.Tombstone, dict[int, tuple[dict, dict]]]] = {}
_LOCKED: set[frozenset] = set()  # missing key ids already warned about
# an event file unchanged this long that holds nothing forgotten is recorded so (tombstone.clean)
# and not read for it again; a busy one (today's appends) is checked in each process
STABLE_S = 600


def _ledger(files) -> tombstone.Tombstone:
    """The tombstone of the ledger events in `files` (the redact*.jsonl ones), under this
    device's keys."""
    t = tombstone.of(
        ev
        for path, _, view in files
        if os.path.basename(path).startswith(tombstone.SESSION)
        for ev in view
    )
    if t.missing and t.missing not in _LOCKED:
        _LOCKED.add(t.missing)
        log.warning(
            "this device lacks the redaction key %s, so events another device brought "
            "in are served unchecked",
            ", ".join(sorted(t.missing)),
        )
    return t


def _redacted(path: str, evs: list[dict], tomb: tombstone.Tombstone) -> list[dict]:
    """`evs` (file `path`'s) as `tomb` redacts them: an event redacted for an earlier view under
    the same ledger is reused (the memo holds it, so its id() is not reused meanwhile)."""
    old, memo = _RED.get(path, (None, {}))
    if old is not tomb:
        memo = {}
    new, out = {}, []
    for ev in evs:
        hit = memo.get(id(ev))
        if hit is None or hit[0] is not ev:
            hit = (ev, tomb.event(ev))
        new[id(ev)] = hit
        out.append(hit[1])
    _RED[path] = (tomb, new)
    return out


def _unforgotten(root: Path, files, tomb: tombstone.Tombstone, settled: bool = False) -> list:
    """`files` with each view as `tomb` redacts it, but the files this device found holding
    nothing forgotten under the same ledger before (`tombstone.clean`): they are not looked at.
    A file found clean and unchanged for STABLE_S joins that record, at once when `settled`
    (a forget's sweep has just made them so)."""
    known = tombstone.clean(root, tomb)
    out, rec, grew, old = [], {}, False, (time.time() - STABLE_S) * 1e9
    for path, key, view in files:
        if known.get(path) == list(key):
            rec[path] = list(key)
        else:
            red = _redacted(path, view, tomb)
            if (settled or key[1] < old) and red == view:
                rec[path], grew = list(key), True
            view = red
        out.append((path, key, view))
    if grew:  # files gone or changed leave the record
        tombstone.clean(root, tomb, rec)
    return out


def _merged(files: list[tuple[str, tuple, list[dict]]], session: str | None = None) -> list[dict]:
    """The events of `files`, each id once. A file not named <session>.jsonl is a sync tool's
    conflict copy (Syncthing, OneDrive, Dropbox: `keepfold doctor` names them): it adds only the
    ids the session files lack (the other device's appends) and, when `session` is given, only
    that session's events. An id held with other content keeps the session file's (a copy's,
    between copies, the first by path), with one warning per copy."""
    own = [
        SESSION_RE.fullmatch(os.path.splitext(os.path.basename(path))[0]) is not None
        for path, _, _ in files
    ]
    if all(own):  # no copies: nothing to merge
        return [ev for _, _, view in files for ev in view]
    seen: dict[str, dict] = {}
    out = []
    # session files first (a stable sort: path order within each)
    for mine, (path, _, view) in sorted(zip(own, files, strict=True), key=lambda f: not f[0]):
        for ev in view:
            if not mine and session is not None and ev.get("session") != session:
                continue
            first = seen.setdefault(ev["id"], ev)
            if first is ev:
                out.append(ev)
            elif first != ev and not mine and path not in _WARNED:
                _WARNED.add(path)
                log.warning(
                    "%s (a sync conflict copy) holds events that differ from another "
                    "file's with the same id; the session file's are kept",
                    path,
                )
    return out


def _scan(path) -> list[os.DirEntry]:
    try:
        with os.scandir(path) as it:
            return list(it)
    except OSError:  # missing (no events yet) or removed meanwhile: as glob, nothing there
        return []


# ---- the shared view ----------------------------------------------------------------------------

_STEP = 256  # the chained id digest is stored at every _STEP-th position
_H0 = bytes(16)
_MASK = (1 << 128) - 1
_HIST = 64  # change records a View keeps for stable() and changed_from()


def _blake(data: bytes) -> bytes:
    return hashlib.blake2b(data, digest_size=16).digest()


def kind_key(ev: dict) -> str:
    """The kind an event is counted under: `kind`, but `log:<payload.kind>` for a log event
    (`log:` alone without one)."""
    k = ev.get("kind")
    if k == "log":
        p = ev.get("payload")
        pk = p.get("kind") if isinstance(p, dict) else None
        return "log:" + (pk if isinstance(pk, str) else "")
    return k if isinstance(k, str) else ""


def _ev_key(ev: dict) -> tuple[str, str]:
    return ev["ts"], ev["id"]


@dataclass(frozen=True)
class Token:
    """A View as a fold saw it: what `View.stable` and `changed_from` compare a later view with.
    `uid` names the chain of views of one events folder in one process; a token from another
    process, or from before this process rebuilt from scratch, is stable for 0 events."""

    uid: int
    gen: int
    n: int
    ledger: str


class View:
    """An immutable snapshot of the merged, redacted log: every event once, by (ts, id). Shared
    between callers: never mutate `events` or the dicts in it (iter_events copies them).

    `gen` stays while the log only grows at its end and bumps on any other change (a late older
    event, a conflict copy, a rewritten or shrunk file, a ledger change). The chained digest
    covers the ids in order, so `digest(k)` equals a fresh recompute over `events[:k]`."""

    __slots__ = (
        "gen",
        "n",
        "events",
        "ledger",
        "_uid",
        "_hist",
        "_marks",
        "_head",
        "_pos",
        "_sum",
        "_files",
    )

    def __init__(self, events, gen, ledger, uid, hist, marks, head, pos, sums, files):
        self.events, self.n, self.gen, self.ledger = events, len(events), gen, ledger
        self._uid, self._hist, self._marks, self._head = uid, hist, marks, head
        self._pos, self._sum, self._files = pos, sums, files

    @property
    def token(self) -> Token:
        return Token(self._uid, self.gen, self.n, self.ledger)

    def digest(self, k: int | None = None) -> str:
        """Hex chained blake2b-128 over the ids of `events[:k]` (all by default): O(1) at `n`,
        else a recompute from the nearest stored mark, at most _STEP ids."""
        k = self.n if k is None else k
        if not 0 <= k <= self.n:
            raise ValueError(f"digest position {k} is outside 0..{self.n}")
        if k == self.n:
            return self._head.hex()
        j = k // _STEP
        h = self._marks[j]
        for ev in self.events[j * _STEP : k]:
            h = _blake(h + _blake(ev["id"].encode()))
        return h.hex()

    def pos(self, key: tuple[str, str]) -> int:
        """The first index whose (ts, id) is greater than `key`."""
        return bisect.bisect_right(self.events, key, key=_ev_key)

    def kinds(self, keys: Iterable[str]) -> str:
        """One digest of the events under those kind keys: changes when one of them is added,
        removed or reordered, not when only another kind's events are."""
        return _blake(
            "\n".join(f"{k}={self._sum.get(k, 0):032x}" for k in sorted(set(keys))).encode()
        ).hex()

    def of_kinds(self, keys: Iterable[str]) -> list[dict]:
        """The events under those kind keys, in view order (what a filter of `events` gives)."""
        lists = [self._pos[k] for k in set(keys) if k in self._pos]
        ev = self.events
        return [ev[i] for i in (lists[0] if len(lists) == 1 else heapq.merge(*lists))]

    def _since(self, token: Token) -> list[tuple] | None:
        """The change records after `token`, or None when this view cannot tell."""
        if token.uid != self._uid or token.gen > self.gen:
            return None
        if token.gen == self.gen:
            return []
        if not self._hist or self._hist[0][0] > token.gen + 1:
            return None
        return [h for h in self._hist if h[0] > token.gen]

    def stable(self, token: Token) -> int:
        """How many events from the start are the same events, in the same order, as in the
        view `token` came from: its n after a pure append, where the first change lies after a
        late event or a reorder, 0 after a ledger change or when unknown."""
        recs = self._since(token)
        if recs is None:
            return 0
        return min(token.n, self.n, *(lp for _, lp, _ in recs))

    def changed_from(self, token: Token) -> tuple[str, str] | None:
        """The smallest (ts, id) of a change inside the events `token`'s view held (a later
        one, past its end, is an append to it); ("", "") when unknown or after a ledger change;
        None when it only grew."""
        recs = self._since(token)
        if recs is None:
            return "", ""
        return min((key for _, lp, key in recs if lp < token.n), default=None)


def _index(events: list[dict], start: int, marks: list, head: bytes, pos: dict, sums: dict):
    """Add events[start:] to the digest marks, the per-kind position lists and kind sums, which
    the caller owns (copies of a former view's). The kind sum adds blake2b of each id, mod 2**128:
    it needs no order, as the order of a kind's events follows from which ids it holds."""
    for k in {kind_key(ev) for ev in events[start:]}:
        pos[k] = list(pos.get(k, ()))  # copy on write: a former view keeps its own lists
    for i in range(start, len(events)):
        ev = events[i]
        if i % _STEP == 0:
            marks.append(head)
        h = _blake(ev["id"].encode())
        head = _blake(head + h)
        k = kind_key(ev)
        pos[k].append(i)
        sums[k] = (sums.get(k, 0) + int.from_bytes(h, "big")) & _MASK
    return head


def _ledger_hex(tomb: tombstone.Tombstone) -> str:
    """Hex of the ledger and keys `tomb` holds (stable across processes); "" for no ledger."""
    if not tomb:
        return ""
    if (h := getattr(tomb, "_view_hex", None)) is None:
        h = _blake("\n".join([*sorted(tomb.entries), *sorted(tomb.ident[1])]).encode()).hex()
        vars(tomb)["_view_hex"] = h  # a cache on the ledger object; not declared on Tombstone
    return h


def _common(a: list[dict], b: list[dict]) -> int:
    """How many leading events `a` and `b` share (the same dict, or an equal one)."""
    i, n = 0, min(len(a), len(b))
    while i < n and (a[i] is b[i] or a[i] == b[i]):
        i += 1
    return i


def _grow(prev: View, files, tomb: tombstone.Tombstone):
    """(tail events, per-file records) when `files` only grew at their ends since `prev`, each
    parse extended in place (not read again); None otherwise. A record is (the _Parsed, events
    taken, the last one's id)."""
    tail, recs = [], {}
    for path, _, view in files:
        # n is read once: another thread's _files() may extend this parse in place meanwhile
        p, n = _PARSED.get(path), len(view)
        rec = prev._files.get(path)
        if p is None:
            return None
        if rec is None:
            tail += view[:n]
        elif rec[0] is not p or n < rec[1] or (rec[1] and view[rec[1] - 1]["id"] != rec[2]):
            return None
        else:
            tail += view[rec[1] : n]
        recs[path] = (p, n, view[n - 1]["id"] if n else "")
    if not prev._files.keys() <= recs.keys():
        return None
    return ([tomb.event(ev) for ev in tail] if tomb else tail), recs


class EventLog:
    def __init__(self, vault: Vault):
        self.vault = vault
        self._keys: dict[str, dict] = {}
        self._sig: dict[str, tuple] | None = None  # the file keys self._keys was built from

    # ---- reading ------------------------------------------------------------

    def _dir(self):
        return self.vault.root / "events"

    def iter_events(self, session: str | None = None) -> Iterator[dict]:
        """All events (or one session's), sorted by (ts, id). Bad lines are logged and skipped."""
        if session is not None and not SESSION_RE.fullmatch(session):
            raise invalid("session must be s_<ULID>, cli or import.")
        # shortcut: shallow copies of each event guard top-level edits only; nested dicts are
        # shared and no caller mutates them. Deep-copy here if one ever must.
        if session is not None:  # its few files: merged and sorted afresh
            tomb = (
                tombstone.Tombstone()
                if session == tombstone.SESSION
                else _ledger(self._files(tombstone.SESSION))
            )
            out = [tomb.event(ev) for ev in _merged(self._files(session), session)]
            out.sort(key=lambda e: (e["ts"], e["id"]))
            return iter(out)
        return map(dict.copy, self.view().events)  # copied as read: a view is never changed

    def view(self) -> View:
        """The merged, redacted log as a shared View. After an append it adds the new events to
        the one before (no merge, no sort of the rest) unless they sort before the last one."""
        d = str(self._dir())
        with _VIEW_LOCK:
            files = self._files()
            tomb = _ledger(files)
            sig = tuple((path, key) for path, key, _ in files) + ((tomb.ident,) if tomb else ())
            got, prev = _VIEWS.get(d), _BUILDS.get(d)
            if prev is not None and (got is None or got[1] is not prev.events):
                prev = None  # a test cleared _VIEWS: start a new chain
            if prev is not None and got is not None and got[0] == sig:
                return prev
            ledger = _ledger_hex(tomb)
            own = all(
                SESSION_RE.fullmatch(os.path.splitext(os.path.basename(p))[0]) for p, _, _ in files
            )
            # a view built with a conflict copy has no per-file records (_files None): rebuild
            grown = (
                _grow(prev, files, tomb)
                if prev is not None and own and prev._files is not None and ledger == prev.ledger
                else None
            )
            if prev is not None and grown is not None:  # grown is only ever set from a prev
                tail, recs = grown
                tail.sort(key=_ev_key)
                evs, gen, hist = prev.events, prev.gen, prev._hist
                marks, head, pos, sums = prev._marks, prev._head, prev._pos, prev._sum
                if tail:
                    n = len(evs)
                    evs = evs + tail
                    if n and _ev_key(tail[0]) <= _ev_key(evs[n - 1]):  # a late older event
                        evs.sort(key=_ev_key)
                        lp = bisect.bisect_right(prev.events, _ev_key(tail[0]), key=_ev_key)
                        gen, hist = gen + 1, (*hist, (gen + 1, lp, _ev_key(tail[0])))[-_HIST:]
                        marks, head, pos, sums, start = [], _H0, {}, {}, 0
                    else:
                        marks, pos, sums, start = list(marks), dict(pos), dict(sums), n
                    head = _index(evs, start, marks, head, pos, sums)
                view = View(evs, gen, ledger, prev._uid, hist, marks, head, pos, sums, recs)
            else:
                files = [(path, key, v[:]) for path, key, v in files]  # fixed lengths, as above
                evs = _merged(_unforgotten(self.vault.root, files, tomb) if tomb else files)
                evs.sort(key=_ev_key)
                recs = (
                    {
                        path: (_PARSED.get(path), len(v), v[-1]["id"] if v else "")
                        for path, _, v in files
                    }
                    if own
                    else None
                )
                marks, pos, sums, head, start = [], {}, {}, _H0, 0
                if prev is None:
                    gen, uid, hist = 1, next(_UIDS), ()
                else:
                    uid = prev._uid
                    same = ledger == prev.ledger
                    lp = _common(prev.events, evs) if same else 0
                    if same and lp == len(prev.events):  # only appended: carry the index on
                        gen, hist, start = prev.gen, prev._hist, lp
                        marks, pos, sums, head = (
                            list(prev._marks),
                            dict(prev._pos),
                            dict(prev._sum),
                            prev._head,
                        )
                    else:
                        low = (
                            ("", "")
                            if not same
                            else min(_ev_key(x[lp]) for x in (prev.events, evs) if lp < len(x))
                        )
                        gen, hist = prev.gen + 1, (*prev._hist, (prev.gen + 1, lp, low))[-_HIST:]
                head = _index(evs, start, marks, head, pos, sums)
                view = View(evs, gen, ledger, uid, hist, marks, head, pos, sums, recs)
            _BUILDS[d] = view
            _VIEWS[d] = (sig, view.events)
            return view

    def changed_from(self, token: Token) -> tuple[str, str] | None:
        """The smallest (ts, id) of anything that changed among the events of the view
        `token` came from, other than events added after its end (a late older event, a rewritten
        or removed file, a conflict copy); ("", "") for a ledger change or an unknown token; None
        when the log only grew."""
        return self.view().changed_from(token)

    def settle(self) -> None:
        """After a forget's sweep: every event file holding nothing forgotten is recorded clean
        now (`tombstone.clean`), without waiting out STABLE_S, so the next cold read of a big
        log does not redact it all again."""
        files = self._files()
        if tomb := _ledger(files):
            _unforgotten(self.vault.root, files, tomb, settled=True)

    def signature(self) -> tuple:
        """Every event file with its (ino, mtime_ns, size): while it is equal, so is
        iter_events(). Checking the files reads (and caches) any that changed."""
        return tuple((Path(path), key) for path, key, _ in self._files())

    def _files(self, session: str | None = None) -> list[tuple[str, tuple, list[dict]]]:
        """(path, key, parsed events) of every events/*/*/*.jsonl file, or of `<session>*.jsonl`
        (its sync conflict copies too), by path. Each key and its events are read under the lock,
        so the events are never older than the key. A file is statted only when its (mtime, size)
        in the folder listing changed (or RESTAT_S passed): on Windows os.scandir gives those
        without a system call, and only the inode needs a stat."""
        # every read of the log (iter_events, signature, the key map) lists the files here
        seams.check(self.vault.root, "read")
        # shortcut: names match case-sensitively (glob did not on Windows); Keepfold's files
        # and the sync tools' conflict copies keep `<session>*.jsonl` as written
        prefix = session or ""
        out, now, where = [], time.monotonic(), str(self._dir())
        due = now - _CHECKED.get(where, -RESTAT_S) >= RESTAT_S
        if due and session is None:  # a session's call checks only its own files
            _CHECKED[where] = now
        months = sorted(
            m.path for y in _scan(where) if y.is_dir() for m in _scan(y.path) if m.is_dir()
        )
        for i, month in enumerate(months):
            # appends land in the newest month (or the one before, near a month's end); older
            # files change by a whole-file replace (undo, a sync tool), which a listing shows
            full = due and i >= len(months) - 2
            for f in _scan(month):
                name = f.name
                if not (name.endswith(".jsonl") and name.startswith(prefix)):
                    continue
                path = f.path
                try:
                    st = f.stat()  # POSIX: a full stat; Windows: the listing's, st_ino 0
                    listed = (st.st_ino, st.st_mtime_ns, st.st_size)
                    hit = _PARSED.get(path)
                    if not full and hit is not None and hit.listed == listed:
                        # unlocked: writers set .key last, so .view read after it is as new
                        out.append((path, hit.key, hit.view))
                        continue
                    with _PARSE_LOCK:
                        hit = _PARSED.get(path)
                        if hit is None or hit.listed != listed or full:
                            # before the read: a later change shows next time
                            key = listed if listed[0] else _stat_key(os.stat(path))
                            if hit is None or hit.key != key:
                                hit = _PARSED[path] = _parse_file(path, key, hit)
                            hit.listed = listed
                        out.append((path, hit.key, hit.view))
                except OSError as e:
                    log.warning("skipping %s: %s", path, e)
        out.sort(key=lambda f: f[0])
        return out

    def _key_map(self) -> dict[str, dict]:
        """key -> its first event (by ts, id), shared with the cache. Rebuilt whenever any file
        changed other than by this instance's own append (which updates it in place): another
        process's keys and a file reverted by keepfold undo must both be seen."""
        files = self._files()
        sig = {path: key for path, key, _ in files}
        if sig != self._sig:
            self._keys = {}
            for ev in _merged(files):
                self._add_key(ev)
            self._sig = sig
        return self._keys

    def _add_key(self, ev: dict) -> None:
        k, keys = ev.get("key"), self._keys
        if isinstance(k, str) and (
            k not in keys or (ev["ts"], ev["id"]) < (keys[k]["ts"], keys[k]["id"])
        ):
            keys[k] = ev

    def has_key(self, key) -> bool:
        return key in self._key_map()

    # ---- writing ------------------------------------------------------------

    def new_id(self, now: datetime) -> str:
        from ulid import ULID  # lazy: its import costs ~0.3 s, and readers (prime-hook) never mint

        global _LAST_ID
        new = ULID.from_datetime(now)
        with _ID_LOCK:
            if int(new) <= _LAST_ID:
                new = ULID.from_int(_LAST_ID + 1)  # keep ids monotonic in this process
            _LAST_ID = int(new)
        return str(new)

    def append(
        self,
        *,
        session: str,
        kind: str,
        source: str,
        fields: dict,
        mode: str | None = None,
        key: str | None = None,
        predicted_p: float | None = None,
        grader: dict | None = None,
        now: datetime | None = None,
        event_id: str | None = None,  # from `new_id`: a claim write's marker names it first
    ) -> dict:
        seams.check(self.vault.root, "write")  # before the key map, which returns old events
        if not isinstance(session, str) or not SESSION_RE.fullmatch(session):
            raise invalid("session must be s_<ULID>, cli or import.")
        if kind not in KINDS:
            raise invalid(f"kind must be one of {', '.join(sorted(KINDS))}.")
        if (kind == tombstone.KIND) != (session == tombstone.SESSION):  # the ledger stands apart
            raise invalid("Only a forget writes redact events, and only to the redact session.")
        if source not in SOURCES:
            raise invalid(f"source must be one of {', '.join(sorted(SOURCES))}.")
        if mode is not None and mode not in MODES:
            raise invalid(f"mode must be one of {', '.join(sorted(MODES))}.")
        if key is not None:
            _check_text("key", key, 300)
        if predicted_p is not None and (
            isinstance(predicted_p, bool)
            or not isinstance(predicted_p, (int, float))
            or not 0 <= predicted_p <= 1
        ):
            raise invalid("predicted_p must be a number from 0 to 1.")
        if grader is not None:
            if not isinstance(grader, dict) or not set(grader) <= {"client", "model"}:
                raise invalid("grader may hold only client and model.")
            for name, value in grader.items():
                if value is not None:
                    _check_text(f"grader.{name}", value, 300)
        _check_fields(fields)
        for s in _strings([fields, grader, key]):
            scan_secrets(s)

        now = now or eventclock.server_now(self._dir())
        now = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
        with self.vault.lock():
            keys = self._key_map() if key is not None else {}  # unkeyed: no repeat to find
            if key is not None and key in keys:
                old = keys[key]
                if _what(old) != _what({"kind": kind, **fields}):  # a retry repeats the call
                    raise invalid(
                        "This key is already used by a different call; use a new key (or none)."
                    )
                # a copy (the cached event is shared), redacted as every read is
                return _ledger(self._files(tombstone.SESSION)).event(old)
            eid = event_id or self.new_id(now)
            event = {
                "id": eid,
                "key": eid if key is None else key,
                "ts": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "day": local_day(now),
                "session": session,
                "kind": kind,
            }
            if mode is not None:
                event["mode"] = mode
            event["source"] = source
            event.update(fields)
            if predicted_p is not None:
                event["predicted_p"] = float(predicted_p)
            if grader is not None:
                event["grader"] = grader
            event["schema"] = 1
            if kind != tombstone.KIND:  # what a forget took is not written again either
                event = tombstone.of(tombstone.ledger(self.vault)).event(event)
            self._write(event)
        return event

    def _write(self, event: dict) -> None:
        year, month = event["day"][:4], event["day"][5:7]
        path = self._dir() / year / month / f"{event['session']}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        line = (json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        if len(line) > MAX_EVENT_BYTES:
            raise invalid(
                f"The payload is {len(line) // 1024} KB; the limit is "
                f"{MAX_EVENT_BYTES // 1024} KB; shorten the gist or split it into "
                "several log calls."
            )
        try:
            before = _stat_key(path.stat())
        except FileNotFoundError:
            before = None
        with open(path, "ab+", buffering=0) as f:  # unbuffered: a failed write cannot linger
            size = f.seek(0, os.SEEK_END)
            try:
                if size:
                    f.seek(size - 1)
                    if f.read(1) != b"\n":
                        # the line may be a whole event, so keep it; a torn one is skipped on read
                        log.warning("closing an unterminated last line in %s", path)
                        f.write(b"\n")
                if f.write(line) != len(line):
                    raise OSError(errno.ENOSPC, "short write")
                os.fsync(f.fileno())
                if size == 0:  # a new file: its name must reach the disk too
                    sync_dir(path)
            except OSError as e:
                try:  # drop a half-written line, as the file was before this append
                    f.truncate(size)
                except OSError:
                    log.warning("could not cut a failed append from %s", path)
                if full := disk_full(e):
                    raise full from e
                raise
        self.vault._track(path)
        self._remember(str(path), before, size, line)  # as os.scandir spells it

    def _remember(self, path: str, before, size: int, line: bytes) -> None:
        """Fold our own append into the parse cache, and the key map, so the next call reads
        nothing back. Only when the cache held the whole file just before the write; otherwise
        the next read catches up from the file."""
        with _PARSE_LOCK:  # the whole body, so a reader cannot extend the same hit meanwhile
            hit = _PARSED.get(path)
            if before is None and size == 0:
                hit = _Parsed()
            elif hit is None or hit.key != before or hit.length != size:
                return
            try:
                after = _stat_key(os.stat(path))
            except OSError:
                _PARSED.pop(path, None)
                return
            ev = json.loads(line)  # a copy of the returned event, exactly as a re-read gives it
            hit.events.append(ev)
            hit.lines += 1
            hit.length += len(line)
            hit.tail = (hit.tail + line)[-_TAIL:]
            hit.key = after
            _PARSED[path] = hit
            if self._sig is not None and self._sig.get(path) == before:
                self._sig[path] = after
                self._add_key(ev)


def check_assessment_result(score, day) -> None:
    if score is not None and (
        isinstance(score, bool)
        or not isinstance(score, (str, int, float))
        or (isinstance(score, float) and not math.isfinite(score))
    ):
        raise invalid("score must be a string or a number.")
    if day is not None:
        check_day("date", day)


def log_assessment(
    log: EventLog,
    *,
    session: str,
    source: str,
    assessment: str,
    outcome: str,
    score=None,
    company: str | None = None,
    kind: str | None = None,
    date: str | None = None,
    felt_weak: list[str] | None = None,
    key: str | None = None,
    error_type: str | None = None,
    sections: dict | None = None,
    **stamp,
) -> dict:
    """assessment_result: create the note if missing, set outcome/score, log the event.
    `error_type` (planner.ERROR_TYPES, checked by the caller) and `sections` (a timed paper's
    planner.check_sections rows) stay in the event only.

    `stamp` (mode, grader, now) passes through to EventLog.append.
    """
    check_assessment_result(score, date)  # before the note exists
    if company is not None and not isinstance(company, str):
        raise invalid("company must be text.")
    payload = {"kind": "assessment_result", "assessment": assessment, "outcome": outcome}
    for name, value in (
        ("score", score),
        ("company", company),
        ("assessment_kind", kind),
        ("date", date),
        ("felt_weak", felt_weak),
        ("error_type", error_type),
        ("sections", sections),
    ):
        if value not in (None, "", []):
            payload[name] = value
    fields = {"object": f"assessment:{assessment}", "payload": payload}
    _check_fields(fields)  # too long or odd values are refused before anything is written
    vault = log.vault
    try:
        vault.read("assessment", assessment)
    except VaultError as e:
        if e.code != "unknown_id":
            raise
        props = {
            k: v for k, v in (("company", company), ("kind", kind), ("date", date)) if v is not None
        }
        word = (kind or "").upper() if kind == "oa" else kind
        title = " ".join(filter(None, (company, word))) or assessment
        vault.create_note(
            "assessment", assessment, {**props, "outcome": outcome}, f"# {title}\n\n## Notes\n"
        )
    vault.set_field("assessment", assessment, "outcome", outcome)
    if score is not None:
        vault.set_field("assessment", assessment, "score", score)
    return log.append(session=session, kind="log", source=source, key=key, fields=fields, **stamp)


def void_event(
    log: EventLog, *, session: str, event_id: str, reason: str, source: str, **stamp
) -> tuple[dict, dict]:
    """Append a `void` for `event_id` (must exist, not be a void, not be voided already).
    Returns (void event, target event); `stamp` (mode, grader, now) goes to EventLog.append."""
    if not isinstance(reason, str) or not reason.strip():
        raise invalid("reason is required.")
    with log.vault.lock():  # two voids of one event must not both pass the check
        events = list(log.iter_events())
        target = next((e for e in events if e["id"] == event_id), None)
        if target is None:
            raise VaultError("unknown_id", f"No event '{event_id}' in the log.")
        if target.get("kind") == "void":
            raise invalid("A void cannot be voided.")
        if any(e.get("kind") == "void" and e.get("ref") == event_id for e in events):
            raise invalid(f"Event '{event_id}' is already voided.")
        ev = log.append(
            session=session,
            kind="void",
            source=source,
            **stamp,
            fields={"ref": event_id, "payload": {"reason": reason.strip()}},
        )
        _restore_note(log, target)
    return ev, target


# payload kind -> (note kind, payload id key, note field, default when no live event is left)
_RESTORE = {
    "problem_status": ("problem", "problem", "status", "todo"),
    "assessment_result": ("assessment", "assessment", "outcome", "pending"),
}


def _restore_note(log: EventLog, target: dict) -> None:
    """After a void, reset the field the voided event set, from the latest live event of the same
    kind, unless the note no longer holds the voided value (a later hand edit is kept). An
    assessment's score goes the same way: the latest live score, or no score at all."""
    pl = target.get("payload")
    if not isinstance(pl, dict):
        return
    spec = _RESTORE.get(pl.get("kind"))
    if spec is None:
        return
    nkind, idkey, field, default = spec
    nid = pl.get(idkey)
    try:
        note = log.vault.read(nkind, nid)
    except VaultError:
        return
    mine = [
        e
        for e in live(log.iter_events())
        if isinstance(e.get("payload"), dict)
        and e["payload"].get("kind") == pl["kind"]
        and e["payload"].get(idkey) == nid
    ]
    values = {}
    if note.fields.get(field) == pl.get(field):
        latest = mine[-1] if mine else None
        values[field] = latest["payload"][field] if latest else default
        if nkind == "problem":
            # the default is "todo", so "solved" can only come from `latest`
            solved = latest is not None and values[field] == "solved"
            values["solved_on"] = latest["day"] if solved else None
    if "score" in pl and note.fields.get("score") == pl["score"]:
        # log_assessment writes a score only when given, so the note holds the last one given
        values["score"] = next(
            (e["payload"]["score"] for e in reversed(mine) if "score" in e["payload"]), None
        )
    if values:
        log.vault._edit_fields(nkind, nid, values)


LESSON_VERDICTS = ("helped", "hurt", "no_effect", "confounded")  # Harness²'s four
_LESSON_KEYS = ("playbook", "verdict", "evidence")


def playbook_id(vault: Vault, ref, hidden, what: str, required: bool = False) -> str | None:
    """The bare id of the playbook `ref` names (`cv-bullets` or `[[cv-bullets]]`) for the log
    kind `what`; None when `ref` is None and not `required`. An unknown id, a page that is no
    playbook (a `note` tagged `playbook`) and a private or `hidden` page all get one message,
    so a reply never says a private page exists."""
    from keepfold.review import PLAYBOOK_TAG  # review imports this module

    if ref is None and not required:
        return None
    pid = ref.strip().removeprefix("[[").removesuffix("]]") if isinstance(ref, str) else None
    if not pid or not ID_RE.fullmatch(pid):
        raise invalid(
            f"{what} needs payload.playbook: the id of a playbook page, "
            "such as cv-bullets or [[cv-bullets]]."
        )
    try:
        n = vault.read("note", pid)
        tags = n.fields.get("tags")
        found = (
            PLAYBOOK_TAG in (tags if isinstance(tags, list) else [tags])
            and not is_private(n)
            and pid not in hidden
        )
    except VaultError:
        found = False
    if not found:
        raise invalid(
            f"No playbook '{pid}'; use the id of a playbook page (a note tagged playbook)."
        )
    return pid


def lesson_outcome_payload(vault: Vault, p, hidden=frozenset()) -> dict:
    """The checked payload of a `lesson_outcome` log event, shared by `keepfold_log` and
    `keepfold lessons outcome`. Only playbook, verdict and evidence are read; every other key,
    each server-stamped name included, is refused. An unknown id, a page that is no playbook (a
    `note` tagged `playbook`) and a private page all get one message, so a reply never says a
    private page exists. `hidden`: ids the caller's view may not name (the MCP index's
    `_private`: under a private parent, or withheld from this app), read the same way."""
    if not isinstance(p, dict):
        raise invalid("payload must be an object.")
    if extra := [k for k in p if k not in _LESSON_KEYS]:
        name = str(extra[0])[:40]
        raise invalid(
            f"lesson_outcome takes only {', '.join(_LESSON_KEYS)}; '{name}' is not "
            "allowed." + (" The server fills it." if name in SERVER_FIELDS else "")
        )
    verdict = p.get("verdict")
    if not isinstance(verdict, str) or verdict not in LESSON_VERDICTS:
        raise invalid(f"lesson_outcome needs payload.verdict: {', '.join(LESSON_VERDICTS)}.")
    evidence = p.get("evidence")
    if evidence is not None:
        _check_text("evidence", evidence, 300)
        if "\n" in evidence.strip() or "\r" in evidence.strip():
            raise invalid("evidence must be one line.")
        evidence = evidence.strip()
    pid = playbook_id(vault, p.get("playbook"), hidden, "lesson_outcome", required=True)
    return {
        "kind": "lesson_outcome",
        "playbook": pid,
        "verdict": verdict,
        **({"evidence": evidence} if evidence else {}),
    }
