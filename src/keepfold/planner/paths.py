"""Learning paths: the tracks, applications and tests of a journey, grouped at read time.

A path is a fold over the pages and the events, never stored; the only field it reads that the
person can set is a track's `path`. Three kinds exist:

- `placement`: tracks whose path is `placement` (or that read as placement), every application,
  and every assessment with a company, an application link or a placement kind;
- `plan`: the tracks that share a path key (a personal syllabus, a blockchain path...);
- `coursework`: dated assessments no company, application or track claims (end-semester exams),
  and the tracks whose path is `coursework`: its courses (credits, grade, attendance, marks:
  `planner.coursework`).

The tracks of a path are its phases, in creation order, and a finished phase stays. A concept may
sit in several paths (`path_concepts`). Private pages and hidden concepts are in none. Nothing
here writes: the dashboard (`keepfold.dashboard.paths`) adds levels, due counts and readiness.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import NamedTuple

from keepfold import levels, loops, pending
from keepfold.catalog import page_slug
from keepfold.events import EventLog
from keepfold.index_cols import EDGE_KEYS, edge_targets, link_targets
from keepfold.planner import coursework, path_concepts, sheet
from keepfold.planner.assessments import _day
from keepfold.planner.path_activity import Activity
from keepfold.planner.placement import CLOSED_STAGES
from keepfold.planner.plans import _deadline, plans, section_of
from keepfold.vault import is_private, read_notes

PLACEMENT, COURSEWORK = "placement", "coursework"
TITLES = {PLACEMENT: "Placement prep", COURSEWORK: "Coursework"}
# an assessment of one of these kinds belongs to placement even with no company
PLACEMENT_KINDS = ("oa", "online assessment", "interview", "aptitude", "mock")
# the fields that link one page to another (`course`: an assessment's course track)
LINK_KEYS = (*EDGE_KEYS, "tested_concepts", "course")
ENDED = ("done", "dropped")
# a company named as one of these (or nothing) was never recorded
NO_COMPANY = ("", "unknown")
_PAREN = re.compile(r"\([^)]*\)")
_LEGAL = re.compile(
    r"[\s,.]*\b(?:co|ltd|limited|inc|incorporated|corp|corporation|llc|pvt|private|plc)\b\.?\s*$",
    re.IGNORECASE,
)


@dataclass
class Phase:
    """One track of a path. Strings are raw note text: the caller escapes them."""

    id: str
    title: str
    status: str  # active | done | dropped
    started: str  # the day the track was made
    ended: str | None  # the day its status was set to done or dropped
    done: int  # ticked steps
    left: int  # unticked steps
    section: str | None  # the heading above the next step ("Day 14")
    step: str | None  # the next step's title
    deadline: str | None
    sheet: dict | None = None  # planner.sheet.fold: set when the steps are problem links


@dataclass
class Company:
    """One company inside the placement path. Closed: every application of it has ended."""

    name: str
    applications: list[dict]  # {id, title, stage (raw status), closed}
    tests: list[str]
    concepts: list[str]
    plans: list[str]  # placement tracks that link one of its applications or tests
    closed: bool
    asked: list[str] = field(default_factory=list)  # titles of the concepts its taken rounds tested
    notes: dict[str, str] = field(default_factory=dict)  # test id -> last line under its `## Notes`


@dataclass
class LearningPath:
    id: str
    kind: str  # placement | plan | coursework
    title: str
    summary: str | None
    status: str  # active | done | dropped
    deadline: str | None  # the soonest day still ahead (active phases; placement: pending tests)
    phases: list[Phase]
    tests: list[str]  # assessment ids, by date
    companies: list[Company]
    concepts: list[str]
    last_day: str | None  # the latest study on a path concept or track
    courses: list[dict] = field(default_factory=list)  # coursework only: planner.coursework
    sgpa: float | None = None  # coursework only

    @property
    def current(self) -> Phase | None:
        """The earliest-started phase still active."""
        return next((p for p in self.phases if p.status == "active"), None)


class _Pool(NamedTuple):
    """The shown tracks, applications and tests, and which pages link which (either way)."""

    tracks: list
    apps: list
    tests: list
    near: dict[str, set[str]]


@dataclass
class _Group:
    tracks: list = field(default_factory=list)
    apps: list = field(default_factory=list)
    tests: list = field(default_factory=list)


@dataclass
class _Ctx:
    catalog: object
    pcs: dict
    hide: set
    today: date
    created: Callable
    activity: Activity
    plans: dict[str, dict]
    pool: _Pool
    problems: dict[str, str | None]  # problem id -> status


def paths(
    vault,
    catalog,
    *,
    hide: set[str],
    pcs: dict,
    today: date,
    activity: Callable[[], Activity],
    created: Callable = loops.created,
) -> list[LearningPath]:
    """Every learning path, active first, then the most recently studied.

    `hide`: ids no view shows (planner.hidden); `pcs`: levels.problem_concepts; `activity`
    gives the event fold (path_activity), called only when a path exists; `created` is
    loops.created (a caller may memoise it)."""
    pool = _pool(vault, hide)
    groups = _groups(pool)
    if not groups:
        return []
    shown = plans(vault, catalog, hide, pcs, include_ended=True) if pool.tracks else []
    problems = {  # a private problem counts nowhere, not even as a number
        n.id: n.fields.get("status") for n in read_notes(vault, "problem") if not is_private(n)
    }
    by_id = {p["id"]: p for p in shown}
    held = hide | _pending(vault)  # a bare, unlearned concept is on no path
    ctx = _Ctx(catalog, pcs, held, today, created, activity(), by_id, pool, problems)
    found = [_path(key, group, ctx) for key, group in groups.items()]
    return sorted(
        found, key=lambda p: (p.status != "active", -_ordinal(p.last_day), p.title.casefold())
    )


def _pending(vault) -> set[str]:
    """The pending concepts (keepfold.pending): filed with no body or source, never learned."""
    return pending.pending_ids(read_notes(vault, "concept"), EventLog(vault).iter_events())


def _ordinal(day: str | None) -> int:
    return date.fromisoformat(day).toordinal() if day else 0


# ---- which path a page belongs to ----------------------------------------------------------


def _links(note) -> set[str]:
    found = set(link_targets(note.body))
    for key in LINK_KEYS:
        found.update(edge_targets(note.fields.get(key) or []))
    return found


def _pool(vault, hide: set[str]) -> _Pool:
    kept = {
        kind: [n for n in vault.iter_notes(kind) if not is_private(n) and n.id not in hide]
        for kind in ("track", "application", "assessment")
    }
    near: dict[str, set[str]] = defaultdict(set)
    for note in (n for notes in kept.values() for n in notes):
        for target in _links(note):
            near[note.id].add(target)
            near[target].add(note.id)
    tests = sorted(kept["assessment"], key=_by_date)
    return _Pool(kept["track"], kept["application"], tests, near)


def _by_date(test) -> tuple:
    day = str(test.fields.get("date") or "")[:10]
    return (not day, day, test.id)


def _is_placement_test(test) -> bool:
    f = test.fields
    return bool(f.get("company") or f.get("application")) or (
        str(f.get("kind") or "").strip().lower() in PLACEMENT_KINDS
    )


def _path_key(track, pool: _Pool, placement_ids: set[str]) -> str:
    """The track's `path` field, else placement when it reads or links as placement, else
    its own id (a one-track path)."""
    declared = track.fields.get("path")
    if isinstance(declared, str) and (key := page_slug(declared.strip())):
        return key
    words = f"{track.fields.get('title') or ''} {track.id.replace('-', ' ')}"
    if loops.PLACEMENT_TITLE.search(words) or pool.near.get(track.id, set()) & placement_ids:
        return PLACEMENT
    return track.id


def _groups(pool: _Pool) -> dict[str, _Group]:
    groups: dict[str, _Group] = defaultdict(_Group)
    placement_tests = {t.id for t in pool.tests if _is_placement_test(t)}
    placed = placement_tests | {a.id for a in pool.apps}
    for track in pool.tracks:
        groups[_path_key(track, pool, placed)].tracks.append(track)
    if pool.apps:
        groups[PLACEMENT].apps.extend(pool.apps)
    for test in pool.tests:
        for key in _test_keys(test, pool, groups, placement_tests):
            groups[key].tests.append(test)
    return dict(groups)


def _test_keys(test, pool: _Pool, groups: dict, placement_tests: set[str]) -> list[str]:
    """Placement for a placement test; else the paths whose tracks link it (a track claims its
    exam instead of leaving it in coursework); else coursework."""
    if test.id in placement_tests:
        return [PLACEMENT]
    near = pool.near.get(test.id, set())
    claimed = sorted(k for k, g in groups.items() if any(t.id in near for t in g.tracks))
    return claimed or [COURSEWORK]


# ---- one path ------------------------------------------------------------------------------


def _path(key: str, group: _Group, ctx: _Ctx) -> LearningPath:
    # past phases first, by the day they ended (an edited done track's file time moves, so `started`
    # can lie), then the going ones
    phases = sorted(
        (_phase(t, ctx) for t in group.tracks),
        key=lambda p: (p.status == "active", p.ended or p.started, p.id),
    )
    concepts = _concepts(group, phases, ctx)
    # a plan with no phase of its key's name takes its first phase in time's title
    first = min(phases, key=lambda p: (p.started, p.id), default=None)
    titled = next((p for p in phases if p.id == key), first)
    plan = key not in TITLES and titled is not None
    course = coursework.fold(group.tracks, group.tests) if key == COURSEWORK else None
    return LearningPath(
        id=key,
        kind=key if key in TITLES else "plan",
        title=titled.title if plan else TITLES[key],
        summary=_summary(group, titled) if plan else None,
        status=_status(group, phases, bool(concepts)),
        deadline=_deadline_of(key, group, phases, ctx.today),
        phases=phases,
        tests=[t.id for t in group.tests],
        companies=_companies(group, ctx) if key == PLACEMENT else [],
        concepts=sorted(concepts),
        last_day=_last_day(concepts | {t.id for t in group.tracks}, ctx.activity),
        courses=course.courses if course else [],
        sgpa=course.sgpa if course else None,
    )


def _summary(group: _Group, phase: Phase) -> str | None:
    track = next(t for t in group.tracks if t.id == phase.id)
    text = track.fields.get("summary")
    return text if isinstance(text, str) and text.strip() else None


def _ended_day(track, started: str, ctx: _Ctx) -> str | None:
    """The day a finished track's status was set, else its last event day (a touch naming it),
    never before it began."""
    day = ctx.activity.status_days.get(track.id) or ctx.activity.touched.get(track.id)
    return max(day, started) if day else None


def _phase(track, ctx: _Ctx) -> Phase:
    row = ctx.plans[track.id]
    status = track.fields.get("status")
    status = status if status in ENDED else "active"
    step = row["steps"][0] if row["steps"] else None
    deadline = _deadline(track)
    started = ctx.created(track).isoformat()
    return Phase(
        id=track.id,
        title=row["title"],
        status=status,
        started=started,
        ended=_ended_day(track, started, ctx) if status in ENDED else None,
        done=row["done"],
        left=len(row["steps"]),
        section=section_of(track.body, step) if step else None,
        step=step["title"] if step else None,
        deadline=deadline.isoformat() if deadline else None,
        sheet=sheet.fold(track.body, ctx.problems),
    )


def _is_pending(test) -> bool:
    return str(test.fields.get("outcome") or "pending") == "pending"


def _status(group: _Group, phases: list[Phase], has_concepts: bool) -> str:
    """Active while a phase, an open application or a pending test is; else done, or dropped
    when every phase was dropped. A path with no phase and no concept has nothing to finish: it
    stays active (an empty Coursework path holding only resulted exams)."""
    open_work = any(a.fields.get("status") not in CLOSED_STAGES for a in group.apps) or any(
        map(_is_pending, group.tests)
    )
    if open_work or any(p.status == "active" for p in phases) or not (phases or has_concepts):
        return "active"
    return "dropped" if phases and all(p.status == "dropped" for p in phases) else "done"


def _deadline_of(key: str, group: _Group, phases: list[Phase], today: date) -> str | None:
    days = [date.fromisoformat(p.deadline) for p in phases if p.status == "active" and p.deadline]
    if key == PLACEMENT:
        days += [
            d for t in group.tests if _is_pending(t) and (d := _day(t.fields.get("date") or ""))
        ]
    ahead = [d for d in days if d >= today]
    return min(ahead).isoformat() if ahead else None


def _last_day(ids: set[str], activity: Activity) -> str | None:
    """The latest study day on a concept of the path, or touch naming a concept or track."""
    days = [d for i in ids for d in activity.days.get(i, ())]
    return max([*days, *(activity.touched[i] for i in ids if i in activity.touched)], default=None)


# ---- the concepts of a path ----------------------------------------------------------------


def _shown(catalog, ids: set[str], hide: set[str]) -> set[str]:
    return {
        c
        for c in ids
        if c not in hide and c in catalog.entries and catalog.entries[c].kind == "concept"
    }


def _span_end(phase: Phase) -> str:
    """The last day a phase was open. A finished phase with no recorded end (its status was set
    by hand) is taken to end the day it began: claiming more would pull in later study."""
    if phase.status == "active":
        return path_concepts.OPEN_END
    return phase.ended or phase.started


def _concepts(group: _Group, phases: list[Phase], ctx: _Ctx) -> set[str]:
    """Tested, planned and subject concepts, plus those of their domains studied while a phase
    was open (path_concepts)."""
    cat, found = ctx.catalog, set()
    for test in group.tests:
        found |= path_concepts.tested(cat, test)
    for track in group.tracks:
        found |= path_concepts.planned(cat, ctx.pcs, ctx.pool.near.get(track.id, set()))
        found |= path_concepts.subject_concepts(cat, track)
    found = _shown(cat, found, ctx.hide)
    spans = [(p.started, _span_end(p)) for p in phases]
    domains = {cat.entries[c].domain for c in found} - {path_concepts.junk_domain()}
    return found | _shown(cat, path_concepts.learned(cat, ctx.activity, domains, spans), ctx.hide)


# ---- companies -----------------------------------------------------------------------------


def _app_company(app) -> str:
    return str(app.fields.get("company") or app.fields.get("title") or app.id).strip()


def company_name(raw: str) -> str:
    """A company as shown: no parenthesised domain, no Co., Ltd., Inc., Corporation tail, and an
    all-caps legal name ("DENSO CORPORATION") in plain case. "" when it was not recorded."""
    name = " ".join(_PAREN.sub(" ", raw).split())
    cut = name
    while (short := _LEGAL.sub("", cut)) and short != cut:
        cut = short
    name = cut.strip(" ,.") or name
    if name.casefold() in NO_COMPANY:
        return ""
    return name.title() if name.isupper() and name != raw.strip() and len(name) > 4 else name


def _test_company(test, apps: list, pool: _Pool) -> str:
    """The company an assessment names, else that of an application linked with it."""
    name = str(test.fields.get("company") or "").strip()
    return name or next((_app_company(a) for a in apps if a.id in pool.near.get(test.id, ())), "")


def _app_ref(app) -> dict:
    status = app.fields.get("status")
    return {
        "id": app.id,
        "title": str(app.fields.get("title") or app.id),
        "stage": status if isinstance(status, str) else None,
        "closed": status in CLOSED_STAGES,
    }


def _companies(group: _Group, ctx: _Ctx) -> list[Company]:
    """One entry per company (by its shown name, case-folded), open ones first, then by name; the
    company not recorded (name "") last."""
    slots: dict[str, tuple[str, list, list]] = {}

    def slot(raw: str) -> tuple[str, list, list]:
        name = company_name(raw)
        return slots.setdefault(re.sub(r"\W+", "", name.casefold()), (name, [], []))

    for app in group.apps:
        slot(_app_company(app))[1].append(app)
    for test in group.tests:
        if raw := _test_company(test, group.apps, ctx.pool):
            slot(raw)[2].append(test)
    found = [_company(*s, group, ctx) for s in slots.values()]
    return sorted(found, key=lambda c: (not c.name, c.closed, c.name.casefold()))


def _round_note(test) -> str | None:
    """The student's latest line under the round's `## Notes` heading (raw text)."""
    lines, inside = [], False
    for line in test.body.splitlines():
        if line.startswith("## "):
            inside = line.strip() == "## Notes"
        elif inside and line.strip():
            lines.append(line.strip())
    return lines[-1] if lines else None


def _company(name: str, apps: list, tests: list, group: _Group, ctx: _Ctx) -> Company:
    refs = [_app_ref(a) for a in apps]
    mine = {n.id for n in (*apps, *tests)}
    ids = {c for t in tests for c in path_concepts.tested(ctx.catalog, t)}
    taken = {c for t in tests if not _is_pending(t) for c in path_concepts.tested(ctx.catalog, t)}
    notes = {t.id: n for t in tests if (n := _round_note(t))}
    return Company(
        name=name,
        applications=refs,
        tests=[t.id for t in tests],
        concepts=sorted(_shown(ctx.catalog, ids, ctx.hide)),
        plans=sorted(t.id for t in group.tracks if ctx.pool.near.get(t.id, set()) & mine),
        closed=bool(refs) and all(r["closed"] for r in refs),
        asked=sorted(ctx.catalog.entries[c].title for c in _shown(ctx.catalog, taken, ctx.hide)),
        notes=notes,
    )


def phase_paths(vault, catalog, today: date) -> dict[str, tuple[LearningPath, int]]:
    """Track id -> (its path, its 1-based phase number): what plan lists in the tools name. The
    event fold is skipped (an empty Activity), so a path's `last_day` is not meaningful here."""
    from keepfold.planner.visibility import hidden

    pcs, empty = levels.problem_concepts(vault), Activity({}, {}, {}, {})
    found = paths(
        vault, catalog, hide=hidden(vault, catalog), pcs=pcs, today=today, activity=lambda: empty
    )
    return {ph.id: (p, n) for p in found for n, ph in enumerate(p.phases, 1)}
