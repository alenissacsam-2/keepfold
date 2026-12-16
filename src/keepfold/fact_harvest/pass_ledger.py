"""Which passes the owner kept or undid, and whether the imports producer is paused.

A fold over the event log and the harvest state: a pass whose session is gone from the log counts
its lines as rejects; one still there KEEP_DAYS later counts them as accepts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from keepfold import review
from keepfold import safety_net as sn
from keepfold.events import EventLog, local_day, parse_ts
from keepfold.vault import Vault

from .consts import KEEP_DAYS, PASSES, PRODUCER, STATE

__all__ = (
    "ledger",
    "paused",
    "pending",
)


def ledger(vault: Vault, events=None, now: datetime | None = None) -> dict:
    """Judge the lines these passes saved: {accept, reject, paused} (the module
    docstring's rules), over STATE's passes and the event log (`events`, read when None)."""
    events = list(EventLog(vault).iter_events() if events is None else events)
    voided = review._voided(events)
    since = max(
        (
            parse_ts(e["ts"])
            for e in events
            if e.get("kind") == "change"
            and e.get("id") not in voided
            and isinstance(c := review._payload(e).get("change"), dict)
            and c.get("tool") == "resume"
            and c.get("producer") == PRODUCER
            and c.get("confirm") == "clicked"
            and e.get("ts")
        ),
        default=None,
    )
    sessions = {e.get("session") for e in events}
    cut = local_day((now or datetime.now(UTC)) - timedelta(days=KEEP_DAYS))
    n = {"accept": 0, "reject": 0}
    for p in sn._load(vault, STATE).get(PASSES) or ():
        try:
            at, day, saved = datetime.fromisoformat(p["ts"]), str(p["day"]), int(p["saved"])
        except KeyError, TypeError, ValueError:
            continue
        if since is not None and at <= since:
            continue
        if p.get("session") not in sessions:
            n["reject"] += saved
        elif day <= cut:
            n["accept"] += saved
    return {
        **n,
        "paused": n["accept"] + n["reject"] >= review.PAUSE_AFTER and n["reject"] > n["accept"],
    }


def paused(vault: Vault) -> bool:
    """Is the imports producer paused, by Review clicks (review.ledger) or by the
    passes the owner undid (`ledger`)?"""
    events = list(EventLog(vault).iter_events())
    return review.ledger(events)[PRODUCER]["paused"] or ledger(vault, events)["paused"]


def pending(vault: Vault) -> bool:
    """Is there a page for a pass to look at (stats only), counting the chats only Tier 0
    read (`l2: false`), which a pass with a model reads again?"""
    return bool(sn._todo(vault, sn._load(vault, STATE), True))
