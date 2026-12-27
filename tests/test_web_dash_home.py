# ruff: noqa: E501, F811
"""The shared stubs and fixture data of the dashboard's Home tests: a rich home, the answers of a quiet app (`APP`), a
snapshot, and the chat stream. The tests themselves are test_web_dash_home_tiles_*.py and test_web_dash_home_dock.py;
the Study, Library and cutover tests import these helpers too."""

import json
import os
from pathlib import Path

import pytest
from _web_dash_helpers import (
    PAGES,
    STUB,
    _now_iso,
    _snap,
    focus_new,  # noqa: F401
    home_data,
    run,
    serve,
    url,  # noqa: F401  (a fixture)
)
from _web_shell_helpers import click, key, until, wait
from test_app import call, fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
HOME_SRC = ROOT / "web" / "src" / "dash" / "home"
TODAY = "2026-12-12"
HOSTILE = "<img src=x onerror=alert(1)> [[notes/limits]] <script>alert(2)</script>"

# ---- a full home: every board has something ----

P = [
    {**PAGES[0], "path": "notes/limits.md"},
    PAGES[1],
    PAGES[2],
    {
        "id": "loops/ship",
        "title": "Ship the parser",
        "kind": "loop",
        "cluster": "c2",
        "summary": "v1 only",
        "body": "",
        "tags": [],
        "props": {},
        "links": [],
    },
    {
        "id": "assess/dsa",
        "title": "DSA exam",
        "kind": "assessment",
        "cluster": "c1",
        "summary": None,
        "body": "",
        "tags": [],
        "props": {},
        "links": [],
    },
    {
        "id": "notes/old-idea",
        "title": "An old idea",
        "kind": "note",
        "cluster": "c2",
        "summary": "Worth another look.",
        "date": "2026-03-05",
        "body": "",
        "tags": [],
        "props": {},
        "links": [],
    },
    {
        "id": "people/asha",
        "title": "Asha",
        "kind": "person",
        "cluster": None,
        "summary": "Study partner",
        "updated": "2026-12-01",
        "body": "",
        "tags": [],
        "props": {},
        "links": [],
    },
]


def rich(**over) -> dict:
    d = home_data(
        pages=P,
        edition="student",
        studies=True,
        clusters=[
            {"id": "c1", "title": "Maths", "kind": "topic", "count": 3},
            {"id": "c2", "title": "Rust", "kind": "topic", "count": 2},
        ],
        graph={"nodes": [{"id": p["id"], "title": p["title"]} for p in P], "links": []},
        brain={"nodes": {"ids": ["notes/limits", "notes/series"]}},
        exams=[
            {
                "id": "assess/dsa",
                "company": "DSA",
                "title": "DSA exam",
                "kind": "test",
                "date": "2026-12-14",
                "days_left": 2,
            },
            {
                "id": "assess/google",
                "company": "Google",
                "title": "Google",
                "kind": "interview",
                "date": "2026-12-30",
                "days_left": 18,
            },
        ],
        assessments=[],
        next_up=[
            {
                "subject": {"id": "c1", "title": "Maths"},
                "keep": {"unit": "days", "v": 9},
                "items": [
                    {
                        "id": "notes/limits",
                        "title": "Limits and continuity",
                        "kind": "unchecked",
                        "state": "learning",
                        "why": "Taught, not yet checked",
                    },
                    {
                        "id": "notes/series",
                        "title": "Series",
                        "kind": "refresh",
                        "state": "needs_refresh",
                    },
                ],
            }
        ],
        today=[],
        loops=[
            {
                "id": "loops/ship",
                "title": "Ship the parser",
                "loop_type": "commitment",
                "created": "2026-12-01",
                "due": TODAY,
                "summary": "v1 only",
            }
        ],
        follow_ups=[{"id": "notes/series", "title": "Series", "review_on": "2026-12-10"}],
        resurface=[
            {
                "id": "notes/old-idea",
                "title": "An old idea",
                "kind": "note",
                "summary": "Worth another look.",
            }
        ],
        feed={
            "today": [
                {
                    "ts": "2026-12-12T09:30:00+05:30",
                    "day": TODAY,
                    "kind": "note",
                    "id": "notes/series",
                    "title": "Series",
                    "detail": "Saved a note",
                    "subject": {"id": "c1", "title": "Maths"},
                },
                {
                    "ts": "2026-12-12T10:05:00+05:30",
                    "day": TODAY,
                    "kind": "ask",
                    "id": "notes/rust",
                    "title": "Rust ownership",
                    "detail": "Asked",
                    "subject": None,
                },
            ],
            "week": [
                {
                    "ts": "2026-12-10T18:00:00+05:30",
                    "day": "2026-12-10",
                    "kind": "note",
                    "id": "notes/limits",
                    "title": "Limits and continuity",
                    "detail": "Taught",
                    "subject": {"id": "c1", "title": "Maths"},
                }
            ],
        },
        unsettled=[
            {
                "id": "assess/old",
                "title": "Old test",
                "why": "date passed",
                "date": "2026-12-10",
                "kind": "test",
            },
            {"id": "assess/nodate", "title": "Mock round", "why": "no date", "kind": "test"},
            {
                "id": "tracks/sprint",
                "title": "Sprint",
                "why": "plan past deadline",
                "date": "2026-12-01",
                "kind": "track",
            },
        ],
        exam_suggestions=[{"title": "OS exam", "day": "2026-12-18", "kind": "exam"}],
        cold_check=True,
        signals={"study": 4, "build": 2, "research": 1},
        recent_signals={},
        pick_order=[],
        home_layout=None,
        get_started=None,
        first_run=False,
        imported=True,
        first_run_hidden=False,
        connected=True,
    )
    return {**d, **over}


# the answers of a quiet app, for every call Home makes
APP = r"""
window.__stub['/api/chat'] = { missing: [], loads: null };
window.__stub['/api/import/pickup'] = { found: null, remind: false };
window.__stub['/api/night/letter'] = { morning: false, lines: [] };
window.__stub['/api/home/check'] = { items: [] };
window.__stub['/api/home/check/answer'] = { ok: true };
window.__bodies = [];
const rec = (path, f) => (u, o) => { const b = JSON.parse(o.body); window.__bodies.push([path, b]); return f(b); };
window.__stub['/api/home/date'] = rec('date', (b) => b.when < '2026-12-12' ? { status: 400, json: { error: 'That date has passed.' } } : { title: b.what, date: b.when });
window.__stub['/api/home/settle'] = rec('settle', () => ({ ok: true }));
window.__stub['/api/home/layout'] = rec('layout', (b) => ({ home_layout: b.order || null }));
window.__stub['/api/home/fact'] = rec('fact', () => ({ saved: ['I work nights'] }));
window.__chat = () => ({ status: 200, json: {} });
// the chat POST answers with a real Response (a stream), which the page stub cannot make
const f0 = window.fetch;
window.fetch = (u, o) => {
  if (new URL(u, location.href).pathname === '/api/chat' && o && o.method === 'POST') {
    window.__calls.push('POST /api/chat');
    window.__chatBodies = (window.__chatBodies || []).concat([JSON.parse(o.body)]);
    return Promise.resolve(window.__chat(o)).then((v) => (v instanceof Response ? v : new Response(JSON.stringify(v.json), { status: v.status || 200 })));
  }
  return f0(u, o);
};
"""
# A page's entry staggers its tiles in and rolls the counts up (pageEntry.ts, kit/Roll.tsx); a test that measures a tile or reads a count starts after both are over.
HOME = "!!document.querySelector('#home .hm-bento') && !document.querySelector('#home [data-in], .k-roll-out') && !document.querySelector('.hm-due .k-roll[aria-label=\"0\"]')"


def app(home=None, extra: str = "", version=None) -> list:
    return [STUB, serve(home if home is not None else rich(), version) + APP + extra]


def posts() -> str:
    """The POSTs the page made, as 'path body'."""
    return "window.__calls.filter((c) => c.startsWith('POST'))"


def snap(tmp_path, data=None, name="home.html") -> str:
    return _snap(
        tmp_path, data if data is not None else rich(as_of=_now_iso(), day=_now_iso()[:10]), name
    )


# ---- the screenshots (KEEPFOLD_SHOTS=<folder>) ----

SCHEMES = {
    "light": [("prefers-color-scheme", "light"), ("forced-colors", "none")],
    "dark": [("prefers-color-scheme", "dark"), ("forced-colors", "none")],
    "forced": [("prefers-color-scheme", "light"), ("forced-colors", "active")],
}


# ---- helpers ----

HEADS = "[...document.querySelectorAll('#view-home .board h2')].map((h) => h.textContent)"
TOAST = "(document.querySelector('.toast-msg') || {}).textContent || ''"
# set a field the way a person does (React reads the input event), then say it changed
SETV = "const setv = (sel, v, evt = 'input') => { const e = document.querySelector(sel); Object.getOwnPropertyDescriptor(e.constructor.prototype, 'value').set.call(e, v); e.dispatchEvent(new Event(evt, { bubbles: true })); };"
SPACE = key(" ", "Space", 32)


def at_width(w: int, h: int = 800) -> list:
    """Resize, then wait for the header to take its layout for that width. The page hears the media query change on the next frame
    (the header's tabs give way to the tab bar), so a click placed before then lands on the old layout."""
    return [
        {"op": "viewport", "w": w, "h": h},
        until(
            "!!document.querySelector('.dtabbar')"
            if w < 760
            else "document.querySelectorAll('.dtab').length > 0",
            8000,
        ),
    ]


ALL = "[...document.querySelectorAll('#view-home .brow-t .brow-ttl, #view-home .nu-ttl')].map((t) => t.textContent)"
LISTEN = "window.__bus = []; for (const n of ['kf:brain-hover', 'kf:brain-show']) document.addEventListener(n, (e) => window.__bus.push([n.slice(9), e.detail])); 1"


def tab_to_help() -> list:
    # the header's tabs shift a few pixels as the clock and the fonts arrive, so a click placed at once can land beside Help
    return [wait(300), click("#tab-help"), until("!!document.querySelector('.help h2')")]


# ---- 1. every control on Home (test_dashboard_js.py :547) ----


# ---- 2. an empty vault says how to fill each list (:750) ----


# ---- 3. a live update lands in place (:988) ----


# ---- 4. the 90-second check, by keyboard only (:1084) ----

CHECK = {
    "items": [
        {
            "id": "notes/limits",
            "title": "Hashing",
            "summary": "Keys to slots via a hash fast <img src=x onerror=alert(1)>",
        },
        {"id": "notes/series", "title": "Arrays", "summary": None},
        {"id": "notes/rust", "title": "Ownership", "summary": "One owner."},
    ]
}
CHECK_JS = f"window.__stub['/api/home/check'] = {json.dumps(CHECK)};"
FAST = "const si = window.setInterval; window.setInterval = (f, ms) => si(f, ms === 1000 ? 20 : ms);"  # 90 s in a moment


# ---- 5. the pickup card (:1168) ----

FOUND = {
    "found": {
        "name": "claude.ai",
        "day": "2026-12-11",
        "file": "a&amp;b.zip",
        "host": "claude.ai",
        "path": "C:/Downloads/a&amp;b.zip",
        "source": "claude",
    },
    "remind": False,
}


# ---- 6. the morning card (:1740) ----

LETTER = {
    "day": "2026-12-05",
    "title": "While you slept",
    "morning": True,
    "week": None,
    "lines": [
        {"id": "filed", "n": 140, "text": "Filed 140 chats into 9 topics."},
        {"id": "found", "n": 23, "k": 5, "text": "Found 23 things about you (5 to confirm)."},
        {"id": "grew", "n": 14, "text": f'Your brain grew a "{HOSTILE}" lobe.'},
        {"id": "backlog", "n": 340, "text": "340 chats left to read."},
    ],
}


# ---- 7. Add a date, settle, the calendar's suggestions (:1432) ----

BODIES = "window.__bodies.slice()"
EXAMS = "#b-exams"
FORM_FOCUS = "document.activeElement.id"


# ---- 8. no study features for someone who does not study (:955) ----


# ---- 9. Help ----

HELP_MD = "Read this first.\nIt is for Claude.\n---\n| Command | What it does |\n|---|---|\n| `/keepfold review` | Review what is due |\n| `/keepfold log assessment\\|result` | Records a result |\n| `keepfold doctor` | Check the setup |\n| `plain` | Not a command |\n"


# ---- 10. the layout follows the vault, Pin layout, Get started (test_home_layout.py, test_home_picks.py) ----


def builder(**over) -> dict:
    return rich(
        studies=False,
        signals={"study": 0, "build": 5, "research": 2},
        exams=[],
        assessments=[],
        unsettled=[],
        exam_suggestions=[],
        next_up=[],
        cold_check=False,
        **over,
    )


START = {
    "get_started": {"fact": False, "imported": False},
    "connected": False,
    "first_run": True,
    "first_run_hidden": False,
}
GS = ["Tell Keepfold one thing about you", "Connect an AI app", "Bring in what you already have"]


# ---- 11. Quick chat ----

CHAT_EVENTS = [
    {"id": "chat-1"},
    {"t": "tok", "s": "A limit é日本 "},
    {
        "t": "tok",
        "s": "says **f(x)** heads, see [[notes/series]] and [[nope]] [bad](http://evil.example) ![i](http://evil.example/p.png).",
    },
    {
        "t": "src",
        "sources": [
            {"n": 1, "title": "Limits and continuity", "path": "notes/limits.md"},
            {"n": 2, "title": "Gone", "path": "x.md"},
        ],
    },
]
STREAM = """window.__chat = () => { const b = new TextEncoder().encode(window.__lines.map((l) => JSON.stringify(l) + '\\n').join('')), cuts = window.__cuts.slice().sort((x, y) => x - y);
  const parts = []; let at = 0; for (const c of [...cuts, b.length]) { if (c > at) parts.push(b.slice(at, c)); at = Math.max(at, c); }
  return new Response(new ReadableStream({ start(c) { for (const p of parts) c.enqueue(p); c.close(); } }), { status: 200 }); };
window.__lines = %s; window.__cuts = [];
window.__ask = async (cuts, text) => { window.__cuts = cuts; window.__setv('#qc-q', text || 'What is a limit?'); const n = (window.__chatBodies || []).length;
  document.querySelector('#b-chat .btn-primary').click();
  for (let i = 0; i < 200 && !((window.__chatBodies || []).length > n && document.querySelector('#qc-q').value === '' && document.querySelector('.qc-out').getAttribute('aria-busy') === 'false'); i++) await new Promise((r) => setTimeout(r, 25));
  return document.querySelector('.qc-out').innerHTML; };"""


# ---- 12. untrusted text is text ----


# ---- 13. the accessibility harness (the P2-2 helper: axe, forced colours, 320 px, 200 % zoom, text spacing) ----


def _serve_home(live, monkeypatch, **over):
    monkeypatch.setitem(live.get, "/api/home", lambda *_: rich(**over))
    monkeypatch.setitem(
        live.get, "/api/home/version", lambda *_: {"v": "v1", "private": False, "update": None}
    )
    monkeypatch.setitem(live.get, "/api/home/check", lambda *_: CHECK)
    # the other calls Home makes: a quiet app (a real one answers from the test vault, or refuses)
    monkeypatch.setitem(live.get, "/api/chat", lambda *_: {"missing": [], "loads": None})
    monkeypatch.setitem(live.get, "/api/import/pickup", lambda *_: {"found": None, "remind": False})
    monkeypatch.setitem(live.get, "/api/night/letter", lambda *_: {"morning": False, "lines": []})
    return f"http://127.0.0.1:{live.port}/?t={live.token}"


# ---- the Home dock with a web address typed: its Ctrl+Enter hint shows (KEEPFOLD_SHOTS=<folder>) ----

SETDOCK = (
    "(() => { const e = document.querySelector('.ks-dock-input'); e.focus(); "
    "Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, 'https://example.com/a-long-read'); "
    "e.dispatchEvent(new Event('input', { bubbles: true })); return e.value; })()"
)


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshot_home_dock_with_a_web_address_typed(tmp_path, url):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            {"op": "viewport", "w": 1440, "h": 900},
            {"op": "eval", "js": SETDOCK, "as": "typed"},
            wait(400),
            {
                "op": "eval",
                "js": "document.querySelector('.ks-hint')?.textContent || ''",
                "as": "hint",
            },
            {"op": "shot", "path": str(d / "home-dock-url-light-1440.png")},
        ],
        init=app(),
    )
    assert out["by"]["typed"] == "https://example.com/a-long-read"
    assert out["by"]["hint"]
    assert out["errors"] == []
