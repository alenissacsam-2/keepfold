"""Remedial paths: when a learner misses a concept whose prerequisite is weak, say so.

A pure fold over the catalog's `requires` edges, the concept states and the live events; nothing
is stored. `route` answers "go back to <prerequisite> first" with the reason in plain words:
"you missed X twice since your last pass, and Y was never passed". Prime's Teacher card, the
Study tab and `keepfold_context` all read it, so they give one answer.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NamedTuple

from keepfold import events as _events
from keepfold.levels import SOLID_PASS_DAYS

LOW_RECALL = 0.5  # under this retrievability a prerequisite is likely forgotten
MAX_STEPS = 2  # prerequisites named at most
MAX_VISITED = 40  # prerequisites looked at at most (a cycle or a huge tree stays cheap)
MISS = ("wrong", "partial")  # the verdicts the fold opens a mistake for


class Step(NamedTuple):
    """One prerequisite to go back to: its id and why it is weak."""

    id: str
    why: str  # "was never passed", "needs a refresh" or "is likely forgotten"


class Route(NamedTuple):
    """Go back to `steps` before `concept`: it was missed `misses` times since its last pass."""

    concept: str
    misses: int
    steps: tuple[Step, ...]


def _is_miss(ev: dict) -> bool:
    raw = ev.get("payload")
    payload: dict = raw if isinstance(raw, dict) else {}
    if ev.get("kind") == "grade":
        return ev.get("verdict") in MISS
    if ev.get("kind") != "log":
        return False
    return payload.get("kind") == "stuck" or (
        payload.get("kind") == "self_report" and payload.get("verdict") in MISS
    )


def misses(events, concept: str, since: str | None) -> int:
    """The graded fails, wrong self-reports and `stuck` logs on `concept` after day `since` (its
    last pass day; None: ever). shortcut: a remapped event counts where it is written, as
    `prime.teacher.taught_facts` reads them; the fold's open mistakes are the exact count."""
    obj = f"concept:{concept}"
    return sum(
        1
        for ev in _events.live(events)
        if ev.get("object") == obj and _is_miss(ev) and str(ev.get("day") or "") > (since or "")
    )


def _weak(st) -> str | None:
    """Why a prerequisite with state `st` needs work first, or None when it holds: it unlocks
    as `planner.states.is_ready` reads it (Solid or enough pass days) and is not forgotten."""
    state, passes = getattr(st, "state", "not_started"), getattr(st, "pass_days", 0)
    if state == "needs_refresh":
        return "needs a refresh"
    if state != "solid" and passes < SOLID_PASS_DAYS:
        return "was never passed" if passes == 0 else "is not solid yet"
    recall = getattr(st, "retrievability", None)
    return "is likely forgotten" if recall is not None and recall < LOW_RECALL else None


def _below(catalog, concept: str) -> list[str]:
    """The prerequisites of `concept`, nearest first: breadth first over `requires`, cycle-safe,
    at most MAX_VISITED."""
    seen, queue = {concept: None}, list(catalog.entries[concept].requires)  # a dict keeps order
    while queue and len(seen) <= MAX_VISITED:
        r = queue.pop(0)
        if r not in seen and r in catalog.entries:
            seen[r] = None
            queue += catalog.entries[r].requires
    return [r for r in seen if r != concept]


def route(catalog, states: Mapping[str, Any], events, concept: str, may_name=None) -> Route | None:
    """The route back for `concept`, or None: it was not missed since its last pass, or no
    prerequisite is weak. A weak prerequisite that rests on a weak one is skipped for that one
    (go back to the root first). `may_name(id)`: whether the caller may name a prerequisite
    (None: any). Deterministic: the same vault gives the same route."""
    if concept not in catalog.entries:
        return None
    n = misses(events, concept, getattr(states.get(concept), "last_pass_day", None))
    weak = {r: why for r in _below(catalog, concept) if (why := _weak(states.get(r)))}
    roots = [
        Step(r, why)
        for r, why in weak.items()
        if not weak.keys() & set(_below(catalog, r)) and (may_name is None or may_name(r))
    ]
    return Route(concept, n, tuple(roots[:MAX_STEPS])) if n and roots else None


def says(r: Route, titles: dict[str, str]) -> str:
    """The route in one line: "Go back to A first: missed twice since your last pass; A was
    never passed". `titles` gives the (already safe) title of each id."""
    when = {1: "once", 2: "twice"}.get(r.misses, f"{r.misses} times")
    why = " and ".join(f"{titles[s.id]} {s.why}" for s in r.steps)
    names = " and ".join(titles[s.id] for s in r.steps)
    return f"Go back to {names} first: missed {when} since your last pass; {why}"
