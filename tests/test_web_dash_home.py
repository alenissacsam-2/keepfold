# ruff: noqa: E501, F811
"""The dashboard's Home and Help in the React build (web/src/dash/home): the departures stack (Get
started, the morning card, the pickup card, the 90-second check), Next up as a real table, the boards,
Quick chat, Pin layout and Help, live (the page at /, under the app's CSP) and as a snapshot (a
file under the hash-only CSP), in a real headless Chrome or Edge, driven by tests/shell_driver.cjs. They
port the old dashboard's Home and Help tests (test_dashboard_js.py :547 :750 :955 :988 :1084 :1168 :1212
:1306 :1432 :1740, test_home_layout.py, test_home_picks.py). Skipped without node 22+ or a Chromium
browser. The app's answers are stubbed in the page (window.__stub), so nothing real runs."""

import json
import os
import random
import re
from pathlib import Path

import pytest
from a11y_harness import check_a11y
from test_app import call, fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_dash import (
    PAGES,
    STUB,
    E,
    U,
    _now_iso,
    _snap,
    clean,
    focus_new,  # noqa: F401
    home_data,
    run,
    serve,
    url,  # noqa: F401  (a fixture)
)
from test_web_shell import click, key, run_page, until, wait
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
HOME = "!!document.querySelector('#home .board')"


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


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    chat = (
        "window.__chat = () => new Response(new ReadableStream({ start(c) { const e = new TextEncoder(); "
        "for (const l of [{ id: 'c1' }, { t: 'tok', s: 'A limit says where **f(x)** heads, see [[notes/series]]. ' }, { t: 'src', sources: [{ n: 1, title: 'Limits and continuity', path: 'notes/limits.md' }, { n: 2, title: 'Gone', path: 'x.md' }] }]) c.enqueue(e.encode(JSON.stringify(l) + '\\n')); c.close(); } }), { status: 200 });"
    )
    letter = "window.__stub['/api/night/letter'] = { morning: true, title: 'While you were away', lines: [{ id: 'filed', text: 'Filed 140 chats into 9 topics.' }, { id: 'found', k: 5, text: 'Found 23 things about you (5 to confirm).' }] };"
    pickup = "window.__stub['/api/import/pickup'] = { found: { name: 'claude.ai', day: '2026-12-11', file: 'data-2026-12-11.zip', host: 'claude.ai', path: 'C:/x.zip', source: 'claude' }, remind: false };"
    check = "window.__stub['/api/home/check'] = { items: [{ id: 'notes/limits', title: 'Limits and continuity', summary: 'How a function behaves near a point.' }, { id: 'notes/series', title: 'Series', summary: null }] };"
    start = {
        "get_started": {"fact": True, "imported": False},
        "connected": False,
        "first_run": True,
        "first_run_hidden": False,
    }
    states = {  # name: (home, extra stub JS, steps to reach it, what to scroll to for the shot)
        "home": (rich(), "", [until(HOME), wait(300)], None),
        "home-boards": (rich(), "", [until(HOME), wait(300)], "#home-row-a"),
        "home-chat": (
            rich(),
            chat,
            [
                until(HOME),
                click("#qc-q"),
                *[key(c, "Key" + c.upper(), ord(c.upper())) for c in "limits"],
                key("Enter", "Enter", 13),
                until("!!document.querySelector('.qc-out .chip')"),
                wait(300),
            ],
            "#b-chat",
        ),
        "home-cold": (
            rich(),
            check,
            [
                until("!!document.querySelector('#cold-open')"),
                click("#cold-open"),
                until("!!document.querySelector('.cold-item')"),
                wait(400),
            ],
            "#b-cold",
        ),
        "home-cold-revealed": (
            rich(),
            check,
            [
                until("!!document.querySelector('#cold-open')"),
                click("#cold-open"),
                until("!!document.querySelector('.cold-item')"),
                click(".cold-item button"),
                wait(300),
            ],
            "#b-cold",
        ),
        "home-morning-pickup": (
            rich(),
            letter + pickup,
            [
                until("!!document.querySelector('#b-pickup')"),
                until("!!document.querySelector('#b-morning')"),
                wait(400),
            ],
            None,
        ),
        "home-get-started": (
            rich(**start),
            "",
            [until("!!document.querySelector('#b-start')"), wait(300)],
            None,
        ),
        "home-date-form": (
            rich(),
            "",
            [
                until(HOME),
                click("#date-open"),
                until("!!document.querySelector('#date-what')"),
                wait(300),
            ],
            "#b-exams",
        ),
        "home-settle-form": (
            rich(),
            "",
            [
                until(HOME),
                click("button[aria-label='Add date: Mock round']"),
                until("!!document.querySelector('form.date-form input')"),
                wait(300),
            ],
            "#b-exams",
        ),
        "home-first-run": (
            rich(next_up=[], exams=[], loops=[], follow_ups=[], first_run=True),
            "",
            [until("!!document.querySelector('#first-run')"), wait(300)],
            None,
        ),
        "home-empty": (
            home_data(
                first_run=False,
                edition="student",
                studies=True,
                pages=[],
                clusters=[],
                graph={"nodes": [], "links": []},
                brain={"nodes": {"ids": []}},
                signals={},
                help={},
            ),
            "",
            [until(HOME), wait(300)],
            None,
        ),
        "home-empty-boards": (
            home_data(
                first_run=False,
                edition="student",
                studies=True,
                pages=[],
                clusters=[],
                graph={"nodes": [], "links": []},
                brain={"nodes": {"ids": []}},
                signals={},
                help={},
            ),
            "",
            [until(HOME), wait(300)],
            "#home-row-a",
        ),
        "home-personal": (
            rich(edition="personal", studies=False),
            "",
            [until(HOME), wait(300)],
            "#home-row-a",
        ),
        "home-feed-fresh": (
            rich(),
            "",
            [
                until(HOME),
                {
                    "op": "eval",
                    "js": "window.__stub['/api/home/version'] = { v: 'v2', private: false, update: null }; window.__stub['/api/home/delta'] = "
                    + json.dumps(
                        {
                            "v": "v2",
                            "full": False,
                            "sections": {
                                "feed": {
                                    "today": [
                                        {
                                            "ts": "2026-12-12T11:00:00+05:30",
                                            "day": TODAY,
                                            "kind": "note",
                                            "id": "notes/rust",
                                            "title": "Fresh note",
                                            "detail": "Saved",
                                            "subject": None,
                                        },
                                        *rich()["feed"]["today"],
                                    ],
                                    "week": [],
                                }
                            },
                        }
                    )
                    + "; 1",
                },
                until("!!document.querySelector('.fresh-dot')", 8000),
                wait(200),
            ],
            "#b-feed",
        ),
        "home-palette": (
            rich(),
            "",
            [
                until(HOME),
                {
                    "op": "eval",
                    "js": "document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true })); 1",
                },
                until("!!document.querySelector('.palette')"),
                wait(300),
            ],
            None,
        ),
        "help": (
            rich(),
            "",
            [
                until(HOME),
                click("#tab-help"),
                until("!!document.querySelector('.help h2')"),
                wait(300),
            ],
            None,
        ),
        "help-lower": (
            rich(),
            "",
            [
                until(HOME),
                click("#tab-help"),
                until("!!document.querySelector('.help h2')"),
                wait(300),
            ],
            "#b-sections",
        ),
        "help-empty": (
            rich(help={}),
            "",
            [
                until(HOME),
                click("#tab-help"),
                until("!!document.querySelector('.help h2')"),
                wait(300),
            ],
            None,
        ),
    }
    scroll = lambda t: (  # noqa: E731
        f"(() => {{ window.scrollTo(0, 0); const e = {json.dumps(t)} && document.querySelector({json.dumps(t)}); if (e) {{ e.scrollIntoView({{ block: 'start' }}); window.scrollBy(0, -72); }} return 1; }})()"
    )
    for name, (data, extra, pre, target) in states.items():
        steps = list(pre)
        for scheme, feats in SCHEMES.items():
            for w, h in ((1440, 900), (320, 700)):
                steps += [
                    {"op": "media", "features": [{"name": n, "value": v} for n, v in feats]},
                    {"op": "viewport", "w": w, "h": h},
                    wait(400),
                    {"op": "eval", "js": scroll(target)},
                    wait(150),
                    {"op": "shot", "path": str(d / f"{name}-{scheme}-{w}.png")},
                ]
        out = run_page(tmp_path, url, steps, init=app(data, extra))
        assert out["errors"] == [], (name, out["errors"])
    for name, target in (("snapshot", None), ("snapshot-boards", "#home-row-a")):
        steps = [until(HOME)]
        for scheme, feats in SCHEMES.items():
            for w, h in ((1440, 900), (320, 700)):
                steps += [
                    {"op": "media", "features": [{"name": n, "value": v} for n, v in feats]},
                    {"op": "viewport", "w": w, "h": h},
                    wait(400),
                    {"op": "eval", "js": scroll(target)},
                    wait(150),
                    {"op": "shot", "path": str(d / f"{name}-{scheme}-{w}.png")},
                ]
        out = run_page(
            tmp_path,
            snap(tmp_path, rich(as_of=_now_iso(), day=_now_iso()[:10]), "shot.html"),
            steps,
            init=[STUB],
        )
        assert out["errors"] == [], (name, out["errors"])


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


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_live_home_shows_every_board_and_control_and_each_does_what_it_says(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("listen", LISTEN),
            E("heads", HEADS),
            E("departures", "document.querySelector('#departures')"),
            E("caption", "document.querySelector('table.nu caption').textContent"),
            E("cols", "[...document.querySelectorAll('table.nu th')].map((t) => t.textContent)"),
            E(
                "rows",
                "[...document.querySelectorAll('table.nu tbody tr')].map((r) => [...r.children].slice(0, 4).map((c) => c.textContent))",
            ),
            E(
                "acts",
                "[...document.querySelectorAll('table.nu tbody tr')].map((r) => [...r.querySelectorAll('button.dbtn')].map((b) => b.getAttribute('aria-label')))",
            ),
            E(
                "shapes",
                "[...document.querySelectorAll('table.nu tbody tr')].map((r) => r.querySelectorAll('.nu-status svg').length).slice(0, 3)",
            ),
            E(
                "glyphs",
                "/[\\u25cf\\u25d0\\u21bb\\u25cc\\u25cb\\u25ab]/.test(document.querySelector('table.nu').textContent)",
            ),
            E("foot", "document.querySelector('#next-up .hfoot').textContent"),
            E("keep", "document.querySelector('.hkeep').textContent"),
            E(
                "band",
                "[document.querySelector('#cold-open').textContent, document.querySelector('#cold-open').getAttribute('aria-label')]",
            ),
            E(
                "brain",
                "[document.querySelector('.brain-slot').dataset.slot, document.querySelector('.brain-slot').textContent, document.querySelector('#b-brain .board-note').textContent]",
            ),
            E(
                "chat",
                "[document.querySelector('label[for=qc-q]').textContent, document.querySelector('#qc-q').type, !!document.querySelector('a[href=\"/manage#chat\"]')]",
            ),
            E("pin", "document.querySelector('.home-pin button').textContent"),
            E(
                "rowa",
                "[...document.querySelectorAll('#home-row-a > *')].map((b) => b.querySelector('h2').textContent)",
            ),
            E(
                "rowb",
                "[...document.querySelectorAll('#home-row-b > *')].map((b) => b.querySelector('h2').textContent)",
            ),
            # Copy prompt: ids only
            click("table.nu tbody tr:nth-child(1) button[aria-label='Copy prompt']"),
            U("t1", f"({TOAST}) === 'Copied.'"),
            E("c1", "window.__copied"),
            click("#b-loops button[aria-label='Copy prompt']"),
            E("c2", "window.__copied.slice(1)"),
            # the row lights its page in the brain; Show in brain calls it
            E("prep", "document.activeElement.blur(); 1"),
            {"op": "moveaway"},
            E("reset", "window.__bus.length = 0; 1"),
            {"op": "move", "sel": "table.nu tbody tr:nth-child(2)"},
            E("hov1", "window.__bus.slice()"),
            {"op": "moveaway"},
            E("hov2", "window.__bus.slice(1)"),
            E(
                "focus",
                "document.querySelector('table.nu tbody tr:nth-child(3) .nu-ttl').focus(); window.__bus.slice(2)",
            ),
            click("table.nu tbody tr:nth-child(2) button[aria-label='Show in brain']"),
            E("show", "window.__bus.filter((e) => e[0] === 'show')"),
            # Show in brain opens the Brain tab; the rest of the check goes on from Home
            E("shown", "document.querySelector('[role=tab][aria-selected=true]').id"),
            click("#tab-home"),
            until(HOME),
            # Focus: a toggle that Esc lets go
            click("table.nu tbody tr:nth-child(2) button[aria-label='Focus']"),
            E(
                "f1",
                "document.querySelector('table.nu tbody tr:nth-child(2) button[aria-label=Focus]').getAttribute('aria-pressed')",
            ),
            key("Escape", "Escape", 27),
            E(
                "f2",
                "document.querySelector('table.nu tbody tr:nth-child(2) button[aria-label=Focus]').getAttribute('aria-pressed')",
            ),
            # the item opens the reader
            click("table.nu tbody tr:nth-child(2) .nu-ttl"),
            E("reader", "document.body.dataset.reader"),
            # the feed range is two radios
            E(
                "range",
                "[...document.querySelectorAll('input[name=feed-range]')].map((r) => [r.value, r.checked])",
            ),
            E(
                "feed0",
                "[...document.querySelectorAll('#b-feed .brow-ttl')].map((t) => t.textContent)",
            ),
            click("input[value=week]"),
            E(
                "feed1",
                "[...document.querySelectorAll('#b-feed .brow-ttl')].map((t) => t.textContent)",
            ),
            E("feed1h", "[...document.querySelectorAll('#b-feed h3')].map((h) => h.textContent)"),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["heads"] == [
        "Next up",
        "Your brain",
        "Live feed",
        "Exams and deadlines",
        "Quick chat",
        "Open loops",
        "Back on your mind",
    ], v["heads"]
    assert (
        v["departures"] is None
        and v["caption"] == "Next up"
        and v["cols"] == ["Time", "Item", "Topic", "Status", "Actions"]
    )
    assert v["rows"] == [
        ["In 2 days", "DSA, testAssessment", "Maths", "Due"],
        ["Now", "Limits and continuityTaught, not yet checked", "Maths", "Learning"],
        ["Next", "SeriesRefresh", "Maths", "Needs refresh"],
        ["Today", "Ship the parserOpen loop", "Rust", "Open"],
        ["10 Dec", "SeriesDecision to revisit", "Maths", "Due"],
    ], v["rows"]
    assert (
        v["shapes"] == [0, 1, 1] and v["glyphs"] is False
    )  # the kit's State: an svg shape and the word (none for a word status), no Unicode glyph
    assert v["acts"][0] == ["Copy prompt", "Show in brain"] and v["acts"][1] == [
        "Copy prompt",
        "Show in brain",
        "Focus",
    ]
    assert (
        v["foot"] == "That is everything due today."
        and v["keep"] == "Maths: Stays sharp about 9 days"
    )
    assert v["band"] == ["90-second check", "Start a 90-second check of what is due"]
    assert v["brain"] == [
        "home",
        "The 3D brain could not start on this computer. Reload",
        "7 pages in 2 topics",
    ]
    assert v["chat"] == ["Ask your notes", "text", True] and v["pin"] == "Pin layout"
    assert v["rowa"] == ["Live feed", "Exams and deadlines", "Quick chat"] and v["rowb"] == [
        "Open loops",
        "Back on your mind",
    ]
    assert v["c1"] == ["/keepfold mock assess/dsa"] and v["c2"] == [
        "Let's work on the open loop [[loops/ship]] from Keepfold."
    ]
    assert v["hov1"] == [["hover", "notes/limits"]] and v["hov2"] == [["hover", None]]
    assert v["focus"] == [["hover", "notes/series"]] and v["show"] == [["show", "notes/limits"]]
    assert v["shown"] == "tab-brain", v["shown"]
    assert v["f1"] == "true" and v["f2"] == "false" and v["reader"] == "notes/limits"
    assert (
        v["range"] == [["today", True], ["week", False]]
        and v["feed0"] == ["Series", "Rust ownership"]
        and v["feed1"] == ["Limits and continuity"]
        and v["feed1h"] == ["Maths"]
    )
    clean(out)


# ---- 2. an empty vault says how to fill each list (:750) ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_an_empty_home_says_how_to_fill_each_list_in_one_sentence(tmp_path, url):
    empty = home_data(
        first_run=False, edition="student", studies=True, imported=True, signals={}, help={}
    )
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("heads", HEADS),
            E(
                "sentences",
                "[...document.querySelectorAll('#view-home .hempty, #next-up .hfoot')].map((e) => e.textContent)",
            ),
            E("table", "!!document.querySelector('table.nu')"),
            E(
                "controls",
                "[...document.querySelectorAll('#view-home button')].map((b) => b.textContent)",
            ),
            *tab_to_help(),
            E("help", "[...document.querySelectorAll('.help .hempty')].map((e) => e.textContent)"),
        ],
        init=app(empty),
    )
    v = out["by"]
    assert v["heads"] == [
        "Next up",
        "Your brain",
        "Live feed",
        "Exams and deadlines",
        "Quick chat",
        "Open loops",
        "Back on your mind",
    ], v["heads"]
    assert v["sentences"] == [
        "Board clear. Nothing due. Run /keepfold in Claude to start something new.",
        "Nothing yet today. What you save, study and ask shows up here.",
        "Add an exam date. Tell any Claude chat about a test and its date.",
        "No open loops. Say 'remind me to…' in any Claude chat.",
        "Nothing coming back today. Old ideas and decisions return here when they are due another look.",
    ]
    for line in v["sentences"]:  # one sentence that says what fills it, never a bare "None"
        assert len(line.split()) >= 5 and line.endswith((".", "…")), line
    assert v["table"] is False and "90-second check" not in v["controls"]
    assert v["help"] == ["Run /keepfold help in Claude for every command."] * 2
    clean(out)


# ---- 3. a live update lands in place (:988) ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_live_home_applies_a_new_note_in_place_and_keeps_focus_and_the_chat_text(tmp_path, url):
    feed = rich()["feed"]
    newer = {
        "ts": "2026-12-12T11:00:00+05:30",
        "day": TODAY,
        "kind": "note",
        "id": "notes/rust",
        "title": "Fresh note",
        "detail": "Saved",
        "subject": None,
    }
    delta = {
        "v": "v2",
        "full": False,
        "sections": {"feed": {"today": [newer, *feed["today"]], "week": feed["week"]}, "loops": []},
    }
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            click("#qc-q"),
            *[key(c, "Key" + c.upper(), ord(c.upper())) for c in "abc"],
            E(
                "mark",
                "window.__q = document.querySelector('#qc-q'); window.__row = document.querySelector('table.nu tbody tr'); window.__board = document.querySelector('#b-exams'); window.scrollTo(0, 120); [window.__q.value, window.scrollY]",
            ),
            E("fresh0", "document.querySelectorAll('.fresh-dot').length"),
            E(
                "flip",
                f"window.__stub['/api/home/version'] = {{ v: 'v2', private: false, update: null }}; window.__stub['/api/home/delta'] = {json.dumps(delta)}; 1",
            ),
            U(
                "new",
                "[...document.querySelectorAll('#b-feed .brow-ttl')].some((t) => t.textContent === 'Fresh note')",
                8000,
            ),
            E(
                "same",
                "[document.activeElement === window.__q, window.__q.isConnected, window.__q.value, window.__row.isConnected, window.__board.isConnected, window.scrollY]",
            ),
            E(
                "dot",
                "[...document.querySelectorAll('.fresh-dot')].map((d) => d.closest('.brow').querySelector('.brow-ttl').textContent)",
            ),
            E(
                "sr",
                "[...document.querySelectorAll('.fresh-dot + .visually-hidden')].map((e) => e.textContent)",
            ),
            E(
                "loops",
                "[document.querySelector('#b-loops .hempty').textContent, document.querySelectorAll('table.nu tbody tr').length]",
            ),
            # the same data again redraws nothing: the dot stays until the next data
            wait(3600),
            E("dot2", "document.querySelectorAll('.fresh-dot').length"),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["mark"][0] == "abc" and v["fresh0"] == 0
    assert (
        v["same"][:5] == [True, True, "abc", True, True] and v["same"][5] == v["mark"][1]
    )  # focus, text, rows, scroll survive
    assert v["dot"] == ["Fresh note"] and v["sr"] == ["New"] and v["dot2"] == 1
    assert (
        v["loops"][0].startswith("No open loops.") and v["loops"][1] == 4
    )  # the loop left Next up too
    clean(out)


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


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_live_home_runs_a_90_second_check_with_the_keyboard_alone(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("focus", "document.querySelector('#cold-open').focus(); document.activeElement.id"),
            SPACE,
            U("open", "!!document.querySelector('.cold-item')"),
            E("opener", "document.querySelector('#cold-open').getAttribute('aria-expanded')"),
            E(
                "first",
                "document.querySelector('#departures .cold-unfold') === document.querySelector('#departures').firstElementChild",
            ),
            E(
                "titles",
                "[...document.querySelectorAll('.cold-item h3')].map((h) => h.textContent)",
            ),
            E(
                "timer",
                "[document.querySelector('.cold-timer').getAttribute('role'), document.querySelector('.cold-timer').textContent]",
            ),
            E("focus1", "document.activeElement.getAttribute('aria-label')"),
            E(
                "nolimit",
                "[document.querySelector('.cold input').type, document.querySelector('.cold input').checked, document.querySelector('.cold label').textContent]",
            ),
            E("before", "document.querySelectorAll('.cold-sum, .cold-acts').length"),
            SPACE,
            E(
                "sum",
                "[document.querySelector('.cold-sum').textContent, document.querySelector('.cold-sum').children.length, document.querySelectorAll('.cold-item img').length]",
            ),
            E(
                "labels",
                "[...document.querySelectorAll('.cold-item:first-of-type .cold-acts button')].map((b) => [b.type, b.textContent, b.getAttribute('aria-label')])",
            ),
            E("focus2", "document.activeElement.textContent"),
            key("Tab", "Tab", 9),
            E("focus3", "document.activeElement.textContent"),
            SPACE,
            U("said", "!!document.querySelector('.cold-item:first-of-type p.muted').textContent"),
            E("saidt", "document.querySelector('.cold-item:first-of-type p.muted').textContent"),
            E(
                "disabled",
                "[...document.querySelectorAll('.cold-item:first-of-type .cold-acts button')].map((b) => b.getAttribute('aria-disabled'))",
            ),
            E("post", posts()),
            wait(1200),
            E("ticked", "document.querySelector('.cold-timer').textContent"),
            key("Escape", "Escape", 27),
            E(
                "closed",
                "[!document.querySelector('#b-cold'), document.activeElement.id, document.querySelector('#cold-open').getAttribute('aria-expanded')]",
            ),
        ],
        init=app(extra=CHECK_JS),
    )
    v = out["by"]
    assert v["focus"] == "cold-open" and v["opener"] == "true" and v["first"] is True
    assert v["titles"] == ["Hashing", "Arrays", "Ownership"]
    assert v["timer"][0] == "timer" and v["timer"][1] in ("1:30 left", "1:29 left")
    assert v["focus1"] == "Reveal what you wrote about Hashing" and v["nolimit"] == [
        "checkbox",
        False,
        " No time limit",
    ]
    assert v["before"] == 0
    assert v["sum"] == [
        "Keys to slots via a hash fast <img src=x onerror=alert(1)>",
        0,
        0,
    ]  # shown as text, no element from it
    assert v["labels"] == [
        ["button", "Forgot", "Forgot: Hashing"],
        ["button", "Shaky", "Shaky: Hashing"],
        ["button", "Knew it", "Knew it: Hashing"],
    ]
    assert v["focus2"] == "Forgot" and v["focus3"] == "Shaky"
    assert re.fullmatch(r"Saved: Shaky, answered in \d+ s\.", v["saidt"]), v[
        "saidt"
    ]  # measured in the page, never sent
    assert v["disabled"] == ["true", "true", "true"]
    assert v["post"] == ["POST /api/home/check/answer"]
    assert v["ticked"].endswith(" left") and v["ticked"] != v["timer"][1]
    assert v["closed"] == [True, "cold-open", "false"]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_90_second_check_says_when_nothing_is_due_fails_to_load_runs_out_and_finishes(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            click("#cold-open"),
            until(
                "!!document.querySelector('.cold-timer') && document.querySelector('.cold-timer').textContent !== ''"
            ),
            E(
                "empty",
                "[document.querySelector('.cold-timer').textContent, document.activeElement.getAttribute('aria-label'), document.querySelectorAll('.cold-item').length]",
            ),
            key("Escape", "Escape", 27),
            E(
                "fail",
                "window.__stub['/api/home/check'] = { status: 500, json: { error: 'The app is busy.' } }; 1",
            ),
            click("#cold-open"),
            U(
                "failed",
                "document.querySelector('.cold-timer').textContent.startsWith('The check')",
            ),
            E(
                "failt",
                "[document.querySelector('.cold-timer').textContent, document.activeElement.textContent]",
            ),
            key("Escape", "Escape", 27),
            # the clock runs out: unanswered ones are not recorded and the buttons stop
            E("items", f"window.__stub['/api/home/check'] = {json.dumps(CHECK)}; 1"),
            click("#cold-open"),
            U(
                "up",
                "document.querySelector('.cold-timer').textContent.startsWith('Time is up')",
                8000,
            ),
            E(
                "upt",
                "[document.querySelector('.cold-timer').textContent, document.querySelector('.cold input').disabled, [...document.querySelectorAll('.cold-acts button')].length]",
            ),
            key("Escape", "Escape", 27),
            # answering every one before the end
            click("#cold-open"),
            U("again", "!!document.querySelector('.cold-item')"),
            E(
                "nol",
                "document.querySelector('.cold input').click(); document.querySelector('.cold-timer').textContent",
            ),
            E(
                "all",
                """(async () => { for (let i = 0; i < 3; i++) { const it = document.querySelectorAll('.cold-item')[i];
            it.querySelector('button').click(); await new Promise((r) => setTimeout(r, 60)); it.querySelector('.cold-acts button').click(); await new Promise((r) => setTimeout(r, 120)); }
            return document.querySelector('.cold-timer').textContent; })()""",
            ),
            E("posts", posts()),
        ],
        init=app(extra=FAST),
    )
    v = out["by"]
    assert v["empty"] == ["Nothing is due right now.", "Close the 90-second check", 0]
    assert v["failt"] == ["The check could not load. The app is busy.", "Close"]
    assert v["upt"][0] == "Time is up. Unanswered ones are not recorded." and v["upt"][1] is True
    assert v["nol"] == "No time limit" and v["all"] == "Done. Your answers are saved."
    assert v["posts"].count("POST /api/home/check/answer") == 3
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_90_second_check_starts_without_a_time_limit_and_without_motion_when_motion_is_reduced(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            click("#cold-open"),
            until("!!document.querySelector('.cold-item')"),
            wait(500),
            E(
                "t",
                "[document.querySelector('.cold-timer').textContent, document.querySelector('.cold input').checked]",
            ),
            E(
                "anims",
                "[document.getAnimations().filter((a) => !a.timeline || a.timeline.constructor === DocumentTimeline).length, getComputedStyle(document.querySelector('.cold-unfold')).animationName]",
            ),
        ],
        init=app(extra=CHECK_JS),
        reduced=True,
    )
    assert out["by"]["t"] == ["No time limit", True] and out["by"]["anims"] == [0, "none"]
    # and with motion allowed the panel unfolds from the button (one CSS animation, 220 ms)
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            click("#cold-open"),
            until("!!document.querySelector('.cold-item')"),
            E(
                "a",
                "[getComputedStyle(document.querySelector('.cold-unfold')).animationName, getComputedStyle(document.querySelector('.cold-unfold')).animationDuration]",
            ),
        ],
        init=app(extra=CHECK_JS),
    )
    assert out["by"]["a"] == ["unfold", "0.22s"]
    clean(out)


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


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_live_home_offers_a_downloaded_export_and_not_this_one_removes_it(tmp_path, url):
    busy = "window.__stub['/api/import/pickup/add'] = { status: 409, json: { error: 'Wait: Indexing is still running.' } }; window.__stub['/api/import/pickup/dismiss'] = { ok: true };"
    out = run(
        tmp_path,
        url,
        [
            U("card", "!!document.querySelector('#b-pickup')"),
            E(
                "first",
                "document.querySelector('#b-pickup') === document.querySelector('#departures').firstElementChild",
            ),
            E(
                "title",
                "[document.querySelector('#b-pickup h2').textContent, document.querySelector('#b-pickup .brow-ttl').textContent, document.querySelector('#b-pickup .brow-sub').textContent, document.querySelector('#b-pickup .brow-sub').children.length]",
            ),
            E(
                "buttons",
                "[...document.querySelectorAll('#b-pickup button')].map((b) => b.textContent)",
            ),
            click("#b-pickup button"),
            U("toast", f"({TOAST}) !== ''"),
            E("toast", TOAST),
            E("stays", "!!document.querySelector('#b-pickup')"),
            E("buttons2", "[...document.querySelectorAll('#b-pickup button')][1].click(); 1"),
            U("gone", "!document.querySelector('#b-pickup')"),
            E("focus", "document.activeElement.id"),
            E("posts", posts()),
        ],
        init=app(extra=f"window.__stub['/api/import/pickup'] = {json.dumps(FOUND)};" + busy),
    )
    v = out["by"]
    assert v["first"] is True and v["title"][0] == "Found in Downloads"
    assert (
        v["title"][1] == "You downloaded a claude.ai export on 11 Dec. Add its chats to Keepfold?"
    )
    assert (
        v["title"][2] == "a&amp;b.zip, from claude.ai" and v["title"][3] == 0
    )  # the name is text, entity and all
    assert (
        v["buttons"] == ["Add chats", "Not this one"]
        and v["toast"] == "Wait: Indexing is still running."
        and v["stays"] is True
    )
    assert v["focus"] == "h-home" and v["posts"] == [
        "POST /api/import/pickup/add",
        "POST /api/import/pickup/dismiss",
    ]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_claude_ai_reminder_card_says_how_or_later_and_google_history_says_history(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            U("card", "!!document.querySelector('#b-pickup')"),
            E(
                "card",
                "[document.querySelector('#b-pickup h2').textContent, document.querySelector('#b-pickup .brow-ttl').textContent, [...document.querySelectorAll('#b-pickup a, #b-pickup button')].map((e) => [e.textContent, e.getAttribute('href')])]",
            ),
            click("#b-pickup button"),
            U("gone", "!document.querySelector('#b-pickup')"),
            E("posts", posts()),
        ],
        init=app(
            extra="window.__stub['/api/import/pickup'] = { found: null, remind: true }; window.__stub['/api/import/pickup/later'] = { ok: true };"
        ),
    )
    v = out["by"]
    assert v["card"] == [
        "claude.ai chats",
        "Export your claude.ai chats so Keepfold keeps all of them (2 minutes)",
        [["Show me how", "/manage#import-claude"], ["Later", None]],
    ]
    assert v["posts"] == ["POST /api/import/pickup/later"]
    clean(out)
    g = dict(FOUND["found"], source="google-activity", host=None)
    out = run(
        tmp_path,
        url,
        [
            U("card", "!!document.querySelector('#b-pickup')"),
            E(
                "buttons",
                "[...document.querySelectorAll('#b-pickup button')].map((b) => b.textContent)",
            ),
            E("sub", "document.querySelector('#b-pickup .brow-sub').textContent"),
        ],
        init=app(
            extra=f"window.__stub['/api/import/pickup'] = {json.dumps({'found': g, 'remind': False})};"
        ),
    )
    assert (
        out["by"]["buttons"] == ["Add history", "Not this one"]
        and out["by"]["sub"] == "a&amp;b.zip"
    )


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


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_morning_card_shows_the_letter_as_text_in_both_themes(tmp_path, url):
    bg = "getComputedStyle(document.querySelector('#b-morning')).backgroundColor"
    out = run(
        tmp_path,
        url,
        [
            U("card", "!!document.querySelector('#b-morning')"),
            E(
                "first",
                "document.querySelector('#b-morning') === document.querySelector('#departures').firstElementChild",
            ),
            E("title", "document.querySelector('#b-morning h2').textContent"),
            E(
                "rows",
                "[...document.querySelectorAll('#b-morning .brow-ttl')].map((e) => e.textContent)",
            ),
            E(
                "links",
                "[...document.querySelectorAll('#b-morning .hlinks a')].map((a) => [a.textContent, a.getAttribute('href')])",
            ),
            E(
                "tags",
                "[...new Set([...document.querySelectorAll('#b-morning *')].map((e) => e.tagName.toLowerCase()))].sort()",
            ),
            E("anchors", "document.querySelectorAll('#b-morning a').length"),
            E("light", bg),
            {"op": "media", "features": [{"name": "prefers-color-scheme", "value": "dark"}]},
            wait(100),
            E("dark", bg),
        ],
        init=app(extra=f"window.__stub['/api/night/letter'] = {json.dumps(LETTER)};"),
    )
    v = out["by"]
    assert v["first"] is True and v["title"] == "While you slept"
    assert v["rows"] == [ln["text"] for ln in LETTER["lines"]]
    assert v["links"] == [
        ["Answer them in Needs you", "/manage#review"],
        ["Undo last night in Today’s wrap-up", "/manage#tonight"],
    ]
    assert "img" not in v["tags"] and "script" not in v["tags"] and v["anchors"] == 2
    assert v["light"] != v["dark"]
    clean(out)
    # nothing to answer: no link to Needs you
    calm = dict(LETTER, lines=[{"id": "filed", "n": 1, "text": "Filed 1 chat."}])
    out = run(
        tmp_path,
        url,
        [
            U("card", "!!document.querySelector('#b-morning')"),
            E(
                "links",
                "[...document.querySelectorAll('#b-morning .hlinks a')].map((a) => a.getAttribute('href'))",
            ),
        ],
        init=app(extra=f"window.__stub['/api/night/letter'] = {json.dumps(calm)};"),
    )
    assert out["by"]["links"] == ["/manage#tonight"]


# ---- 7. Add a date, settle, the calendar's suggestions (:1432) ----

BODIES = "window.__bodies.slice()"
EXAMS = "#b-exams"
FORM_FOCUS = "document.activeElement.id"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("narrow", [None, 375])
def test_the_live_home_adds_an_exam_date_with_the_servers_words_and_the_keyboard(
    tmp_path, url, narrow
):
    view = at_width(narrow) if narrow else []
    shown = "(b) => b.offsetParent !== null && b.getBoundingClientRect().width > 0 && b.getBoundingClientRect().left >= 0 && b.getBoundingClientRect().right <= innerWidth"
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            *view,
            E("setv", SETV + " window.__setv = setv; 1"),
            E(
                "suggested",
                f"[...document.querySelectorAll('{EXAMS} .hrow:not(.settle)')].filter((r) => r.querySelector('button.btn')).map((r) => [r.querySelector('.brow-ttl').textContent, r.querySelector('button.btn').textContent, r.querySelector('button.btn').getAttribute('aria-label')])",
            ),
            E(
                "exams",
                f"[...document.querySelectorAll('{EXAMS} .hrow:not(.settle)')].filter((r) => !r.querySelector('button.btn')).map((r) => r.querySelector('.brow-ttl').textContent)",
            ),
            click("#date-open"),
            U("form", "!!document.querySelector('#date-what')"),
            E(
                "open",
                f"[!document.querySelector('#date-open'), {FORM_FOCUS}, [...document.querySelectorAll('form.date-form label')].map((l) => [l.textContent, l.htmlFor, !!document.getElementById(l.htmlFor)])]",
            ),
            E(
                "fields",
                "(() => { const w = document.querySelector('#date-what'), d = document.querySelector('#date-when'), k = document.querySelector('#date-kind'); return [w.placeholder, w.maxLength, w.required, d.type, d.min, k.value, [...k.options].map((o) => o.textContent), document.querySelector('form.date-form').noValidate]; })()",
            ),
            E(
                "buttons",
                "[...document.querySelectorAll('form.date-form button')].map((b) => [b.type, b.textContent])",
            ),
            # Esc closes the form and puts the focus back on Add a date; so does Cancel
            key("Escape", "Escape", 27),
            E("esc", f"[!document.querySelector('form.date-form'), {FORM_FOCUS}]"),
            click("#date-open"),
            U("form2", "!!document.querySelector('#date-what')"),
            click("form.date-form button:nth-of-type(2)"),
            E("cancel", FORM_FOCUS),
            # a refusal: the server's words in the toast, and the form stays open
            click("#date-open"),
            U("form3", "!!document.querySelector('#date-what')"),
            E(
                "fill1",
                "window.__setv('#date-what', 'DSA exam'); window.__setv('#date-when', '2001-01-01'); document.querySelector('form.date-form').requestSubmit(); 1",
            ),
            U("refused", f"({TOAST}) === 'That date has passed.'"),
            E("stays", "!!document.querySelector('form.date-form')"),
            E(
                "visible",
                f"(() => {{ const ok = {shown}; return [[...document.querySelectorAll('{EXAMS} .hrow button.btn, form.date-form button')].map((b) => [b.textContent, ok(b)]), document.documentElement.scrollWidth > innerWidth]; }})()",
            ),
            # the submit: added, the form closes, the focus is back on its opener
            E(
                "fill2",
                "window.__setv('#date-when', '2026-12-20'); window.__setv('#date-what', 'DSA &amp; <i exam'); document.querySelector('form.date-form').requestSubmit(); 1",
            ),
            U("added", f"({TOAST}).startsWith('Added:')"),
            E("addedt", TOAST),
            U("closed", "!document.querySelector('form.date-form')"),
            E("focus", FORM_FOCUS),
            # a calendar event that looks like an exam is one click
            click(f"{EXAMS} button[aria-label='Add as exam: OS exam']"),
            U("sug", f"({TOAST}) === 'Added: OS exam on 18 Dec.'"),
            E("bodies", BODIES),
            E("imgs", "document.querySelectorAll('#view-home img, #view-home i').length"),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["suggested"] == [["OS exam", "Add as exam", "Add as exam: OS exam"]] and v[
        "exams"
    ] == ["DSA, test", "Google, interview"]
    assert v["open"][:2] == [True, "date-what"] and v["open"][2] == [
        ["What", "date-what", True],
        ["When", "date-when", True],
        ["Exam or deadline", "date-kind", True],
    ]
    assert v["fields"] == ["DSA exam", 120, True, "date", TODAY, "exam", ["Exam", "Deadline"], True]
    assert v["buttons"] == [["submit", "Add"], ["button", "Cancel"]]
    assert v["esc"] == [True, "date-open"] and v["cancel"] == "date-open"
    assert (
        v["stays"] is True and v["visible"][1] is False and all(ok for _, ok in v["visible"][0])
    ), v["visible"]
    assert (
        v["addedt"] == "Added: DSA &amp; <i exam on 20 Dec."
        and v["focus"] == "date-open"
        and v["imgs"] == 0
    )
    assert v["bodies"] == [
        ["date", {"what": "DSA exam", "when": "2001-01-01", "kind": "exam"}],
        ["date", {"what": "DSA &amp; <i exam", "when": "2026-12-20", "kind": "exam"}],
        ["date", {"what": "OS exam", "when": "2026-12-18", "kind": "exam"}],
    ]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_settle_rows_post_the_outcome_open_a_date_form_that_esc_closes_and_say_so(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("setv", SETV + " window.__setv = setv; 1"),
            E(
                "rows",
                f"[...document.querySelectorAll('{EXAMS} .settle')].map((r) => [r.querySelector('.brow-ttl').textContent, r.querySelector('.brow-sub').textContent, [...r.querySelectorAll('button')].map((b) => b.getAttribute('aria-label'))])",
            ),
            E("sub", f"document.querySelector('{EXAMS} h3').textContent"),
            click("button[aria-label='Passed: Old test']"),
            U("saved", f"({TOAST}) === 'Saved: Old test passed.'"),
            # no date: an inline date form, labelled, Esc closes it and the focus goes back to its button
            click("button[aria-label='Add date: Mock round']"),
            U("form", "!!document.querySelector('form.date-form input[type=date]')"),
            E(
                "form",
                f"(() => {{ const i = document.querySelector('form.date-form input'); return [{FORM_FOCUS}.startsWith('settle-'), document.querySelector('label[for=' + i.id + ']').textContent, i.min, document.querySelector('form.date-form button').getAttribute('aria-label')]; }})()",
            ),
            key("Escape", "Escape", 27),
            E(
                "esc",
                "[!document.querySelector('form.date-form'), document.activeElement.getAttribute('aria-label')]",
            ),
            click("button[aria-label='Add date: Mock round']"),
            U("form2", "!!document.querySelector('form.date-form input')"),
            click("form.date-form button[type=submit]"),
            U("pick", f"({TOAST}) === 'Pick a date.'"),
            E(
                "fill",
                "window.__setv('form.date-form input', '2026-12-20'); document.querySelector('form.date-form').requestSubmit(); 1",
            ),
            U("said", f"({TOAST}) === 'Saved: Mock round on 20 Dec.'"),
            # a plan past its deadline asks for a new one, not before today
            click("button[aria-label='New deadline: Sprint']"),
            U("form3", "!!document.querySelector('form.date-form input')"),
            E(
                "plan",
                "(() => { const i = document.querySelector('form.date-form input'); return [document.querySelector('label[for=' + i.id + ']').textContent, i.min, document.querySelector('form.date-form button').getAttribute('aria-label')]; })()",
            ),
            E("bodies", BODIES),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["rows"] == [
        [
            "Old test",
            "date passed, 10 Dec",
            ["Taken: Old test", "Passed: Old test", "Failed: Old test", "Not sure: Old test"],
        ],
        ["Mock round", "no date", ["Add date: Mock round"]],
        ["Sprint", "plan past its deadline, 1 Dec", ["Done: Sprint", "New deadline: Sprint"]],
    ]
    assert v["sub"] == "Needs a date or a result"
    assert v["form"] == [True, "Date", "", "Save the date for Mock round"] and v["esc"] == [
        True,
        "Add date: Mock round",
    ]
    assert v["plan"] == ["New deadline", TODAY, "Save the deadline for Sprint"]
    assert v["bodies"] == [
        ["settle", {"id": "assess/old", "outcome": "pass"}],
        ["settle", {"id": "assess/nodate", "date": "2026-12-20"}],
    ]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_esc_closes_one_layer_at_a_time_the_newest_first(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            click("#cold-open"),
            until("!!document.querySelector('.cold-item')"),
            click("#date-open"),
            until("!!document.querySelector('#date-what')"),
            key("Escape", "Escape", 27),
            E(
                "one",
                "[!!document.querySelector('#b-cold'), !!document.querySelector('#date-what'), document.activeElement.id]",
            ),
            key("Escape", "Escape", 27),
            E("two", "[!!document.querySelector('#b-cold'), document.activeElement.id]"),
        ],
        init=app(extra=CHECK_JS),
    )
    assert out["by"]["one"] == [True, False, "date-open"] and out["by"]["two"] == [
        False,
        "cold-open",
    ]
    clean(out)


# ---- 8. no study features for someone who does not study (:955) ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_personal_home_has_no_study_features_and_its_own_boards(tmp_path, url):
    personal = rich(
        edition="personal",
        studies=False,
        imported=False,
        exams=[],
        next_up=[],
        follow_ups=[],
        loops=[],
        feed={
            "today": rich()["feed"]["today"]
            + [
                {
                    "ts": "2026-12-12T12:00:00+05:30",
                    "day": TODAY,
                    "kind": "chat",
                    "id": "notes/rust",
                    "title": "A chat",
                    "detail": "Claude",
                }
            ],
            "week": [],
        },
    )
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("tabs", "[...document.querySelectorAll('[role=tab]')].map((t) => t.textContent)"),
            E("heads", HEADS),
            E(
                "steps",
                "[...document.querySelectorAll('#first-run .hrow')].map((r) => [r.querySelector('.code').textContent, r.querySelector('.brow-ttl').textContent])",
            ),
            E(
                "feed",
                "[...document.querySelectorAll('#b-feed .brow-ttl')].map((t) => t.textContent)",
            ),
            E(
                "rows",
                "[[...document.querySelectorAll('#home-row-a > *')].map((b) => b.querySelector('h2').textContent), [...document.querySelectorAll('#home-row-b > *')].map((b) => b.querySelector('h2').textContent)]",
            ),
            E(
                "chats",
                "[...document.querySelectorAll('#b-chats .brow-ttl')].map((t) => t.textContent)",
            ),
            E(
                "people",
                "[...document.querySelectorAll('#b-people .brow-ttl')].map((t) => t.textContent)",
            ),
            E("pin", "!!document.querySelector('.home-pin')"),
            E(
                "chat",
                "document.querySelector('.qc-need') && document.querySelector('.qc-need').textContent",
            ),
            E("study", "!!document.querySelector('#view-study')"),
            E("add", "!!document.querySelector('#date-open')"),
        ],
        init=app(personal, "window.__stub['/api/chat'] = { missing: ['llm'], loads: null };"),
    )
    v = out["by"]
    assert (
        v["tabs"] == ["Home", "Brain", "Library", "You", "Timeline", "Ideas", "Help"]
        and v["study"] is False
        and v["add"] is False
        and v["pin"] is False
    )
    assert v["heads"] == [
        "Start here",
        "Your brain",
        "Live feed",
        "Recent AI chats",
        "Quick chat",
        "Open loops",
        "People",
        "Journal",
    ], v["heads"]
    assert v["steps"] == [["1", "Add your chats"], ["2", "Connect an AI app"], ["3", "Ask Chat"]]
    assert v["feed"] == ["Series", "A chat"]  # a study row (an ask) stays out of a personal feed
    assert v["rows"] == [
        ["Live feed", "Recent AI chats", "Quick chat"],
        ["Open loops", "People", "Journal"],
    ]
    assert v["chats"] == ["A chat"] and v["people"] == ["Asha"]
    assert (
        v["chat"].endswith("your notes, saved chats, browsing. Set up a local model")
        and "study" not in v["chat"]
    )
    clean(out)
    # once something is imported the everyone steps go, and the empty Next up says what shows there
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("heads", HEADS),
            E("foot", "document.querySelector('#next-up .hfoot').textContent"),
        ],
        init=app(
            rich(
                edition="business",
                studies=False,
                imported=True,
                exams=[],
                next_up=[],
                follow_ups=[],
                loops=[],
            )
        ),
    )
    assert (
        "Start here" not in out["by"]["heads"]
        and out["by"]["foot"] == "Nothing next. Open loops and decisions that come due show here."
    )
    # a student who has never been checked gets the study steps
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E(
                "steps",
                "[...document.querySelectorAll('#first-run .brow-ttl')].map((t) => t.textContent)",
            ),
        ],
        init=app(rich(first_run=True, exams=[], next_up=[], follow_ups=[], loops=[])),
    )
    assert out["by"]["steps"] == [
        "Add a test date",
        "Run /keepfold in Claude",
        "Import your notes or chats",
    ]


# ---- 9. Help ----

HELP_MD = "Read this first.\nIt is for Claude.\n---\n| Command | What it does |\n|---|---|\n| `/keepfold review` | Review what is due |\n| `/keepfold log assessment\\|result` | Records a result |\n| `keepfold doctor` | Check the setup |\n| `plain` | Not a command |\n"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_help_renders_the_commands_table_with_a_copy_button_and_a_cell_keeps_its_escaped_pipe(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            *tab_to_help(),
            E(
                "lines",
                "[...document.querySelectorAll('.help .prose p')].map((p) => p.textContent)",
            ),
            E(
                "heads",
                "[...document.querySelectorAll('.help h2, .help h3')].map((h) => h.tagName + ' ' + h.textContent)",
            ),
            E(
                "table",
                "[...document.querySelectorAll('.help-cmds tbody tr')].map((r) => [...r.children].map((c) => c.textContent))",
            ),
            E("head", "[...document.querySelectorAll('.help-cmds th')].map((c) => c.textContent)"),
            E(
                "copy",
                "[...document.querySelectorAll('.help-cmds .copycell button')].map((b) => b.getAttribute('aria-label'))",
            ),
            click(".help-cmds button[aria-label='Copy /keepfold review']"),
            U("t", f"({TOAST}) === 'Copied.'"),
            E("copied", "window.__copied"),
            E("names", "document.querySelector('.help .md:not(.help-cmds)').textContent"),
            E(
                "sections",
                "[...document.querySelectorAll('.help-sections tr')].map((r) => [r.querySelector('kbd').textContent, r.querySelector('th').textContent])",
            ),
            E(
                "saving",
                "document.querySelectorAll('#view-help h2')[1].nextElementSibling.children.length",
            ),
            E(
                "md",
                "[...new Set([...document.querySelectorAll('.help-cmds *')].map((e) => e.tagName.toLowerCase()))].sort()",
            ),
        ],
        init=app(
            rich(
                help={
                    "commands_md": HELP_MD,
                    "glossary_md": "**Fold** is a saved page. [[notes/series]] is one.",
                }
            )
        ),
    )
    v = out["by"]
    assert v["lines"][0].endswith(", Asha. Here is everything Keepfold can do.")
    assert (
        v["lines"][1]
        == "This page is read-only: buttons copy a command to paste into Claude; Claude does every write."
    )
    assert v["lines"][2] == "New to Keepfold? Show the welcome guide"
    assert v["heads"] == [
        "H2 Commands",
        "H2 How saving works",
        "H2 The names",
        "H2 This dashboard",
        "H2 Sections",
        "H3 Keyboard",
    ]
    assert v["head"] == ["Command", "What it does"]
    assert v["table"] == [
        ["/keepfold review", "Review what is due"],
        ["/keepfold log assessment|result", "Records a result"],
        ["keepfold doctor", "Check the setup"],
        ["plain", "Not a command"],
    ]
    assert v["copy"] == [
        "Copy /keepfold review",
        "Copy /keepfold log assessment|result",
        "Copy keepfold doctor",
    ] and v["copied"] == ["/keepfold review"]
    assert v["names"] == "Fold is a saved page. Series is one." and v["saving"] == 5
    assert v["sections"] == [
        [str(i + 1), f"{i + 1} {t}"]
        for i, t in enumerate(
            ["Home", "Brain", "Library", "You", "Timeline", "Ideas", "Study", "Help"]
        )
    ]
    assert set(v["md"]) <= {
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
        "code",
        "span",
        "button",
        "svg",
        "path",
        "rect",
        "circle",
        "line",
        "div",
        "p",
    }
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_keyboard_list_in_help_is_the_one_keymap_the_shell_keeps(tmp_path, url):
    # the four global lines here, and the Brain section in brain/keys.ts: the one list
    keys = (ROOT / "web" / "src" / "dash" / "keys.ts").read_text(encoding="utf-8") + (
        ROOT / "web" / "src" / "dash" / "brain" / "keys.ts"
    ).read_text(encoding="utf-8")
    want = re.findall(
        r"\{ k: (?:t\()?('[^']*'|`[^`]*`)(?:, \{ n: String\(n\) \})?\)?, t: (?:t\()?('(?:[^'\\]|\\.)*'|\"[^\"]*\")\)?(?:, aria: '[^']*')? \}",
        keys,
    )
    assert len(want) == 13
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            *tab_to_help(),
            E(
                "keys",
                "[...document.querySelectorAll('.help h3 + ul li')].map((li) => [li.querySelector('kbd').textContent, li.textContent])",
            ),
            E("n", "document.querySelectorAll('[role=tab]').length"),
        ],
        init=app(),
    )
    v = out["by"]
    assert len(v["keys"]) == len(want) and v["n"] == 8
    assert [k for k, _ in v["keys"]][:2] == ["Ctrl+K", "1 to 8"]
    assert v["keys"][0][1] == "Ctrl+K search pages, sections and commands"
    # the same line, one tab fewer, for an edition without Study
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            *tab_to_help(),
            E("k", "document.querySelectorAll('.help h3 + ul li kbd')[1].textContent"),
        ],
        init=app(rich(edition="personal", studies=False)),
    )
    assert out["by"]["k"] == "1 to 7"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_help_links_to_the_welcome_guide_only_when_the_app_serves_home_and_a_snapshot_says_no(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            *tab_to_help(),
            E(
                "links",
                "[...document.querySelectorAll('#view-help a')].map((a) => [a.getAttribute('href'), a.textContent])",
            ),
            E("empty", "[...document.querySelectorAll('.help .hempty')].map((e) => e.textContent)"),
        ],
        init=app(rich(help={})),
    )
    assert ["/manage#welcome", "Show the welcome guide"] in out["by"]["links"] and out["by"][
        "empty"
    ] == ["Run /keepfold help in Claude for every command."] * 2
    out = run(
        tmp_path,
        snap(tmp_path),
        [
            until(HOME),
            *tab_to_help(),
            E("links", "document.querySelectorAll('#view-help a').length"),
            E("calls", "window.__calls"),
        ],
        init=[STUB],
    )
    assert out["by"]["links"] == 0 and out["by"]["calls"] == []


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


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("width", [1280, 375])
def test_a_builders_home_puts_build_first_and_pins(tmp_path, url, width):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            *at_width(width),
            E("heads", HEADS),
            E("rowb", "[...document.querySelectorAll('#home-row-b h2')].map((h) => h.textContent)"),
            E(
                "pin",
                "[document.querySelector('.home-pin button').textContent, document.querySelector('#home').lastElementChild === document.querySelector('.home-pin')]",
            ),
            E("over", "document.documentElement.scrollWidth > innerWidth"),
            click(".home-pin button"),
            U(
                "pinned",
                "document.querySelector('.home-pin button').textContent === 'Unpin layout'",
            ),
            E(
                "after",
                f"[document.activeElement === document.querySelector('.home-pin button'), {TOAST}]",
            ),
            click(".home-pin button"),
            U(
                "unpinned",
                "document.querySelector('.home-pin button').textContent === 'Pin layout'",
            ),
            E("toast2", TOAST),
            E("bodies", BODIES),
        ],
        init=app(builder()),
    )
    v = out["by"]
    assert "Exams and deadlines" not in v["heads"] and v["rowb"] == [
        "Open loops",
        "Back on your mind",
    ], v
    assert v["pin"] == ["Pin layout", True] and v["over"] is False
    assert (
        v["after"] == [True, "Home keeps this layout."]
        and v["toast2"] == "Home orders its boards by itself again."
    )
    assert v["bodies"] == [
        ["layout", {"order": ["build", "research", "study"]}],
        ["layout", {"order": None}],
    ]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_pinned_order_wins_over_the_signals(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("rowb", "[...document.querySelectorAll('#home-row-b h2')].map((h) => h.textContent)"),
            E("pin", "document.querySelector('.home-pin button').textContent"),
        ],
        init=app(builder(home_layout=["research", "build"])),
    )
    assert (
        out["by"]["rowb"] == ["Back on your mind", "Open loops"]
        and out["by"]["pin"] == "Unpin layout"
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    "picks, studies, heads",
    [
        ([], False, ["Open loops", "Back on your mind"]),  # Skip: today's order
        (["research", "build"], False, ["Back on your mind", "Open loops"]),
        (["study", "research"], True, ["Exams and deadlines", "Back on your mind", "Open loops"]),
    ],
)
def test_an_empty_home_orders_its_boards_by_the_picks(tmp_path, url, picks, studies, heads):
    """Nothing is hidden by a pick, Study shows on day one for a student."""
    d = home_data(
        studies=studies,
        edition="student",
        signals={"study": 0, "build": 0, "research": 0},
        pick_order=picks,
        first_run=False,
        imported=True,
    )
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E(
                "heads",
                "[...document.querySelectorAll('#view-home .board h2')].map((h) => h.textContent).filter((t) => ['Exams and deadlines', 'Open loops', 'Back on your mind'].includes(t))",
            ),
        ],
        init=app(d),
    )
    assert out["by"]["heads"] == heads


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_snapshot_bakes_the_pinned_order_and_has_no_pin_link_and_no_write_control(tmp_path):
    pinned = rich(
        as_of=_now_iso(),
        day=_now_iso()[:10],
        studies=False,
        signals={"study": 0, "build": 1, "research": 9},
        home_layout=["build", "research", "study"],
        unsettled=[],
        exam_suggestions=[],
        get_started={"fact": False, "imported": False},
        first_run_hidden=False,
    )
    out = run(
        tmp_path,
        snap(tmp_path, pinned),
        [
            until(HOME),
            wait(3300),
            E(
                "heads",
                "[...document.querySelectorAll('#home-row-a h2')].map((h) => h.textContent)",
            ),
            E("rowb", "document.querySelector('#home-row-b').hidden"),
            E(
                "gone",
                "['#cold-open', '#date-open', '#qc-q', '.home-pin', '#b-start', '#b-pickup', '#b-morning', 'input[name=feed-range]'].map((s) => document.querySelectorAll(s).length)",
            ),
            E("calls", "window.__calls"),
            E("copy", "document.querySelectorAll('button[aria-label=\"Copy prompt\"]').length > 0"),
        ],
        init=[STUB],
    )
    v = out["by"]
    assert v["heads"] == [
        "Open loops",
        "Back on your mind",
    ]  # pinned: build before research, though research scores higher; no study
    assert v["gone"] == [0] * 8 and v["calls"] == [] and v["copy"] is True and v["rowb"] is True
    assert out["errors"] == [] and out["csp"] == []  # the one inlined style is the snapshot's own
    full = rich(as_of=_now_iso(), day=_now_iso()[:10])
    out = run(
        tmp_path,
        snap(tmp_path, full, "full.html"),
        [
            until(HOME),
            E(
                "settle",
                "[document.querySelectorAll('#b-exams .settle').length, document.querySelectorAll('#b-exams .settle button').length]",
            ),
            E("heads", HEADS),
        ],
        init=[STUB],
    )
    assert out["by"]["settle"][0] == 3 and out["by"]["settle"][1] == 0
    assert out["by"]["heads"] == [
        "Next up",
        "Your brain",
        "Exams and deadlines",
        "Open loops",
        "Back on your mind",
    ]


START = {
    "get_started": {"fact": False, "imported": False},
    "connected": False,
    "first_run": True,
    "first_run_hidden": False,
}
GS = ["Tell Keepfold one thing about you", "Connect an AI app", "Bring in what you already have"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("width", [1280, 375])
def test_a_new_vault_gets_started_in_three_steps(tmp_path, url, width):
    """0 of 3 at first, Get started first on Home and the only first-run board; a line about you saves; a step that
    turns done is said in the live region; Hide closes it and sets first_run_hidden."""
    ticks = lambda **k: json.dumps({"v": "v2", "full": False, "sections": k})  # noqa: E731
    flip = lambda d, v: (  # noqa: E731
        f"window.__stub['/api/home/version'] = {{ v: '{v}', private: false, update: null }}; window.__stub['/api/home/delta'] = {d}; 1"
    )
    out = run(
        tmp_path,
        url,
        [
            until("!!document.querySelector('#b-start')"),
            *at_width(width),
            E("setv", SETV + " window.__setv = setv; 1"),
            E(
                "first",
                "document.querySelector('#b-start') === document.querySelector('#departures').firstElementChild",
            ),
            E(
                "board",
                "[document.querySelector('#b-start h2').textContent, document.querySelector('#b-start .board-note').textContent, !!document.querySelector('#first-run')]",
            ),
            E(
                "steps",
                "[...document.querySelectorAll('#b-start .step')].map((l) => [l.querySelector('.step-mark').textContent, l.querySelector('.step-ttl').textContent, l.querySelector('.step-ttl').className])",
            ),
            E(
                "links",
                "[...document.querySelectorAll('#b-start a.btn')].map((a) => [a.textContent, a.getAttribute('href')])",
            ),
            E(
                "input",
                "const i = document.querySelector('#gs-fact'); [document.querySelector('label[for=gs-fact]').textContent, i.maxLength, document.querySelector('#b-start .hfoot button').textContent, document.querySelector('#b-start .hfoot button').getAttribute('aria-label')]",
            ),
            E(
                "inside",
                "[...document.querySelectorAll('#b-start input, #b-start button, #b-start a')].every((b) => { const r = b.getBoundingClientRect(); return r.width > 0 && r.left >= 0 && r.right <= innerWidth; })",
            ),
            E(
                "fill",
                "window.__setv('#gs-fact', 'I work night shifts as a nurse'); document.querySelector('form.gs-form').requestSubmit(); 1",
            ),
            U("saved", f"({TOAST}) === 'Saved to your profile.'"),
            E("cleared", "document.querySelector('#gs-fact').value"),
            # the tick comes with the next data load (the first poll after a save is at once; here the stub answers it)
            E("f1", flip(ticks(get_started={"fact": True, "imported": False}), "v2")),
            U(
                "t1",
                "document.querySelector('#b-start .board-note').textContent === '1 of 3 done'",
                8000,
            ),
            E(
                "done1",
                "[document.querySelector('.step-done') !== null, document.querySelector('.step-struck').textContent, document.querySelector('#b-start .step-mark').getAttribute('aria-hidden')]",
            ),
            # a step done elsewhere (the app's Connect) is said, with no toast in the way
            wait(3600),
            E(
                "f2",
                flip(json.dumps({"v": "v3", "full": False, "sections": {"connected": True}}), "v3"),
            ),
            U("said", "document.querySelector('#announce').textContent !== ''", 8000),
            E("saidt", "document.querySelector('#announce').textContent"),
            E("t2", "document.querySelector('#b-start .board-note').textContent"),
            click("#b-start .hfoot button"),
            U("hidden", "!document.querySelector('#b-start')"),
            E("toast", TOAST),
            E("focus", "document.activeElement.id"),
            E("bodies", BODIES),
        ],
        init=app(rich(**START)),
    )
    v = out["by"]
    assert v["first"] is True and v["board"] == ["Get started", "0 of 3 done", False], v["board"]
    assert v["steps"] == [
        ["1", GS[0], "step-ttl"],
        ["2", GS[1], "step-ttl"],
        ["3", GS[2], "step-ttl"],
    ]
    assert v["links"] == [["Connect", "/manage#connect"], ["Import", "/manage#setup"]]
    assert (
        v["input"]
        == ["Where you work or study, or what you are into", 300, "Hide", "Hide Get started"]
        and v["inside"] is True
        and v["cleared"] == ""
    )
    assert v["done1"] == [True, "Done: " + GS[0], "true"]
    assert v["saidt"] == f"Step 2 of 3 done: {GS[1]}." and v["t2"] == "2 of 3 done"
    assert (
        v["toast"] == "Get started is hidden. Settings still has Connect AI apps and Setup."
        and v["focus"] == "h-home"
    )
    assert v["bodies"] == [
        ["fact", {"text": "I work night shifts as a nurse"}],
        ["layout", {"first_run_hidden": True}],
    ]
    clean(out)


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


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_quick_chat_streams_the_answer_as_text_the_same_whatever_the_chunks(tmp_path, url):
    """A seeded property: the NDJSON body cut anywhere (inside a line, inside a multi-byte character) gives the same
    answer. KEEPFOLD_CHAT_SEED=<n> replays a run."""
    seed = int(os.environ.get("KEEPFOLD_CHAT_SEED", random.SystemRandom().randrange(1 << 30)))
    rng = random.Random(seed)
    size = len("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in CHAT_EVENTS).encode()) + 40
    runs = [[] for _ in range(2)] + [
        sorted(rng.sample(range(1, size), rng.randint(1, 12))) for _ in range(14)
    ]
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("setv", SETV + " window.__setv = setv; 1"),
            E("stream", STREAM % json.dumps(CHAT_EVENTS, ensure_ascii=False) + " 1"),
            E(
                "label",
                "[document.querySelector('label[for=qc-q]').textContent, document.querySelector('#qc-q').autocomplete]",
            ),
            E("first", f"window.__ask({json.dumps(runs[0])})"),
            E(
                "sem",
                "[document.querySelector('.qc-out .md').textContent, [...document.querySelectorAll('.qc-out button.wl')].map((b) => b.textContent), [...document.querySelectorAll('.qc-out .wl-missing')].map((b) => b.textContent), "
                "document.querySelectorAll('.qc-out a, .qc-out img, .qc-out script').length, [...document.querySelectorAll('.qc-out .chip')].map((c) => [c.tagName, c.textContent, c.getAttribute('aria-label')])]",
            ),
            E("bodies", "window.__chatBodies"),
            E("cleared", "document.querySelector('#qc-q').value"),
            E(
                "many",
                f"(async () => {{ const all = []; for (const c of {json.dumps(runs[1:])}) all.push(await window.__ask(c)); return all; }})()",
            ),
            click("button.chip-btn"),
            E("reader", "document.body.dataset.reader"),
            E("last", "window.__chatBodies.map((b) => b.id)"),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["label"] == ["Ask your notes", "off"]
    assert v["sem"][0] == "A limit é日本 says f(x) heads, see Series and nope bad .", v["sem"][
        0
    ]  # the link keeps its label, the image is gone
    assert v["sem"][1:4] == [["Series"], ["nope"], 0] and v["sem"][4] == [
        ["BUTTON", "1 Limits and continuity", "Open source 1: Limits and continuity"],
        ["SPAN", "2 Gone", None],
    ]
    assert v["bodies"][0] == {"id": None, "text": "What is a limit?"} and v["cleared"] == ""
    assert all(h == v["first"] for h in v["many"]), f"KEEPFOLD_CHAT_SEED={seed}"
    assert v["reader"] == "notes/limits" and set(v["last"][1:]) == {
        "chat-1"
    }  # the chat id comes back with the next question
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_quick_chat_says_thinking_asks_once_and_waits_for_enter_outside_a_composition(
    tmp_path, url
):
    hold = "window.__chat = () => new Promise((r) => { window.__release = r; }); 1"
    release = "window.__release(new Response(JSON.stringify({ t: 'text', s: 'Done.' }) + '\\n', { status: 200 })); 1"
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("setv", SETV + " window.__setv = setv; 1"),
            E("hold", hold),
            click("#qc-q"),
            key("q", "KeyQ", 81),
            # Enter in the middle of a composition is not a question
            E(
                "ime",
                "document.querySelector('#qc-q').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', isComposing: true, bubbles: true })); (window.__chatBodies || []).length",
            ),
            key("Enter", "Enter", 13),
            U("busy", "document.querySelector('.qc-out').getAttribute('aria-busy') === 'true'"),
            E("thinking", "document.querySelector('.qc-out').textContent"),
            key("Enter", "Enter", 13),
            E("once", "window.__chatBodies.length"),
            E("release", release),
            U(
                "done",
                "document.querySelector('.qc-out').getAttribute('aria-busy') === 'false' && document.querySelector('.qc-out').textContent === 'Done.'",
            ),
            E("kept", "[document.querySelector('#qc-q').value, document.activeElement.id]"),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["ime"] == 0 and v["thinking"] == "Thinking…" and v["once"] == 1 and v["kept"][0] == ""
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    "body, want, kept",
    [
        (
            "JSON.stringify({ t: 'err', code: 'no_local_model', message: 'No model is loaded.' }) + '\\n'",
            ("No model is loaded. Set up a local model", "/manage#llm"),
            "q",
        ),
        (
            "JSON.stringify({ t: 'err', code: 'not_set_up', message: 'Keepfold is not set up.' }) + '\\n'",
            ("Keepfold is not set up. Finish setup", "/manage#setup"),
            "q",
        ),
        (
            "JSON.stringify({ t: 'err', code: 'x', message: 'The model said no.' }) + '\\n'",
            ("The model said no.", None),
            "q",
        ),
        ("JSON.stringify({ t: 'text', s: '' }) + '\\n'", ("No answer.", None), ""),
        ("'{broken'.concat('\\n')", ("Expected property name", None), "q"),
    ],
)
def test_quick_chat_shows_each_failure_in_the_servers_words_with_the_page_that_fixes_it(
    tmp_path, url, body, want, kept
):
    ask = "(async () => { window.__setv('#qc-q', 'q'); document.querySelector('#b-chat .btn-primary').click(); for (let i = 0; i < 400 && document.querySelector('.qc-out').getAttribute('aria-busy') !== 'false'; i++) await new Promise((r) => setTimeout(r, 25)); await new Promise((r) => setTimeout(r, 50)); const p = document.querySelector('.qc-out p'); return [p ? p.textContent : '', p && p.querySelector('a') ? p.querySelector('a').getAttribute('href') : null, document.querySelector('#qc-q').value]; })()"
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("setv", SETV + " window.__setv = setv; 1"),
            E("fail", f"window.__chat = () => new Response({body}, {{ status: 200 }}); 1"),
            E("got", ask),
        ],
        init=app(),
    )
    text, href, left = out["by"]["got"]
    assert (
        want[0] in text and href == want[1] and left == kept
    )  # a failed question stays for another try
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_quick_chat_failures_of_the_app_itself_and_the_nudges_when_nothing_is_set_up(tmp_path, url):
    ask = "(async () => { window.__setv('#qc-q', 'q'); document.querySelector('#b-chat .btn-primary').click(); for (let i = 0; i < 400 && document.querySelector('.qc-out').getAttribute('aria-busy') !== 'false'; i++) await new Promise((r) => setTimeout(r, 25)); await new Promise((r) => setTimeout(r, 50)); return document.querySelector('.qc-out').textContent; })()"
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("setv", SETV + " window.__setv = setv; 1"),
            E(
                "http",
                "window.__chat = () => ({ status: 409, json: { error: 'Wait: Indexing is still running.' } }); 1",
            ),
            E("h", ask),
            E("down", "window.__chat = () => { throw new TypeError('Failed to fetch'); }; 1"),
            E("d", ask),
            E(
                "need",
                "document.querySelector('.qc-need') && document.querySelector('.qc-need').textContent",
            ),
        ],
        init=app(extra="window.__stub['/api/chat'] = { missing: ['llm'], loads: null };"),
    )
    v = out["by"]
    assert v["h"] == "Wait: Indexing is still running." and v["d"] == "The app is not answering."
    assert (
        v["need"]
        == "No local model is set up yet, so this chat can only count and list what Keepfold keeps: your notes, saved chats, browsing and study. Set up a local model"
    )
    clean(out)
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            U("loads", "!!document.querySelector('.qc-need')"),
            E(
                "t",
                "[document.querySelector('.qc-need').textContent, document.querySelector('.qc-need a').getAttribute('href')]",
            ),
        ],
        init=app(extra="window.__stub['/api/chat'] = { missing: [], loads: 'Qwen 2B' };"),
    )
    assert out["by"]["t"] == [
        "Qwen 2B is set up; LM Studio loads it into memory when you ask. To turn it off: Local model.",
        "/manage#llm",
    ]


# ---- 12. untrusted text is text ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_hostile_titles_and_summaries_stay_text_on_home_and_make_no_link_or_image(tmp_path, url):
    evil = [
        {
            **p,
            "title": HOSTILE + str(i),
            "summary": "[x](javascript:alert(1)) ![y](http://evil.example/p.png) " + HOSTILE,
        }
        for i, p in enumerate(P)
    ]
    d = rich(
        pages=evil,
        exams=[
            {
                "id": "assess/dsa",
                "company": HOSTILE,
                "title": HOSTILE,
                "kind": "test",
                "date": "2026-12-14",
                "days_left": 2,
            }
        ],
        next_up=[
            {
                "subject": {"id": "c1", "title": HOSTILE},
                "keep": {"text": HOSTILE},
                "items": [
                    {
                        "id": "notes/limits",
                        "title": HOSTILE,
                        "kind": "unchecked",
                        "state": "learning",
                        "why": HOSTILE,
                    }
                ],
            }
        ],
        loops=[
            {
                "id": "loops/ship",
                "title": HOSTILE,
                "loop_type": HOSTILE,
                "created": "2026-12-01",
                "due": TODAY,
                "summary": HOSTILE,
            }
        ],
        clusters=[
            {"id": "c1", "title": HOSTILE, "kind": "topic", "count": 2},
            {"id": "c2", "title": "Rust", "kind": "topic", "count": 2},
        ],
        feed={
            "today": [
                {
                    "ts": "2026-12-12T09:30:00+05:30",
                    "day": TODAY,
                    "kind": "note",
                    "id": "notes/series",
                    "title": HOSTILE,
                    "detail": HOSTILE,
                    "subject": {"id": "c1", "title": HOSTILE},
                }
            ],
            "week": [],
        },
        unsettled=[
            {
                "id": "assess/old",
                "title": HOSTILE,
                "why": "date passed",
                "date": "2026-12-10",
                "kind": "test",
            }
        ],
        exam_suggestions=[{"title": HOSTILE, "day": "2026-12-18", "kind": "exam"}],
    )
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E(
                "bad",
                "[document.querySelectorAll('#view-home img, #view-home script, #view-home [onerror], #view-home iframe').length, [...document.querySelectorAll('#view-home a')].map((a) => a.getAttribute('href')), "
                "[...document.querySelectorAll('#view-home *')].filter((e) => [...e.attributes].some((a) => a.name.startsWith('on') || /javascript:/i.test(a.value))).length]",
            ),
            E(
                "text",
                "document.querySelector('#view-home').textContent.includes('<img src=x onerror=alert(1)>')",
            ),
        ],
        init=app(d),
    )
    v = out["by"]
    assert (
        v["bad"][0] == 0
        and v["bad"][2] == 0
        and set(v["bad"][1]) <= {"/manage#chat", "/manage#xray"}
        and v["text"] is True
    )
    clean(out)


def test_no_html_sink_and_no_fetch_in_the_home_sources_and_every_write_goes_through_the_one_api_file():
    sinks = re.compile(
        r"dangerouslySetInnerHTML|innerHTML|outerHTML|insertAdjacentHTML|document\.write|createContextualFragment|eval\s*\(|new Function"
    )
    files = sorted(HOME_SRC.glob("*.ts*"))
    assert len(files) >= 9
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert not sinks.search(text), p.name
        assert (
            "<style" not in text
            and 'style="' not in text
            and not re.search(r"\bfetch\(|XMLHttpRequest|sendBeacon|WebSocket", text)
        ), p.name
    assert [p.name for p in files if "from '../md'" in p.read_text(encoding="utf-8")] == [
        "QuickChat.tsx",
    ]  # the one Markdown path (Help, the other one, moved out of the dashboard)
    assert not (ROOT / "web" / "src" / "dash" / "home" / "md.ts").exists()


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


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    "state, ready",
    [
        ("home", "!!document.querySelector('#home .nu')"),
        (
            "cold",
            "(document.querySelector('#cold-open')?.click(), !!document.querySelector('.cold-item'))",
        ),
        (
            "date-form",
            "(document.querySelector('#date-open')?.click(), !!document.querySelector('#date-what'))",
        ),
        (
            "help",
            "(location.hash !== '#help' && (location.hash = '#help'), !document.querySelector('#view-help').hidden)",
        ),
    ],
)
def test_the_live_home_and_help_pass_the_accessibility_harness(
    tmp_path, live, monkeypatch, state, ready
):
    report = check_a11y(
        _serve_home(
            live,
            monkeypatch,
            help={"commands_md": HELP_MD, "glossary_md": "**Fold** is a saved page."},
        ),
        tmp_path,
        ready_js=ready,
    )
    assert report["problems"] == [], report["problems"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    "name, over",
    [
        ("get-started", START),
        (
            "first-run",
            {"first_run": True, "exams": [], "next_up": [], "follow_ups": [], "loops": []},
        ),
        ("personal", {"edition": "personal", "studies": False}),
        (
            "empty",
            {
                "pages": [],
                "exams": [],
                "next_up": [],
                "loops": [],
                "follow_ups": [],
                "resurface": [],
                "feed": {"today": [], "week": []},
                "unsettled": [],
                "exam_suggestions": [],
                "first_run": False,
            },
        ),
    ],
)
def test_the_other_home_states_pass_the_accessibility_harness(
    tmp_path, live, monkeypatch, name, over
):
    report = check_a11y(
        _serve_home(live, monkeypatch, **over),
        tmp_path,
        ready_js="!!document.querySelector('#home .board')",
    )
    assert report["problems"] == [], (name, report["problems"])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_home_and_help_pass_the_accessibility_harness(tmp_path):
    for ready in (
        "!!document.querySelector('#home .nu')",
        "(location.hash !== '#help' && (location.hash = '#help'), !document.querySelector('#view-help').hidden)",
    ):
        report = check_a11y(snap(tmp_path), tmp_path, ready_js=ready)
        assert report["problems"] == [], (ready, report["problems"])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_step_that_turns_done_while_the_saved_toast_shows_is_said_after_the_toast_not_dropped(
    tmp_path, url
):
    delta = json.dumps(
        {"v": "v2", "full": False, "sections": {"get_started": {"fact": True, "imported": False}}}
    )
    extra = (
        "window.__stub['/api/home/fact'] = () => { window.__facted = true; return { saved: ['x'] }; };"
        "window.__stub['/api/home/version'] = () => ({ v: window.__facted ? 'v2' : 'v1', private: false, update: null });"
        f"window.__stub['/api/home/delta'] = {delta};"
    )
    watch = (
        "window.__said = []; new MutationObserver(() => { const t = document.querySelector('#announce').textContent; if (t) window.__said.push([Math.round(performance.now()), t]); })"
        ".observe(document.querySelector('#announce'), { childList: true, characterData: true, subtree: true }); 1"
    )
    out = run(
        tmp_path,
        url,
        [
            until("!!document.querySelector('#b-start')"),
            E("setv", SETV + " window.__setv = setv; 1"),
            E("watch", watch),
            E(
                "fill",
                "window.__setv('#gs-fact', 'I work nights'); document.querySelector('form.gs-form').requestSubmit(); 1",
            ),
            U("saved", f"({TOAST}) === 'Saved to your profile.'"),
            U(
                "note",
                "document.querySelector('#b-start .board-note').textContent === '1 of 3 done'",
                8000,
            ),
            E("during", f"[({TOAST}) !== '', window.__said.map((x) => x[1])]"),
            U("later", "window.__said.some((x) => x[1].startsWith('Step 1 of 3 done'))", 9000),
            E("said", "window.__said.map((x) => x[1])"),
            U("gone", "!document.querySelector('.toast-msg')", 9000),
        ],
        init=app(rich(**START), extra),
    )
    v = out["by"]
    assert v["during"][0] is True and not any(t.startswith("Step 1") for t in v["during"][1]), v[
        "during"
    ]  # the tick came with the toast still up
    assert v["said"][-1] == f"Step 1 of 3 done: {GS[0]}." and "Saved to your profile." in v["said"]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_board_that_moves_to_the_other_row_keeps_the_text_in_its_open_forms(tmp_path, url):
    # Exams sits between the feed and the chat while study leads; when build and research outscore it, it moves to the row below
    delta = json.dumps(
        {"v": "v2", "full": False, "sections": {"signals": {"study": 1, "build": 5, "research": 2}}}
    )
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("setv", SETV + " window.__setv = setv; 1"),
            E("row", "document.querySelector('#b-exams').parentElement.id"),
            click("#date-open"),
            U("form", "!!document.querySelector('#date-what')"),
            E(
                "type",
                "window.__setv('#date-what', 'Physics viva'); window.__setv('#date-when', '2026-12-22'); window.__setv('#date-kind', 'deadline', 'change'); window.__old = document.querySelector('#b-exams'); 1",
            ),
            click("button[aria-label='Add date: Mock round']"),
            U("sform", "!!document.querySelector('form.date-form input[id^=settle-]')"),
            E("type2", "window.__setv('form.date-form input[id^=settle-]', '2026-12-29'); 1"),
            E(
                "flip",
                f"window.__stub['/api/home/version'] = {{ v: 'v2', private: false, update: null }}; window.__stub['/api/home/delta'] = {delta}; 1",
            ),
            U(
                "moved",
                "document.querySelector('#b-exams') && document.querySelector('#b-exams').parentElement.id === 'home-row-b'",
                9000,
            ),
            E(
                "after",
                "[document.querySelector('#b-exams') !== window.__old, document.querySelector('#date-what').value, document.querySelector('#date-when').value, document.querySelector('#date-kind').value, document.querySelector('form.date-form input[id^=settle-]').value]",
            ),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["row"] == "home-row-a" and v["after"] == [
        True,
        "Physics viva",
        "2026-12-22",
        "deadline",
        "2026-12-29",
    ], v["after"]
    clean(out)


def test_a_topic_chip_takes_the_colour_of_its_lobe_slot_not_its_rank_and_keeps_it_when_the_clusters_reorder(
    tmp_path, url
):
    first = [("c1", "Maths", 5), ("c2", "Rust", 2), ("c3", "Chem", 0)]
    flipped = [first[2], first[1], first[0]]
    cl = lambda order: [{"id": i, "title": t, "kind": "topic", "count": 2} for i, t, _ in order]  # noqa: E731
    br = lambda order: {  # noqa: E731
        "nodes": {"ids": []},
        "lobes": [{"id": i, "slot": sl} for i, _, sl in order],
    }
    pages = [
        {
            "id": f"notes/n{k}",
            "title": f"N{k}",
            "kind": "note",
            "cluster": c,
            "summary": None,
            "body": "",
            "tags": [],
            "props": {},
            "links": [],
        }
        for k, c in enumerate(["c1", "c2", "c3"])
    ]
    items = [
        {"id": p["id"], "title": p["title"], "kind": "unchecked", "state": "learning"}
        for p in pages
    ]  # the topic of an item is its page's cluster
    d = rich(
        pages=[*P, *pages],
        clusters=cl(first),
        brain=br(first),
        next_up=[{"subject": None, "items": items}],
    )
    delta = {"v": "v2", "full": False, "sections": {"clusters": cl(flipped), "brain": br(flipped)}}
    chips = "[...document.querySelectorAll('table.nu tbody tr')].filter((r) => /N[012]/.test(r.textContent)).map((r) => r.querySelector('.chip-region')).map((c) => [c.textContent, c.querySelector('.rdot').style.background, c.querySelector('.rdot').classList.contains('rdot-none')])"
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("a", chips),
            E(
                "flip",
                f"window.__stub['/api/home/version'] = {{ v: 'v2', private: false, update: null }}; window.__stub['/api/home/delta'] = {json.dumps(delta)}; 1",
            ),
            U("b", "window.__calls.some((c) => c.includes('/api/home/delta'))", 8000),
            wait(400),
            E("b", chips),
        ],
        init=app(d),
    )
    want = [
        ["Maths", "var(--color-data-5)", False],
        ["Rust", "var(--color-data-2)", False],
        ["Chem", "", True],
    ]  # slot 0: the ring, no colour
    assert out["by"]["a"] == want and out["by"]["b"] == want, out[
        "by"
    ]  # the slot, not the rank; a reorder moves nothing
    clean(out)
