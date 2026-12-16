"""The levels fold as a state that takes events one at a time, and its disk form."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

from fsrs import Card

from .cells import _MEMO, _Cell, _chain, _record
from .facts import _Facts, _matters
from .items import _ASK_KEYS, _Item, _Items
from .rating import _jitter, _new_scheduler, _retrievability
from .states import (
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

__all__ = ("_Acc",)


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
