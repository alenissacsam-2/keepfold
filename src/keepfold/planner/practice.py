"""Practice: the cold sweep, time budgets and mock papers."""

from __future__ import annotations

from datetime import date, datetime

from keepfold import levels
from keepfold.events import EventLog, local_day
from keepfold.planner.assessments import _upcoming, _weights, assessments
from keepfold.planner.states import is_due
from keepfold.planner.visibility import hidden
from keepfold.vault import invalid, is_private, read_notes

SWEEP_CAP = 10

# minutes per plan item: ESTIMATES, not measurements (council item 7 guessed recall ~1,
# application ~5, problem ~15). warmup is one recall question; asked and refresh are a recall
# question plus grading; unchecked and confident_miss are an application check that may re-teach
# a gap; track items are mostly problems; new means teaching a concept, then checking it.
# `problem` and `question` are mock-paper items with and without a problem anchor.
MINUTES = {
    "warmup": 1,
    "sweep": 1,
    "asked": 2,
    "refresh": 2,
    "unchecked": 5,
    "confident_miss": 5,
    "question": 5,
    "track": 15,
    "new": 15,
    "problem": 15,
}
MINUTES_MAX = 240  # the longest session a `minutes` input may ask for
PAPER_MINUTES, PAPER_PRESETS = 45, (15, 30, 45)  # the owner has not picked the default yet
UNKNOWN_DATE = "2026-10-01"  # the removed importer's placeholder day for undated rows


def sweep(
    vault,
    catalog,
    states,
    *,
    now: datetime,
    events: list[dict] | None = None,
) -> list[dict]:
    """A cold re-check of up to SWEEP_CAP concepts (ideas-r2 #3), as plan items.

    First the concepts whose only grade evidence is imported: every graded item (grade,
    self_report, solved problem_status) on them has `source: imported` or the UNKNOWN_DATE day.
    Then the most overdue other due concepts. Each group by placement weight (the highest
    `tests` weight any assessment gives the concept), then lowest recall / earliest due. The
    pick is interleaved so no two neighbours share a domain where the counts allow it.
    """
    day = local_day(now)
    events = list(EventLog(vault).iter_events()) if events is None else list(events)
    private = hidden(vault, catalog)
    concepts = {c for c, e in catalog.entries.items() if e.kind == "concept" and c not in private}
    real: dict[str, bool] = {}  # graded concept -> has evidence that is not imported
    for it in levels._items(events, levels.problem_concepts(vault)):
        if it.verdict is not None and it.concept in concepts:
            real[it.concept] = real.get(it.concept, False) or (
                it.ev.get("source") != "imported" and it.ev.get("day") != UNKNOWN_DATE
            )
    weight: dict[str, float] = {}
    for a in assessments(vault):
        for c, w in _weights(catalog, a["tests"]).items():
            weight[c] = max(weight.get(c, 0.0), w)

    def r(c):
        x = getattr(states.get(c), "retrievability", None)
        return 0.0 if x is None else x

    imported = sorted(
        (c for c, has in real.items() if not has), key=lambda c: (-weight.get(c, 0.0), r(c), c)
    )
    overdue = sorted(
        (c for c in concepts if real.get(c) and is_due(states.get(c), day)),
        key=lambda c: (-weight.get(c, 0.0), str(states[c].next_due or ""), c),
    )
    out = []
    for c in _interleave(catalog, (imported + overdue)[:SWEEP_CAP]):
        st = states.get(c)
        why = (
            "Only imported evidence"
            if c in imported
            else f"due {st.next_due}"
            if st.next_due
            else "Needs refresh"
        )
        out.append(
            {
                "kind": "sweep",
                "id": c,
                "title": catalog.entries[c].title,
                "state": st.state if st else "not_started",
                "why": why,
            }
        )
    return out


def _interleave(catalog, ids: list[str]) -> list[str]:
    """`ids` reordered so no two neighbours share a domain where the counts allow it; otherwise
    the given (priority) order is kept."""
    left, out, last = list(ids), [], None
    while left:
        doms = [catalog.entries[c].domain for c in left]
        top = max(dict.fromkeys(doms), key=doms.count)  # first-listed domain wins a tie
        # a domain holding over half of what is left must go now, or two of it end up adjacent
        if top != last and 2 * doms.count(top) > len(left):
            n = doms.index(top)
        else:
            n = next((i for i, d in enumerate(doms) if d != last), 0)
        out.append(left.pop(n))
        last = catalog.entries[out[-1]].domain
    return out


def check_minutes(minutes, presets: tuple[int, ...] | None = None) -> int | None:
    """A `minutes` input checked at the boundary: None, or a whole number 1..MINUTES_MAX (one
    of `presets` when given)."""
    if minutes is None:
        return None
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= MINUTES_MAX:
        raise invalid(f"minutes must be a whole number from 1 to {MINUTES_MAX}.")
    if presets and minutes not in presets:
        raise invalid(f"minutes must be one of {', '.join(map(str, presets))}.")
    return minutes


def estimate(items: list[dict]) -> int:
    """Estimated minutes for plan items (MINUTES; a 'more' pointer is no task: 0)."""
    return sum(
        i["minutes"]
        if "minutes" in i
        else 0
        if i.get("more")
        else MINUTES.get(i["kind"], MINUTES["question"])
        for i in items
    )


def fit(items: list[dict], minutes: int) -> list[dict]:
    """The plan cut to a time budget: items in their given order while the estimates fit, then
    the tail is dropped (never reordered). A first item longer than the whole budget is kept
    alone, so the top priority is never dropped for being big."""
    out = []
    for i in items:
        if out and estimate(out) + estimate([i]) > minutes:
            break
        out.append(i)
    return out


def budget_note(items: list[dict], minutes: int) -> str:
    return f"about {estimate(items)} of {minutes} min (estimate)"


def mock_paper(
    vault, catalog, states, *, now: datetime, minutes: int = PAPER_MINUTES
) -> list[dict]:
    """A practice paper's questions for the active assistant to write, as items {kind: paper,
    id, title, state, why, anchor, minutes}, fitted to `minutes`, domains interleaved.

    Concepts come from the soonest pending non-private assessment's `tests` weights, else (no
    such assessment) every concept with evidence. Rank: weight x (1 - recall now, + 1 with an
    open mistake), then lowest recall, then id. `anchor` is a non-private problem on the concept
    (unsolved first, each used once; the item is then a problem), else a resource covering it,
    else None. Private and hidden concepts never appear.
    """
    from keepfold.index import _edge_targets  # index imports planner

    day = date.fromisoformat(local_day(now))
    private = hidden(vault, catalog)
    target, weight = None, {}
    for a in _upcoming(vault, day):
        weight = {
            c: w for c, w in _weights(catalog, a["tests"]).items() if c not in private and w > 0
        }
        if not a["private"] and weight:
            target = a
            break
    if target is None:
        weight = {
            c: 1.0
            for c, e in catalog.entries.items()
            if e.kind == "concept" and c in states and c not in private
        }

    def recall(c):
        return levels.recall_at(states.get(c), now)

    def open_m(c):
        return bool(getattr(states.get(c), "open_mistakes", None))

    ranked = sorted(weight, key=lambda c: (-weight[c] * (1 - recall(c) + open_m(c)), recall(c), c))
    problems: dict[str, list[tuple[bool, str]]] = {}
    pcs = levels.problem_concepts(vault)
    for n in read_notes(vault, "problem"):
        if n.id not in private and not is_private(n):
            for c in pcs.get(n.id, []):
                problems.setdefault(c, []).append((n.fields.get("status") == "solved", n.id))
    resources: dict[str, str] = {}
    for n in read_notes(vault, "resource"):
        if not is_private(n):
            for c in _edge_targets(n.fields.get("covers") or []):
                resources[c] = min(resources.get(c, n.id), n.id)
    if target:
        n = target["days"]
        when = "today" if n == 0 else "tomorrow" if n == 1 else f"in {n} days"
        exam = f"{target['company'] or target['id']} test {when}"
    items, used = [], set()
    for c in ranked:
        prob = next((p for _, p in sorted(problems.get(c, [])) if p not in used), None)
        used.add(prob)
        st = states.get(c)
        why = (
            ([f"{exam} (weight {weight[c]:g})"] if target else [])
            + (["open mistake"] if open_m(c) else [])
            + [f"recall {recall(c):.0%}" if getattr(st, "last_review", None) else "not yet checked"]
        )
        items.append(
            {
                "kind": "paper",
                "id": c,
                "title": catalog.entries[c].title,
                "state": st.state if st else "not_started",
                "why": " · ".join(why),
                "anchor": prob or resources.get(c),
                "minutes": MINUTES["problem" if prob else "question"],
            }
        )
    kept = {i["id"]: i for i in fit(items, minutes)}
    return [kept[c] for c in _interleave(catalog, list(kept))]
