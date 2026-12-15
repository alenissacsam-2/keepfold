"""Levels as pure folds over events (SPEC §5, §15a.13, §15a.15-16, §15a.21, §0 U1).

Nothing here is stored: every state is recomputed from the event log on demand.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from operator import is_

from fsrs import Card, Rating, Scheduler, State

from keepfold import events as _events
from keepfold import foldcache
from keepfold.events import EventLog

STATES = ("not_started", "unverified", "learning", "needs_refresh", "solid")
GLYPH = {"not_started": "○", "unverified": "◌", "learning": "◐", "needs_refresh": "↻", "solid": "●"}
LABEL = {
    "not_started": "Not started",
    "unverified": "Unverified",
    "learning": "Learning",
    "needs_refresh": "Needs refresh",
    "solid": "Solid",
}
RETENTION, HIGH_RETENTION = 0.85, 0.90
RESOLVE_EXPOSURES, RESOLVE_DAYS = 3, 2
SOLID_STABILITY, SOLID_PASS_DAYS = 10.0, 2  # Solid needs FSRS stability ≥ 10 d and 2 pass days
SOLID_GAP_DAYS = 7  # (default) Solid also needs a pass day ≥ 7 days after the first pass day
SOLID_REST_DAYS = 3  # (default) ... and ≥ 3 days after the previous graded day
REMEDIATION_MAX_STABILITY = 10.0  # wrong-then-fixed is Hard only below this stability
JITTER = 0.05  # deterministic ± spread of due dates for intervals ≥ 3 d
DEPTH = ("application", "transfer")
# `log` payload kinds _items folds into learning evidence; keep in step with its checks.
# The planner's warm-up gap counts only these logs, not always-on ledger lines (touch, need...).
EVIDENCE_LOG_KINDS = ("taught", "self_report", "problem_status")
# Event kinds `_items` folds (`void` is applied earlier, by `placed`; `remap` through its map).
# Only these count as evidence, so a kind a later Keepfold adds never does (D7 1.5).
FOLD_KINDS = ("ask", "grade", "log", "taught")
LEECH_LAPSES = 5  # Anki's leech: forgotten this often after it was learned; rewrite, don't drill


@dataclass
class ConceptState:
    id: str
    state: str = "not_started"
    stability: float | None = None
    pass_days: int = 0
    depth_pass: bool = False
    last_pass_day: str | None = None
    interval_days: int | None = None
    next_due: str | None = None
    retrievability: float | None = None
    last_review: datetime | None = None  # the FSRS card's last review (in memory only)
    open_mistakes: list[str] = field(default_factory=list)
    unchecked: bool = False
    last_taught_day: str | None = None  # local day of the latest `taught` event
    asked_not_graded: int = 0
    attempts: int = 0
    last_seen: str | None = None
    confident_miss: str | None = None  # day of a recent confidence-4 wrong not yet passed
    gap_pass: bool = False  # a pass day ≥ SOLID_GAP_DAYS after the first, ≥ SOLID_REST_DAYS rest
    solid_after: str | None = None  # only the gap blocks Solid: a pass from this day would do
    lapses: int = 0  # days rated Again after the card was learned (`_schedule`); never cleared


def is_leech(st) -> bool:
    return getattr(st, "lapses", 0) >= LEECH_LAPSES


def gap_note(st) -> str:
    """The learner-facing reason when only the gap rule keeps a concept from Solid."""
    when = getattr(st, "solid_after", None)
    return f"one more check after a break (from {when})" if when else ""


@dataclass
class MistakeState:
    id: str
    status: str = "open"
    count: int = 0
    last_day: str | None = None
    concepts: list[str] = field(default_factory=list)
    exposures: list[str] = field(default_factory=list, repr=False)  # days since last occurrence


@dataclass
class _Item:
    """One normalised event: the concept it lands on and its verdict, if any."""

    ev: dict
    concept: str | None
    verdict: str | None = None
    hints: int = 0
    confidence: int | None = None
    taught: bool = False
    item_type: str | None = None  # recall | application | transfer; None reads as recall
    also: list[str] = field(default_factory=list)  # secondary concepts a correct credits
    credit: bool = False  # an `also` copy on a secondary concept: one Hard review, nothing else
    warm: bool = False  # the concept was already taught or exercised earlier this local day
    primed: bool = False  # ... taught or `also`-credited, not just graded (ends the cold block)


def _prefixed(value, prefix: str) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    return value if ":" in value else f"{prefix}:{value}"


def placed(events: Iterable[dict]) -> list[dict]:
    """The live events in (ts, id) order, each regrade (a self_report whose payload
    `regrade_of` names a voided grade: a spot-check flip, written by the server) moved to that
    grade's day, ts and place, so a verdict fixed later rates the day it was answered (B4)."""
    raw = sorted(events, key=lambda e: (e["ts"], e["id"]))
    voided = {e.get("ref") for e in raw if e.get("kind") == "void"}
    grades = {e["id"]: e for e in raw if e.get("kind") == "grade" and e["id"] in voided}
    out = []
    for e in _events.live(raw):
        pl = e.get("payload")
        r = (
            pl.get("regrade_of")
            if e.get("kind") == "log" and isinstance(pl, dict) and pl.get("kind") == "self_report"
            else None
        )
        o = grades.get(r) if isinstance(r, str) else None
        out.append(
            ((o or e)["ts"], (o or e)["id"], {**e, "day": o["day"], "ts": o["ts"]} if o else e)
        )
    return [e for *_, e in sorted(out, key=lambda t: t[:2])]


_ASK_KEYS = ("object", "problem", "also", "targets_mistakes", "item_type")


class _Items:
    """What a pass over placed events (live, regrades moved) remembers from one event to the
    next: the remap map, the asks, and the touched, primed, graded and solved sets. `item` turns
    one event into its `_Item`; `_items` runs a whole list through it, the levels accumulator
    one event at a time."""

    def __init__(self, problem_concepts: dict[str, str | list[str]] | None = None):
        self.problems = problem_concepts or {}
        self.remap: dict[str, str] = {}  # ref -> object, last one wins
        self.asks: dict[str, dict] = {}  # ask id -> its _ASK_KEYS fields
        self.touched: set[tuple[str | None, str | None]] = set()  # (concept, day) taught/graded
        self.primed: set[tuple[str | None, str | None]] = set()  # (concept, day) taught/credited
        self.solved: dict[str, str] = {}  # problem id -> first day it had a correct item
        self.graded: set[tuple[str | None, str | None]] = set()  # (problem id, day) with a grade

    def follow(self, obj: str | None) -> str | None:
        remap = self.remap
        if obj not in remap:  # nearly every object
            return obj
        seen = set()
        while obj in remap and obj not in seen:  # transitive, cycle-safe
            seen.add(obj)
            obj = remap[obj]
        return obj

    def concept_of(self, obj: str | None) -> str | None:
        obj = self.follow(obj)
        return obj.split(":", 1)[1] if isinstance(obj, str) and obj.startswith("concept:") else None

    def linked(self, pid: str | None) -> list[str]:  # a problem's concepts, primary first
        cs = self.problems.get(pid.split(":", 1)[1]) if pid else None
        return [cs] if isinstance(cs, str) else list(cs or [])

    def item(self, ev: dict) -> _Item | None:
        """Resolve one event's concept and pull out its verdict; None when it is not evidence."""
        kind = ev.get("kind")
        if kind not in FOLD_KINDS:  # remap, resume, close, open, change and any future kind
            return None
        if kind == "grade" and ev.get("ref") in self.asks:  # grade of a registered ask item
            ask = self.asks[ev["ref"]]
            ev = {**{k: ask[k] for k in _ASK_KEYS if k in ask}, **ev}
            if ask.get("targets_mistakes"):  # a grade may name its own too: take the union
                ev["targets_mistakes"] = list(
                    dict.fromkeys([*ask["targets_mistakes"], *(ev.get("targets_mistakes") or [])])
                )
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        pkind = payload.get("kind") if kind == "log" else None
        if pkind is not None and pkind not in EVIDENCE_LOG_KINDS:
            pkind = None  # touch, need, journal...: never taught, verdict or problem evidence

        def get(name, ev=ev, payload=payload):
            return ev.get(name, payload.get(name))

        obj = (
            ev.get("object")
            or _prefixed(payload.get("concept"), "concept")
            or ev.get("problem")
            or _prefixed(payload.get("problem"), "problem")
        )
        obj = self.follow(obj)
        on_problem = isinstance(obj, str) and obj.startswith("problem:")
        pid = obj if on_problem else _prefixed(get("problem"), "problem")
        concept = self.concept_of(
            _prefixed((self.linked(pid) or [None])[0], "concept") if on_problem else obj
        )
        raw = get("also") if isinstance(get("also"), list) else []
        also = [self.concept_of(_prefixed(a, "concept")) for a in [*raw, *self.linked(pid)[1:]]]

        item = _Item(
            ev,
            concept,
            taught=kind == "taught" or pkind == "taught",
            also=[a for a in dict.fromkeys(also) if a and a != concept],
        )
        day = ev.get("day")
        if kind == "grade" or pkind == "self_report":
            item.verdict = get("verdict")
            self.graded.add((pid, day))
        elif pkind == "problem_status" and payload.get("status") == "solved":
            # after that day's graded answer (a mock code phase) it is bookkeeping (board L2)
            item.verdict = None if pid and (pid, day) in self.graded else "correct"
        elif pkind == "problem_status" and payload.get("status") == "todo":
            return None  # a plan, not evidence
        if item.verdict not in ("correct", "partial", "wrong"):
            item.verdict = None
        item.hints = get("hints") if isinstance(get("hints"), int) else 0
        item.confidence = get("confidence")
        item.item_type = ev.get("item_type")
        if item.item_type is None and (get("problem") or pkind == "problem_status"):
            # solving a problem applies the concept; re-solving one already solved correctly
            # on an earlier day recalls a remembered solution (LEARN-7)
            item.item_type = (
                "recall" if day and pid in self.solved and self.solved[pid] < day else "application"
            )
        if kind != "ask":
            item.warm = (concept, day) in self.touched
            item.primed = (concept, day) in self.primed
            if item.taught or item.verdict is not None:
                self.touched.add((concept, day))
            if item.taught:
                self.primed.add((concept, day))
            if item.verdict == "correct":
                self.touched.update((a, day) for a in item.also)
                self.primed.update((a, day) for a in item.also)
                if pid:
                    self.solved.setdefault(pid, day)
        return item


_share: ContextVar[dict | None] = ContextVar("keepfold_levels_share", default=None)


@contextmanager
def sharing():
    """One rebuild's view of the log. Inside the block, `_items`, `fold` and `mistakes_as_of`
    over the same event objects and problem concepts read one resolved stream (void, regrade,
    remap and each event's concept done once) instead of resolving it again for each pass, and
    `planner.hidden` walks the vault once (it keeps its answer in the dict `shared()` gives).
    Nothing outlives the block; the log and the notes must not change while it is open."""
    token = _share.set({})
    try:
        yield
    finally:
        _share.reset(token)


def shared() -> dict | None:
    """The open `sharing()` block's dict (a pass keeps what it reads once under its own key), or
    None outside one."""
    return _share.get()


def _stream(
    events: Iterable[dict], problem_concepts: dict[str, str | list[str]] | None, share: bool = True
) -> tuple[list[dict], list[_Item | None], _Items]:
    """The placed events, each one's `_Item` (None when it is not evidence) and the `_Items`
    state after the last one. Shared inside `sharing()` while the events are the same objects."""
    events = events if isinstance(events, list) else list(events)
    pcs = problem_concepts or {}
    cache = _share.get() if share else None
    hit = cache.get("s") if cache is not None else None
    if (
        hit
        and hit[3] == pcs
        and len(hit[0]) == len(events)
        and all(map(is_, hit[0], events, strict=True))
    ):
        return hit[1], hit[2], hit[4]
    evs = placed(events)
    b = _Items(pcs)
    b.remap = {
        e["ref"]: e["object"]
        for e in evs
        if e.get("kind") == "remap" and e.get("ref") and e.get("object")
    }
    b.asks = {
        e["id"]: {k: e[k] for k in _ASK_KEYS if k in e} for e in evs if e.get("kind") == "ask"
    }
    its = [b.item(ev) for ev in evs]
    if cache is not None:
        cache["s"] = (list(events), evs, its, dict(pcs), b)  # a list of its own
    return evs, its, b


def _items(
    events: Iterable[dict],
    problem_concepts: dict[str, str | list[str]] | None,
) -> Iterator[_Item]:
    """Apply void, regrade and remap, resolve each event's concept, and pull out its verdict."""
    return (it for it in _stream(events, problem_concepts)[1] if it is not None)


def _score(it: _Item) -> float:
    if it.verdict == "correct":
        return 1.0 if it.hints <= 1 else 0.5
    return 0.5 if it.verdict == "partial" else 0.0


def _rating(it: _Item) -> Rating:
    if it.verdict == "wrong":
        return Rating.Again
    if it.verdict == "partial" or it.hints >= 2:
        return Rating.Hard
    if it.hints == 0 and (
        it.confidence == 4
        or (it.item_type == "transfer" and isinstance(it.confidence, int) and it.confidence >= 3)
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


def _day_rating(items: list[_Item], card: Card) -> Rating:
    """Rate the day by its cold retrieval (LEARN-2, G1): the cold block is every primary item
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
    after_gap = (
        card.last_review is not None
        and (  # last_review is `_review_at` its day
            date.fromisoformat(primary[0].ev["day"]) - card.last_review.date()
        ).days
        >= SOLID_GAP_DAYS
    )
    guarded = after_gap or (card.stability or 0) >= REMEDIATION_MAX_STABILITY
    batch = _cold_block(primary)
    if len(batch) >= 2:
        share = sum(map(_score, batch)) / len(batch)
        rating = (
            Rating.Easy
            if all(_rating(i) == Rating.Easy for i in batch)
            else Rating.Good
            if share >= 0.8
            else Rating.Hard
            if share >= 0.5
            else Rating.Again
        )
        if rating == Rating.Hard and guarded and any(i.verdict == "wrong" for i in batch):
            rating = Rating.Again  # a lapse in the block: the same guards as remediation
    elif primary[0].warm:
        rating = min(map(_rating, primary))
    else:
        rating = _rating(primary[0])
        if rating > Rating.Hard and not _pass_day(primary):
            rating = Rating.Hard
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
    scheduler = Scheduler(
        desired_retention=retention, learning_steps=(), relearning_steps=(), enable_fuzzing=False
    )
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


class _Cell:
    """One concept as the accumulator keeps it: counters and the reduced items of its graded
    days, plus `key`, a chained digest of those items in arrival order (what the day loop and
    the FSRS schedule depend on)."""

    __slots__ = ("last_seen", "attempts", "last_taught_day", "taught_n", "verdict_n", "days", "key")

    def __init__(self):
        self.last_seen: str | None = None
        self.attempts = 0
        self.last_taught_day: str | None = None
        self.taught_n: int | None = None  # item number of the latest `taught`
        self.verdict_n = -1  # item number of the latest verdict
        self.days: dict[str, list[tuple]] = {}  # day -> (credit, verdict, confidence, hints,
        self.key = ""  #                                   item_type, warm, primed) per item


def _chain(key: str, day: str | None, t: tuple) -> str:
    return hashlib.blake2b(f"{key}|{day}|{t!r}".encode(), digest_size=12).hexdigest()


def _item_of(day: str, concept: str, t: tuple) -> _Item:
    """The `_Item` `_day_rating` and `_schedule` read, back from its reduced tuple."""
    return _Item(
        {"day": day},
        concept,
        verdict=t[1],
        hints=t[3],
        confidence=t[2],
        item_type=t[4],
        credit=t[0],
        warm=t[5],
        primed=t[6],
    )


def _summarise(per_day: dict[str, list[_Item]]) -> tuple:
    """The day loop of `fold`: (pass_days, last_pass_day, gap_pass, confident_miss, depth_pass,
    last_graded, first_pass). `last_graded` is the last day with primary items; `also` credit
    never passes a day."""
    last_graded = first_pass = last_pass_day = confident_miss = None
    pass_days, gap_pass, depth_pass = 0, False, False
    for day in sorted(per_day):
        items = [i for i in per_day[day] if not i.credit]
        if not items:
            continue
        d = date.fromisoformat(day)
        # a gap pass: ≥ 7 days after the first pass day and ≥ 3 days off before it (§15a.25)
        gap = first_pass is not None and (
            (d - date.fromisoformat(first_pass)).days >= SOLID_GAP_DAYS
            and (d - date.fromisoformat(last_graded)).days >= SOLID_REST_DAYS
        )
        last_graded = day
        for i in items:  # a correct on a later day clears a confident miss (§15a.20)
            if i.verdict == "wrong" and i.confidence == 4:
                confident_miss = day
            elif (
                i.verdict == "correct" and i.hints <= 1 and confident_miss and day > confident_miss
            ):
                confident_miss = None
            if i.verdict == "correct" and i.hints <= 1 and i.item_type in DEPTH:
                depth_pass = True
        if _pass_day(items):
            pass_days, last_pass_day = pass_days + 1, day
            gap_pass = gap_pass or gap
            first_pass = first_pass or day
    return pass_days, last_pass_day, gap_pass, confident_miss, depth_pass, last_graded, first_pass


# Per concept, by the chained digest of its day items: the day loop, and the FSRS card for each
# retention. A digest names the items, so a hit is exact for any vault, state or day; it makes a
# new day or an exam date cost no `_schedule`, and a new item cost one concept's.
_MEMO: dict[str, dict] = {}
_MEMO_MAX = 8192


def _per_day(c: str, cell: _Cell) -> dict[str, list[_Item]]:
    return {day: [_item_of(day, c, t) for t in ts] for day, ts in cell.days.items()}


def _record(c: str, cell: _Cell, retention: float) -> dict:
    rec = _MEMO.get(cell.key)
    if rec is None:
        if len(_MEMO) >= _MEMO_MAX:
            for k in list(_MEMO)[: _MEMO_MAX // 2]:
                _MEMO.pop(k, None)
        per_day = _per_day(c, cell)
        rec = _MEMO[cell.key] = {"loop": _summarise(per_day), "last": max(per_day), "sched": {}}
    if retention not in rec["sched"]:
        scheduler, card, lapses = _schedule(_per_day(c, cell), retention)
        interval = (card.due.date() - date.fromisoformat(rec["last"])).days
        rec["sched"][retention] = (scheduler, card, lapses, interval)
    return rec


def _new_scheduler(retention: float) -> Scheduler:
    return Scheduler(
        desired_retention=retention, learning_steps=(), relearning_steps=(), enable_fuzzing=False
    )


class _Facts:
    """What the whole log says about the events in it, read once per view: the ids a void
    names, the remap map, and each regrade (a self_report whose `regrade_of` names a voided
    grade) as `placed` moves it, under that grade's id. A fold of a log in order needs these
    before the events they change, so they ride in the slot's `inputs`: when one changes the
    fold starts over."""

    __slots__ = ("voided", "remap", "at", "moved", "digest")

    def __init__(self, voided, remap, at, ooo=()):
        self.voided, self.remap, self.at = voided, remap, at
        self.moved = {r["id"] for rs in at.values() for r in rs}
        self.digest = hashlib.blake2b(
            json.dumps(
                [
                    sorted(v for v in voided if isinstance(v, str)),
                    sorted(remap.items()),
                    sorted(at.items()),
                    list(ooo),
                ],
                sort_keys=True,
                default=str,
            ).encode(),
            digest_size=16,
        ).hexdigest()


# The kinds whose events change what earlier events fold to (a void, a remap, a regrade: a
# self_report with `regrade_of`): `_facts` reads them, and a disk slot is not resumed over a tail
# that holds one (`cold_ok`). One set, so the two cannot drift; grade and ask are read by
# `_facts` too (`ooo`) but only append.
_BACK_KINDS = frozenset({"void", "remap", "log:self_report"})
_FACT_KINDS = _BACK_KINDS | {"grade", "ask"}
_FACTS: dict[str, tuple] = {}


def _facts(view) -> _Facts:
    key = (view.token.uid, view.gen, view.ledger, view.kinds(_FACT_KINDS))
    hit = _FACTS.get("last")
    if hit is not None and hit[0] == key:
        return hit[1]
    voided = {e.get("ref") for e in view.of_kinds(("void",))}
    remap = {
        e["ref"]: e["object"]
        for e in view.of_kinds(("remap",))
        if e["id"] not in voided and e.get("ref") and e.get("object")
    }
    regrades = [
        e
        for e in view.of_kinds(("log:self_report",))
        if e["id"] not in voided
        and isinstance(e.get("payload"), dict)
        and isinstance(e["payload"].get("regrade_of"), str)
    ]
    at: dict[str, list[dict]] = {}
    all_grades = view.of_kinds(("grade",))
    if regrades:
        targets = {e["payload"]["regrade_of"] for e in regrades}
        grades = {e["id"]: e for e in all_grades if e["id"] in voided and e["id"] in targets}
        for e in regrades:
            if (o := grades.get(e["payload"]["regrade_of"])) is not None:
                at.setdefault(o["id"], []).append({**e, "day": o["day"], "ts": o["ts"]})
    # asks a live grade names from before them (a clock behind): `start` folds those grades with
    # the ask, so the ask ids ride in the digest and a change of them starts the fold over
    asked = {e["id"]: (e["ts"], e["id"]) for e in view.of_kinds(("ask",)) if e["id"] not in voided}
    ooo = sorted(
        {
            r
            for g in all_grades
            if g["id"] not in voided
            and isinstance(r := g.get("ref"), str)
            and r in asked
            and asked[r] > (g["ts"], g["id"])
        }
    )
    facts = _Facts(voided, remap, at, ooo)
    _FACTS["last"] = (key, facts)
    return facts


def _matters(ev: dict) -> bool:
    """False for a `log` event `_Items.item` can do nothing with: no evidence kind and no
    object, problem, concept or also to land on (a touch, a chat_saved...)."""
    p = ev.get("payload")
    if not isinstance(p, dict):
        p = {}
    if p.get("kind") in EVIDENCE_LOG_KINDS:
        return True
    return bool(
        ev.get("object")
        or ev.get("problem")
        or ev.get("also")
        or p.get("concept")
        or p.get("problem")
        or p.get("also")
    )


class _Acc:
    """The levels fold as a state that takes events one at a time (R72). `feed` takes the log
    in (ts, id) order with `facts` (see _Facts) bound; `apply` takes events already live and
    placed, as `fold` does. `result` is the fold's output as of a day, from this state."""

    def __init__(self, problem_concepts=None):
        self.b = _Items(problem_concepts)
        self.n = 0  # items so far
        self.cells: dict[str, _Cell] = {}  # concept -> its counters and days, by first sight
        self.evidence: set[str] = set()
        self.mistakes: dict[str, MistakeState] = {}
        self.last_q: dict[str, str] = {}  # concept -> its last question, raw
        self.grade_refs: set = set()  # refs of every grade, voided ones too (they settle asks)
        self.open_asks: dict[str, str] = {}  # ask id -> concept, until a grade names it
        self.ask_cnt: dict[str, int] = {}  # concept -> open asks
        self.voided: set = set()
        self.at: dict[str, list[dict]] = {}
        self.moved: set[str] = set()

    def bind(self, facts: _Facts) -> None:
        self.voided, self.at, self.moved, self.b.remap = (
            facts.voided,
            facts.at,
            facts.moved,
            facts.remap,
        )

    def cell(self, c: str) -> _Cell:
        cell = self.cells.get(c)
        if cell is None:
            cell = self.cells[c] = _Cell()
        return cell

    def _add(self, cell: _Cell, day: str | None, t: tuple) -> None:
        cell.days.setdefault(day, []).append(t)
        cell.key = _chain(cell.key, day, t)

    def _settle(self, ref) -> None:
        self.grade_refs.add(ref)
        if (c := self.open_asks.pop(ref, None)) is not None:
            self.ask_cnt[c] -= 1

    def feed(self, ev: dict) -> None:
        k = ev.get("kind")
        if k == "void" or k == "remap":  # in the facts
            return
        eid = ev["id"]
        if eid in self.voided:
            if k == "grade":
                self._settle(ev.get("ref"))
                for r in self.at.get(eid, ()):  # its regrades take its place
                    self.apply(r)
            return
        if eid in self.moved or (k == "log" and not _matters(ev)):
            return
        self.apply(ev)

    def back_ref(self, ev: dict) -> bool:
        """An ask after a grade that names it: the grade was folded without it."""
        return (
            ev.get("kind") == "ask" and ev["id"] in self.grade_refs and ev["id"] not in self.voided
        )

    def apply(self, ev: dict) -> None:
        kind = ev.get("kind")
        if kind == "ask":
            self.b.asks[ev["id"]] = {k: ev[k] for k in _ASK_KEYS if k in ev}
        elif kind == "grade":
            self._settle(ev.get("ref"))
        if (it := self.b.item(ev)) is not None:
            self._take(it)

    def _take(self, it: _Item) -> None:
        n, self.n = self.n, self.n + 1
        ev, c = it.ev, it.concept
        kind, day = ev.get("kind"), ev.get("day")
        cell = None
        if c is not None:
            cell = self.cell(c)
            cell.last_seen = max(filter(None, (cell.last_seen, day)), default=None)
            q = ev.get("question")
            if c and isinstance(q, str) and q.strip():  # ts order: last wins
                self.last_q[c] = q
        if kind == "ask":
            if c is not None and ev["id"] not in self.grade_refs:
                self.open_asks[ev["id"]] = c
                self.ask_cnt[c] = self.ask_cnt.get(c, 0) + 1
            return
        if c is not None:
            self.evidence.add(c)
        if it.taught and c is not None:
            cell.taught_n, cell.last_taught_day = n, day
        if it.verdict is None:
            return
        if cell is not None:
            cell.attempts += 1
            cell.verdict_n = n
            self._add(
                cell,
                day,
                (False, it.verdict, it.confidence, it.hints, it.item_type, it.warm, it.primed),
            )
        if it.verdict == "correct":  # a wrong never touches the also-concepts
            for a in it.also:
                sa = self.cell(a)
                sa.last_seen = max(filter(None, (sa.last_seen, day)), default=None)
                self.evidence.add(a)
                self._add(
                    sa, day, (True, None, it.confidence, it.hints, it.item_type, it.warm, it.primed)
                )
        self._mistaken(it)

    def _mistaken(self, it: _Item) -> None:
        """What a graded item does to the mistakes (all of it that does not touch a cell)."""
        ev, c, day, mistakes = it.ev, it.concept, it.ev.get("day"), self.mistakes
        if it.verdict in ("wrong", "partial"):
            for m in ev.get("mistakes") or []:
                ms = mistakes.setdefault(m, MistakeState(m))
                ms.status, ms.count, ms.last_day, ms.exposures = "open", ms.count + 1, day, []
                if c is not None and c not in ms.concepts:
                    ms.concepts.append(c)
        elif it.verdict == "correct":
            for m in ev.get("targets_mistakes") or []:
                ms = mistakes.get(m)
                if ms is None or ms.status != "open":
                    continue
                ms.exposures.append(day)
                if (
                    len(ms.exposures) >= RESOLVE_EXPOSURES
                    and len(set(ms.exposures)) >= RESOLVE_DAYS
                ):
                    ms.status = "resolved"

    def result(
        self,
        today: str,
        high: set[str] | frozenset[str] = frozenset(),
    ) -> tuple[dict[str, ConceptState], dict[str, MistakeState]]:
        """The states as of local day `today`; the schedule of a concept whose items did not
        change comes from `_MEMO`. Never changes the accumulator."""
        today_d = date.fromisoformat(today)
        noon = datetime.combine(today_d, time(12)).astimezone(UTC)  # naive -> system zone
        mistakes = {
            m: MistakeState(
                ms.id, ms.status, ms.count, ms.last_day, list(ms.concepts), list(ms.exposures)
            )
            for m, ms in self.mistakes.items()
        }
        open_by_concept: dict[str, list[str]] = {}
        for m, ms in sorted(mistakes.items()):
            if ms.status == "open":
                for c in ms.concepts:
                    open_by_concept.setdefault(c, []).append(m)
        concepts: dict[str, ConceptState] = {}
        for c, cell in self.cells.items():
            st = concepts[c] = ConceptState(
                c,
                last_seen=cell.last_seen,
                attempts=cell.attempts,
                last_taught_day=cell.last_taught_day,
                asked_not_graded=self.ask_cnt.get(c, 0),
            )
            last_graded = first_pass = None
            rec = None
            if cell.days:
                rec = _record(c, cell, HIGH_RETENTION if c in high else RETENTION)
                (
                    st.pass_days,
                    st.last_pass_day,
                    st.gap_pass,
                    st.confident_miss,
                    st.depth_pass,
                    last_graded,
                    first_pass,
                ) = rec["loop"]
            if st.confident_miss and (today_d - date.fromisoformat(st.confident_miss)).days >= 7:
                st.confident_miss = None
            if rec is not None:
                scheduler, card, st.lapses, interval = rec["sched"][
                    HIGH_RETENTION if c in high else RETENTION
                ]
                last = date.fromisoformat(rec["last"])  # due is _review_at(last) + interval
                st.interval_days = interval + _jitter(c, len(cell.days), interval)
                st.next_due = (last + timedelta(days=st.interval_days)).isoformat()
                st.stability = round(card.stability, 2)
                st.retrievability = round(_retrievability(scheduler, card, noon), 3)  # unjittered
                st.last_review = card.last_review
            st.unchecked = cell.taught_n is not None and cell.taught_n > cell.verdict_n
            st.open_mistakes = open_by_concept.get(c, [])
            if c not in self.evidence:
                st.state = "not_started"
            elif not cell.days:
                st.state = "unverified"
            elif (
                st.stability >= SOLID_STABILITY
                and st.pass_days >= SOLID_PASS_DAYS
                and last_graded is not None
                and st.last_pass_day == last_graded
                and st.depth_pass
            ):
                if st.gap_pass:  # Solid is shown after a real gap, not only predicted (LEARN-1)
                    st.state = (
                        "solid" if today_d <= date.fromisoformat(st.next_due) else "needs_refresh"
                    )
                else:  # the label waits for the check, and the check is due on solid_after
                    st.state = "learning"
                    st.solid_after = max(
                        date.fromisoformat(first_pass) + timedelta(days=SOLID_GAP_DAYS),
                        date.fromisoformat(last_graded) + timedelta(days=SOLID_REST_DAYS),
                    ).isoformat()
                    if st.solid_after < st.next_due:  # one place, so every due view agrees
                        st.next_due = st.solid_after
                        st.interval_days = (
                            date.fromisoformat(st.next_due) - date.fromisoformat(rec["last"])
                        ).days
            else:
                st.state = "learning"
        return concepts, mistakes

    # -- disk and checkpoint form: JSON-safe --

    def dump(self) -> dict:
        memo = {}
        for cell in self.cells.values():
            rec = _MEMO.get(cell.key) if cell.days else None
            if rec is not None:
                memo[cell.key] = {
                    "loop": list(rec["loop"]),
                    "last": rec["last"],
                    "sched": {
                        repr(r): [card.to_dict(), lapses, interval]
                        for r, (_, card, lapses, interval) in rec["sched"].items()
                    },
                }
        b = self.b
        return {
            "pcs": b.problems,
            "remap": b.remap,
            "asks": b.asks,
            "solved": b.solved,
            "touched": sorted(map(list, b.touched), key=repr),
            "primed": sorted(map(list, b.primed), key=repr),
            "graded": sorted(map(list, b.graded), key=repr),
            "n": self.n,
            "evidence": sorted(self.evidence),
            "last_q": self.last_q,
            "mistakes": [
                [m, ms.status, ms.count, ms.last_day, ms.concepts, ms.exposures]
                for m, ms in self.mistakes.items()
            ],
            "grade_refs": sorted(r for r in self.grade_refs if isinstance(r, str)),
            "open_asks": self.open_asks,
            "ask_cnt": self.ask_cnt,
            "voided": sorted(v for v in self.voided if isinstance(v, str)),
            "at": self.at,
            "memo": memo,
            "cells": [
                [
                    c,
                    cell.last_seen,
                    cell.attempts,
                    cell.last_taught_day,
                    cell.taught_n,
                    cell.verdict_n,
                    cell.days,
                    cell.key,
                ]
                for c, cell in self.cells.items()
            ],
        }

    @classmethod
    def load(cls, d: dict) -> _Acc:
        s = cls(d["pcs"])
        b = s.b
        b.remap, b.asks, b.solved = d["remap"], d["asks"], d["solved"]
        b.touched = {tuple(x) for x in d["touched"]}
        b.primed = {tuple(x) for x in d["primed"]}
        b.graded = {tuple(x) for x in d["graded"]}
        s.n, s.evidence, s.last_q = d["n"], set(d["evidence"]), d["last_q"]
        s.mistakes = {
            m: MistakeState(m, status, count, last_day, concepts, exposures)
            for m, status, count, last_day, concepts, exposures in d["mistakes"]
        }
        s.grade_refs, s.open_asks, s.ask_cnt = set(d["grade_refs"]), d["open_asks"], d["ask_cnt"]
        s.at = d["at"]
        s.voided = set(d["voided"])
        s.moved = {r["id"] for rs in s.at.values() for r in rs}
        for c, last_seen, attempts, taught_day, taught_n, verdict_n, days, key in d["cells"]:
            cell = s.cells[c] = _Cell()
            cell.last_seen, cell.attempts, cell.last_taught_day = last_seen, attempts, taught_day
            cell.taught_n, cell.verdict_n, cell.key = taught_n, verdict_n, key
            cell.days = {day: [tuple(t) for t in ts] for day, ts in days.items()}
        for key, m in d["memo"].items():
            if key not in _MEMO:
                _MEMO[key] = {
                    "loop": tuple(m["loop"]),
                    "last": m["last"],
                    "sched": {
                        float(r): (_new_scheduler(float(r)), Card.from_dict(card), lapses, interval)
                        for r, (card, lapses, interval) in m["sched"].items()
                    },
                }
        return s


def fold(
    events: Iterable[dict],
    today: str,
    problem_concepts: dict[str, str | list[str]] | None = None,
    high_retention: set[str] | None = None,
) -> tuple[dict[str, ConceptState], dict[str, MistakeState]]:
    """Replay events into concept and mistake states as of local day `today`.

    `problem_concepts` maps a problem id to its concepts (primary first) or just its primary.

    Concepts in `high_retention` (tested by an exam soon) are scheduled at 0.90, others 0.85.
    This is the full fold, the reference the resumable one (`replay`) must equal.
    """
    events = list(events)
    evs, its, b = _stream(events, problem_concepts)
    acc = _Acc(problem_concepts)
    acc.b = b
    # a voided grade still settles its ask (B1): a void or a flip must not reopen it for good
    acc.grade_refs = {e.get("ref") for e in events if e.get("kind") == "grade"}
    for ev, it in zip(evs, its, strict=True):  # `apply`, with the items resolved already
        if ev.get("kind") == "grade":
            acc._settle(ev.get("ref"))
        if it is not None:
            acc._take(it)
    return acc.result(today, high_retention or frozenset())


def mistakes_as_of(
    events: Iterable[dict],
    day: str,
    problem_concepts: dict[str, str | list[str]] | None = None,
) -> dict[str, MistakeState]:
    """`fold(old, day, ...)[1]` for old = the events whose day is not after `day` (a missing day
    reads as before it): the mistakes as the log stood then, a later void, remap or regrade not
    yet written. The mistakes are a fold of the items alone, so when the items of `old` are the
    first ones of the whole log's (the usual case: days follow ts) they come from the shared
    stream; else `old` is resolved by itself."""
    events = events if isinstance(events, list) else list(events)
    old = [e for e in events if str(e.get("day", "")) <= day]
    evs, its, b = _stream(events, problem_concepts)
    evs_old = placed(old)
    k = len(evs_old)
    # the first k items are `old`'s own when the events are the same, and so are what an item
    # reads from the rest of the log: the remap map and the asks its grades name
    asks_old = {
        e["id"]: {key: e[key] for key in _ASK_KEYS if key in e}
        for e in evs_old
        if e.get("kind") == "ask"
    }
    remap_old = {
        e["ref"]: e["object"]
        for e in evs_old
        if e.get("kind") == "remap" and e.get("ref") and e.get("object")
    }
    if (
        k <= len(evs)
        and remap_old == b.remap
        and all(x is y or x == y for x, y in zip(evs_old, evs, strict=False))
        and all(
            b.asks.get(r) == asks_old.get(r)
            for ev in evs_old
            if ev.get("kind") == "grade" and (r := ev.get("ref")) in b.asks
        )
    ):
        its_old = its[:k]
    else:
        its_old = _stream(old, problem_concepts, share=False)[1]
    acc = _Acc(problem_concepts)
    for it in its_old:
        if it is not None and it.verdict is not None and it.ev.get("kind") != "ask":
            acc._mistaken(it)
    return acc.mistakes


def predicted_p(
    events: Iterable[dict],
    concept: str,
    now: datetime,
    problem_concepts: dict[str, str | list[str]] | None = None,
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
    scheduler, card, _ = _schedule(per_day)
    return _retrievability(scheduler, card, now)


def calibration(
    events: Iterable[dict],
    problem_concepts: dict[str, str | list[str]] | None = None,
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


# F1, in memory only, one vault at a time (a server has one; tests make hundreds), the slot
# replaced whole by one assignment:
# "problems": ((the vault root, its problem files' (path, mtime_ns, size)), problem_concepts)
_LAST: dict[str, tuple] = {}


class _AnyLog(frozenset):
    """The kind keys the levels fold reads: its own and every `log:<payload kind>`, because a
    log of any payload kind that names an object lands on a concept."""

    def __contains__(self, key) -> bool:
        return frozenset.__contains__(self, key) or (
            isinstance(key, str) and key.startswith("log:")
        )


SPEC = foldcache.Spec(
    "levels",
    ("keepfold.levels", "keepfold.events", "keepfold.foldcache"),
    _AnyLog({"ask", "grade", "taught", "void", "remap"}),
    "none",
    False,
)


class _Ctx:
    """What a levels `get` is given besides the view: the problem notes' concepts and the
    concepts of an exam soon."""

    __slots__ = ("view", "pcs", "high")

    def __init__(self, view, pcs, high):
        self.view, self.pcs, self.high = view, pcs or {}, frozenset(high or ())


class _Levels:
    """foldcache's Resumable for the levels fold. `today` is a day, then "|" and a digest of
    the exam concepts when there are some, or None for the last questions alone."""

    def start(self, ctx):
        s = _Acc(ctx.pcs)
        s.bind(_facts(ctx.view))
        # every live ask up front, as `fold` has them: a grade that sorts before its ask
        # still takes the ask's fields
        s.b.asks = {
            e["id"]: {k: e[k] for k in _ASK_KEYS if k in e}
            for e in ctx.view.of_kinds(("ask",))
            if e["id"] not in s.voided
        }
        return s

    def feed(self, s, ev):
        s.feed(ev)

    def back_ref(self, s, ev):
        return s.back_ref(ev)

    def finish(self, s, ctx, today):
        if today is None:
            return {}, {}, dict(s.last_q)
        day, _, _ = today.partition("|")
        return (*s.result(day, ctx.high), dict(s.last_q))

    def dump(self, s):
        return s.dump()

    def load(self, d):
        return _Acc.load(d)

    def inputs(self, ctx):
        """The problem notes' concepts, the facts of the log and the chain of views: a change
        of any starts the fold over."""
        return hashlib.blake2b(
            json.dumps(
                [ctx.pcs, _facts(ctx.view).digest, ctx.view.token.uid], sort_keys=True
            ).encode(),
            digest_size=16,
        ).hexdigest()

    def disk_inputs(self, ctx):
        """`inputs` for a disk slot, from the problem notes' concepts alone: a new process has
        no view to read the facts of the log from."""
        return hashlib.blake2b(
            json.dumps(ctx.pcs, sort_keys=True).encode(), digest_size=16
        ).hexdigest()

    def cold_ok(self, tail):
        """A tail a loaded state can take: no void, remap or regrade, whose effect reaches back
        over the events the state folded."""
        return not any(
            _events.kind_key(e) in _BACK_KINDS
            and (e.get("kind") != "log" or "regrade_of" in e["payload"])
            for e in tail
        )


foldcache.register(SPEC, _Levels())


def _folded(vault, today: str | None, high: Iterable[str] | None = None):
    """The cached fold of the vault's whole log: (concepts, mistakes, last questions)."""
    high = frozenset(high or ())
    token = (
        None
        if today is None
        else (
            today
            if not high
            else f"{today}|"
            + hashlib.blake2b("\n".join(sorted(high)).encode(), digest_size=8).hexdigest()
        )
    )
    pcs = problem_concepts(vault)
    if (hit := foldcache.cold(vault, SPEC, _Ctx(None, pcs, high), token)) is not None:
        return hit  # a disk slot and the event files' tails: no view built
    view = EventLog(vault).view()
    return foldcache.get(view, SPEC, _Ctx(view, pcs, high), token, vault)


def last_questions(vault) -> dict[str, str]:
    """concept -> the last question asked on it (ask or grade events), raw untrusted text."""
    return dict(_folded(vault, None)[2])


def replay(
    vault,
    today: str | None = None,
    events: Iterable[dict] | None = None,
    high_retention: set[str] | None = None,
) -> tuple[dict[str, ConceptState], dict[str, MistakeState]]:
    """Fold the vault's event log (or `events`); problem primaries come from problems/*.md.
    The log goes through foldcache: a day or exam change, or a few new events, costs little."""
    today = today or _events.local_day(datetime.now(UTC))
    if events is not None:
        return fold(events, today, problem_concepts(vault), high_retention)
    states, mistakes, _ = _folded(vault, today, high_retention)
    return _own(states), _own(mistakes)


def _own(states: dict) -> dict:
    """A copy the caller may change (new state objects, their own lists, dicts and sets): the
    cache keeps its states as folded. A fraction of deepcopy's cost; the field types are pinned
    by tests/test_replay_cache.py so a new mutable kind cannot slip past."""
    out = {}
    for k, st in states.items():
        st = out[k] = copy.copy(st)
        for name, v in vars(st).items():
            if isinstance(v, (list, dict, set)):
                setattr(st, name, copy.copy(v))
    return out


def problem_concepts(vault) -> dict[str, list[str]]:
    """problem id -> its concept ids, primary first (the rest earn `also` credit)."""
    from keepfold.index import _edge_targets  # index imports levels

    files = []
    for e in vault.note_entries("problem"):  # the listing's data, as Index._scan reads it
        try:
            st = e.stat()  # before the parse: a change after it misses next time
        except OSError:
            continue
        files.append((e.path, st.st_mtime_ns, st.st_size))
    sig = (vault.root, files)
    hit = _LAST.get("problems")
    if hit is None or hit[0] != sig:
        hit = _LAST["problems"] = (
            sig,
            {
                note.id: cs
                for note in vault.iter_notes("problem")
                if (cs := _edge_targets(note.fields.get("concepts") or []))
            },
        )
    return {k: list(v) for k, v in hit[1].items()}  # the caller's own copy
