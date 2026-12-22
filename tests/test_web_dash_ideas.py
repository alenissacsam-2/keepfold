# ruff: noqa: E501
"""The data of the dashboard tests that need every page kind (`ready()`: loops, plans, assessments, applications, history), and
the check that the dash bundle holds no d3. The Ideas tab it was written for left the dashboard; its hostile-text check moved to
test_web_dash_home_tiles_*.py (Due today and Ideas you came back to) and test_web_dash_study_*.py."""

import re
from pathlib import Path

import pytest
from _web_dash_helpers import STUB, E, _now_iso, _snap, clean, home_data, run, serve, url  # noqa: F401  (url is a fixture)
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src" / "dash"
WEB = ROOT / "src" / "keepfold" / "assets" / "web"
TODAY = "2026-12-12"
HOSTILE = "<img src=x onerror=alert(1)> [[notes/limits]] <script>alert(2)</script>"


def pg(id, title, kind="note", **kw):
    return {
        "id": id,
        "title": title,
        "kind": kind,
        "cluster": kw.pop("cluster", "c1"),
        "summary": kw.pop("summary", None),
        "body": "",
        "tags": kw.pop("tags", []),
        "props": kw.pop("props", {}),
        "links": [],
        **kw,
    }


PAGES = [
    pg(
        "notes/limits",
        "Limits and continuity",
        "concept",
        summary="How a function behaves near a point.",
    ),
    pg("notes/old-idea", "An old idea", "note", date="2026-03-10"),
    pg(
        "ideas/new", "A fresh idea", "note", tags=["idea"], date="2026-12-05", summary="Try a lens."
    ),
    pg("ideas/old", "A stale idea", "note", tags=["idea"], date="2026-10-01"),
    pg(
        "ideas/perm",
        "A permanent note",
        "note",
        props={"note_type": "permanent"},
        date="2026-12-10",
    ),
    pg("loops/ship", "Ship the parser", "loop"),
    pg("mistakes/m1", "Sign of the limit", "mistake"),
]
LOOPS = [
    {
        "id": "loops/ship",
        "title": "Ship the parser",
        "loop_type": "commitment",
        "created": "2026-12-03",
        "due": "2026-12-15",
        "summary": "v1 only",
    },
    {
        "id": "loops/why",
        "title": "Why is it slow",
        "loop_type": "question",
        "created": "2026-12-01",
    },
    {"id": "loops/idea", "title": "A tool for tags", "loop_type": "idea"},
    {"id": "loops/odd", "title": "Something else", "loop_type": "weird", "due": "2026-12-01"},
]
WEEKS = [
    {"start": f"2026-{m:02d}-{d:02d}", "answers": a}
    for (m, d), a in zip(
        [(10, 19), (10, 26), (11, 2), (11, 9), (11, 16), (11, 23), (11, 30), (12, 7)],
        [0, 3, 8, 5, 12, 7, 2, 9],
        strict=True,
    )
]
HIST = [
    {
        "id": f"assess/{o}",
        "company": o.title(),
        "kind": "test",
        "date": "2026-11-0" + str(i + 1),
        "outcome": o,
        "score": "80" if o == "pass" else None,
    }
    for i, o in enumerate(["pass", "fail", "pending", "taken", "unknown"])
]


def ready(over=None, **kw) -> dict:
    base = {
        "pages": PAGES,
        "day": TODAY,
        "as_of": "2026-12-12T14:05:00+05:30",
        "edition": "student",
        "studies": True,
        "clusters": [{"id": "c1", "title": "Maths"}],
        "graph": {"nodes": [{"id": p["id"], "title": p["title"]} for p in PAGES], "links": []},
        "brain": {"nodes": {"ids": ["notes/limits", "loops/ship"]}},
        "loops": LOOPS,
        "follow_ups": [
            {"id": "notes/limits", "title": "Limits and continuity", "review_on": "2026-12-20"}
        ],
        "resurface": [
            {
                "id": "notes/old-idea",
                "title": "An old idea",
                "kind": "note",
                "summary": "Worth another look.",
            }
        ],
        "plans": [
            {
                "id": "tracks/sprint",
                "title": "Sprint",
                "next": ["Read chapter 2"],
                "done": 3,
                "left": 5,
            },
            {"id": "tracks/done", "title": "All done plan", "next": [], "done": 4, "left": 0},
        ],
        "counts": {
            "solid": 4,
            "learning": 3,
            "needs_refresh": 2,
            "unverified": 1,
            "not_started": 6,
        },
        "today": [
            {
                "id": "notes/limits",
                "title": "Limits and continuity",
                "kind": "unchecked",
                "state": "learning",
                "why": "Taught, not yet checked",
            },
            {
                "id": "notes/old-idea",
                "title": "An old idea",
                "kind": "refresh",
                "state": "needs_refresh",
                "why": "Due for refresh",
            },
        ],
        "leeches": [
            {"id": "notes/limits", "title": "Limits and continuity", "lapses": 5},
            {"id": "notes/old-idea", "title": "An old idea", "lapses": 4},
        ],
        "unsettled": [
            {
                "id": "assess/old",
                "title": "Old test",
                "why": "date passed",
                "date": "2026-12-10",
                "kind": "test",
            }
        ],
        "assessments": [
            {
                "id": "assess/dsa",
                "company": "DSA",
                "kind": "test",
                "date": "2026-12-15",
                "days_left": 3,
                "outcome": "pending",
                "domains": ["Maths"],
                "readiness": {
                    "solid": 5,
                    "total": 8,
                    "share": 0.62,
                    "forecast": 0.78,
                    "calibrating": None,
                },
            },
            {
                "id": "assess/g",
                "company": "Google",
                "kind": "interview",
                "date": "2026-12-30",
                "days_left": 18,
                "outcome": "pending",
                "domains": [],
                "readiness": {
                    "solid": 1,
                    "total": 4,
                    "share": None,
                    "forecast": None,
                    "calibrating": {"n": 3, "need": 20},
                },
            },
            {
                "id": "assess/h",
                "company": "Hooli",
                "kind": "test",
                "date": "2026-12-31",
                "days_left": 19,
                "outcome": "pending",
                "domains": [],
                "readiness": {
                    "solid": 2,
                    "total": 4,
                    "share": None,
                    "forecast": None,
                    "calibrating": {"n": 25, "need": 20},
                },
            },
            {
                "id": "assess/none",
                "company": "Empty",
                "kind": "test",
                "date": None,
                "days_left": None,
                "outcome": "pending",
                "domains": [],
                "readiness": {
                    "solid": 0,
                    "total": 0,
                    "share": None,
                    "forecast": None,
                    "calibrating": None,
                },
            },
        ],
        "applications": [
            {
                "id": "apps/acme",
                "title": "Acme",
                "stage_word": "Applied",
                "why": "Next: OA",
                "eligibility": {"verdict": "unknown", "why": "no CGPA"},
            }
        ],
        "oa_errors": [{"label": "Timeouts", "n": 2}, {"label": "Off by one", "n": 1}],
        "mistakes": [
            {
                "id": "mistakes/m1",
                "title": "Sign of the limit",
                "count": 3,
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
        "history": {"weeks": WEEKS, "assessments": HIST, "mistakes": {"opened": 7, "resolved": 5}},
        "confidence": [
            {"label": "1", "n": 3, "right": 1, "share": 0.33},
            {"label": "4", "n": 2, "right": 2, "share": None},
        ],
        "first_run": False,
        "plan_cleared": False,
    }
    return home_data(**{**base, **(over or {}), **kw})


# ---- no browser: the bundle and the source ----


def test_no_d3_in_the_bundle():
    js = (WEB / "dash.js").read_text(encoding="utf-8")
    assert not re.search(r"scaleUtc|scaleBand|d3-scale|d3-array|d3-selection|d3\.v7|d3js", js)
