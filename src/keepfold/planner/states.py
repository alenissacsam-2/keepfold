"""Concept states for planning: current states, due and ready, taught-not-checked, questions."""

from __future__ import annotations

import time as clock
from datetime import date

from keepfold import flags, levels
from keepfold.catalog import Catalog
from keepfold.levels import ConceptState
from keepfold.planner.assessments import exam_concepts
from keepfold.planner.visibility import hidden

UNCHECKED_DAYS = 7  # a concept leaves the "Taught, not yet checked" lane after this many days

STUDY_KINDS = ("ask", "grade", "taught")  # plus `log` events with an evidence payload kind


def _studied(ev: dict) -> bool:
    """Learning evidence, not an always-on ledger line (touch, need, access, journal...)."""
    p = ev.get("payload")
    return ev.get("kind") in STUDY_KINDS or (
        ev.get("kind") == "log"
        and isinstance(p, dict)
        and p.get("kind") in levels.EVIDENCE_LOG_KINDS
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

    `keep` = (gen, ttl_s), for the server's every-call refresh (R71 B8: the fold's own stat
    walks over the event files and the copy of every state cost 35 ms of every call at 20k
    pages): while `gen` (the caller's cue that something this process wrote moved: its vault
    writes and appended events) and `today` are the same and `ttl_s` has not passed, the last
    answer is returned as it is. An edit made outside this process shows after `ttl_s`, as an
    outside edit of a page does (RESCAN_S). The kept answer is shared: read it, never change it.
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


def fresh_unchecked(states, day: date | str) -> list[str]:
    """Taught, not yet checked: newest taught first (ties by id), without concepts last taught
    more than UNCHECKED_DAYS before `day` (their state and other lanes stay). One rule for the
    planner lane, the start card and the session end card."""
    day = date.fromisoformat(day) if isinstance(day, str) else day

    def fresh(st):
        t = getattr(st, "last_taught_day", None)
        return getattr(st, "unchecked", False) and (
            t is None or (day - date.fromisoformat(t)).days <= UNCHECKED_DAYS
        )

    ids = sorted(c for c, st in states.items() if fresh(st))
    # stable sort: equal days keep id order
    return sorted(
        ids, key=lambda c: getattr(states[c], "last_taught_day", None) or "", reverse=True
    )


def last_questions(vault, events: list[dict] | None = None) -> dict[str, str]:
    """concept -> the last question asked on it (ask or grade events), raw untrusted text:
    Today.md's offline cue (ideas-r2 #13). The caller escapes it."""
    if events is None:  # the log's resumable fold (foldcache) carries it
        return levels.last_questions(vault)
    out: dict[str, str] = {}
    for it in levels._items(events, levels.problem_concepts(vault)):  # ts order: last wins
        q = it.ev.get("question")
        if it.concept and isinstance(q, str) and q.strip():
            out[it.concept] = q
    return out


def next_question(
    vault, catalog, states, day: str, events: list[dict] | None = None
) -> dict | None:
    """The Student layer's one next retrieval question: a confident miss first, else the most
    overdue concept, that has a past question (last_questions) and is not hidden. {id, title,
    why, question (raw untrusted text; the caller wraps or escapes it)}. None outside the
    student edition."""
    if flags.edition() != "student":
        return None
    asked = last_questions(vault, events)
    rows = [
        (not st.confident_miss, str(st.next_due or "")[:10], c)
        for c, st in states.items()
        if c in asked and c in catalog.entries and (st.confident_miss or is_due(st, day))
    ]
    if rows:  # `hidden` walks the vault: only when a question is a candidate
        hide = hidden(vault, catalog)
        rows = [r for r in rows if r[2] not in hide]
    if not rows:
        return None
    plain, due, c = min(rows)
    return {
        "id": c,
        "title": catalog.entries[c].title,
        "question": asked[c],
        "why": f"confident miss on {states[c].confident_miss}"
        if not plain
        else "overdue" + (f" since {due}" if due else ""),
    }


def leech_why(st) -> str:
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


def is_ready(state: str | None, concept, states: dict) -> bool:
    """Ready to learn: not yet learned (not Solid, not Needs refresh) and every prerequisite
    of the catalog entry `concept` is Solid or has SOLID_PASS_DAYS pass days (unlocking needs
    "learned", not the gap-checked "retained", so the sprint never waits a week). Shared by
    the planner and keepfold_find(ready)."""
    return state in ("not_started", "unverified", "learning") and all(
        getattr(states.get(r), "state", None) == "solid"
        or getattr(states.get(r), "pass_days", 0) >= levels.SOLID_PASS_DAYS
        for r in concept.requires
    )
