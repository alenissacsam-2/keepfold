"""The dashboard's `paths`: one row per learning path (planner.paths), the Study page's grouping.

A fold over the pages, the events and the concept states, never stored. A path's `concepts` are
ids only (the page joins them with the graph's nodes, which carry state and due day). Every note
text goes through `render.plain`, like every other row, and a path holds no private page.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta

from keepfold import levels, planner
from keepfold.planner import Activity
from keepfold.planner.paths import COURSEWORK, PLACEMENT, Company, LearningPath, Phase
from keepfold.planner.placement import furthest_stage
from keepfold.render import plain

WEEK_DAYS = 7
TITLE_CUT, STEP_CUT, SUMMARY_CUT, NOTE_CUT = 120, 200, 160, 110
_LIST_MARK = re.compile(r"^(?:[-*+>]|\d+[.)])\s+")


@dataclass
class PathInputs:
    """What the rows join the paths with."""

    states: dict  # concept id -> its state
    tests: dict[str, dict]  # assessment id -> the blob's assessment row
    applications: dict[str, dict]  # open application id -> the blob's application row
    activity: Activity
    trend: dict[str, list[dict]]  # timed paper section -> its last sittings (planner.section_trend)
    today: date


def path_rows(found: list[LearningPath], inputs: PathInputs) -> list[dict]:
    """The rows of `found`, in its order (active paths first, then the most recently studied)."""
    return [_row(p, inputs) for p in found]


def _row(path: LearningPath, inputs: PathInputs) -> dict:
    today = inputs.today
    deadline = date.fromisoformat(path.deadline) if path.deadline else None
    week = _week(path.concepts, inputs.activity, today)
    return {
        **(_coursework(path) if path.kind == COURSEWORK else {}),
        **({"mock": _mock(inputs.trend)} if path.kind == PLACEMENT else {}),
        "id": path.id,
        "kind": path.kind,
        "title": plain(path.title, TITLE_CUT) or path.id,
        "summary": _text(path.summary, SUMMARY_CUT),
        "status": path.status,
        "deadline": path.deadline,
        "days_left": (deadline - today).days if deadline else None,
        "phases": [_phase_row(p) for p in path.phases],
        "current": _current(path.current),
        "concepts": path.concepts,
        "counts": _counts(path.concepts, inputs.states),
        "due": sum(planner.is_due(inputs.states.get(c), today.isoformat()) for c in path.concepts),
        "last_day": path.last_day,
        "tests": [_test_row(inputs.tests[i]) for i in path.tests if i in inputs.tests],
        "companies": [_company_row(c, inputs) for c in path.companies],
        "week": week,
        "minutes_week": sum(w["minutes"] for w in week),
        "streak": planner.path_streak(path.concepts, inputs.activity, today),
    }


def _coursework(path: LearningPath) -> dict:
    """The coursework path's courses (their titles as plain text) and its SGPA."""
    courses = [
        {
            **c,
            "title": plain(c["title"], TITLE_CUT) or c["id"],
            "marks": [{**m, "title": plain(m["title"], TITLE_CUT) or m["id"]} for m in c["marks"]],
        }
        for c in path.courses
    ]
    return {"courses": courses, "sgpa": path.sgpa}


def _text(value: str | None, cut: int = STEP_CUT) -> str | None:
    """Note text as plain text, None when nothing is left."""
    return (plain(value, cut) or None) if value else None


def _note(value: str | None) -> str | None:
    """A student's note as one plain line: no list marker, cut at a word."""
    text = plain(_LIST_MARK.sub("", value.strip()), 4 * NOTE_CUT) if value else ""
    if len(text) > NOTE_CUT:
        text = text[:NOTE_CUT].rsplit(" ", 1)[0].rstrip(" ,;:.(") + "…"
    return text or None


def _phase_row(phase: Phase) -> dict:
    return {
        "id": phase.id,
        "title": plain(phase.title, TITLE_CUT) or phase.id,
        "status": phase.status,
        "started": phase.started,
        "ended": phase.ended,
        "done": phase.done,
        "left": phase.left,
        "section": _text(phase.section),
        "next": _text(phase.step),
        "sheet": _sheet(phase.sheet),
    }


def _sheet(sheet: dict | None) -> dict | None:
    """A problem sheet's progress, its topic names as plain text."""
    if sheet is None:
        return None
    topics = [{**t, "topic": plain(t["topic"], TITLE_CUT)} for t in sheet["topics"]]
    return {**sheet, "topics": topics}


def _current(phase: Phase | None) -> dict | None:
    if phase is None:
        return None
    return {"phase": phase.id, "section": _text(phase.section), "step": _text(phase.step)}


def _counts(concepts: list[str], states: dict) -> dict[str, int]:
    tally = Counter(states[c].state if c in states else "not_started" for c in concepts)
    return {state: tally[state] for state in levels.STATES}


def _week(concepts: list[str], activity: Activity, today: date) -> list[dict]:
    """Graded answers and active minutes per day on the path's concepts, the last WEEK_DAYS days,
    oldest first."""
    days = [(today - timedelta(days=n)).isoformat() for n in range(WEEK_DAYS - 1, -1, -1)]
    return [
        {
            "day": d,
            "answers": sum(activity.answers.get(c, {}).get(d, 0) for c in concepts),
            "minutes": planner.path_minutes(concepts, activity, d),
        }
        for d in days
    ]


def _test_row(row: dict) -> dict:
    ready = row["readiness"]
    return {
        "id": row["id"],
        "title": row["title"] or plain(planner.label(row)),
        "company": row["company"],
        "kind": row["kind"],
        "date": row["date"],
        "days_left": row["days_left"],
        "outcome": row["outcome"],
        "readiness": {k: ready[k] for k in ("solid", "total", "share")},
    }


def _application_row(ref: dict, inputs: PathInputs) -> dict:
    """The pipeline row of an open application, else a bare one for a closed or unstaged one."""
    if ref["id"] in inputs.applications:
        row = inputs.applications[ref["id"]]
        return {k: row[k] for k in ("id", "title", "stage", "stage_word", "why")}
    stage = ref["stage"]
    return {
        "id": ref["id"],
        "title": plain(ref["title"]) or ref["id"],
        "stage": stage,
        "stage_word": planner.STAGE_WORDS.get(stage, stage),
        "why": None,
    }


def _round_row(test_id: str, company: Company, inputs: PathInputs) -> dict:
    """One round of a company: its date, kind and result, and the student's last note on it."""
    row = inputs.tests[test_id]
    taken = row["outcome"] not in (None, "pending") or (row["days_left"] or 0) < 0
    result = row["outcome"] in ("pass", "fail")
    return {
        "id": test_id,
        "kind": row["kind"],
        "date": row["date"],
        "days_left": row["days_left"],
        "outcome": row["outcome"],
        "status": ("result" if result else "waiting") if taken else "upcoming",
        "note": _note(company.notes.get(test_id)),
    }


def _company_row(company: Company, inputs: PathInputs) -> dict:
    rounds = [_round_row(t, company, inputs) for t in company.tests if t in inputs.tests]
    taken = [r["kind"].lower() for r in rounds if r["status"] != "upcoming" and r["kind"]]
    statuses = [inputs.applications.get(a["id"], a)["stage"] for a in company.applications]
    return {
        "stage": furthest_stage(statuses, taken, bool(rounds)),
        "rounds": rounds,
        "asked": [plain(a, TITLE_CUT) for a in company.asked],
        "last_note": next((r["note"] for r in reversed(rounds) if r["note"]), None),
        "company": plain(company.name),
        "applications": [_application_row(a, inputs) for a in company.applications],
        "tests": [t for t in company.tests if t in inputs.tests],
        "concepts": company.concepts,
        "plans": company.plans,
        "closed": company.closed,
    }


def _mock(trend: dict[str, list[dict]]) -> dict:
    """The placement path's timed paper: the sections with their minutes, and the score and time
    trend per section (a fold of the events; only sections that have been sat appear)."""
    return {"sections": planner.timed_sections(), "trend": trend}
