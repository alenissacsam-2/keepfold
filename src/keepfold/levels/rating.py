"""Turn a concept's graded days into an FSRS card and a summary of the days.

In: per-day lists of `_Item`. Out: the card (stability, due date), its lapses, the pass-day
summary the Solid rule reads, and retrievability at a time. A day is one review: the cold block
of its answers sets the rating (see `_day_rating`). Pure: nothing is read from disk."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import UTC, date, datetime, time
from functools import cache

from fsrs import Card, Rating, Scheduler, State

from .items import _Item
from .states import (
    DEPTH,
    IMPORT_SPREAD_DAYS,
    JITTER,
    REMEDIATION_MAX_STABILITY,
    RETENTION,
    SOLID_GAP_DAYS,
    SOLID_REST_DAYS,
    ConceptState,
)

__all__ = (
    "_score",
    "_rating",
    "_pass_day",
    "_review_at",
    "_cold_block",
    "_day_rating",
    "_schedule",
    "_jitter",
    "_import_offset",
    "_credit",
    "_retrievability",
    "_CURVE",
    "recall_at",
    "_summarise",
    "_is_gap_pass",
    "_scan_items",
    "_new_scheduler",
)


def _score(it: _Item) -> float:
    if it.verdict == "correct":
        return 1.0 if it.hints <= 1 else 0.5
    return 0.5 if it.verdict == "partial" else 0.0


def _rating(it: _Item) -> Rating:
    if it.verdict == "wrong":
        return Rating.Again
    if it.verdict == "partial" or it.hints >= 2:
        return Rating.Hard
    if (
        it.hints == 0
        and not it.primed
        and (  # taught earlier that day: warm, never Easy
            it.confidence == 4
            or (
                it.item_type == "transfer" and isinstance(it.confidence, int) and it.confidence >= 3
            )
        )
    ):
        return Rating.Easy
    return Rating.Good


def _pass_day(primary: list[_Item]) -> bool:
    """Primary share ≥ 0.8 and no confidence-4 wrong."""
    return sum(map(_score, primary)) / len(primary) >= 0.8 and not any(
        i.verdict == "wrong" and i.confidence == 4 for i in primary
    )


def _review_at(day: str) -> datetime:
    """One FSRS review per local day at 12:00 UTC of that day, so consecutive days are exactly
    1 d apart (py-fsrs floors elapsed days; under 24 h is a same-day review)."""
    return datetime.combine(date.fromisoformat(day), time(12), UTC)


def _cold_block(primary: list[_Item]) -> list[_Item]:
    """The leading primary items before the first teaching (a `taught` or `also` credit on
    the concept that day); empty when the day starts warm."""
    if primary[0].warm:
        return []
    n = 1
    while n < len(primary) and not primary[n].primed:
        n += 1
    return primary[:n]


def _guarded(primary: list[_Item], card: Card) -> bool:
    """A long gap since the last review, or a mature card: a lapse there stays Again."""
    after_gap = (
        card.last_review is not None
        and (  # last_review is `_review_at` its day
            date.fromisoformat(primary[0].ev["day"]) - card.last_review.date()
        ).days
        >= SOLID_GAP_DAYS
    )
    return after_gap or (card.stability or 0) >= REMEDIATION_MAX_STABILITY


def _share_rating(batch: list[_Item]) -> Rating:
    """The cold block's rating by its pass share: all Easy is Easy, then 0.8, then 0.5."""
    if all(_rating(i) == Rating.Easy for i in batch):
        return Rating.Easy
    share = sum(map(_score, batch)) / len(batch)
    if share >= 0.8:
        return Rating.Good
    return Rating.Hard if share >= 0.5 else Rating.Again


def _batch_rating(primary: list[_Item], batch: list[_Item], guarded: bool) -> Rating:
    """The day's rating before the remediation rule: by the cold block, else by the first item."""
    if len(batch) >= 2:
        rating = _share_rating(batch)
        if rating == Rating.Hard and guarded and any(i.verdict == "wrong" for i in batch):
            return Rating.Again  # a lapse in the block: the same guards as remediation
        return rating
    if primary[0].warm:
        return min(map(_rating, primary))
    rating = _rating(primary[0])
    return Rating.Hard if rating > Rating.Hard and not _pass_day(primary) else rating


def _day_rating(items: list[_Item], card: Card) -> Rating:
    """Rate the day by its cold retrieval: the cold block is every primary item
    before the first teaching that day (a `taught` or `also` credit on the concept), starting
    only when nothing on the concept came earlier that local day. Later quiz questions are
    usually different questions, not retries, so the block is rated by its pass share: all Easy
    → Easy, ≥ 0.8 → Good, ≥ 0.5 → Hard, else Again; items after the teaching do not cap it.
    Items after teaching follow it, so they do not measure retention across the gap. A single
    cold item is rated alone (hints ≥ 2 already make it Hard), and Good/Easy on a day that is
    not a pass day is capped at Hard. With no cold item (taught first) the worst primary rating
    is used, as before. A day of `also` credit only is Hard. A day with a confidence-4 wrong is
    Again: a confident miss is never softened, so it never lengthens the interval. A wrong
    fixed later the same day (last primary correct at hints ≤ 1, after the cold block) is Hard
    while the card is new or below REMEDIATION_MAX_STABILITY and the last review is under
    SOLID_GAP_DAYS old: Hard after a long gap is read by FSRS as a hard-won recall at low R and
    inflates stability, so a lapse across a gap or on a mature card stays Again. The same guards
    hold inside the block: a Hard share that includes a wrong is Again across a gap or on a
    mature card (a cold right-then-wrong pair is still a lapse there)."""
    primary = [i for i in items if not i.credit]
    if not primary:
        return Rating.Hard
    if any(i.verdict == "wrong" and i.confidence == 4 for i in primary):
        return Rating.Again
    guarded = _guarded(primary, card)
    batch = _cold_block(primary)
    rating = _batch_rating(primary, batch, guarded)
    if (
        rating == Rating.Again
        and len(primary) > len(batch)  # the fix came after the block
        and primary[-1].verdict == "correct"
        and primary[-1].hints <= 1
        and not guarded
    ):
        return Rating.Hard
    return rating


def _schedule(
    per_day: dict[str, list[_Item]],
    retention: float = RETENTION,
) -> tuple[Scheduler, Card, int]:
    """One FSRS-6 card replayed with one review per local day (see `_day_rating`), and its
    lapses: days rated Again on a card in Review state that had a day rated above Again before.
    With no learning steps py-fsrs puts a card in Review after its first day whatever the
    rating, so the earlier non-Again day is what marks it learned (a miss while learning is not
    a lapse)."""
    scheduler = _new_scheduler(retention)
    card = Card(card_id=1)
    lapses, learned = 0, False
    for day in sorted(per_day):
        rating = _day_rating(per_day[day], card)
        lapses += rating == Rating.Again and learned and card.state == State.Review
        learned = learned or rating != Rating.Again
        card, _ = scheduler.review_card(card, rating, _review_at(day))
    return scheduler, card, lapses


def _jitter(concept: str, review_count: int, interval: int) -> int:
    """Days to shift a due date: ±JITTER of the interval, seeded by sha256 (`hash()` changes
    per process), only for intervals of 3 days or more."""
    if interval < 3:
        return 0
    u = int(hashlib.sha256(f"{concept}:{review_count}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    return round(interval * (2 * u - 1) * JITTER)


def _import_offset(concept: str) -> int:
    """Days after the first live event that an import-only concept is first due: a stable hash of
    its id mod IMPORT_SPREAD_DAYS (sha256, as `_jitter`; never random, never stored)."""
    return (
        int(hashlib.sha256(f"{concept}:import".encode()).hexdigest()[:8], 16) % IMPORT_SPREAD_DAYS
    )


def _credit(it: _Item, concept: str) -> _Item:
    return replace(it, concept=concept, verdict=None, also=[], credit=True)


def _retrievability(scheduler: Scheduler, card: Card, now: datetime) -> float:
    """FSRS-6 forgetting curve over fractional elapsed days (py-fsrs floors to whole days,
    so a review under 24 h ago would read R = 1)."""
    if card.last_review is None or card.stability is None:
        return 0.0
    t = max((now - card.last_review).total_seconds() / 86400, 0.0)
    decay = -scheduler.parameters[20]
    factor = 0.9 ** (1 / decay) - 1
    return (1 + factor * t / card.stability) ** decay


_CURVE = Scheduler()  # default FSRS-6 parameters: retention changes intervals, not the curve


def recall_at(st: ConceptState | None, when: datetime) -> float:
    """Retrievability of the fold's card (unjittered) at `when`; 0 with no reviews (no memory
    to forecast; `predicted_p` keeps its 0.5 prior for single-item forecasts)."""
    if st is None or st.last_review is None or st.stability is None:
        return 0.0
    card = Card(card_id=1, stability=st.stability, last_review=st.last_review)
    return _retrievability(_CURVE, card, when.replace(tzinfo=UTC) if when.tzinfo is None else when)


def _is_gap_pass(day: str, first_pass: str | None, last_graded: str | None) -> bool:
    """A gap pass: >= 7 days after the first pass day and >= 3 days off before it."""
    if first_pass is None:
        return False
    assert last_graded is not None  # a first pass day implies a graded one
    d = date.fromisoformat(day)
    return (d - date.fromisoformat(first_pass)).days >= SOLID_GAP_DAYS and (
        d - date.fromisoformat(last_graded)
    ).days >= SOLID_REST_DAYS


def _scan_items(
    items: list[_Item], day: str, confident_miss: str | None
) -> tuple[str | None, bool]:
    """A day's items: the confident miss after them (a correct on a later day clears one) and
    whether one passed at a depth the learner applied or transferred."""
    depth = False
    for i in items:
        if i.verdict == "wrong" and i.confidence == 4:
            confident_miss = day
        elif i.verdict == "correct" and i.hints <= 1 and confident_miss and day > confident_miss:
            confident_miss = None
        if i.verdict == "correct" and i.hints <= 1 and i.item_type in DEPTH:
            depth = True
    return confident_miss, depth


def _stronger(checked, items: list[_Item]):
    """`checked` after `items`: True (a click, external, kept) outranks "key" (the AI's own key)."""
    for i in items:
        if i.verified and i.verdict == "correct":
            checked = True if checked is True or i.verified is True else "key"
    return checked


def _summarise(per_day: dict[str, list[_Item]]) -> tuple:
    """The day loop of `fold`: (pass_days, last_pass_day, gap_pass, confident_miss, depth_pass,
    last_graded, first_pass, checked, probe_failed). `last_graded` is the last day with primary
    items; `also` credit never passes a day; `checked`: a pass day held a verified correct item;
    `probe_failed`: the latest graded probe (the skill in a changed form) was not a pass."""
    last_graded = first_pass = last_pass_day = confident_miss = None
    pass_days, gap_pass, depth_pass, checked, probe_failed = 0, False, False, False, False
    for day in sorted(per_day):
        items = [i for i in per_day[day] if not i.credit]
        if not items:
            continue
        for i in items:
            if i.probe and i.verdict is not None:
                probe_failed = i.verdict != "correct" or i.hints > 1
        gap = _is_gap_pass(day, first_pass, last_graded)
        last_graded = day
        confident_miss, depth = _scan_items(items, day, confident_miss)
        depth_pass = depth_pass or depth
        if _pass_day(items):
            pass_days, last_pass_day = pass_days + 1, day
            gap_pass = gap_pass or gap
            first_pass = first_pass or day
            checked = _stronger(checked, items)
    return (
        pass_days,
        last_pass_day,
        gap_pass,
        confident_miss,
        depth_pass,
        last_graded,
        first_pass,
        checked,
        probe_failed,
    )


@cache
def _new_scheduler(retention: float) -> Scheduler:
    """One scheduler per retention: it holds parameters only and no review changes it."""
    return Scheduler(
        desired_retention=retention, learning_steps=(), relearning_steps=(), enable_fuzzing=False
    )
