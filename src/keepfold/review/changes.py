"""Reading the log's `change` events: which are voided, their payload, a dismissed line's
mark (`text_hash`, never the text itself) and the day a number of days back. Every fold in this
package starts here."""

from __future__ import annotations

import datetime as dt
import hashlib
from collections.abc import Iterable, Iterator

from keepfold import claims

__all__ = (
    "text_hash",
    "_voided",
    "_payload",
    "live_changes",
    "claim_ids",
    "_dismisses",
    "dismissal_hashes",
    "dismissed_hashes",
    "clicked_sessions",
    "dismissed",
    "days_before",
)


def text_hash(text: str) -> str:
    """A dismissed line's mark in its `dismiss` change event: never the text itself."""
    return hashlib.sha256(claims.norm(text).encode()).hexdigest()[:16]


def _voided(events: list[dict]) -> set:
    return {e.get("ref") for e in events if e.get("kind") == "void"}


def _payload(e: dict) -> dict:
    return e["payload"] if isinstance(e.get("payload"), dict) else {}


def live_changes(events: list[dict]) -> Iterator[tuple[dict, dict]]:
    """Each `change` event Undo has not voided, as (event, its `change` dict), in log order.
    `events` is a list: it is read twice."""
    voided = _voided(events)
    for e in events:
        if e.get("kind") != "change" or e.get("id") in voided:
            continue
        if isinstance(c := _payload(e).get("change"), dict):
            yield e, c


def claim_ids(c: dict) -> list:
    """The claim ids a change names: its `claim`, a list or a single id."""
    return c["claim"] if isinstance(c["claim"], list) else [c["claim"]]


def _dismisses(live: Iterable[tuple[dict, dict]], card: str, since: str | None) -> Iterator[dict]:
    """The `dismiss` changes among `live` (`live_changes`) on id `card`; with `since` (an ISO day),
    only those after that day."""
    for e, c in live:
        if (
            c.get("tool") == "dismiss"
            and c.get("id") == card
            and (since is None or str(e.get("day") or "") > since)
        ):
            yield c


def dismissal_hashes(live: Iterable[tuple[dict, dict]], card: str, since: str | None = None) -> set:
    """The hashes held by the `dismiss` changes on id `card` among `live` (a Keep or Dismiss in
    the app). For a fold that reads `live_changes` once and asks about several cards."""
    return {c.get("hash") for c in _dismisses(live, card, since)}


def dismissed_hashes(events: list[dict], card: str, since: str | None = None) -> set:
    """The hashes held by the `dismiss` changes on id `card` (a Keep or Dismiss in the app)."""
    return dismissal_hashes(live_changes(events), card, since)


def clicked_sessions(events: list[dict], today: str, cards: tuple[str, ...]) -> set:
    """The sessions (one per click) with a change this calendar month stamped with a card in
    `cards`."""
    month = today[:7]
    return {
        e.get("session")
        for e, c in live_changes(events)
        if c.get("card") in cards and str(e.get("day") or "")[:7] == month
    }


def dismissed(events, page: str, text: str) -> bool:
    """True when Dismiss in the app dropped `text` for me/<page> (a `dismiss` change event)."""
    h = text_hash(text)
    return any(c.get("hash") == h for c in _dismisses(live_changes(list(events)), page, None))


def days_before(today: str, days: int) -> str:
    """The ISO day `days` before `today`: what a fold compares an event's or line's day with."""
    return (dt.date.fromisoformat(today) - dt.timedelta(days=days)).isoformat()
