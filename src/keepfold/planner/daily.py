"""Today's plan, the week summary and Next up."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from keepfold import levels
from keepfold.events import KINDS, EventLog, live, local_day
from keepfold.levels import ConceptState
from keepfold.planner.assessments import (
    WINDOW,
    _concepts,
    _day,
    _upcoming,
    _weights,
    assessments,
    readiness,
    recall_on_day,
)
from keepfold.planner.plans import _subject, plans
from keepfold.planner.practice import sweep
from keepfold.planner.states import (
    _studied,
    current_states,
    fresh_unchecked,
    is_due,
    is_ready,
    leech_why,
)
from keepfold.planner.visibility import hidden, hidden_mistakes
from keepfold.vault import is_private, read_notes

CAP, SHORT_CAP = 15, 5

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

    def see(subject, ev):
        subject = of_track.get(subject, subject)
        ts = str(ev.get("ts") or "")
        if subject and ts > out.get(subject, {}).get("ts", ""):
            out[subject] = {"ts": ts, "day": ev.get("day")}

    for it in levels._items([e for e in events if "ts" in e and "id" in e], pcs):
        p = it.ev.get("payload")
        if it.ev.get("kind") == "log" and isinstance(p, dict) and p.get("kind") == "touch":
            for id in p.get("ids") or []:
                if isinstance(id, str):
                    see(_subject(catalog, id, pcs), it.ev)
        elif it.concept and _studied(it.ev):
            see(_subject(catalog, it.concept), it.ev)
    return out


def _by_recency(subjects: list, last: dict[str, dict]) -> list:
    """`subjects` most recently studied first; never studied last; ties keep the given order."""
    return sorted(subjects, key=lambda s: last.get(s, {}).get("ts", ""), reverse=True)


def _weak_boost(vault, catalog, events: list[dict], today: date) -> dict[str, float]:
    """§15a.5: for 14 days after an assessment_result, a fail boosts its tested concepts by
    their weights and each felt_weak entry boosts its concepts by 1."""
    tests = {a["id"]: a["tests"] for a in assessments(vault)}
    out: dict[str, float] = {}
    for e in live(events):
        p = e.get("payload")
        d = _day(e.get("day"))
        if (
            not isinstance(p, dict)
            or p.get("kind") != "assessment_result"
            or d is None
            or not 0 <= (today - d).days < WINDOW
        ):
            continue
        w = _weights(catalog, tests.get(p.get("assessment"))) if p.get("outcome") == "fail" else {}
        for name in p.get("felt_weak") or []:
            for c in _concepts(catalog, name):
                w[c] = max(w.get(c, 0.0), 1.0)
        for c, x in w.items():
            out[c] = max(out.get(c, 0.0), x)
    return out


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

    def state_of(id):
        st = states.get(id)
        return st.state if st else ("not_started" if id in catalog.entries else None)

    def item(kind, id, why, title=None):
        if title is None:
            e = catalog.entries.get(id)
            title = e.title if e else id
        return {
            "kind": kind,
            "id": id,
            "title": title,
            "state": state_of(id),
            "why": why,
            "subject": _subject(catalog, id),
        }

    private = hidden(vault, catalog)  # no lane may show a private subject
    visible = sorted((c, st) for c, st in states.items() if c not in private)

    def taught_age(st):
        return (day - date.fromisoformat(st.last_taught_day)).days if st.last_taught_day else None

    def taught_why(n):
        when = (
            None if n is None else "today" if n == 0 else "yesterday" if n == 1 else f"{n} days ago"
        )
        return f"Taught {when}, not yet checked" if when else "Taught, not yet checked"

    out = [
        item("unchecked", c, taught_why(taught_age(states[c])))
        for c in fresh_unchecked(dict(visible), day)
    ]
    out += [
        item("asked", c, f"{st.asked_not_graded} asked, not graded")
        for c, st in visible
        if st.asked_not_graded
    ]
    seen = {i["id"] for i in out}
    out += [
        item("confident_miss", c, f"confident miss on {st.confident_miss}")  # uncapped
        for c, st in visible
        if getattr(st, "confident_miss", None) and c not in seen
    ]
    pcs = levels.problem_concepts(vault)
    tracks = plans(vault, catalog, private, pcs)
    active = last_active(vault, catalog, events, pcs, tracks)
    on_track: set[str] = set()
    steps = []  # each plan's next steps, then its pointer; plans in vault order
    if mode != "review":
        for p in tracks:
            on_track.update(p["links"])
            lane = [
                {**item("track", s["id"], p["title"], s["title"]), "subject": p["subject"]}
                for s in p["steps"][:STEPS_SHOWN]
            ]
            if len(p["steps"]) > STEPS_SHOWN:  # ideas-r2 #6: no count
                lane.append(
                    {
                        **item("track", None, p["title"], f"More steps are in {p['title']}"),
                        "subject": p["subject"],
                        "more": p["id"],
                    }
                )
            steps += lane

    taken = {i["id"] for i in out + steps} | private

    warm = []
    if mode != "review":
        studied = [e["day"] for e in events if _studied(e) and e.get("day")]
        last = _day(max(studied)) if studied else None
        if last and (day - last).days >= WARMUP_GAP:
            recent = sorted(
                (st for st in states.values() if st.last_seen and st.id not in taken),
                key=lambda st: (st.last_seen, st.id),
                reverse=True,
            )
            warm = [
                item("warmup", st.id, "Warm-up after a break")
                for st in recent[: min(WARMUP_MAX, cap)]
            ]
            taken |= {i["id"] for i in warm}

    upcoming = _upcoming(vault, day)
    clock: dict[str, tuple[float, str]] = {}  # concept -> (max weight, soonest exam's why)
    for a in upcoming:
        if a["days"] > WINDOW:
            continue
        n = a["days"]
        when = "today" if n == 0 else "tomorrow" if n == 1 else f"in {n} days"
        why = f"a private test {when}" if a["private"] else f"{a['company'] or a['id']} test {when}"
        for c, w in _weights(catalog, a["tests"]).items():
            clock[c] = (max(w, clock[c][0]), clock[c][1]) if c in clock else (w, why)
    boost = _weak_boost(vault, catalog, events, day)
    for c, (w, _) in clock.items():
        boost[c] = max(boost.get(c, 0.0), w)

    def risk(c):
        st = states.get(c) or ConceptState(c)
        r = getattr(st, "retrievability", None)
        if r is not None:
            base = 1 - r
        elif st.last_pass_day and st.interval_days:
            base = (day - date.fromisoformat(st.last_pass_day)).days / st.interval_days
        else:
            base = 1.0  # never passed: treat as fully at risk
        return base * (1 + boost.get(c, 0.0))

    due = {c for c, st in states.items() if is_due(st, day.isoformat())}
    # only graded concepts; Not started / Unverified exam concepts enter through `new`
    pulled = {c for c in clock if state_of(c) in ("learning", "needs_refresh")}
    topic_ids = set(_concepts(catalog, topic)) if topic else set()
    ranked = sorted(
        (c for c in due | pulled if c not in taken), key=lambda c: (c not in topic_ids, -risk(c), c)
    )

    ready = []
    if mode != "review":
        tested = {c for a in upcoming for c in _weights(catalog, a["tests"])}
        ready = [
            e.id
            for e in catalog.entries.values()
            if e.kind == "concept" and e.id not in taken and is_ready(state_of(e.id), e, states)
        ]
        ready.sort(key=lambda c: (c not in topic_ids, c not in on_track, c not in tested))
    room = max(cap - len(warm), 0)
    k = min(NEW_MAX, len(ready), room)  # keep 1-2 slots for new topics inside the cap

    def refresh_why(c):
        if c in clock:
            return clock[c][1]
        if getattr(states.get(c), "solid_after", None):  # only the gap check keeps it off Solid
            return "One more check after a break"
        nd = getattr(states.get(c), "next_due", None)
        return f"due {nd}" if nd else "Needs refresh"

    shown_ids = ranked[: room - k]
    lead = (
        _weak_ancestor(catalog, states, shown_ids, due, taken, day.isoformat())
        if room - k >= 2
        else None
    )
    if lead:  # RR-19: the ancestor leads, inside the cap; the concept that lapsed stays
        a, c = lead
        rest = [x for x in shown_ids if x != a]
        if len(rest) >= room - k:
            rest.remove(next(x for x in reversed(rest) if x != c))
        shown_ids = [a] + rest

    # ideas-r2 #5: a refresh names one problem already solved under the concept, the oldest
    # `solved_on` first (undated last), ties by id
    models: dict[str, tuple[str, str]] = {}
    for n in read_notes(vault, "problem") if shown_ids else ():
        if n.fields.get("status") == "solved" and n.id not in private and not is_private(n):
            key = (str(n.fields.get("solved_on") or "~"), n.id)
            for c in pcs.get(n.id, []):
                models[c] = min(models.get(c, key), key)

    refresh = [
        {**item("refresh", c, refresh_why(c)), **({"model": models[c][1]} if c in models else {})}
        for c in shown_ids
    ]
    shown = {i["id"] for i in refresh}
    new = [item("new", c, "Ready to learn") for c in ready if c not in shown][:k]
    first = []
    if lead:
        first, refresh = refresh[:1], refresh[1:]
        first[0]["why"] = (
            f"{first[0]['title']} first: {catalog.entries[lead[1]].title} builds on it"
        )
    # refreshes and plan steps by subject: a named topic's subject first, then the most
    # recently studied (a paused subject just sinks); ties, and each subject's refreshes, keep
    # the risk order; a refresh in a subject with no plan is a group of its own
    groups: dict = {}
    for i in refresh + steps:
        groups.setdefault(i["subject"], []).append(i)
    named = {_subject(catalog, c) for c in topic_ids}
    order = sorted(_by_recency(list(groups), active), key=lambda s: s not in named)
    out += warm + first + [i for s in order for i in groups[s]] + new
    for i in out:  # a leech keeps its place; its why says to rewrite the note, not drill it
        if levels.is_leech(states.get(i["id"])):
            i["why"] = leech_why(states[i["id"]])
    if mode != "short":
        return out
    # tired evening: confident misses, then concepts an exam within SHORT_EXAM_DAYS tests, then
    # the normal order; one item per concept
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


def _weak_ancestor(
    catalog, states, ids: list[str], due: set[str], taken: set[str], day: str
) -> tuple[str, str] | None:
    """RR-19: (ancestor, concept) for the first due concept in `ids` with a `requires` ancestor
    (nearest first) that is due, Needs refresh or Learning, and not already listed or private
    (`taken`): a lapse often sits in what the concept builds on. One per plan."""
    for c in ids:
        if c not in due:
            continue
        seen, queue = {c}, list(getattr(catalog.entries.get(c), "requires", []))
        while queue:
            a = queue.pop(0)
            if a in seen or (e := catalog.entries.get(a)) is None:
                continue
            seen.add(a)
            st = states.get(a)
            if a not in taken and (is_due(st, day) or getattr(st, "state", None) == "learning"):
                return a, c
            queue += e.requires
    return None


def week_summary(vault, catalog, *, now: datetime) -> dict:
    """The last 7 local days as plain data (§15a.9 `week` mode)."""
    to = date.fromisoformat(local_day(now))
    start = to - timedelta(days=6)
    cut = (start - timedelta(days=1)).isoformat()  # the state just before the week
    events = list(EventLog(vault).iter_events())
    week = [e for e in events if start.isoformat() <= str(e.get("day", "")) <= to.isoformat()]
    # live grades, and a spot-check flip's regrade as one grade on its original day (B8)
    verdicts = [
        e.get("verdict") if e.get("kind") == "grade" else e["payload"].get("verdict")
        for e in levels.placed(events)
        if start.isoformat() <= str(e.get("day", "")) <= to.isoformat()
        and (
            e.get("kind") == "grade"
            or isinstance(e.get("payload"), dict)
            and "regrade_of" in e["payload"]
        )
    ]
    before, m_before = current_states(
        vault, cut, catalog, [e for e in events if str(e.get("day", "")) <= cut]
    )
    after, m_after = current_states(vault, to.isoformat(), catalog, events)

    def st(states, c):
        return states[c].state if c in states else "not_started"

    def status(ms, m):
        return ms[m].status if m in ms else None

    hide = hidden(vault, catalog)  # the week summary reaches MCP: no private subject in it
    hide |= hidden_mistakes(m_after, hide) | hidden_mistakes(m_before, hide)
    changed = [
        {
            "id": c,
            "title": getattr(catalog.entries.get(c), "title", c),
            "before": st(before, c),
            "after": st(after, c),
        }
        for c in sorted(set(before) | set(after))
        if st(before, c) != st(after, c) and c not in hide
    ]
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
        "changed": changed,
        "mistakes_opened": sorted(
            m
            for m in m_after
            if status(m_after, m) == "open" and status(m_before, m) != "open" and m not in hide
        ),
        "mistakes_resolved": sorted(
            m
            for m in m_after
            if status(m_after, m) == "resolved"
            and status(m_before, m) != "resolved"
            and m not in hide
        ),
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
    groups: dict = {}
    for i in items:
        groups.setdefault(i["subject"], []).append(i)
    order = _by_recency([s for s in groups if s is not None], last) + (
        [None] if None in groups else []
    )
    return [
        {
            "subject": s,
            "title": (
                catalog.entries[s].title
                if s in catalog.entries
                else names.get(s, s)
                if s
                else "Other"
            ),
            "last_day": last.get(s, {}).get("day"),
            "items": groups[s],
        }
        for s in order
    ]
