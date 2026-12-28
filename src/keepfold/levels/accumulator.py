"""The levels fold as a state that takes events one at a time, and its disk form.

`_Acc.feed` takes the log in (ts, id) order with the log's facts bound; `apply` takes events
already live and placed, as `fold` does. `result` reads the states as of a day without changing
the accumulator, and `dump` and `load` move it through foldcache's slot files."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import cast

from fsrs import Card

from .cells import _MEMO, _Cell, _chain, _record
from .facts import _Facts, _matters
from .items import _ask_fields, _Item, _Items
from .rating import _import_offset, _jitter, _new_scheduler, _retrievability
from .states import (
    CONFIDENT_MISS_DAYS,
    FOLD_VERSION,
    HIGH_RETENTION,
    RESOLVE_DAYS,
    RESOLVE_EXPOSURES,
    RETENTION,
    SOLID_GAP_DAYS,
    SOLID_PASS_DAYS,
    SOLID_REST_DAYS,
    SOLID_STABILITY,
    ConceptState,
    MistakeState,
)

__all__ = ("_Acc", "_AsOf")


@dataclass(frozen=True)
class _AsOf:
    """The day a fold is read as of: the date, and noon of it in UTC for the forgetting curve."""

    day: date
    noon: datetime

    @classmethod
    def at(cls, today: str) -> _AsOf:
        day = date.fromisoformat(today)
        return cls(day, datetime.combine(day, time(12), UTC))  # as rating._review_at stamps a day


def _seen(cell: _Cell, day: str | None) -> None:
    cell.last_seen = max(filter(None, (cell.last_seen, day)), default=None)


def _day_tuple(it: _Item, *, credit: bool) -> tuple:
    """The reduced item a cell keeps for a day: an `also` credit carries no verdict."""
    verdict = None if credit else it.verdict
    probe = it.probe and not credit
    return (
        credit,
        verdict,
        it.confidence,
        it.hints,
        it.item_type,
        it.warm,
        it.primed,
        it.verified,
        probe,
    )


def _open_by_concept(mistakes: dict[str, MistakeState]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for m, ms in sorted(mistakes.items()):
        if ms.status == "open":
            for c in ms.concepts:
                out.setdefault(c, []).append(m)
    return out


def _faded(miss_day: str, asof: _AsOf) -> bool:
    """A confident miss stops counting this many days on."""
    return (asof.day - date.fromisoformat(miss_day)).days >= CONFIDENT_MISS_DAYS


def _schedule_into(st: ConceptState, cell: _Cell, rec: dict, retention: float, asof: _AsOf) -> None:
    """The due date, interval, stability and retrievability from the memo's FSRS card."""
    scheduler, card, st.lapses, interval = rec["sched"][retention]
    last = date.fromisoformat(rec["last"])  # due is _review_at(last) + interval
    st.interval_days = interval + _jitter(st.id, len(cell.days), interval)
    st.next_due = (last + timedelta(days=st.interval_days)).isoformat()
    st.stability = round(card.stability, 2)
    st.retrievability = round(_retrievability(scheduler, card, asof.noon), 3)  # unjittered
    st.last_review = card.last_review


def _label(st: ConceptState, rec: dict | None, asof: _AsOf, *, has_evidence: bool) -> None:
    """The state name; `rec` is None for a concept with no graded day."""
    if not has_evidence:
        st.state = "not_started"
    elif rec is None:
        st.state = "unverified"
    elif _could_be_solid(st, last_graded=rec["loop"][5]):
        _solid_state(st, rec, asof)
        # Solid on the model's word alone still counts as Solid (nothing waits for a check),
        # but it is not proven: no pass day holds a verified correct
        st.ai_only = st.state in ("solid", "needs_refresh") and not rec["loop"][7]
        st.key_only = st.state == "solid" and rec["loop"][7] == "key"
        st.probe_failed = st.state == "solid" and rec["loop"][8]
    else:
        st.state = "learning"


def _could_be_solid(st: ConceptState, *, last_graded: str | None) -> bool:
    return bool(
        st.stability is not None
        and st.stability >= SOLID_STABILITY
        and st.pass_days >= SOLID_PASS_DAYS
        and last_graded is not None
        and st.last_pass_day == last_graded
        and st.depth_pass
    )


def _solid_state(st: ConceptState, rec: dict, asof: _AsOf) -> None:
    """Solid is shown after a real gap, not only predicted; before it the label waits
    for the check, and the check is due on `solid_after`."""
    assert st.next_due is not None  # a schedule set it before the state is judged
    if st.gap_pass:
        st.state = "solid" if asof.day <= date.fromisoformat(st.next_due) else "needs_refresh"
        return
    st.state = "learning"
    last_graded, first_pass = rec["loop"][5], rec["loop"][6]
    st.solid_after = max(
        date.fromisoformat(first_pass) + timedelta(days=SOLID_GAP_DAYS),
        date.fromisoformat(last_graded) + timedelta(days=SOLID_REST_DAYS),
    ).isoformat()
    if st.solid_after < st.next_due:  # one place, so every due view agrees
        st.next_due = st.solid_after
        st.interval_days = (date.fromisoformat(st.next_due) - date.fromisoformat(rec["last"])).days


def real_question(ev: dict) -> str | None:
    """The question an event asked, or None: empty, or an import's placeholder text
    ("Imported hand-off score ..."), which names no question."""
    q = ev.get("question")
    if not isinstance(q, str) or not q.strip():
        return None
    return None if ev.get("source") == "imported" or q.startswith("Imported hand-off") else q


class _Acc:
    """The levels fold as a state that takes events one at a time. `feed` takes the log
    in (ts, id) order with `facts` (see _Facts) bound; `apply` takes events already live and
    placed, as `fold` does. `result` is the fold's output as of a day, from this state."""

    def __init__(self, problem_concepts=None, version: int = FOLD_VERSION):
        self.version = version  # the fold rules (states.FOLD_VERSION); not stored with the state
        self.resolver = _Items(problem_concepts)
        self.first_live: str | None = None  # day of the first event that is not an import
        self.live: set[str] = set()  # concepts a live (not imported) correct or wrong grade hit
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
        """Take the log's facts (voids, remaps, regrades) the events are read against."""
        self.voided, self.at, self.moved, self.resolver.remap = (
            facts.voided,
            facts.at,
            facts.moved,
            facts.remap,
        )
        self.resolver.verified = facts.verified

    def cell(self, c: str) -> _Cell:
        """The concept's cell, made on first sight."""
        cell = self.cells.get(c)
        if cell is None:
            cell = self.cells[c] = _Cell()
        return cell

    def _add(self, cell: _Cell, day: str | None, t: tuple) -> None:
        cell.days.setdefault(cast(str, day), []).append(t)  # day: stamped by the server
        cell.key = _chain(cell.key, day, t)

    def _settle(self, ref) -> None:
        self.grade_refs.add(ref)
        if (c := self.open_asks.pop(ref, None)) is not None:
            self.ask_cnt[c] -= 1

    def feed(self, ev: dict) -> None:
        """Take one event of the log, in (ts, id) order."""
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
        """Take one event that is already live and placed."""
        kind = ev.get("kind")
        if kind == "ask":
            self.resolver.asks[ev["id"]] = _ask_fields(ev)
        elif kind == "grade":
            self._settle(ev.get("ref"))
        if (it := self.resolver.item(ev)) is not None:
            self._take(it)

    def _see(self, c: str, ev: dict, day: str | None) -> _Cell:
        """The concept's cell, its last-seen day and last question brought up to this event."""
        cell = self.cell(c)
        _seen(cell, day)
        if c and (q := real_question(ev)):  # ts order: last wins
            self.last_q[c] = q
        return cell

    def _open_ask(self, ev: dict, c: str | None) -> None:
        """An ask no grade has named yet is open on its concept."""
        if c is not None and ev["id"] not in self.grade_refs:
            self.open_asks[ev["id"]] = c
            self.ask_cnt[c] = self.ask_cnt.get(c, 0) + 1

    def _credit_also(self, it: _Item, day: str | None) -> None:
        """A correct answer credits each secondary concept with one Hard day item."""
        for a in it.also:
            sa = self.cell(a)
            _seen(sa, day)
            self.evidence.add(a)
            self._add(sa, day, _day_tuple(it, credit=True))

    def _note_live(self, it: _Item) -> None:
        """Remember the first live day and each concept a live grade (or credit) reached."""
        ev = it.ev
        if ev.get("source") == "imported":
            return
        day = ev.get("day")
        if day and (self.first_live is None or day < self.first_live):
            self.first_live = day
        if it.verdict is not None and it.concept is not None:
            self.live.add(it.concept)
            if it.verdict == "correct":
                self.live.update(it.also)

    def _take(self, it: _Item) -> None:
        n, self.n = self.n, self.n + 1
        ev, c = it.ev, it.concept
        day = ev.get("day")
        self._note_live(it)
        cell = self._see(c, ev, day) if c is not None else None
        if ev.get("kind") == "ask":
            self._open_ask(ev, c)
            return
        if c is not None:
            self.evidence.add(c)
            if it.taught and cell is not None:
                cell.taught_n, cell.last_taught_day = n, day
        if it.verdict is None:
            self._stuck(it)
            return
        if cell is not None:
            cell.attempts += 1
            cell.verdict_n = n
            self._add(cell, day, _day_tuple(it, credit=False))
        if it.verdict == "correct":  # a wrong never touches the also-concepts
            self._credit_also(it, day)
        self._mistaken(it)

    def _mistaken(self, it: _Item) -> None:
        """What a graded item does to the mistakes (all of it that does not touch a cell)."""
        if it.verdict in ("wrong", "partial"):
            self._open_mistakes(it)
        elif it.verdict == "correct":
            self._practise_mistakes(it)

    def _open_mistakes(self, it: _Item) -> None:
        """A wrong or partial answer reopens every mistake it names and counts it again."""
        for m in it.ev.get("mistakes") or []:
            self._reopen(m, it.concept, it.ev.get("day"))

    def _stuck(self, it: _Item) -> None:
        """A `stuck` log (keepfold_log kind=stuck) opens the mistake page it made on its concept."""
        p = it.ev.get("payload")
        if isinstance(p, dict) and p.get("kind") == "stuck" and isinstance(p.get("mistake"), str):
            self._reopen(p["mistake"], it.concept, it.ev.get("day"))

    def _reopen(self, m: str, concept: str | None, day: str | None) -> None:
        ms = self.mistakes.setdefault(m, MistakeState(m))
        ms.status, ms.count, ms.last_day, ms.exposures = "open", ms.count + 1, day, []
        if concept is not None and concept not in ms.concepts:
            ms.concepts.append(concept)

    def _practise_mistakes(self, it: _Item) -> None:
        """A correct answer is one exposure of each open mistake it targets; enough exposures on
        enough days resolve it."""
        day = it.ev.get("day")
        for m in it.ev.get("targets_mistakes") or []:
            ms = self.mistakes.get(m)
            if ms is None or ms.status != "open":
                continue
            ms.exposures.append(day)
            if len(ms.exposures) >= RESOLVE_EXPOSURES and len(set(ms.exposures)) >= RESOLVE_DAYS:
                ms.status = "resolved"

    def result(
        self,
        today: str,
        high: set[str] | frozenset[str] = frozenset(),
    ) -> tuple[dict[str, ConceptState], dict[str, MistakeState]]:
        """The states as of local day `today`; the schedule of a concept whose items did not
        change comes from `_MEMO`. Never changes the accumulator."""
        asof = _AsOf.at(today)
        mistakes = {
            m: MistakeState(
                ms.id, ms.status, ms.count, ms.last_day, list(ms.concepts), list(ms.exposures)
            )
            for m, ms in self.mistakes.items()
        }
        open_by_concept = _open_by_concept(mistakes)
        concepts = {
            c: self._concept_state(
                c,
                cell,
                asof,
                open_by_concept.get(c, []),
                HIGH_RETENTION if c in high else RETENTION,
            )
            for c, cell in self.cells.items()
        }
        return concepts, mistakes

    def _concept_state(
        self, c: str, cell: _Cell, asof: _AsOf, open_mistakes: list[str], retention: float
    ) -> ConceptState:
        """One concept's state as of a day, its schedule from the memo."""
        st = ConceptState(
            c,
            last_seen=cell.last_seen,
            attempts=cell.attempts,
            last_taught_day=cell.last_taught_day,
            asked_not_graded=self.ask_cnt.get(c, 0),
        )
        rec = _record(c, cell, retention) if cell.days else None
        if rec is not None:
            pass_days, last_pass_day, gap_pass, confident_miss, depth_pass, *_ = rec["loop"]
            st.pass_days, st.last_pass_day, st.gap_pass = pass_days, last_pass_day, gap_pass
            st.confident_miss, st.depth_pass = confident_miss, depth_pass
        if st.confident_miss and _faded(st.confident_miss, asof):
            st.confident_miss = None
        if rec is not None:
            _schedule_into(st, cell, rec, retention, asof)
        st.unchecked = cell.taught_n is not None and cell.taught_n > cell.verdict_n
        st.open_mistakes = open_mistakes
        _label(st, rec, asof, has_evidence=c in self.evidence)
        if rec is not None and self.version >= 2:
            self._spread_imported(st, rec)
        return st

    def _spread_imported(self, st: ConceptState, rec: dict) -> None:
        """A concept graded only by imports is first due no earlier than its own day in the
        IMPORT_SPREAD_DAYS after the first live event, so an import does not make every concept
        due at once. Only the due date moves: the level, stability and recall do not."""
        if st.id in self.live or self.first_live is None:
            return
        due = date.fromisoformat(self.first_live) + timedelta(days=_import_offset(st.id))
        assert st.next_due is not None  # the schedule is already set
        if due.isoformat() > st.next_due:
            st.next_due = due.isoformat()
            st.interval_days = (due - date.fromisoformat(rec["last"])).days

    # -- disk and checkpoint form: JSON-safe --

    def dump(self) -> dict:
        """The accumulator as JSON-safe data, for a slot file or a checkpoint."""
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
        resolver = self.resolver
        return {
            "pcs": resolver.problems,
            "remap": resolver.remap,
            "asks": resolver.asks,
            "solved": resolver.solved,
            "verified": sorted(resolver.verified),
            "touched": sorted(map(list, resolver.touched), key=repr),
            "primed": sorted(map(list, resolver.primed), key=repr),
            "graded": sorted(map(list, resolver.graded), key=repr),
            "n": self.n,
            "first_live": self.first_live,
            "live": sorted(self.live),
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
        """The accumulator `dump` wrote."""
        s = cls(d["pcs"])
        resolver = s.resolver
        resolver.remap, resolver.asks, resolver.solved = d["remap"], d["asks"], d["solved"]
        resolver.verified = set(d.get("verified", ()))
        resolver.touched = {tuple(x) for x in d["touched"]}
        resolver.primed = {tuple(x) for x in d["primed"]}
        resolver.graded = {tuple(x) for x in d["graded"]}
        s.n, s.evidence, s.last_q = d["n"], set(d["evidence"]), d["last_q"]
        s.first_live, s.live = d["first_live"], set(d["live"])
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
