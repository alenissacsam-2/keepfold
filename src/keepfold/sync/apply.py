"""Applying one bundle from another device (see `keepfold.sync.bundle` for what is in it).

Order, each step safe to run again after a crash (the caller records the bundle as applied only
after all of them):
1. the sender's forget keys join this device's, so what was forgotten can be told here;
2. events are added by id (`merge_events`): the forget ledger first, then the rest with the
   forgotten text redacted, as `EventLog.append` does; one already here is skipped;
3. pages (`pages.apply`) against the ledger as it is now.
A bundle with an event dated more than `eventclock.FUTURE_LIMIT` ahead of this clock is held back
whole (`clock_ahead`, before anything is written; the device's later bundles wait behind it): its
sender's clock is wrong, and an event that far ahead would put every new event here after it.
Fixing that clock does not re-date events already written, so `keepfold sync accept-clock` (the
engine's `accept_clock`) lets the bundles waiting now through, once, with their stamps as written.
An event that is not shaped like one, or a page that is not, is counted and skipped, never
fatal: one bad item must not stop every later bundle. A ledger that names a forget key this device
still lacks stops the bundle (`key_missing`) before any of its events or pages is written, since
forgotten text could not be told from the rest.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from keepfold import devicekeys as dk
from keepfold import eventclock, tombstone
from keepfold.events import SESSION_RE, EventLog
from keepfold.vault import Vault, VaultError, check_day

from . import bundle as bundles
from . import crashpoint, pages

_ULID = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")
_TS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


def _valid_event(ev: Any) -> bool:  # untrusted: any shape from a peer
    try:
        check_day("day", ev["day"])
        return bool(
            isinstance(ev, dict)
            and _ULID.fullmatch(ev["id"])
            and _TS.fullmatch(ev["ts"])
            and SESSION_RE.fullmatch(ev["session"])
            and isinstance(ev["kind"], str)
            and (ev["kind"] == tombstone.KIND) == (ev["session"] == tombstone.SESSION)
            and isinstance(ev.get("key", ""), str)
            and _stamps_ok(ev)
        )
    except KeyError, TypeError, VaultError:
        return False


def _stamps_ok(ev: dict) -> bool:
    """The server stamps a peer wrote (`events.SERVER_FIELDS`) are kept as written, so an event
    reads the same on every device; only their types are checked (not the values: an older
    Keepfold wrote other `source`/`mode` names)."""
    p, grader = ev.get("predicted_p"), ev.get("grader")
    return (
        all(isinstance(ev.get(k, ""), str) for k in ("source", "actor", "mode"))
        and (p is None or (type(p) in (int, float) and 0 <= p <= 1))
        and (
            grader is None
            or (
                isinstance(grader, dict)
                and set(grader) <= {"client", "model"}
                and all(v is None or isinstance(v, str) for v in grader.values())
            )
        )
    )


def _add(log: EventLog, events: list[dict], have: set[str], tomb) -> tuple[int, int]:
    """Write each of `events` not in `have` (redacted by `tomb` unless it is a ledger event);
    (written, skipped because it could not be written)."""
    added = skipped = 0
    for ev in events:
        if ev["id"] in have:
            continue
        try:
            log._write(tomb.event(ev) if tomb is not None else ev)  # noqa: SLF001
        except VaultError:  # over the size cap
            skipped += 1
            continue
        have.add(ev["id"])
        added += 1
    return added, skipped


def merge_events(vault: Vault, events: list[dict]) -> tuple[int, int, int]:
    """Add the events of another device that this log lacks: (added, malformed, too big). The
    ones already here are neither."""
    log = EventLog(vault)
    good = [e for e in events if _valid_event(e)]
    ledger = [e for e in good if e["kind"] == tombstone.KIND]
    rest = [e for e in good if e["kind"] != tombstone.KIND]
    with vault.lock():
        have = {e["id"] for e in log.view().events}
        added, big = _add(log, ledger, have, None)
        if added:
            tombstone.refresh(vault)
        tomb = tombstone.load(vault)  # key_missing: nothing but ledger events is written
        more, big_rest = _add(log, rest, have, tomb)
    return added + more, len(events) - len(good), big + big_rest


def _when(text: str) -> datetime:
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return datetime.fromtimestamp(0, UTC)


def ahead_text(ts: str) -> str:
    """How far ahead of this clock the stamp `ts` is, in the largest whole unit ("400 days")."""
    secs = int((_when(ts) - datetime.now(UTC)).total_seconds())
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if secs >= size:
            n = secs // size
            return f"{n} {unit}{'s' if n != 1 else ''}"
    return "under a minute"


def _refuse_future(vault: Vault, state: dict, bundle: bundles.Bundle) -> None:
    """Hold the bundle (`clock_ahead`) when an event is over the limit ahead, unless
    `keepfold sync accept-clock` accepted this and every earlier bundle of its device. What was
    held is kept in `state["clock_held"]` for `sync status`."""
    far = [e["ts"] for e in bundle.events if _valid_event(e) and eventclock.too_far(e["ts"])]
    if not far or state["clock_ok"].get(bundle.signer, 0) >= bundle.seq:
        return
    kid = bundle.signer
    text = ahead_text(max(far))
    state["clock_held"][kid] = {"seq": bundle.seq, "text": text}
    name = next((d["name"] for d in dk.devices(vault) if d["kid"] == kid), kid)
    raise VaultError(
        "clock_ahead",
        f"{name} ({kid}) wrote an event dated {text} ahead of this clock, over the hour allowed, "
        "so its bundle waits. Setting its clock right (time, date and zone) fixes new events only. "
        "To apply what it has sent so far, dates as written, run "
        f"`keepfold sync accept-clock {kid}`.",
    )


def apply_bundle(vault: Vault, state: dict, bundle: bundles.Bundle) -> Counter:
    """Apply `bundle` (steps in the module doc); counts of what happened: `events`, `bad_events`,
    `big_events`, and one for each page outcome (`new`, `overwrite`, `same`, `conflict`,
    `refused`, `bad`)."""
    counts: Counter = Counter()
    _refuse_future(vault, state, bundle)
    if bundle.keys is not None:
        bundles.open_keys(vault, bundle.keys, bundle.signer)
    crashpoint.point()
    counts["events"], counts["bad_events"], counts["big_events"] = merge_events(
        vault, bundle.events
    )
    state["ev_recent"].update({e["id"]: e["ts"] for e in bundle.events if _valid_event(e)})
    crashpoint.point()
    tomb = tombstone.read(vault)
    when = _when(bundle.t)
    for page in bundle.pages:
        counts[pages.apply(vault, state, tomb, page, signer=bundle.signer, when=when)] += 1
        crashpoint.point()
    return counts
