"""Reading the log's `change` events: which are voided, their payload, and a dismissed line's
mark (`text_hash`, never the text itself). Every fold in this package starts here."""

from __future__ import annotations

import hashlib

from keepfold import claims

__all__ = (
    "text_hash",
    "_voided",
    "_payload",
    "dismissed",
)


def text_hash(text: str) -> str:
    """A dismissed line's mark in its `dismiss` change event: never the text itself."""
    return hashlib.sha256(claims.norm(text).encode()).hexdigest()[:16]


def _voided(events: list[dict]) -> set:
    return {e.get("ref") for e in events if e.get("kind") == "void"}


def _payload(e: dict) -> dict:
    return e["payload"] if isinstance(e.get("payload"), dict) else {}


def dismissed(events, page: str, text: str) -> bool:
    """True when Dismiss in the app dropped `text` for me/<page> (a `dismiss` change event)."""
    events, h = list(events), text_hash(text)
    voided = _voided(events)
    for e in events:
        c = _payload(e).get("change") if e.get("kind") == "change" else None
        if (
            isinstance(c, dict)
            and c.get("tool") == "dismiss"
            and c.get("id") == page
            and c.get("hash") == h
            and e.get("id") not in voided
        ):
            return True
    return False
