"""Practice: the cold sweep, time budgets and mock papers.

`sweep` is a short re-check of what the vault only knows from imports or what is long overdue;
`estimate`, `fit` and `check_minutes` hold a plan to a time budget; `mock_paper` picks the
questions of a practice paper; the timed section papers (`timed_sections`, `check_sections`,
`section_trend`) hold the OA practice. All of them read notes and events and return plain items.
"""

from __future__ import annotations

from datetime import date, datetime

from keepfold import levels
from keepfold.events import EventLog, live, local_day
from keepfold.planner.assessments import _upcoming, _weights, assessments, days_phrase
from keepfold.planner.states import is_due
from keepfold.planner.visibility import hidden
from keepfold.vault import VaultError, invalid, is_private, read_notes

SWEEP_CAP = 10
# minutes per plan item: ESTIMATES, not measurements (an early guess: recall ~1, application ~5,
# problem ~15). warmup is one recall question; asked and refresh are a recall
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


# ---- the cold sweep -----------------------------------------------------------------------


def sweep(
    vault,
    catalog,
    states,
    *,
    now: datetime,
    events: list[dict] | None = None,
) -> list[dict]:
    """A cold re-check of up to SWEEP_CAP concepts, as plan items.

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
    real = _has_real_evidence(vault, events, concepts)
    weight = _placement_weights(vault, catalog)
    imported = sorted(
        (c for c, has in real.items() if not has),
        key=lambda c: (-weight.get(c, 0.0), _retrievability(states, c), c),
    )
    overdue = sorted(
        (c for c in concepts if real.get(c) and is_due(states.get(c), day)),
        key=lambda c: (-weight.get(c, 0.0), str(states[c].next_due or ""), c),
    )
    picked = _interleave(catalog, (imported + overdue)[:SWEEP_CAP])
    return [_sweep_item(c, catalog, states, only_imported=c in imported) for c in picked]


def _has_real_evidence(vault, events: list[dict], concepts: set[str]) -> dict[str, bool]:
    """Graded concept -> whether any of its evidence is not imported."""
    real: dict[str, bool] = {}
    for it in levels._items(events, levels.problem_concepts(vault)):
        if it.verdict is not None and it.concept in concepts:
            real[it.concept] = real.get(it.concept, False) or (
                it.ev.get("source") != "imported" and it.ev.get("day") != UNKNOWN_DATE
            )
    return real


def _placement_weights(vault, catalog) -> dict[str, float]:
    """Concept -> the highest `tests` weight any assessment gives it."""
    weight: dict[str, float] = {}
    for a in assessments(vault):
        for c, w in _weights(catalog, a["tests"]).items():
            weight[c] = max(weight.get(c, 0.0), w)
    return weight


def _retrievability(states, concept: str) -> float:
    """A concept's recall now, 0 when it has none."""
    recall = getattr(states.get(concept), "retrievability", None)
    return 0.0 if recall is None else recall


def _sweep_item(concept: str, catalog, states, *, only_imported: bool) -> dict:
    """One sweep plan item."""
    st = states.get(concept)
    why = (
        "Only imported evidence"
        if only_imported
        else f"due {st.next_due}"
        if st.next_due
        else "Needs refresh"
    )
    return {
        "kind": "sweep",
        "id": concept,
        "title": catalog.entries[concept].title,
        "state": st.state if st else "not_started",
        "why": why,
    }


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


# ---- time budgets -------------------------------------------------------------------------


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
    """The one-line "about N of M min" note under a fitted plan."""
    return f"about {estimate(items)} of {minutes} min (estimate)"


# ---- mock papers --------------------------------------------------------------------------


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
    day = date.fromisoformat(local_day(now))
    private = hidden(vault, catalog)
    target, weight = _paper_target(vault, catalog, states, private, day)

    def recall(c):
        return levels.recall_at(states.get(c), now)

    ranked = sorted(
        weight,
        key=lambda c: (-weight[c] * (1 - recall(c) + _has_open_mistake(states, c)), recall(c), c),
    )
    problems = _problem_anchors(vault, private)
    resources = _resource_anchors(vault)
    exam = (
        f"{target['company'] or target['id']} test {days_phrase(target['days'])}"
        if target
        else None
    )
    items, used = [], set()
    for c in ranked:
        problem = next((p for _, p in sorted(problems.get(c, [])) if p not in used), None)
        used.add(problem)
        items.append(
            _paper_item(
                c,
                catalog=catalog,
                states=states,
                recall=recall(c),
                weight=weight[c],
                exam=exam,
                anchor=problem,
                fallback_anchor=resources.get(c),
            )
        )
    kept = {i["id"]: i for i in fit(items, minutes)}
    return [kept[c] for c in _interleave(catalog, list(kept))]


def _has_open_mistake(states, concept: str) -> bool:
    return bool(getattr(states.get(concept), "open_mistakes", None))


def _paper_target(vault, catalog, states, private: set[str], day: date) -> tuple[dict | None, dict]:
    """(the soonest pending non-private assessment with weights, concept -> weight); with no
    such assessment, no target and every concept with a state at weight 1."""
    weight: dict = {}
    for a in _upcoming(vault, day):
        weight = {
            c: w for c, w in _weights(catalog, a["tests"]).items() if c not in private and w > 0
        }
        if not a["private"] and weight:
            return a, weight
    return None, {
        c: 1.0
        for c, e in catalog.entries.items()
        if e.kind == "concept" and c in states and c not in private
    }


def _problem_anchors(vault, private: set[str]) -> dict[str, list[tuple[bool, str]]]:
    """Concept -> [(solved, problem id)] of the non-private problems on it."""
    problems: dict[str, list[tuple[bool, str]]] = {}
    pcs = levels.problem_concepts(vault)
    for n in read_notes(vault, "problem"):
        if n.id not in private and not is_private(n):
            for c in pcs.get(n.id, []):
                problems.setdefault(c, []).append((n.fields.get("status") == "solved", n.id))
    return problems


def _resource_anchors(vault) -> dict[str, str]:
    """Concept -> the first (by id) non-private resource that covers it."""
    from keepfold.index import _edge_targets  # index imports planner

    resources: dict[str, str] = {}
    for n in read_notes(vault, "resource"):
        if not is_private(n):
            for c in _edge_targets(n.fields.get("covers") or []):
                resources[c] = min(resources.get(c, n.id), n.id)
    return resources


def _paper_item(
    concept: str,
    *,
    catalog,
    states,
    recall: float,
    weight: float,
    exam: str | None,
    anchor: str | None,
    fallback_anchor: str | None,
) -> dict:
    """One mock-paper question; a problem anchor makes it a (longer) problem item."""
    st = states.get(concept)
    why = (
        ([f"{exam} (weight {weight:g})"] if exam else [])
        + (["open mistake"] if _has_open_mistake(states, concept) else [])
        + [f"recall {recall:.0%}" if getattr(st, "last_review", None) else "not yet checked"]
    )
    return {
        "kind": "paper",
        "id": concept,
        "title": catalog.entries[concept].title,
        "state": st.state if st else "not_started",
        "why": " · ".join(why),
        "anchor": anchor or fallback_anchor,
        "minutes": MINUTES["problem" if anchor else "question"],
    }


# ---- timed section papers -----------------------------------------------------------------
# An online assessment (AMCAT, CoCubes, HackerRank) is a few timed sections. The app times the
# sitting and keeps what the student typed in afterwards; the questions are the platform's own.

# section id -> minutes, an AMCAT-like sitting; the page words the ids
TIMED_SECTIONS = {"quant": 20, "logical": 15, "verbal": 15, "coding": 30}
SECTION_QUESTIONS_MAX = 500
TREND_KEEP = 8  # sittings kept per section in the trend


def timed_sections() -> list[dict]:
    """The sections of a timed paper in order, as [{id, minutes}]."""
    return [{"id": s, "minutes": m} for s, m in TIMED_SECTIONS.items()]


def check_sections(sections) -> dict[str, dict[str, int]] | None:
    """A timed paper's per-section result checked at the boundary: None, or a non-empty
    {section: {correct, total, seconds}} with known sections, whole numbers, `total` 1 to
    SECTION_QUESTIONS_MAX, `correct` up to `total` and `seconds` up to the section's budget
    (counted in minutes, so a section cannot report more time than it had)."""
    if sections is None:
        return None
    if not isinstance(sections, dict) or not sections:
        raise invalid("sections must be an object with at least one section.")
    out = {}
    for name, row in sections.items():
        _check_section(name, row)
        out[name] = dict(row)
    return out


def _check_section(name, row) -> None:
    """One section's {correct, total, seconds} (see `check_sections`)."""
    if name not in TIMED_SECTIONS:
        raise invalid(f"section must be one of {', '.join(TIMED_SECTIONS)}.")
    if not isinstance(row, dict) or set(row) != {"correct", "total", "seconds"}:
        raise invalid(f"{name} needs correct, total and seconds.")
    if any(isinstance(v, bool) or not isinstance(v, int) for v in row.values()):
        raise invalid(f"{name}: correct, total and seconds are whole numbers.")
    if not 1 <= row["total"] <= SECTION_QUESTIONS_MAX:
        raise invalid(f"{name}: total is from 1 to {SECTION_QUESTIONS_MAX}.")
    if not 0 <= row["correct"] <= row["total"]:
        raise invalid(f"{name}: correct is from 0 to the total.")
    if not 0 <= row["seconds"] <= TIMED_SECTIONS[name] * 60:
        raise invalid(f"{name}: seconds is from 0 to {TIMED_SECTIONS[name] * 60}.")


def sections_score(sections: dict[str, dict[str, int]]) -> str:
    """The paper's score as typed marks, `correct/total` over every section."""
    correct = sum(r["correct"] for r in sections.values())
    return f"{correct}/{sum(r['total'] for r in sections.values())}"


def section_trend(events) -> dict[str, list[dict]]:
    """Per section, the last TREND_KEEP timed sittings, oldest first, as {day, correct, total,
    seconds}. A pure fold over the live `assessment_result` events of kind mock that carry
    `sections`; a row that does not pass `check_sections` (a hand-edited line) is skipped."""
    trend: dict[str, list[dict]] = {}
    for e in live(events):
        p = e.get("payload")
        if not (
            isinstance(p, dict)
            and p.get("kind") == "assessment_result"
            and p.get("assessment_kind") == "mock"
            and e.get("day")
        ):
            continue
        try:
            rows = check_sections(p.get("sections"))
        except VaultError:
            continue
        for name, row in (rows or {}).items():
            trend.setdefault(name, []).append({"day": e["day"], **row})
    return {name: rows[-TREND_KEEP:] for name, rows in trend.items()}
