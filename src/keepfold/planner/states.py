"""Concept states for planning: the cached current states, due and ready, taught-not-checked,
and the questions a concept was last asked.

The states themselves are folded by `levels`; this module adds the exam-aware replay as of a
day, and the small rules several views share (what counts as due, ready or freshly taught).
"""

from __future__ import annotations

import time as clock
from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from datetime import date

from keepfold import flags, levels
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.levels import ConceptState
from keepfold.levels.accumulator import real_question
from keepfold.planner.assessments import exam_concepts
from keepfold.planner.visibility import hidden

UNCHECKED_DAYS = 7  # a concept leaves the "Taught, not yet checked" lane after this many days
STUDY_KINDS = ("ask", "grade", "taught")  # plus `log` events with an evidence payload kind


def _studied(ev: dict) -> bool:
    """Learning evidence, not an always-on ledger line (touch, need, access, journal...)."""
    payload = ev.get("payload")
    return ev.get("kind") in STUDY_KINDS or (
        ev.get("kind") == "log"
        and isinstance(payload, dict)
        and payload.get("kind") in levels.EVIDENCE_LOG_KINDS
    )


_KEPT: dict = {}  # vault root -> ((today, gen), made at, the answer): `current_states(keep=)`


def current_states(
    vault,
    today: str,
    catalog=None,
    events=None,
    keep=None,
) -> tuple[dict[str, ConceptState], dict]:
    """The one "current states" path: levels.replay with exam-aware retention as of `today`.

    `keep` = (gen, ttl_s), for the server's every-call refresh (the fold's own stat walks over
    the event files and the copy of every state cost 35 ms of every call at 20k pages): while
    `gen` (the caller's cue that something this process wrote moved: its vault writes and
    appended events) and `today` are the same and `ttl_s` has not passed, the last answer is
    returned as it is. An edit made outside this process shows after `ttl_s`, as an outside
    edit of a page does (RESCAN_S). The kept answer is shared: read it, never change it.
    With `events` nothing is kept (the caller's events are the input)."""
    if keep is not None and events is None:
        gen, ttl = keep
        want, hit = (today, gen), _KEPT.get(vault.root)
        if hit is not None and hit[0] == want and clock.monotonic() - hit[1] < ttl:
            return hit[2]
        made = clock.monotonic()  # before the fold: a write during it shows next time
        out = current_states(vault, today, catalog)
        _KEPT[vault.root] = (want, made, out)
        return out
    catalog = Catalog.load(vault) if catalog is None else catalog
    return levels.replay(
        vault, today=today, events=events, high_retention=exam_concepts(vault, catalog, today)
    )


_OVER_LOG: dict = {}  # (vault root, today, upto) -> (what it was folded from, the answer)


def states_over_log(vault, today: str, catalog, events: list[dict], upto: str | None = None):
    """`current_states(vault, today, catalog, events)` for `events` = the vault's whole log as
    `EventLog.iter_events` gave it, or only those dated `upto` or earlier. A fold of explicit
    events is never kept by the fold cache, and the reflect pack and the week summary each fold
    the log twice (5 s of 7 at 7k pages): this keeps the answer while the log (its view's digest
    and ledger), the exam set and the problems' concepts are the same. Read the answer, never
    change it. Events that are not the whole log are folded as given."""
    view = EventLog(vault).view()
    if len(events) != view.n:
        return current_states(vault, today, catalog, _upto(events, upto))
    high = frozenset(exam_concepts(vault, catalog, today))
    stamp = (view.token, view.digest(), high, repr(levels.problem_concepts(vault)))
    slot = (vault.root, today, upto)
    hit = _OVER_LOG.get(slot)
    if hit is None or hit[0] != stamp:
        hit = _OVER_LOG[slot] = (stamp, current_states(vault, today, catalog, _upto(events, upto)))
    return hit[1]


def _upto(events: list[dict], upto: str | None) -> list[dict]:
    return events if upto is None else [e for e in events if str(e.get("day", "")) <= upto]


def fresh_unchecked(states, day: date | str) -> list[str]:
    """Taught, not yet checked: newest taught first (ties by id), without concepts last taught
    more than UNCHECKED_DAYS before `day` (their state and other lanes stay). One rule for the
    planner lane, the start card and the session end card."""
    day = date.fromisoformat(day) if isinstance(day, str) else day

    def fresh(state):
        taught = getattr(state, "last_taught_day", None)
        return getattr(state, "unchecked", False) and (
            taught is None or (day - date.fromisoformat(taught)).days <= UNCHECKED_DAYS
        )

    ids = sorted(c for c, state in states.items() if fresh(state))
    # stable sort: equal days keep id order
    return sorted(
        ids, key=lambda c: getattr(states[c], "last_taught_day", None) or "", reverse=True
    )


def last_questions(vault, events: list[dict] | None = None) -> dict[str, str]:
    """concept -> the last question asked on it (ask or grade events), raw untrusted text:
    Today.md's offline cue. The caller escapes it."""
    if events is None:  # the log's resumable fold (foldcache) carries it
        return levels.last_questions(vault)
    out: dict[str, str] = {}
    for it in levels._items(events, levels.problem_concepts(vault)):  # ts order: last wins
        if it.concept and (question := real_question(it.ev)):
            out[it.concept] = question
    return out


def next_question(
    vault,
    catalog,
    states,
    day: str,
    events: list[dict] | None = None,
    *,
    prefer: AbstractSet[str] = frozenset(),
) -> dict | None:
    """The Student layer's one next retrieval question: a confident miss first, else the most
    overdue concept, that has a past question (last_questions) and is not hidden. {id, title,
    why, question (raw untrusted text; the caller wraps or escapes it)}. None outside the
    student edition. Concepts in `prefer`, and their prerequisites, come before the rest."""
    if flags.edition() != "student":
        return None
    asked = last_questions(vault, events)
    first = {
        *prefer,
        *(r for c in prefer if c in catalog.entries for r in catalog.entries[c].requires),
    }
    rows = [
        (c not in first, not st.confident_miss, str(st.next_due or "")[:10], c)
        for c, st in states.items()
        if c in asked and c in catalog.entries and (st.confident_miss or is_due(st, day))
    ]
    if rows:  # `hidden` walks the vault: only when a question is a candidate
        hide = hidden(vault, catalog)
        rows = [r for r in rows if r[3] not in hide]
    if not rows:
        return None
    _, no_miss, due, c = min(rows)
    return {
        "id": c,
        "title": catalog.entries[c].title,
        "question": asked[c],
        "why": f"confident miss on {states[c].confident_miss}"
        if not no_miss
        else "overdue" + (f" since {due}" if due else ""),
    }


def leech_why(st) -> str:
    """The line on a concept forgotten again and again: rewrite its note, do not drill it."""
    return (
        f"A topic you keep forgetting: forgotten {st.lapses} times after you learned it. "
        "Simplify or split its note."
    )


def is_due(st, day: str) -> bool:
    """Due on local day `day`: Needs refresh, or a next_due on or before it. Shared by the
    planner and keepfold_find(due)."""
    return st is not None and (
        st.state == "needs_refresh" or bool(st.next_due and str(st.next_due)[:10] <= day)
    )


def is_ready(state: str | None, concept, states: Mapping) -> bool:
    """Ready to learn: not yet learned (not Solid, not Needs refresh) and every prerequisite
    of the catalog entry `concept` is Solid or has SOLID_PASS_DAYS pass days (unlocking needs
    "learned", not the gap-checked "retained", so the sprint never waits a week). Shared by
    the planner and keepfold_find(ready)."""
    return state in ("not_started", "unverified", "learning") and all(
        getattr(states.get(r), "state", None) == "solid"
        or getattr(states.get(r), "pass_days", 0) >= levels.SOLID_PASS_DAYS
        for r in concept.requires
    )


def unchecked_prerequisites(concept, states: dict) -> list[str]:
    """The prerequisites of `concept` whose Solid rests on the model's verdicts alone (no checked
    pass, or a key the AI app wrote matched). For a ready concept these are what its unlock leaned
    on: the planner offers one checked answer on them first; the unlock itself never waits
    (see `is_ready`)."""
    return [
        r
        for r in concept.requires
        if getattr(states.get(r), "ai_only", False) or getattr(states.get(r), "key_only", False)
    ]
