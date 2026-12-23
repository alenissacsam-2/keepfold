# ruff: noqa: E501
"""What the test_web_dash_home_tiles_*.py tests share: stubs, fixtures and helpers.
Nothing here is collected as a test."""

import json
from datetime import UTC, datetime, timedelta

from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_dash_home import HOME as HOME_READY
from test_web_dash_home import TODAY, rich

TOAST = "(document.querySelector('.toast-msg') || {}).textContent || ''"


HOSTILE = "Paging exam is on 14 Jan. [Still right?](http://evil.example/x) ![i](http://evil.example/i.png) <img src=x onerror=alert(1)>"


VIEW = {
    "count": 4,
    "today": [
        {"type": t, "key": k}
        for t, k in [("pending", "p1"), ("goal", "g1"), ("rule", "r1"), ("conflict", "c1")]
    ],
    "pending": [{"key": "p1", "text": HOSTILE, "page": "profile"}],
    "stale": [
        {"key": "g1", "id": "g1", "text": "You prefer morning study. Still true?", "page": "goals"}
    ],
    "rules": [{"key": "r1", "text": "Use short sentences", "chats": 3, "page": "preferences"}],
    "conflicts": [{"key": "c1", "left": {"text": "a"}, "right": {"text": "b"}}],
    "contra": [],
    "unsafe": [],
    "outside": [],
}


# each answer drops its card from Today's 5 and answers with the new view, as the app does
NEEDS = f"""
window.__view = {json.dumps(VIEW)}; window.__posts = [];
window.__stub['/api/review'] = () => window.__view;
for (const p of ['/api/review/approve', '/api/review/dismiss', '/api/review/still', '/api/review/retire', '/api/review/rule/approve', '/api/review/rule/dismiss'])
  window.__stub[p] = (u, o) => {{ const b = JSON.parse(o.body); window.__posts.push([p, b]);
    window.__view = {{ ...window.__view, count: window.__view.count - 1, today: window.__view.today.filter((c) => c.key !== (b.key || b.id)) }}; return window.__view; }};
window.__stub['/api/capture'] = (u, o) => {{ window.__posts.push(['/api/capture', JSON.parse(o.body)]); return {{ kind: 'journal', said: 'Added to today’s journal.' }}; }};
"""


ASKED = """
const call = (ts, ids) => ({ ts, tool: 'keepfold_recall', served: [{ block: 'pages', items: ids.map(([id, title]) => ({ id, kind: 'page', title })) }] });
window.__stub['/api/xray'] = { clients: [
  { client: 'Claude', calls: [call('2026-12-12T11:20:00', [['notes/limits', 'Limits and continuity'], ['notes/series', 'Series'], ['gone/x', 'Not on Home']])] },
  { client: 'Gemini', calls: [call('2026-12-12T09:05:00', [['notes/rust', 'Rust ownership']])] },
] };
"""


HOME = HOME_READY


def _ago(hours: float) -> str:
    return (datetime.now(UTC) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def student(**over) -> dict:
    """The student's home with what the tiles show: a plan, pages kept lately and a brain that grew."""
    d = rich(day=TODAY)
    ids = [p["id"] for p in d["pages"]]
    d["pages"] = [{**p, "links": [i for i in ids if i != p["id"]][:2]} for p in d["pages"]]
    d["brain"] = {
        "nodes": {
            "ids": ids,
            "added": {
                ids[0]: _ago(0.03),
                ids[1]: _ago(2),
                ids[2]: _ago(30),
                ids[3]: _ago(100),
                ids[5]: _ago(24 * 40),
            },
        }
    }
    d["today"] = [
        {
            "kind": "refresh",
            "id": "notes/limits",
            "title": "Limits and continuity",
            "state": "needs_refresh",
            "why": "Due for review",
        },
        {
            "kind": "unchecked",
            "id": "notes/series",
            "title": "Series",
            "state": "learning",
            "why": "Taught, not yet checked",
        },
        {
            "kind": "new",
            "id": "notes/rust",
            "title": "Rust ownership",
            "state": "not_started",
            "why": "Ready to learn",
        },
    ]
    d["brain"]["lobes"] = [{"id": "c1", "slot": 1}, {"id": "c2", "slot": 3}]
    d["paths"] = [
        _path(
            "history",
            "History",
            "Module 1",
            "Reading: causes",
            TODAY,
            {"not_started": 5, "learning": 1},
        ),
        _path(
            "economics",
            "Economics",
            "Module 2",
            None,
            TODAY,
            {"solid": 1, "learning": 4},
            next_="Demand curves",
        ),
        _path("prep", "Placement prep", "Daily drills", "Mock test 3", "2026-12-10", {}),
    ]
    return {**d, **over}


def _path(pid, title, phase, step, last_day, counts, next_=None):
    """A learning path row as dashboard.paths sends it: one active phase, the counts by state, the last study day."""
    return {
        "id": pid,
        "kind": "plan",
        "title": title,
        "summary": None,
        "status": "active",
        "deadline": None,
        "days_left": None,
        "phases": [
            {
                "id": pid,
                "title": phase,
                "status": "active",
                "started": TODAY,
                "ended": None,
                "done": 0,
                "left": 0,
                "section": None,
                "next": next_,
            }
        ],
        "current": {"phase": pid, "section": None, "step": step},
        "concepts": [],
        "counts": counts,
        "due": 0,
        "last_day": last_day,
        "tests": [],
        "companies": [],
        "week": [],
    }


def memory(**over) -> dict:
    """The memory edition's home: people, a week of things kept, a page from this day last year, an idea that came back."""
    d = student(edition="personal", studies=False, today=[], first_run=False, subjects=[], paths=[])
    day = lambda n: (datetime.fromisoformat(TODAY) - timedelta(days=n)).strftime("%Y-%m-%d")  # noqa: E731

    def item(n, kind, i):
        when = day(n)
        return {
            "ts": f"{when}T09:30:00+05:30",
            "day": when,
            "kind": kind,
            "id": f"x{i}",
            "title": "t",
            "detail": "d",
            "subject": None,
        }

    d["feed"] = {
        "today": [item(0, "note", 1), item(0, "chat", 2), item(0, "note", 3)],
        "week": [item(2, "journal", 4), item(3, "note", 5), item(3, "chat", 6), item(5, "note", 7)],
    }
    d["pages"] = [
        *d["pages"],
        {
            "id": "notes/flat",
            "title": "First week in the flat",
            "kind": "note",
            "cluster": None,
            "summary": None,
            "date": "2025-12-12",
            "body": "",
            "tags": [],
            "props": {},
            "links": [],
        },
    ]
    return {**d, **over}


def phone(steps: list, **cfg) -> dict:
    return {"steps": steps, "width": 390, "height": 844, "dpr": 2, **cfg}


# ---- the dock ----

SET = "window.__setv = (v) => { const e = document.querySelector('.ks-dock-input'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, v); e.dispatchEvent(new Event('input', { bubbles: true })); return 1; }; 1"
