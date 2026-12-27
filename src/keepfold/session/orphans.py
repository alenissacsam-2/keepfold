"""Closing sessions that nobody closed: find the sessions with events but no `close` that are idle
or whose server has exited, rebuild what each held from its events, and run the end pipeline for
them."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from keepfold import planner
from keepfold.events import MODES, EventLog, local_day, parse_ts
from keepfold.vault import Vault, _pid_alive

from . import ending, session_model, upkeep

__all__ = (
    "_open_pid",
    "_orphans",
    "_Orphan",
    "_rebuild",
    "sweep",
    "_pid_alive",
)


def _open_pid(evs: list[dict]) -> object:
    """The server process id in a session's `open` event, None when it has none."""
    return next(
        (
            e["payload"].get("pid")
            for e in evs
            if e.get("kind") == "open" and isinstance(e.get("payload"), dict)
        ),
        None,
    )


def _orphans(
    events: list[dict], now: datetime, force: bool
) -> list[tuple[str, list[dict], datetime]]:
    """The sessions with events but no `close` that a sweep may close now, as (id, its events,
    time of its last event): idle over 2 h, or whose server process has exited, or all of them
    with `force`."""
    by_session: dict[str, list[dict]] = {}
    for ev in events:
        sid = ev.get("session")
        if session_model._is_session_id(sid):
            by_session.setdefault(sid, []).append(ev)
    due = []
    for sid, evs in by_session.items():
        if session_model._closed_in(evs):
            continue
        pid = _open_pid(evs)
        alive = type(pid) is int and _pid_alive(pid)
        gone = type(pid) is int and not alive
        last = parse_ts(evs[-1]["ts"])
        # A live server's session may be reading for hours without an event; it closes
        # itself when idle, so a sweep waits a day for it (pid reuse aside)
        if (
            not force
            and not gone
            and now - last <= (session_model.LIVE_CLOSE if alive else session_model.IDLE_CLOSE)
        ):
            continue
        due.append((sid, evs, last))
    return due


@dataclass
class _Orphan:
    """What the in-memory session would hold, rebuilt from an orphan session's events."""

    mode: str
    counts: dict
    ledger: int
    touched: set[str]
    changes: list[dict]


def _rebuild(evs: list[dict]) -> _Orphan:
    """The counts, touched concepts and changes of a session another process ran."""
    kinds = [e.get("kind") for e in evs]
    counts = dict.fromkeys(session_model.COUNT_KINDS, 0)
    counts.update(
        asked=kinds.count("ask"),
        graded=kinds.count("grade"),
        logged=kinds.count("log") + kinds.count("taught"),
    )
    ledger = sum(
        e.get("kind") == "log"
        and isinstance(e.get("payload"), dict)
        and e["payload"].get("kind") in session_model.LEDGER_LOG_KINDS
        for e in evs
    )
    touched = {
        o.split(":", 1)[1]
        for e in evs
        for o in [e.get("object"), *(e.get("also") or [])]
        if isinstance(o, str) and o.startswith("concept:")
    }
    changes = []
    # a claim write that never landed has its change event voided (keepfold.vault.pending)
    voided = {e.get("ref") for e in evs if e.get("kind") == "void"}
    for e in evs:  # what SessionManager.note recorded, as the in-memory close sees it
        p = e.get("payload") if e.get("kind") == "change" else None
        if not isinstance(p, dict) or e.get("id") in voided:
            continue
        if p.get("note") in ("patched", "added"):
            counts[p["note"]] += 1
        if isinstance(p.get("concept"), str):
            touched.add(p["concept"])
        if isinstance(p.get("change"), dict):
            changes.append(p["change"])
    mode = next((e["mode"] for e in evs if e.get("mode") in MODES), "learn")
    return _Orphan(mode, counts, ledger, touched, changes)


def sweep(vault: Vault, clock=datetime.now, *, force: bool = False) -> list[str]:
    """Close orphan sessions (events but no `close`) idle > 2 h or whose server process has
    exited (the pid in its `open` event), or all of them with `force`. A session whose server
    is still alive is left open until it idles out. Housekeeping (see `housekeeping`) runs
    first. Returns the ids closed."""
    upkeep.housekeeping(vault)
    evlog = EventLog(vault)
    events = list(evlog.iter_events())
    now = session_model._utc(clock())
    due = _orphans(events, now, force)
    if not due:
        return []
    # One fold for every orphan. A session cannot be subtracted from a finished fold (each
    # concept's FSRS steps run in day order, a grade settles an ask from any session, a void can
    # cross sessions), so the fold leaves out every orphan closed here: each `before` excludes
    # its own session, and differs from a fold without only it where two orphans share a concept
    closing = {sid for sid, _, _ in due}
    before, _ = planner.current_states(
        vault, local_day(now), events=[e for e in events if e.get("session") not in closing]
    )
    closed = []
    for sid, evs, last in due:
        orphan = _rebuild(evs)
        if session_model._closed_in(evlog.iter_events(session=sid)):
            continue  # another process closed it since the scan; _end re-checks under the lock
        # An idle or orphaned session ended at its last event (+1 s, so the close sorts
        # after it); `force` closes it now
        res = ending._end(
            vault,
            evlog,
            sid=sid,
            mode=orphan.mode,
            started=parse_ts(evs[0]["ts"]),
            ended=now if force else min(now, last + timedelta(seconds=1)),
            now=now,
            counts=orphan.counts,
            touched=orphan.touched,
            before=before,
            summary="auto-closed",
            changes=orphan.changes,
            mark=vault.writes,
            ledger=orphan.ledger,
        )  # another process ran it
        if not res.get("already_closed"):
            closed.append(sid)
    return closed
