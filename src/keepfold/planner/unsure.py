"""The unsure list: concepts a student marked "unsure" or "skipped", as a pure fold over events.

A mark is a `log` event `{kind: "unsure", reason: unsure|skipped, action: add|remove, track?}` on a
concept (keepfold_log, or the Study tab's button). The list sits beside a plan's progress, never in
it: `levels.items` skips these events, so a mark moves no level and no progress. A concept stays
listed until a `remove` (Undo, or the Remove button) or until a CHECKED pass on it after the mark
(`levels.items._Item.verified`: a click, an external source, a kept spot check, or an answer that
matched its key); a pass the model graded alone does not clear it. Nothing is stored.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from keepfold import levels
from keepfold.vault import invalid

__all__ = ["REASONS", "Mark", "check", "open_marks", "is_mark"]

REASONS = ("unsure", "skipped")


@dataclass(frozen=True)
class Mark:
    """One open entry of the list: the concept, why it is there, the plan it was marked in (if
    any), the day it was marked and the event that marked it."""

    concept: str
    reason: str
    track: str | None
    day: str
    event: str


def check(payload: dict) -> tuple[str, str]:
    """(action, reason) of a keepfold_log unsure payload: action add (default) or remove, reason
    unsure (default) or skipped. Anything else is `invalid_argument`."""
    action, reason = payload.get("action", "add"), payload.get("reason", "unsure")
    if action not in ("add", "remove"):
        raise invalid("unsure action must be 'add' or 'remove'.")
    if reason not in REASONS:
        raise invalid("unsure reason must be 'unsure' or 'skipped'.")
    return action, reason


def is_mark(ev: dict) -> bool:
    """Is `ev` an unsure event (add or remove)?"""
    p = ev.get("payload")
    return ev.get("kind") == "log" and isinstance(p, dict) and p.get("kind") == "unsure"


def _marked(open_: dict[str, Mark], cid: str, ev: dict) -> None:
    """Fold one unsure event on concept `cid` into `open_`: a remove drops it, an add puts it
    first (a mark on a listed concept replaces its reason and plan)."""
    p = ev["payload"]
    if p.get("action") == "remove":
        open_.pop(cid, None)
    elif p.get("reason") in REASONS:
        track = p.get("track")
        open_.pop(cid, None)  # a new mark goes to the front
        open_[cid] = Mark(
            cid,
            p["reason"],
            track if isinstance(track, str) else None,
            str(ev.get("day") or ""),
            ev["id"],
        )


def open_marks(
    events: Iterable[dict], problem_concepts: Mapping[str, str | list[str]] | None = None
) -> list[Mark]:
    """The concepts on the list now, newest mark first. Voids, regrades and remaps apply as in
    the levels fold."""
    events = events if isinstance(events, list) else list(events)
    if not any(map(is_mark, events)):  # nearly every prime: no mark, so no fold of the whole log
        return []
    evs, items, resolver = levels._stream(events, problem_concepts)
    open_: dict[str, Mark] = {}
    for ev, item in zip(evs, items, strict=True):
        if is_mark(ev):
            if (cid := resolver.concept_of(ev.get("object"))) is not None:
                _marked(open_, cid, ev)
        elif (  # a checked pass clears it: the model's own verdict never does
            item is not None
            and item.concept in open_
            and item.verdict == "correct"
            and item.verified
        ):
            del open_[item.concept]
    return list(reversed(open_.values()))
