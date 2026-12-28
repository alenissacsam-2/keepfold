"""Today's plan, the week summary and Next up, folded from concept states, plans, exams and events.

Order of Today: unchecked (newest taught first, 7 days at most), asked, confident miss, warm-up,
then refreshes and plan steps grouped by subject (a named topic's subject, then the most recently
studied subject first), then re-solves of solved problems whose concept is due (at most 3, inside
the cap), new. Warm-up + refresh + new share the cap; the others are uncapped. A
plan (a track note) is an ordered list of steps with no dates: its next STEPS_SHOWN undone steps
show, then a pointer to the track. Switching subjects only pauses a plan: nothing is "behind".
`short` mode takes 5: confident misses, then concepts an exam within 2 days tests, then the
normal order. When a due concept builds on (`requires`, transitively) a concept that is due,
Needs refresh or Learning, that ancestor leads the refreshes with one reason line, at most one a
plan.

Everything here is a fold over states, notes and events: nothing is stored, and a private
subject never shows in any lane.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from keepfold import levels
from keepfold.catalog import Catalog
from keepfold.confusion import confused_with, contrast_hint
from keepfold.events import KINDS, EventLog, live, local_day
from keepfold.levels import ConceptState
from keepfold.planner.assessments import (
    WINDOW,
    _concepts,
    _day,
    _upcoming,
    _weights,
    assessments,
    days_phrase,
    readiness,
    recall_on_day,
)
from keepfold.planner.holdout import held, mark_started
from keepfold.planner.plans import _subject, plans
from keepfold.planner.practice import sweep
from keepfold.planner.states import (
    _studied,
    current_states,
    fresh_unchecked,
    is_due,
    is_ready,
    leech_why,
    unchecked_prerequisites,
)
from keepfold.planner.visibility import hidden, hidden_mistakes
from keepfold.vault import is_private, read_notes

CAP, SHORT_CAP = 15, 5
RESOLVE_MAX = 3  # solved problems come back to re-solve, at most this many a day
SHORT_EXAM_DAYS = 2  # short mode pulls concepts an exam this close tests to the front
WARMUP_GAP, WARMUP_MAX, NEW_MAX = 2, 5, 2
STEPS_SHOWN = 3  # next undone steps per plan, in the learner's order; then a "more" item
NO_PLAN_MODES = (
    "home",
    "log",
    "about",
    "week",
    "capture",
    "reflect",
    "project",
    "save",
    "history",
    "mock",
)


# ---- recency ------------------------------------------------------------------------------


def last_active(
    vault, catalog, events: list[dict], pcs: dict | None = None, tracks: list[dict] | None = None
) -> dict[str, dict]:
    """subject -> {ts, day} of the latest study on it: a grade, ask, taught or evidence log on
    one of its concepts or problems, or a touch naming it, one of its pages or its plan. A
    pure fold over events and notes; `tracks` is plans() when the caller already has it."""
    pcs = levels.problem_concepts(vault) if pcs is None else pcs
    tracks = plans(vault, catalog, pcs=pcs) if tracks is None else tracks
    of_track = {t["id"]: t["subject"] for t in tracks}
    out: dict[str, dict] = {}
    for it in levels._items([e for e in events if "ts" in e and "id" in e], pcs):
        touched = _touched_ids(it.ev)
        if touched is not None:
            for page_id in touched:
                _note_study(out, of_track, _subject(catalog, page_id, pcs), it.ev)
        elif it.concept and _studied(it.ev):
            _note_study(out, of_track, _subject(catalog, it.concept), it.ev)
    return out


def _touched_ids(ev: dict) -> list[str] | None:
    """The ids a `touch` log event names, or None when the event is no touch."""
    payload = ev.get("payload")
    if ev.get("kind") == "log" and isinstance(payload, dict) and payload.get("kind") == "touch":
        return [i for i in payload.get("ids") or [] if isinstance(i, str)]
    return None


def _note_study(out: dict, of_track: dict, subject, ev: dict) -> None:
    """Record `ev` as the latest study of `subject` (a plan's id stands for its subject)."""
    subject = of_track.get(subject, subject)
    ts = str(ev.get("ts") or "")
    if subject and ts > out.get(subject, {}).get("ts", ""):
        out[subject] = {"ts": ts, "day": ev.get("day")}


def _by_recency(subjects: list, last: dict[str, dict]) -> list:
    """`subjects` most recently studied first; never studied last; ties keep the given order."""
    return sorted(subjects, key=lambda s: last.get(s, {}).get("ts", ""), reverse=True)


# ---- Today --------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Plan:
    """What one `today` call reads, shared by its lanes."""

    vault: object
    catalog: Catalog
    states: dict
    day: date
    private: set[str]  # no lane may show a private subject

    def state_of(self, concept_id):
        st = self.states.get(concept_id)
        return st.state if st else ("not_started" if concept_id in self.catalog.entries else None)

    def item(self, kind, concept_id, why, title=None) -> dict:
        """One plan item; `title` defaults to the catalog entry's."""
        if title is None:
            entry = self.catalog.entries.get(concept_id)
            title = entry.title if entry else concept_id
        return {
            "kind": kind,
            "id": concept_id,
            "title": title,
            "state": self.state_of(concept_id),
            "why": why,
            "subject": _subject(self.catalog, concept_id),
        }


def today(
    vault,
    catalog,
    states,
    *,
    now: datetime,
    mode: str = "learn",
    topic: str | None = None,
    events: list[dict] | None = None,
    cap: int = CAP,
) -> list[dict]:
    """Today's plan: items {kind, id, title, state, why}; `state` is None for non-concepts.

    kind is unchecked | asked | confident_miss | track | warmup | refresh | new, in that order.
    """
    if mode in NO_PLAN_MODES:
        return []
    if mode == "sweep":
        return sweep(vault, catalog, states, now=now, events=events)
    day = date.fromisoformat(local_day(now))
    events = list(EventLog(vault).iter_events()) if events is None else list(events)
    mark_started(vault, events)
    # held-out concepts (study.holdout) are skipped like private ones: no lane lists them
    plan = _Plan(vault, catalog, states, day, hidden(vault, catalog) | held(states))
    out = _carried_lanes(plan)
    pcs = levels.problem_concepts(vault)
    tracks = plans(vault, catalog, plan.private, pcs)
    active = last_active(vault, catalog, events, pcs, tracks)
    review = mode == "review"  # a review has no plan steps, warm-up or new concepts
    steps, on_track = ([], set()) if review else _track_lanes(plan, tracks)
    taken = {i["id"] for i in out + steps} | plan.private
    warm = [] if review else _warmup_lane(plan, events, taken, cap)
    taken |= {i["id"] for i in warm}

    upcoming = _upcoming(vault, day)
    exam_clock = _exam_clock(catalog, upcoming)
    due = {c for c, st in states.items() if is_due(st, day.isoformat())}
    topic_ids = set(_concepts(catalog, topic)) if topic else set()
    boost = _risk_boost(vault, catalog, events, day, exam_clock)
    ranked = _ranked_refreshes(
        plan, due=due, exam_clock=exam_clock, boost=boost, taken=taken, topic_ids=topic_ids
    )
    ready = [] if review else _ready_ids(plan, upcoming, taken, topic_ids, on_track)
    room = max(cap - len(warm), 0)
    new_slots = min(NEW_MAX, len(ready), room)  # keep 1-2 slots for new topics inside the cap
    first, refresh, new = _refresh_lanes(
        plan, ranked, ready, new_slots, _RefreshCtx(due, taken, exam_clock, pcs, room - new_slots)
    )
    by_subject = _by_subject(catalog, refresh + steps, active, topic_ids)
    listed = {i["id"] for i in out + warm + first + refresh + steps + new}
    check = _lead_check(plan, new, listed)
    left = max(cap - len(warm) - len(first) - len(refresh) - len(new) - len(check), 0)
    resolves = (
        []
        if review
        else _resolve_lane(
            plan,
            due=due,
            boost=boost,
            pcs=pcs,
            events=events,
            slots=min(RESOLVE_MAX, left),
        )
    )
    out += warm + first + by_subject + resolves + check + new
    _mark_leeches(out, states)
    _mark_confused(out, plan, events, pcs)
    return _tired_evening(out, upcoming, catalog) if mode == "short" else out


def _risk_boost(vault, catalog, events: list[dict], day: date, exam_clock: dict) -> dict:
    """concept -> how much a refresh is raised: the exam clock's weights and `_weak_boost`."""
    boost = _weak_boost(vault, catalog, events, day)
    for concept, (weight, _) in exam_clock.items():
        boost[concept] = max(boost.get(concept, 0.0), weight)
    return boost


def _ranked_refreshes(plan, *, due, exam_clock, boost, taken, topic_ids) -> list[str]:
    """The concepts to refresh, a named topic's first, then the riskiest: the due ones and those
    the exam clock pulls in (only graded concepts; Not started and Unverified exam concepts
    enter through `new`)."""
    pulled = {c for c in exam_clock if plan.state_of(c) in ("learning", "needs_refresh")}
    return sorted(
        (c for c in due | pulled if c not in taken),
        key=lambda c: (c not in topic_ids, -_risk(plan, c, boost), c),
    )


def _by_subject(catalog, items: list[dict], active: dict, topic_ids: set[str]) -> list[dict]:
    """Refreshes and plan steps by subject: a named topic's subject first, then the most
    recently studied (a paused subject just sinks); ties, and each subject's refreshes, keep
    the risk order; a refresh in a subject with no plan is a group of its own."""
    groups = _group_by_subject(items)
    named = {_subject(catalog, c) for c in topic_ids}
    order = sorted(_by_recency(list(groups), active), key=lambda s: s not in named)
    return [i for s in order for i in groups[s]]


def _mark_leeches(items: list[dict], states: dict) -> None:
    """A leech keeps its place; its why says to rewrite the note, not drill it."""
    for i in items:
        if levels.is_leech(states.get(i["id"])):
            i["why"] = leech_why(states[i["id"]])


def _mark_confused(items: list[dict], plan: _Plan, events: list[dict], pcs: dict) -> None:
    """A concept the learner keeps mixing up with another gets a contrast line in its why."""
    pairs = confused_with([e for e in events if "ts" in e and "id" in e], pcs)
    for i in items:
        top = pairs.get(i["id"])
        if not top:
            continue
        other_id = top[0][0]
        other = plan.catalog.entries.get(other_id)
        if other and other_id not in plan.private:
            i["why"] = f"{i['why']} {contrast_hint(other.title)}"


def _carried_lanes(plan: _Plan) -> list[dict]:
    """The uncapped lanes: taught but unchecked, asked but not graded, confident misses."""
    visible = sorted((c, st) for c, st in plan.states.items() if c not in plan.private)
    out = [
        plan.item("unchecked", c, _taught_why(_taught_age(plan, plan.states[c])))
        for c in fresh_unchecked(dict(visible), plan.day)
    ]
    out += [
        plan.item("asked", c, f"{st.asked_not_graded} asked, not graded")
        for c, st in visible
        if st.asked_not_graded
    ]
    seen = {i["id"] for i in out}
    out += [
        plan.item("confident_miss", c, f"confident miss on {st.confident_miss}")
        for c, st in visible
        if getattr(st, "confident_miss", None) and c not in seen
    ]
    return out


def _taught_age(plan: _Plan, st) -> int | None:
    """Days since the concept was taught, None when it never was."""
    return (plan.day - date.fromisoformat(st.last_taught_day)).days if st.last_taught_day else None


def _taught_why(days: int | None) -> str:
    if days is None:
        return "Taught, not yet checked"
    when = "today" if days == 0 else "yesterday" if days == 1 else f"{days} days ago"
    return f"Taught {when}, not yet checked"


def _track_lanes(plan: _Plan, tracks: list[dict]) -> tuple[list[dict], set[str]]:
    """Each plan's next steps, then its pointer, plans in vault order; and every id the plans
    link (the concepts that are on a plan)."""
    steps: list[dict] = []
    on_track: set[str] = set()
    for track in tracks:
        on_track.update(track["links"])
        steps += _track_lane(plan, track)
    return steps, on_track


def _track_lane(plan: _Plan, track: dict) -> list[dict]:
    """One plan's next STEPS_SHOWN undone steps, then a pointer to the plan (no count)."""
    subject = track["subject"]
    lane = [
        {**plan.item("track", s["id"], track["title"], s["title"]), "subject": subject}
        for s in track["steps"][:STEPS_SHOWN]
    ]
    if len(track["steps"]) > STEPS_SHOWN:
        pointer = plan.item("track", None, track["title"], f"More steps are in {track['title']}")
        lane.append({**pointer, "subject": subject, "more": track["id"]})
    return lane


def _warmup_lane(plan: _Plan, events: list[dict], taken: set[str], cap: int) -> list[dict]:
    """After a break of WARMUP_GAP days, the most recently seen concepts as a warm-up."""
    studied = [e["day"] for e in events if _studied(e) and e.get("day")]
    last = _day(max(studied)) if studied else None
    if not (last and (plan.day - last).days >= WARMUP_GAP):
        return []
    recent = sorted(
        (st for st in plan.states.values() if st.last_seen and st.id not in taken),
        key=lambda st: (st.last_seen, st.id),
        reverse=True,
    )
    return [
        plan.item("warmup", st.id, "Warm-up after a break") for st in recent[: min(WARMUP_MAX, cap)]
    ]


def _exam_clock(catalog, upcoming: list[dict]) -> dict[str, tuple[float, str]]:
    """concept -> (its heaviest weight, the soonest exam's why) over the exams within WINDOW."""
    exam_clock: dict[str, tuple[float, str]] = {}
    for a in upcoming:
        if a["days"] > WINDOW:
            continue
        when = days_phrase(a["days"])
        why = f"a private test {when}" if a["private"] else f"{a['company'] or a['id']} test {when}"
        for concept, weight in _weights(catalog, a["tests"]).items():
            known = exam_clock.get(concept)
            exam_clock[concept] = (max(weight, known[0]), known[1]) if known else (weight, why)
    return exam_clock


def _risk(plan: _Plan, concept: str, boost: dict[str, float]) -> float:
    """How urgent a refresh is: the chance it is forgotten, raised by its boost."""
    st = plan.states.get(concept) or ConceptState(concept)
    recall = getattr(st, "retrievability", None)
    if recall is not None:
        base = 1 - recall
    elif st.last_pass_day and st.interval_days:
        base = (plan.day - date.fromisoformat(st.last_pass_day)).days / st.interval_days
    else:
        base = 1.0  # never passed: treat as fully at risk
    return base * (1 + boost.get(concept, 0.0))


def _ready_ids(plan, upcoming, taken, topic_ids, on_track) -> list[str]:
    """Concepts ready to learn, a named topic's first, then those on a plan, then those an
    upcoming exam tests."""
    tested = {c for a in upcoming for c in _weights(plan.catalog, a["tests"])}
    ready = [
        e.id
        for e in plan.catalog.entries.values()
        if e.kind == "concept"
        and e.id not in taken
        and is_ready(plan.state_of(e.id), e, plan.states)
    ]
    ready.sort(key=lambda c: (c not in topic_ids, c not in on_track, c not in tested))
    return ready


@dataclass(frozen=True)
class _RefreshCtx:
    """What the refresh lane reads besides the plan."""

    due: set[str]
    taken: set[str]
    exam_clock: dict
    pcs: dict
    slots: int  # refresh places left after the new concepts


def _refresh_lanes(
    plan: _Plan, ranked: list[str], ready: list[str], new_slots: int, ctx: _RefreshCtx
) -> tuple[list[dict], list[dict], list[dict]]:
    """(the leading refresh, the other refreshes, the new concepts), within the cap."""
    shown_ids = ranked[: ctx.slots]
    lead = (
        _weak_ancestor(
            plan.catalog,
            plan.states,
            shown_ids,
            due=ctx.due,
            taken=ctx.taken,
            day=plan.day.isoformat(),
        )
        if ctx.slots >= 2
        else None
    )
    if lead:  # the ancestor leads, inside the cap; the concept that lapsed stays
        ancestor, lapsed = lead
        rest = [x for x in shown_ids if x != ancestor]
        if len(rest) >= ctx.slots:
            rest.remove(next(x for x in reversed(rest) if x != lapsed))
        shown_ids = [ancestor, *rest]
    models = _solved_models(plan, ctx.pcs) if shown_ids else {}
    refresh = [
        {
            **plan.item("refresh", c, _refresh_why(plan, ctx.exam_clock, c)),
            **({"model": models[c][1]} if c in models else {}),
        }
        for c in shown_ids
    ]
    shown = {i["id"] for i in refresh}
    new = [plan.item("new", c, "Ready to learn") for c in ready if c not in shown][:new_slots]
    first = []
    if lead:
        first, refresh = refresh[:1], refresh[1:]
        first[0]["why"] = (
            f"{first[0]['title']} first: {plan.catalog.entries[lead[1]].title} builds on it"
        )
    return first, refresh, new


def _lead_check(plan: _Plan, new: list[dict], listed: set[str]) -> list[dict]:
    """The soft gate: a new concept unlocked off a prerequisite that is Solid on the model's
    word alone is led by one checked answer on that prerequisite (at most one per plan, never
    a block: the new concept stays offered). Gone once a checked pass exists."""
    for item in new:
        for r in unchecked_prerequisites(plan.catalog.entries[item["id"]], plan.states):
            if r not in listed and r not in plan.private:
                return [plan.item("refresh", r, "Needs one checked answer")]
    return []


def _refresh_why(plan: _Plan, exam_clock: dict, concept: str) -> str:
    if concept in exam_clock:
        return exam_clock[concept][1]
    st = plan.states.get(concept)
    if getattr(st, "ai_only", False) or getattr(st, "key_only", False):  # no answer was checked
        return "Needs one checked answer"
    if getattr(
        plan.states.get(concept), "solid_after", None
    ):  # only the gap check keeps it off Solid
        return "One more check after a break"
    next_due = getattr(plan.states.get(concept), "next_due", None)
    return f"due {next_due}" if next_due else "Needs refresh"


def _resolve_lane(
    plan: _Plan, *, due: set[str], boost: dict, pcs: dict, events, slots: int
) -> list[dict]:
    """Solved problems whose linked concept is due come back as `Re-solve` refreshes, riskiest
    concept first, after the concept reviews. A problem attempted since its concept's last review
    is not due again yet. Private problems and concepts never show."""
    picks = _resolve_picks(plan, due, pcs)
    if slots <= 0 or not picks:
        return []
    attempted = _attempt_days(events, pcs)
    picks.sort(key=lambda p: (-_risk(plan, p[1], boost), p[0]))
    fresh = [p for p in picks if not _attempted_since(attempted, p[0], plan.states[p[1]])]
    return [_resolve_item(plan, *p) for p in fresh[:slots]]


def _resolve_picks(plan: _Plan, due: set[str], pcs: dict) -> list[tuple[str, str, str]]:
    """(problem id, its first due concept, its title) for each shown solved problem."""
    out = []
    for n in read_notes(plan.vault, "problem"):
        if n.fields.get("status") != "solved" or n.id in plan.private or is_private(n):
            continue
        concepts = [c for c in pcs.get(n.id, []) if c in due and c not in plan.private]
        if concepts:
            out.append((n.id, concepts[0], str(n.fields.get("title") or n.id)))
    return out


def _attempted_since(attempted: dict[str, str], pid: str, st) -> bool:
    """True when an answer or solve on `pid` is on or after its concept's last review day."""
    if pid not in attempted:
        return False
    review = st.last_review
    return attempted[pid] >= (review.date().isoformat() if review else "")


def _resolve_item(plan: _Plan, pid: str, concept: str, title: str) -> dict:
    entry = plan.catalog.entries.get(concept)
    why = f"{entry.title if entry else concept} is due"
    return {
        **plan.item("refresh", pid, why, title=f"Re-solve {title}"),
        "state": plan.state_of(concept),  # the problem has no level; its concept's shows
        "subject": _subject(plan.catalog, concept),
    }


def _attempt_days(events, pcs: dict) -> dict[str, str]:
    """problem id -> the latest local day an answer or a solve was logged on it."""
    out: dict[str, str] = {}
    for it in levels._items(events, pcs):
        pid = _problem_of(it.ev) if it.verdict is not None else None
        day = it.ev.get("day") or ""
        if pid and day > out.get(pid, ""):
            out[pid] = day
    return out


def _problem_of(ev: dict) -> str | None:
    """The problem an event lands on: its `object`, else its `problem` field.
    shortcut: a remap of a problem id is not followed here, upgrade if remaps grow past rare use."""
    raw = ev.get("payload")
    payload: dict = raw if isinstance(raw, dict) else {}
    obj = ev.get("object")
    if isinstance(obj, str) and obj.startswith("problem:"):
        return obj.removeprefix("problem:")
    pid = ev.get("problem", payload.get("problem"))
    return pid.removeprefix("problem:") if isinstance(pid, str) and pid else None


def _solved_models(plan: _Plan, pcs: dict) -> dict[str, tuple[str, str]]:
    """A refresh names one problem already solved under the concept: the oldest `solved_on`
    first (undated last), ties by id. concept -> (sort key, problem id)."""
    models: dict[str, tuple[str, str]] = {}
    for n in read_notes(plan.vault, "problem"):
        if n.fields.get("status") == "solved" and n.id not in plan.private and not is_private(n):
            key = (str(n.fields.get("solved_on") or "~"), n.id)
            for c in pcs.get(n.id, []):
                models[c] = min(models.get(c, key), key)
    return models


def _group_by_subject(items: list[dict]) -> dict:
    groups: dict = {}
    for i in items:
        groups.setdefault(i["subject"], []).append(i)
    return groups


def _tired_evening(out: list[dict], upcoming: list[dict], catalog) -> list[dict]:
    """Short mode: confident misses, then concepts an exam within SHORT_EXAM_DAYS tests, then
    the normal order; one item per concept, at most SHORT_CAP."""
    soon = {
        c for a in upcoming if a["days"] <= SHORT_EXAM_DAYS for c in _weights(catalog, a["tests"])
    }
    picked, ids = [], set()
    for n in (
        [n for n, i in enumerate(out) if i["kind"] == "confident_miss"]
        + [n for n, i in enumerate(out) if i["id"] in soon]
        + list(range(len(out)))
    ):
        key = out[n]["id"] if out[n]["id"] is not None else n  # free-text plan steps: by slot
        if key not in ids and not out[n].get("more"):  # 5 items to do, not a pointer
            ids.add(key)
            picked.append(out[n])
    return picked[:SHORT_CAP]


def _weak_boost(vault, catalog, events: list[dict], today: date) -> dict[str, float]:
    """For 14 days after an assessment_result, a fail boosts its tested concepts by their
    weights and each felt_weak entry boosts its concepts by 1."""
    tests = {a["id"]: a["tests"] for a in assessments(vault)}
    out: dict[str, float] = {}
    for e in live(events):
        result = _recent_result(e, today)
        if result is None:
            continue
        failed = result.get("outcome") == "fail"
        boosts = _weights(catalog, tests.get(result.get("assessment"))) if failed else {}
        for name in result.get("felt_weak") or []:
            for c in _concepts(catalog, name):
                boosts[c] = max(boosts.get(c, 0.0), 1.0)
        for c, x in boosts.items():
            out[c] = max(out.get(c, 0.0), x)
    return out


def _recent_result(event: dict, today: date) -> dict | None:
    """The payload of an assessment_result event from the last WINDOW days, else None."""
    payload, day = event.get("payload"), _day(event.get("day"))
    if (
        isinstance(payload, dict)
        and payload.get("kind") == "assessment_result"
        and day is not None
        and 0 <= (today - day).days < WINDOW
    ):
        return payload
    return None


def _weak_ancestor(
    catalog, states, ids: list[str], *, due: set[str], taken: set[str], day: str
) -> tuple[str, str] | None:
    """(ancestor, concept) for the first due concept in `ids` with a `requires` ancestor
    (nearest first) that is due, Needs refresh or Learning, and not already listed or private
    (`taken`): a lapse often sits in what the concept builds on. One per plan."""
    for concept in ids:
        if concept in due:
            ancestor = _lapsed_ancestor(catalog, states, concept, taken, day)
            if ancestor is not None:
                return ancestor, concept
    return None


def _lapsed_ancestor(catalog, states, concept: str, taken: set[str], day: str) -> str | None:
    """The nearest prerequisite of `concept` that is due or Learning and not `taken`."""
    seen, queue = {concept}, list(getattr(catalog.entries.get(concept), "requires", []))
    while queue:
        ancestor = queue.pop(0)
        if ancestor in seen or (entry := catalog.entries.get(ancestor)) is None:
            continue
        seen.add(ancestor)
        st = states.get(ancestor)
        if ancestor not in taken and (is_due(st, day) or getattr(st, "state", None) == "learning"):
            return ancestor
        queue += entry.requires
    return None


# ---- the week and Next up -----------------------------------------------------------------


def week_summary(vault, catalog, *, now: datetime) -> dict:
    """The last 7 local days as plain data (`week` mode)."""
    to = date.fromisoformat(local_day(now))
    start = to - timedelta(days=6)
    cut = (start - timedelta(days=1)).isoformat()  # the state just before the week
    events = list(EventLog(vault).iter_events())
    week = [e for e in events if _in_week(e, start, to)]
    verdicts = _week_verdicts(events, start, to)
    before, m_before = current_states(
        vault, cut, catalog, [e for e in events if str(e.get("day", "")) <= cut]
    )
    after, m_after = current_states(vault, to.isoformat(), catalog, events)
    hide = hidden(vault, catalog)  # the week summary reaches MCP: no private subject in it
    hide |= hidden_mistakes(m_after, hide) | hidden_mistakes(m_before, hide)
    return {
        "from": start.isoformat(),
        "to": to.isoformat(),
        "sessions": len(
            {
                e["session"]
                for e in week
                if e.get("kind") in KINDS - {"open"} and str(e.get("session")).startswith("s_")
            }
        ),
        "grades": len(verdicts),
        "correct": verdicts.count("correct"),
        "changed": _changed_states(catalog, before, after, hide),
        "mistakes_opened": _mistakes_that_became("open", m_before, m_after, hide),
        "mistakes_resolved": _mistakes_that_became("resolved", m_before, m_after, hide),
        "upcoming": [
            {k: a[k] for k in ("id", "company", "kind", "date", "days")}
            | {
                "readiness": readiness(vault, catalog, after, a),
                "recall_on_day": recall_on_day(vault, catalog, after, a, now),
            }
            for a in _upcoming(vault, to)
            if a["days"] <= WINDOW
        ],
    }


def _in_week(event: dict, start: date, to: date) -> bool:
    return start.isoformat() <= str(event.get("day", "")) <= to.isoformat()


def _week_verdicts(events: list[dict], start: date, to: date) -> list:
    """The week's live grades, and a spot-check flip's regrade as one grade on its original day."""
    return [
        e.get("verdict") if e.get("kind") == "grade" else e["payload"].get("verdict")
        for e in levels.placed(events)
        if _in_week(e, start, to)
        and (
            e.get("kind") == "grade"
            or isinstance(e.get("payload"), dict)
            and "regrade_of" in e["payload"]
        )
    ]


def _state_of(states: dict, concept: str) -> str:
    return levels.state_name(states.get(concept))


def _changed_states(catalog, before: dict, after: dict, hide: set[str]) -> list[dict]:
    """The concepts whose state differs between the start and the end of the week."""
    return [
        {
            "id": c,
            "title": getattr(catalog.entries.get(c), "title", c),
            "before": _state_of(before, c),
            "after": _state_of(after, c),
        }
        for c in sorted(set(before) | set(after))
        if _state_of(before, c) != _state_of(after, c) and c not in hide
    ]


def _mistakes_that_became(status: str, before: dict, after: dict, hide: set[str]) -> list[str]:
    """Mistakes that have `status` now and had a different one before the week."""

    def status_of(folded, mistake):
        return folded[mistake].status if mistake in folded else None

    return sorted(
        m
        for m in after
        if status_of(after, m) == status and status_of(before, m) != status and m not in hide
    )


def next_up(
    vault,
    catalog,
    states,
    *,
    now: datetime,
    events: list[dict] | None = None,
) -> list[dict]:
    """What to do next, by subject: the home page's "Next up".

    today()'s learn plan (private subjects already left out) grouped by subject, the most
    recently studied subject first (last_active: grades, asks, taught, touches), never studied
    last. Each group is {subject, title, last_day, items}, items in plan order: anything in
    the subject taught but unchecked, asked, missed or a warm-up, its due reviews, its plan's
    next undone steps (no dates), then new concepts. A subject left alone for a while
    just drops down: nothing is "behind" or overdue. Items with no subject (ids outside the
    catalog) form a last group with subject None. Deterministic for the same notes and events.
    `states` is current_states()[0] for the same day.
    """
    events = list(EventLog(vault).iter_events()) if events is None else list(events)
    items = today(vault, catalog, states, now=now, events=events)
    pcs = levels.problem_concepts(vault)
    tracks = plans(vault, catalog, pcs=pcs)
    last = last_active(vault, catalog, events, pcs, tracks)
    names = {t["id"]: t["title"] for t in tracks}
    groups = _group_by_subject(items)
    order = _by_recency([s for s in groups if s is not None], last) + (
        [None] if None in groups else []
    )
    return [
        {
            "subject": s,
            "title": _subject_title(catalog, names, s),
            "last_day": last.get(s, {}).get("day"),
            "items": groups[s],
        }
        for s in order
    ]


def _subject_title(catalog, plan_titles: dict, subject: str | None) -> str:
    """A group's heading: the catalog title, else the plan's, else the id; "Other" for none."""
    if subject in catalog.entries:
        return catalog.entries[subject].title
    return plan_titles.get(subject, subject) if subject else "Other"
