# ruff: noqa: E501
"""What the test_web_dash_study_*.py tests share: stubs, fixtures and helpers.
Nothing here is collected as a test."""

import json

from _web_dash_helpers import PAGES, STUB, home_data, serve
from _web_shell_helpers import until
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_dash_home import APP

TODAY = "2026-12-12"  # a Saturday: its week starts on Monday 7 Dec


# a quiet sky, so the shots and the colours do not depend on the hour the test runs
SKY = "&sky=day"


# the concepts are named like real ones: a row shows the graph node's title, never its id
NAMES = {
    "c/a": "Scheduling",
    "c/b": "Deadlocks",
    "c/c": "Paging",
    "c/d": "TCP handshake",
    "c/e": "Routing",
    "c/f": "Subnetting",
}


def cnode(id, domain, state, r=None, due=None):
    return {
        "id": id,
        "kind": "concept",
        "title": NAMES.get(id, id),
        "domain": domain,
        "r": r,
        "next_due": due,
        "state": state,
    }


def _path(id, kind, title, **over) -> dict:
    return {
        "id": id,
        "kind": kind,
        "title": title,
        "summary": None,
        "status": "active",
        "deadline": None,
        "days_left": None,
        "phases": [],
        "current": None,
        "concepts": [],
        "counts": {},
        "due": 0,
        "last_day": None,
        "tests": [],
        "companies": [],
        "week": [],
        **over,
    }


def _phase(id, title, status="active", done=0, left=0, **over) -> dict:
    return {
        "id": id,
        "title": title,
        "status": status,
        "started": "2026-12-01",
        "ended": None,
        "done": done,
        "left": left,
        "section": None,
        "next": None,
        **over,
    }


WEEK = [
    {"day": f"2026-12-{d:02d}", "answers": a}
    for d, a in zip(range(7, 14), [4, 8, 6, 3, 5, 2, 0], strict=True)
]


PATH_WEEK = [  # the placement path's week: minutes beside the answers, as dashboard.paths sends it
    {"day": w["day"], "answers": w["answers"], "minutes": m}
    for w, m in zip(WEEK, [10, 25, 18, 7, 12, 5, 0], strict=True)
]


ACME_OA = {
    "id": "assess/acme-oa",
    "title": "Acme online test",
    "company": "Acme",
    "kind": "oa",
    "date": "2026-12-15",
    "days_left": 3,
    "outcome": "pending",
    "readiness": {"solid": 1, "total": 2, "share": 0.5},
}


def placement(**over) -> dict:
    base = {
        "deadline": "2026-12-27",
        "days_left": 15,
        "phases": [
            _phase(
                "sprint-one",
                "Phase 1 sprint",
                "done",
                21,
                156,
                started="2026-10-01",
                ended="2026-11-10",
            ),
            _phase("sprint-two", "Phase 2 sprint", started="2026-11-11"),
        ],
        "current": {"phase": "sprint-two", "section": None, "step": None},
        "concepts": ["c/a", "c/b", "c/c", "c/d"],
        "counts": {"solid": 2, "learning": 1, "not_started": 1},
        "due": 1,
        "last_day": "2026-12-11",
        "tests": [
            ACME_OA,
            {
                **ACME_OA,
                "id": "assess/old",
                "title": "Old round",
                "outcome": "passed",
                "days_left": -20,
            },
        ],
        "companies": [
            {
                "company": "Acme",
                "applications": [
                    {
                        "id": "apps/acme",
                        "title": "Acme",
                        "stage": "oa",
                        "stage_word": "Online test",
                        "why": None,
                    }
                ],
                "tests": ["assess/acme-oa"],
                "concepts": ["c/a"],
                "plans": ["sprint-two"],
                "closed": False,
                "rounds": [
                    {
                        "id": "assess/acme-oa",
                        "kind": "oa",
                        "date": "2026-12-24",
                        "days_left": 3,
                        "outcome": "pending",
                        "status": "upcoming",
                        "note": None,
                    },
                    {
                        "id": "assess/acme-hr",
                        "kind": "interview",
                        "date": "2026-12-10",
                        "days_left": -11,
                        "outcome": "taken",
                        "status": "waiting",
                        "note": "Asked <b>heaps</b>",
                    },
                ],
                "asked": ["Heaps"],
                "last_note": "Asked <b>heaps</b>",
            },
            {
                "company": "Zeta",
                "applications": [
                    {
                        "id": "apps/zeta",
                        "title": "Zeta",
                        "stage": "rejected",
                        "stage_word": "Rejected",
                        "why": None,
                    }
                ],
                "tests": [],
                "concepts": [],
                "plans": [],
                "closed": True,
            },
        ],
        "week": PATH_WEEK,
        "streak": 3,
        "minutes_week": 77,
    }
    return _path("placement", "placement", **{"title": "Placement prep", **base, **over})


def civics() -> dict:  # a personal plan with steps
    return _path(
        "civics",
        "plan",
        "Civics syllabus",
        phases=[
            _phase(
                "civics", "Civics syllabus", done=3, left=9, section="Week 3", next="Read chapter 4"
            )
        ],
        current={"phase": "civics", "section": "Week 3", "step": "Read chapter 4"},
        concepts=["c/e", "c/f"],
        counts={"learning": 2},
        last_day="2026-12-10",
    )


def political() -> dict:  # a plan with no steps and no concepts yet
    return _path(
        "political-mind",
        "plan",
        "Political mind master syllabus",
        phases=[_phase("political-mind", "Political mind master syllabus")],
        current={"phase": "political-mind", "section": None, "step": None},
    )


def coursework() -> dict:
    return _path(
        "coursework",
        "coursework",
        "Coursework",
        concepts=["c/d"],
        counts={"solid": 1},
        tests=[
            {
                "id": "assess/os",
                "title": "End-sem exam",
                "company": None,
                "kind": "exam",
                "date": "2026-12-21",
                "days_left": 9,
                "outcome": "pending",
                "readiness": {"solid": 0, "total": 0, "share": None},
            }
        ],
    )


def finished() -> dict:
    return _path(
        "old-sprint",
        "plan",
        "Old sprint",
        status="done",
        phases=[_phase("old-sprint", "Old sprint", "done", 5, 0, ended="2026-11-14")],
        current={"phase": None},
        last_day="2026-11-14",
    )


PATHS = [
    finished(),
    political(),
    coursework(),
    civics(),
    placement(),
]  # unsorted on purpose: the page sorts them


def study(**over) -> dict:
    base = {
        "day": TODAY,
        "studies": True,
        "assessments": [],
        "applications": [],
        "today": [
            {
                "kind": "unchecked",
                "id": "c/paging",
                "title": "Paging",
                "state": "learning",
                "why": "Taught today, not yet checked",
            }
        ],
        "counts": {"solid": 2, "learning": 3, "not_started": 1},
        "graph": {
            "nodes": [
                {"id": "d/sys", "kind": "domain", "title": "Systems"},
                {"id": "d/net", "kind": "domain", "title": "Networks"},
                cnode("c/a", "d/sys", "solid", 0.9, "2026-12-20"),
                cnode("c/b", "d/sys", "learning", 0.5, "2026-12-12"),
                cnode("c/c", "d/sys", "not_started"),
                cnode("c/d", "d/net", "solid", 0.8, "2026-12-30"),
                cnode("c/e", "d/net", "learning", 0.6),
                cnode("c/f", "d/net", "learning", 0.4),
            ],
            "links": [],
        },
        "pages": [*PAGES, {**PAGES[0], "id": "c/b", "title": "Deadlocks"}],
        "mistakes": [
            {
                "id": "mistakes/m1",
                "title": "Belady anomaly",
                "count": 2,
                "last_day": "2026-12-10",
                "status": "open",
            },
            {
                "id": "mistakes/m2",
                "title": "Closed one",
                "count": 1,
                "last_day": "2026-12-01",
                "status": "resolved",
            },
        ],
        "history": {
            "weeks": [],
            "assessments": [],
            "mistakes": {"opened": 1, "resolved": 1},
            "days": WEEK,
        },
        "paths": PATHS,
        "first_run": False,
        "plan_cleared": False,
        "leeches": [],
    }
    return home_data(**{**base, **over})


def app(home=None, extra="") -> list:
    return [STUB, serve(home if home is not None else study()) + APP + extra]


READY = "!document.querySelector('#view-study').hidden && !!document.querySelector('#view-study .st4-paths, #view-study .st4-d')"


STUDY = [{"op": "eval", "js": "location.hash = '#study'; 1"}, until(READY)]


def at(path_id: str) -> list:
    return [
        {"op": "eval", "js": f"location.hash = '#study/{path_id}'; 1"},
        until("!!document.querySelector('#view-study .st4-d')"),
    ]


H1 = "document.querySelector('#view-study h1').textContent"


LEAD = "document.querySelector('#view-study .ks-lead').textContent"


TILES = "[...document.querySelectorAll('#view-study .st4-cross [data-k]')].map((e) => e.dataset.k)"


COPIED = "window.__copied.slice()"


NO_SCROLL = "document.documentElement.scrollWidth <= window.innerWidth"


def text(sel: str) -> str:
    return f"[...document.querySelectorAll({json.dumps(sel)})].map((e) => e.innerText.replace(/\\s+/g, ' ').trim())"
