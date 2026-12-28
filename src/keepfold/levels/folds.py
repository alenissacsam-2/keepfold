"""The reference folds: replay events into states, and read the log as of an earlier day.

`fold` is the full fold the resumable one (`cached.replay`) must equal. `mistakes_as_of`,
`predicted_p` and `calibration` read the same items for the planner and the evaluators. In: event
lists and, for a vault, nothing else; out: states, never written anywhere."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime

from keepfold import events as _events

from . import items, rating
from .accumulator import _Acc
from .items import _ask_fields, _Item, _items, _remap_map, placed
from .rating import _credit, _retrievability
from .states import FOLD_VERSION, STATES, ConceptState, MistakeState

__all__ = (
    "fold",
    "fold_last_questions",
    "mistakes_as_of",
    "predicted_p",
    "calibration",
)


def fold(
    events: Iterable[dict],
    today: str,
    problem_concepts: Mapping[str, str | list[str]] | None = None,
    high_retention: set[str] | None = None,
    version: int = FOLD_VERSION,
) -> tuple[dict[str, ConceptState], dict[str, MistakeState]]:
    """Replay events into concept and mistake states as of local day `today`.

    `version` is the fold rules (states.FOLD_VERSION); 1 is the fold before import-only concepts
    were spread over 14 days.

    `problem_concepts` maps a problem id to its concepts (primary first) or just its primary.

    Concepts in `high_retention` (tested by an exam soon) are scheduled at 0.90, others 0.85.
    This is the full fold, the reference the resumable one (`replay`) must equal.
    """
    return _replayed(events, problem_concepts, version).result(today, high_retention or frozenset())


def fold_last_questions(
    events: Iterable[dict],
    today: str,
    problem_concepts: Mapping[str, str | list[str]] | None = None,
    high_retention: frozenset[str] | set[str] | None = None,
) -> tuple[dict[str, ConceptState], dict[str, MistakeState], dict[str, str]]:
    """`fold`, and the last question asked on each concept (what `cached.last_questions` reads)."""
    acc = _replayed(events, problem_concepts, FOLD_VERSION)
    return (*acc.result(today, high_retention or frozenset()), dict(acc.last_q))


def _replayed(events: Iterable[dict], problem_concepts, version: int) -> _Acc:
    """The accumulator after every event of `events` (the part `fold` and its twin share)."""
    events = list(events)
    evs, its, resolver = items._stream(events, problem_concepts)
    acc = _Acc(problem_concepts, version)
    acc.resolver = resolver
    # a voided grade still settles its ask: a void or a flip must not reopen it for good
    acc.grade_refs = {e.get("ref") for e in events if e.get("kind") == "grade"}
    for ev, it in zip(evs, its, strict=True):  # `apply`, with the items resolved already
        if ev.get("kind") == "grade":
            acc._settle(ev.get("ref"))
        if it is not None:
            acc._take(it)
    return acc


def mistakes_as_of(
    events: Iterable[dict],
    day: str,
    problem_concepts: Mapping[str, str | list[str]] | None = None,
) -> dict[str, MistakeState]:
    """`fold(old, day, ...)[1]` for old = the events whose day is not after `day` (a missing day
    reads as before it): the mistakes as the log stood then, a later void, remap or regrade not
    yet written. The mistakes are a fold of the items alone, so when the items of `old` are the
    first ones of the whole log's (the usual case: days follow ts) they come from the shared
    stream; else `old` is resolved by itself."""
    events = events if isinstance(events, list) else list(events)
    old = [e for e in events if str(e.get("day", "")) <= day]
    evs, its, resolver = items._stream(events, problem_concepts)
    evs_old = placed(old)
    k = len(evs_old)
    # the first k items are `old`'s own when the events are the same, and so are what an item
    # reads from the rest of the log: the remap map and the asks its grades name
    asks_old = {e["id"]: _ask_fields(e) for e in evs_old if e.get("kind") == "ask"}
    remap_old = _remap_map(evs_old)
    if (
        k <= len(evs)
        and remap_old == resolver.remap
        and all(x is y or x == y for x, y in zip(evs_old, evs, strict=False))
        and all(
            resolver.asks.get(r) == asks_old.get(r)
            for ev in evs_old
            if ev.get("kind") == "grade" and (r := ev.get("ref")) in resolver.asks
        )
    ):
        its_old = its[:k]
    else:
        its_old = items._stream(old, problem_concepts, share=False)[1]
    acc = _Acc(problem_concepts)
    for it in its_old:
        if it is not None and it.verdict is not None and it.ev.get("kind") != "ask":
            acc._mistaken(it)
    return acc.mistakes


def predicted_p(
    events: Iterable[dict],
    concept: str,
    now: datetime,
    problem_concepts: Mapping[str, str | list[str]] | None = None,
) -> float:
    """Retrievability of the same FSRS-6 card `fold` builds (unjittered) from the days before
    `now`'s local day; 0.5 with no reviews. Today's items are left out: they follow feedback, so
    they do not measure what was retained (board L6)."""
    now = now.replace(tzinfo=UTC) if now.tzinfo is None else now
    today = _events.local_day(now)
    per_day: dict[str, list[_Item]] = {}
    for it in _items(events, problem_concepts):
        if it.verdict is None or it.ev.get("kind") == "ask" or it.ev["day"] >= today:
            continue
        if it.concept == concept:
            per_day.setdefault(it.ev["day"], []).append(it)
        elif it.verdict == "correct" and concept in it.also:
            per_day.setdefault(it.ev["day"], []).append(_credit(it, concept))
    if not per_day:
        return 0.5
    scheduler, card, _ = rating._schedule(per_day)
    return _retrievability(scheduler, card, now)


def calibration(
    events: Iterable[dict],
    problem_concepts: Mapping[str, str | list[str]] | None = None,
) -> dict[str, tuple[int, int]]:
    """state -> (concept-days, passes): for each local day with a graded primary item on a
    concept, its state from the events before that day, and whether the day's first item was
    a pass (correct at hints ≤ 1). Read-only; one fold per graded day.

    shortcut: exam-aware retention is ignored for past states, fine for a coarse table."""
    events = list(events)
    first: dict[str, dict[str, _Item]] = {}  # day -> concept -> first primary graded item
    for it in _items(events, problem_concepts):
        if it.verdict is not None and it.concept and it.ev.get("kind") != "ask":
            first.setdefault(it.ev["day"], {}).setdefault(it.concept, it)
    out = dict.fromkeys(STATES, (0, 0))
    evs = placed(events)  # voids and remaps apply whenever they were logged
    for day in sorted(first):
        before, _ = fold(
            [e for e in evs if (e.get("day") or "") < day or e.get("kind") == "remap"],
            day,
            problem_concepts,
        )
        for c, it in first[day].items():
            s = before[c].state if c in before else "not_started"
            n, ok = out[s]
            out[s] = (n + 1, ok + (it.verdict == "correct" and it.hints <= 1))
    return out
