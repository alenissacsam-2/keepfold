# ruff: noqa: E501, F811
"""The dashboard's Home in both editions (web/src/dash/home): the greeting and its line, Needs you one question at a
time, the bento (Due today, Just kept, Your brain grew, AI activity; People, This week, On this day, Ideas), the dock,
live under the app's CSP and as a snapshot under the hash-only CSP, in a real headless Chrome or Edge driven by
tests/shell_driver.cjs. The app's answers are stubbed in the page (window.__stub), so nothing real runs.
Screenshots: KEEPFOLD_SHOTS=<folder> pytest tests/test_web_dash_home_tiles.py -k screenshots."""

import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_dash import PAGES, STUB, E, U, _now_iso, clock_at, run, url  # noqa: F401  (url: a fixture)
from test_web_dash_home import TODAY, app, rich, snap
from test_web_shell import click, key, until, wait
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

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
HOME = "!!document.querySelector('#home .hm-bento')"
CARD = "document.querySelector('.hm-needs')"
TEXT = "(document.querySelector('.hm-qtext') || {}).textContent"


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


# ---- the screenshots (KEEPFOLD_SHOTS=<folder>) ----

SHOTS = [  # name, home, live, sky, width, height
    *[
        (f"desk-home-{sky}", student, True, sky, 1440, 900)
        for sky in ("dawn", "day", "dusk", "night")
    ],
    *[
        (f"desk-mhome-{sky}", memory, True, sky, 1440, 900)
        for sky in ("dawn", "day", "dusk", "night")
    ],
    ("phone-home-day", student, True, "day", 390, 844),
    ("phone-home-night", student, True, "night", 390, 844),
    ("phone-mhome-day", memory, True, "day", 390, 844),
    ("phone-mhome-night", memory, True, "night", 390, 844),
    ("snap-home-day", student, False, "day", 1440, 900),
    ("snap-mhome-day", memory, False, "day", 1440, 900),
]


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.parametrize("name,make,is_live,sky,w,h", SHOTS, ids=[s[0] for s in SHOTS])
def test_screenshots(tmp_path, url, name, make, is_live, sky, w, h):
    from test_web_shell import run_page

    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    if is_live:
        target, init = url + f"&sky={sky}", app(make(), NEEDS + ASKED)
    else:
        target, init = (
            snap(tmp_path, make(as_of=_now_iso(), day=_now_iso()[:10]), name + ".html")
            + f"?sky={sky}",
            [STUB],
        )
    steps = [until(HOME), wait(900), {"op": "shot", "path": str(d / f"{name}-built.png")}]
    out = run_page(tmp_path, target, steps, width=w, height=h, dpr=1, init=init)
    assert out["errors"] == [] and out["csp"] == []


# ---- Needs you: one question at a time ----


def test_needs_you_asks_one_question_at_a_time_and_answers_through_the_review_calls(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(f"!!{CARD}"),
            E("head", "document.querySelector('#needs-h').textContent"),
            E(
                "first",
                f"[{TEXT}, document.querySelector('.hm-qkind').textContent, document.querySelectorAll('.hm-needs a, .hm-needs img').length]",
            ),
            E(
                "btns",
                "[...document.querySelectorAll('.hm-acts .k-btn')].map((b) => [b.textContent, b.dataset.sound, b.dataset.variant, b.getBoundingClientRect().height >= 32])",
            ),
            E("badge", "document.querySelector('.ks-side .k-badge').textContent"),
            click(".hm-later"),
            U("second", f"{TEXT} === 'You prefer morning study. Still true?'"),
            E("head2", "document.querySelector('#needs-h').textContent"),
            E("slid", "document.querySelector('.hm-need').dataset.slid"),
            E("focus2", "document.activeElement.className"),
            click(".hm-no"),
            U("third", f"{TEXT} === 'You told 3 chats: Use short sentences'"),
            E("toast", TOAST),
            click(".hm-yes"),
            U("back", f"{TEXT}.startsWith('Paging exam is on 14 Jan.')"),
            E("later", "document.querySelector('.hm-later')"),
            click(".hm-yes"),
            U("gone", f"!{CARD}"),
            E("focus", "document.activeElement.id"),
            E("posts", "window.__posts"),
        ],
        init=app(student(), NEEDS),
    )
    v = out["by"]
    assert v["head"] == "Needs you · 1 of 3"  # the conflict is answered in Needs you itself
    assert v["first"] == [
        "Paging exam is on 14 Jan. Still right?  <img src=x onerror=alert(1)>",
        "Waiting for your approval",
        0,
    ]  # the link keeps its words, the image is gone, the markup stays text
    assert v["btns"] == [
        ["Later S", "tap", "ghost", True],
        ["Not right N", "skip", "ghost", True],
        ["Yes, right Y", "keep", "secondary", True],
    ]
    assert v["badge"] == "4"  # the sidebar counts every line, the card asks three
    assert v["head2"] == "Needs you · 1 of 3" and v["toast"] == "Retired."
    assert (
        v["slid"] == "true" and "hm-q" in v["focus2"]
    )  # the next one slides in and holds the focus
    assert v["later"] is None  # the last question has no Later
    assert v["focus"] == "h-home"  # none left: the page title
    assert v["posts"] == [
        ["/api/review/retire", {"id": "g1"}],
        ["/api/review/rule/approve", {"key": "r1"}],
        ["/api/review/approve", {"key": "p1"}],
    ]
    assert out["errors"] == [] and out["csp"] == []


def test_a_failed_answer_keeps_the_question_and_says_why(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(f"!!{CARD}"),
            E(
                "fail",
                "window.__stub['/api/review/approve'] = () => ({ status: 400, json: { error: 'No such line.' } }); 1",
            ),
            click(".hm-yes"),
            U("toast", f"({TOAST}) === 'No such line.'"),
            E("still", f"{TEXT}.startsWith('Paging exam')"),
        ],
        init=app(student(), NEEDS),
    )
    assert out["by"]["still"] is True and out["errors"] == []


def test_a_review_with_nothing_to_answer_has_no_card_and_the_line_says_so(tmp_path, url):
    quiet = "window.__stub['/api/review'] = { count: 0, today: [], pending: [], stale: [], rules: [], conflicts: [], contra: [], unsafe: [], outside: [] };"
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E("card", f"!!{CARD}"),
            E("lead", "document.querySelector('.ks-lead').textContent"),
        ],
        init=app(student(), quiet),
    )
    assert out["by"]["card"] is False and "wait for your click" not in out["by"]["lead"]


# ---- the snapshot: no Needs, no dock, no call ----


def test_the_snapshot_has_no_needs_card_no_dock_no_ai_tile_and_makes_no_call(tmp_path):
    for make in (student, memory):
        out = run(
            tmp_path,
            snap(tmp_path, make(as_of=_now_iso(), day=_now_iso()[:10]), f"{make.__name__}.html"),
            [
                until(HOME),
                wait(400),
                E(
                    "gone",
                    "['.hm-needs', '.ks-dock', '[data-dock]', '.hm-asked', '.hm-answer'].map((s) => document.querySelectorAll(s).length)",
                ),
                E("tiles", "document.querySelectorAll('.hm-bento > *').length"),
                E("calls", "window.__calls"),
            ],
            init=[STUB],
        )
        v = out["by"]
        assert v["gone"] == [0, 0, 0, 0, 0] and v["tiles"] >= 3 and v["calls"] == []
        assert out["errors"] == [] and out["csp"] == []


# ---- the greeting follows the clock, never the sky ----


def test_the_greeting_follows_the_local_clock_not_the_sky_phase(tmp_path, url):
    cases = [
        (4, 59, "day", "Good evening"),
        (5, 0, "night", "Good morning"),
        (11, 21, "dusk", "Good morning"),
        (11, 26, "night", "Good morning"),
        (12, 0, "dawn", "Good afternoon"),
        (16, 59, "dusk", "Good afternoon"),
        (17, 0, "dawn", "Good evening"),
        (22, 30, "day", "Good evening"),
    ]
    for h, m, sky, word in cases:
        out = run(
            tmp_path,
            url + f"&sky={sky}",
            [until(HOME), E("g", "document.querySelector('#view-home h1').textContent")],
            init=app(student(), clock_at(h, m)),
        )
        assert out["by"]["g"] == f"{word}, Asha", (h, m, sky)
        assert out["errors"] == []


# ---- the line under the greeting, the editions ----


def test_the_student_home_names_what_is_due_and_what_waits_and_the_memory_home_what_was_kept(
    tmp_path, url
):
    s = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E("lead", "[...document.querySelectorAll('.ks-lead b')].map((b) => b.textContent)"),
            E("h2", "[...document.querySelectorAll('#home h2')].map((h) => h.textContent)"),
            E("due", "document.querySelector('.hm-due .hm-big').textContent"),
        ],
        init=app(student(), NEEDS + ASKED),
    )
    v = s["by"]
    assert (
        v["lead"] == ["5 reviews"] and v["due"] == "5"
    )  # 3 in the plan, a loop due today, a decision already late
    assert v["h2"] == [
        "Needs you · 1 of 3",
        "Due today",
        "Just kept",
        "Your brain grew",
        "Studying now",
        "People",
        "AI activity",
        "This week",
        "Ideas you came back to",
    ]  # the tail follows the bento; a tile with nothing to say is not drawn
    m = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E("lead", "[...document.querySelectorAll('.ks-lead b')].map((b) => b.textContent)"),
            E("h2", "[...document.querySelectorAll('#home h2')].map((h) => h.textContent)"),
            E("ph", "document.querySelector('.ks-dock-input').placeholder"),
            E(
                "nav",
                "[...document.querySelectorAll('.ks-side .ks-item')].map((a) => a.textContent.trim())",
            ),
        ],
        init=app(memory(), NEEDS),
    )
    v = m["by"]
    assert v["lead"] == ["7 things", "4 lines"]
    assert v["h2"] == [
        "Needs you · 1 of 3",
        "Just kept",
        "Your brain grew",
        "People",
        "This week",
        "On this day, a year ago",
        "Ideas you came back to",
    ]
    assert v["ph"] == "Keep a thought, or ask about anything" and "Study" not in v["nav"]
    assert s["errors"] == [] and m["errors"] == []


def test_just_kept_says_today_not_a_dot_and_the_tiles_read_the_pages(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E(
                "kept",
                "[document.querySelector('.hm-kept-head').textContent, document.querySelectorAll('.hm-kept .hm-dot, .hm-kept [class*=dot]').length, document.querySelector('.hm-kept-item[data-main]').textContent]",
            ),
            E(
                "grew",
                "[document.querySelector('.hm-grew-n').textContent, document.querySelector('.hm-grew-s').textContent, document.querySelectorAll('.hm-star').length, document.querySelectorAll('.hm-star[data-fresh]').length]",
            ),
            E("stone", "getComputedStyle(document.querySelector('.hm-grew')).backgroundColor"),
            E(
                "bars",
                "[...document.querySelectorAll('.hm-due .k-bars-row b')].length + ':' + document.querySelectorAll('.hm-due .k-bars-row b[data-lit]').length",
            ),
        ],
        init=app(student(), ""),
    )
    v = out["by"]
    assert (
        v["kept"][0] == "Just keptToday"
        and v["kept"][1] == 0
        and v["kept"][2].startswith("Limits and continuityConcept, ")
    )
    assert (
        v["grew"][0] == "+4"
        and v["grew"][1] == "new memories kept this week, most in Maths"
        and v["grew"][2] == 4
        and v["grew"][3] == 1
    )
    assert (
        v["stone"] == "rgb(237, 228, 216)" and v["bars"] == "7:1"
    )  # stone #EDE4D8 by day: today is the one lit bar


def test_the_night_brain_tile_is_charcoal(tmp_path, url):
    out = run(
        tmp_path,
        url + "&sky=night",
        [
            until(HOME),
            wait(300),
            E("stone", "getComputedStyle(document.querySelector('.hm-grew')).backgroundColor"),
        ],
        init=app(student(), ""),
    )
    assert out["by"]["stone"] == "rgb(43, 39, 36)"  # #2B2724, warm charcoal (W2 night elevation)


# ---- untrusted text stays text ----


def test_page_titles_and_ai_names_are_text_on_every_tile(tmp_path, url):
    bad = "<img src=x onerror=window.__x=1>"
    d = student()
    d["pages"] = [{**d["pages"][0], "title": bad}, *d["pages"][1:]]
    d["people"] = []
    ids = [p["id"] for p in d["pages"]]
    d["brain"]["nodes"]["added"] = {ids[0]: _ago(0.01)}
    asked = ASKED.replace("'Claude'", "'<b>Claude</b>'")
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E(
                "x",
                "[document.querySelectorAll('#home img, #home .hm-asked b').length, window.__x || null, document.querySelector('.hm-kept-item[data-main]').textContent.includes('<img')]",
            ),
        ],
        init=app(d, asked),
    )
    assert out["by"]["x"] == [0, None, True] and out["errors"] == [] and out["csp"] == []


def test_hostile_loops_follow_ups_and_ideas_are_text_on_the_due_and_back_tiles(tmp_path, url):
    """Ported from the old Ideas tab: a loop's title, a follow-up's title and a returned idea's title and summary are text, never
    an element, an href or a handler, on the tiles that now show them (Due today, and Ideas you came back to)."""
    bad = "<img src=x onerror=window.__x=1> [[notes/limits]] <script>alert(2)</script>"
    d = student()
    day = d["day"]
    d["today"] = []
    d["loops"] = [
        {
            "id": "loops/x",
            "title": bad,
            "loop_type": "idea",
            "created": "2026-12-01",
            "due": day,
            "summary": bad,
        }
    ]
    d["follow_ups"] = [{"id": "fu/x", "title": bad, "review_on": day}]
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E(
                "x",
                "[document.querySelectorAll('.hm-due img, .hm-due script, .hm-due a').length, window.__x || null, [...document.querySelectorAll('.hm-due-rows li span')].map((e) => e.textContent)]",
            ),
        ],
        init=app(d, ""),
    )
    n, fired, due = out["by"]["x"]
    assert n == 0 and fired is None and due == [bad, bad]
    assert out["errors"] == [] and out["csp"] == []
    m = memory()
    m["resurface"] = [{"id": "ideas/x", "title": bad, "summary": bad}]
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E(
                "x",
                "[document.querySelectorAll('.hm-back img, .hm-back script, .hm-back a').length, window.__x || null, [...document.querySelectorAll('.hm-ideas .hm-open, .hm-ideas .hm-when')].map((e) => e.textContent)]",
            ),
        ],
        init=app(m, ""),
    )
    n, fired, ideas = out["by"]["x"]
    assert n == 0 and fired is None and ideas == [bad, bad]
    assert out["errors"] == [] and out["csp"] == []


def test_study_is_absent_for_a_personal_edition_its_hash_falls_back_to_home_and_its_digit_key_does_nothing(
    tmp_path, url
):
    """Ported from the old Study-absence test: no Study place, no panel, #study lands on Home and the key for a third place is skipped."""
    out = run(
        tmp_path,
        url + "#study",
        [
            until(HOME),
            E(
                "tabs",
                "[...document.querySelectorAll('.ks-nav .ks-item-label')].map((t) => t.textContent)",
            ),
            E("panel", "!!document.querySelector('#view-study')"),
            E("hash", "location.hash"),
            key("3", "Digit3", 51),
            wait(300),
            E(
                "after",
                "[location.hash, document.querySelector('.ks-item[aria-current=page]').textContent]",
            ),
        ],
        init=app(memory(), ""),
    )
    v = out["by"]
    assert "Study" not in v["tabs"] and v["tabs"][:2] == ["Home", "Brain"]
    assert v["panel"] is False and v["hash"] == "#home" and v["after"][0] == "#home"
    assert out["errors"] == []


# ---- the dock ----

SET = "window.__setv = (v) => { const e = document.querySelector('.ks-dock-input'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, v); e.dispatchEvent(new Event('input', { bubbles: true })); return 1; }; 1"
CHAT = (
    "window.__chat = () => new Response(new ReadableStream({ start(c) { const e = new TextEncoder(); "
    "for (const l of [{ id: 'c1' }, { t: 'tok', s: 'A limit says where **f(x)** heads, see [[notes/series]]. ' }, { t: 'src', sources: [{ n: 1, title: 'Limits and continuity', path: 'notes/limits.md' }, { n: 2, title: 'Gone', path: 'x.md' }] }]) c.enqueue(e.encode(JSON.stringify(l) + '\\n')); c.close(); } }), { status: 200 });"
)


def test_the_dock_asks_with_enter_keeps_with_ctrl_enter_and_closes_with_escape(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("setv", SET),
            E(
                "dock",
                "[!!document.querySelector('.ks-dock[data-dock]'), document.querySelector('.ks-hint').textContent, document.querySelector('.ks-dock-input').placeholder]",
            ),
            E("typed", "window.__setv('Buy milk')"),
            E(
                "ctrl",
                "document.querySelector('.ks-dock-input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, bubbles: true, cancelable: true })); 1",
            ),
            U("kept", f"({TOAST}) === 'Added to today’s journal.'"),
            E("cleared", "document.querySelector('.ks-dock-input').value"),
            E("typed2", "window.__setv('What is a limit?')"),
            E(
                "enter",
                "document.querySelector('.ks-dock-input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })); 1",
            ),
            U("answer", "!!document.querySelector('.hm-answer .md')"),
            E(
                "src",
                "[...document.querySelectorAll('.hm-answer .hm-chips li')].map((l) => [l.textContent, !!l.querySelector('button')])",
            ),
            E("sent", "window.__chatBodies"),
            E(
                "esc",
                "document.querySelector('.ks-dock-input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); 1",
            ),
            U("closed", "!document.querySelector('.hm-answer')"),
            E("posts", "window.__posts"),
            E("cleared2", "document.querySelector('.ks-dock-input').value"),
        ],
        init=app(student(), NEEDS + CHAT),
    )
    v = out["by"]
    assert v["dock"] == [True, "Enter asks · Ctrl Enter keeps", "Ask or keep anything"]
    assert (
        v["cleared"] == ""
        and v["cleared2"] == ""
        and v["posts"] == [["/api/capture", {"text": "Buy milk"}]]
    )
    assert v["src"] == [
        ["1 Limits and continuity", True],
        ["2 Gone", False],
    ]  # a source the vault does not have is a label, not a button
    assert v["sent"] == [{"id": None, "text": "What is a limit?"}]
    assert out["errors"] == [] and out["csp"] == []


# ---- a phone: the first card is above the fold ----


def test_on_a_phone_the_first_card_starts_above_the_fold_and_the_dock_is_gone(tmp_path, url):
    probe = "(() => { const top = (s) => { const e = document.querySelector(s); return e ? Math.round(e.getBoundingClientRect().top) : null; }; return [top('.hm-needs'), top('.hm-bento > *'), (document.querySelector('.ks-dock') ? getComputedStyle(document.querySelector('.ks-dock')).display : 'none'), document.documentElement.scrollWidth <= 390]; })()"
    out = run(
        tmp_path,
        url + "&sky=day",
        [
            until(HOME),
            wait(400),
            E("fold", probe),
            E(
                "cols",
                "getComputedStyle(document.querySelector('.hm-bento')).gridTemplateColumns.split(' ').length",
            ),
            E(
                "mascot",
                "Math.round(document.querySelector('.ks-mascot').getBoundingClientRect().width)",
            ),
        ],
        init=app(student(), NEEDS + ASKED),
        width=390,
        height=844,
    )
    v = out["by"]
    assert (
        v["fold"][0] < 844
        and v["fold"][1] < 844
        and v["fold"][2] == "none"
        and v["fold"][3] is True
    )
    assert v["cols"] == 1 and v["mascot"] <= 56  # the student's tiles are one column
    snapshot = run(
        tmp_path,
        snap(tmp_path, student(as_of=_now_iso(), day=_now_iso()[:10]), "ph.html"),
        [until(HOME), wait(300), E("fold", probe)],
        init=[STUB],
        width=390,
        height=844,
    )
    assert snapshot["by"]["fold"][1] < 844 and snapshot["by"]["fold"][3] is True


# ---- untrusted text, on every tile ----

EVIL = "<img src=x onerror=window.__x=1> [[notes/limits]] <script>window.__x=2</script> [x](javascript:alert(1)) ![y](http://evil.example/p.png)"


def test_hostile_titles_summaries_and_names_stay_text_on_every_tile(tmp_path, url):
    d = memory()
    evil = [{**p, "title": EVIL + str(i), "summary": EVIL} for i, p in enumerate(d["pages"])]
    evil[-1] = {**evil[-1], "kind": "person", "updated": "2026-12-12"}
    d["pages"] = evil
    ids = [p["id"] for p in evil]
    d["brain"] = {"nodes": {"ids": ids, "added": {i: _ago(1 + n) for n, i in enumerate(ids)}}}
    d["resurface"] = [{"id": ids[0], "title": EVIL, "kind": "note", "summary": EVIL}]
    d["clusters"] = [{"id": "c1", "title": EVIL}, {"id": "c2", "title": "Rust"}]
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E(
                "n",
                "[document.querySelectorAll('#home img, #home script, #home a[href^=javascript], #home .hm-bento a').length, window.__x || null]",
            ),
            E(
                "text",
                "[...document.querySelectorAll('.hm-kept .hm-open, .hm-people .hm-open, .hm-back .hm-open')].map((e) => e.textContent.startsWith('<img'))",
            ),
        ],
        init=app(d, NEEDS + ASKED.replace("'Claude'", "'<i>Claude</i>'")),
    )
    v = out["by"]
    assert v["n"][0] == 0 and v["n"][1] is None and all(v["text"]) and len(v["text"]) >= 3
    assert out["errors"] == [] and out["csp"] == []


def test_the_home_sources_have_no_html_sink_no_fetch_and_one_markdown_path():
    src = Path(__file__).resolve().parents[1] / "web" / "src" / "dash" / "home"
    sinks = re.compile(
        r"dangerouslySetInnerHTML|innerHTML|outerHTML|insertAdjacentHTML|document\.write|createContextualFragment|eval\s*\(|new Function"
    )
    files = sorted(src.glob("*.ts*"))
    assert len(files) >= 15
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert not sinks.search(text), p.name
        assert (
            "<style" not in text
            and 'style="' not in text
            and not re.search(r"\bfetch\(|XMLHttpRequest|sendBeacon|WebSocket", text)
        ), p.name
    assert [p.name for p in files if "from '../md'" in p.read_text(encoding="utf-8")] == [
        "HomeDock.tsx"
    ]  # the one Markdown path
    # every call to the app goes through the dashboard's one api file
    assert sorted(p.name for p in files if "from '../api'" in p.read_text(encoding="utf-8")) == [
        "Asked.tsx",
        "HomeDock.tsx",
        "Needs.tsx",
    ]


# ---- the same data again redraws nothing; a new page lands in place ----


def test_a_new_page_lands_in_place_and_keeps_the_text_in_the_dock_and_its_focus(tmp_path, url):
    d = student()
    ids = [p["id"] for p in d["pages"]]
    added = {**d["brain"]["nodes"]["added"], ids[4]: _ago(0.001)}
    delta = {
        "v": "v2",
        "full": False,
        "sections": {"brain": {"nodes": {"ids": ids, "added": added}}},
    }
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(300),
            click(".ks-dock-input"),
            *[key(c, "Key" + c.upper(), ord(c.upper())) for c in "abc"],
            E(
                "mark",
                "window.__q = document.querySelector('.ks-dock-input'); window.__tile = document.querySelector('.hm-due'); [window.__q.value, document.querySelector('.hm-grew-n').textContent]",
            ),
            E(
                "flip",
                f"window.__stub['/api/home/version'] = {{ v: 'v2', private: false, update: null }}; window.__stub['/api/home/delta'] = {json.dumps(delta)}; 1",
            ),
            U("grew", "document.querySelector('.hm-grew-n').textContent === '+5'", 8000),
            E(
                "same",
                "[document.activeElement === window.__q, window.__q.value, window.__tile.isConnected]",
            ),
        ],
        init=app(d, NEEDS),
    )
    v = out["by"]
    assert v["mark"] == ["abc", "+4"] and v["same"] == [True, "abc", True]
    assert out["errors"] == []


# ---- motion, speed ----


def test_under_reduced_motion_the_next_question_only_fades_and_the_answer_is_quick(tmp_path, url):
    observe = "window.__inp = 0; window.__ev = []; new PerformanceObserver((l) => l.getEntries().forEach((e) => { window.__ev.push([e.name, Math.round(e.duration), Math.round(e.processingStart - e.startTime), Math.round(e.processingEnd - e.processingStart)]); if (/^(pointerdown|pointerup|mouseup|click|keydown|keyup)$/.test(e.name)) window.__inp = Math.max(window.__inp, e.duration); })).observe({ type: 'event', durationThreshold: 16, buffered: true }); 1"
    out = run(
        tmp_path,
        url,
        [
            until(f"!!{CARD}"),
            E("observe", observe),
            click(
                ".hm-later"
            ),  # the first sound of a page makes its audio context: a one-time cost that is not Home's
            U("warm", f"{TEXT}.startsWith('You prefer morning study')"),
            wait(800),
            E("reset", "window.__inp = 0; window.__ev.length = 0; 1"),
            click(".hm-no"),
            U("next", f"{TEXT}.startsWith('You told 3 chats')"),
            E(
                "anim",
                "(() => { const s = getComputedStyle(document.querySelector('.hm-need')); return [s.animationName, s.animationDuration, s.transform]; })()",
            ),
            wait(300),
            E("inp", "window.__inp"),
            E("ev", "window.__ev.sort((a, b) => b[1] - a[1]).slice(0, 4)"),
        ],
        init=app(student(), NEEDS),
        reduced=True,
    )
    v = out["by"]
    assert (
        v["anim"][0] == "hm-fade"
        and v["anim"][1] == "0.12s"
        and v["anim"][2] in ("none", "matrix(1, 0, 0, 1, 0, 0)")
    )  # opacity only, the token's 120 ms
    assert v["inp"] < 200, v["ev"]  # the answer paints within 200 ms (INP)


def test_the_next_question_slides_in_by_16_px_in_220_ms(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(f"!!{CARD}"),
            E("first", "getComputedStyle(document.querySelector('.hm-need')).animationName"),
            click(".hm-no"),
            U("next", f"{TEXT}.startsWith('You prefer morning study')"),
            E(
                "anim",
                "(() => { const s = getComputedStyle(document.querySelector('.hm-need')); return [s.animationName, s.animationDuration, s.animationTimingFunction]; })()",
            ),
        ],
        init=app(student(), NEEDS),
    )
    assert out["by"]["first"] == "none"  # the first question is simply there
    assert out["by"]["anim"] == ["hm-in", "0.22s", "cubic-bezier(0.22, 1, 0.36, 1)"]


# ---- the accessibility harness (axe, forced colours, 320 px, 200 % zoom, text spacing) ----


@pytest.mark.parametrize("name, make", [("student", student), ("memory", memory)])
def test_the_live_home_passes_the_accessibility_harness(tmp_path, url, name, make):
    from a11y_harness import check_a11y

    report = check_a11y(url, tmp_path, ready_js=HOME, init=app(make(), NEEDS + ASKED))
    assert report["problems"] == [], (name, report["problems"])


def test_an_empty_home_and_the_snapshots_pass_the_accessibility_harness(tmp_path, url):
    from a11y_harness import check_a11y

    empty = {
        "pages": [],
        "exams": [],
        "next_up": [],
        "today": [],
        "loops": [],
        "follow_ups": [],
        "resurface": [],
        "feed": {"today": [], "week": []},
        "brain": {"nodes": {"ids": [], "added": {}}},
        "first_run": True,
    }
    report = check_a11y(
        url,
        tmp_path,
        ready_js=HOME,
        init=app(
            student(**empty),
            "window.__stub['/api/review'] = { count: 0, today: [] }; window.__stub['/api/xray'] = { clients: [] };",
        ),
    )
    assert report["problems"] == [], ("empty", report["problems"])
    for name, make in (("student", student), ("memory", memory)):
        report = check_a11y(
            snap(tmp_path, make(as_of=_now_iso(), day=_now_iso()[:10]), f"a11y-{name}.html"),
            tmp_path,
            ready_js=HOME,
        )
        assert report["problems"] == [], (name, report["problems"])


MODES = {
    "forced": [{"name": "forced-colors", "value": "active"}],
    "reduced-transparency": [{"name": "prefers-reduced-transparency", "value": "reduce"}],
}


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.parametrize("mode", list(MODES))
def test_screenshots_of_the_system_modes(tmp_path, url, mode):
    from test_web_shell import run_page

    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    steps = [
        until(HOME),
        {"op": "media", "features": MODES[mode]},
        wait(900),
        {"op": "shot", "path": str(d / f"desk-home-day-{mode}-built.png")},
    ]
    out = run_page(
        tmp_path,
        url + "&sky=day",
        steps,
        width=1440,
        height=900,
        dpr=1,
        init=app(student(), NEEDS + ASKED),
    )
    assert out["errors"] == [] and out["csp"] == []


def test_start_review_copies_the_command_only_and_a_due_row_takes_its_topics_colour(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(300),
            click(".hm-due .hm-start"),
            U("toast", f"({TOAST}).startsWith('Copied /keepfold review')"),
            E("copied", "window.__copied"),
            E(
                "dots",
                "[...document.querySelectorAll('.hm-due-rows .hm-dot')].map((d) => d.style.background)",
            ),
        ],
        init=app(student(), ""),
    )
    v = out["by"]
    assert v["copied"] == ["/keepfold review"]  # a command, never a note's title or text
    assert (
        "var(--color-data-1)" in v["dots"][0] and "var(--color-data-3)" in v["dots"][2]
    )  # the lobe's own slot, as the Brain draws it
    assert out["errors"] == [] and out["csp"] == []


# ---- the student's bento: Studying now, the start button, no empty box, a long title ----

BOXES = "[...document.querySelectorAll('.hm-bento > *, .hm-tail > *')].map((e) => [e.className.split(' ').find((c) => c.startsWith('hm-')), e.innerText.trim().length > 0])"


def test_studying_now_lists_the_plans_going_at_once_and_a_tile_with_nothing_to_say_is_not_drawn(
    tmp_path, url
):
    more = [
        *student()["paths"],
        *(_path(f"s{i}", f"Path {i}", "Module 1", None, None, {"learning": 1}) for i in range(3)),
    ]
    bare = student(
        subjects=[],
        paths=[],
        resurface=[],
        feed={"today": [], "week": []},
        pages=[p for p in student()["pages"] if p["kind"] != "person"],
    )
    probe = "[...document.querySelectorAll('.hm-studying li')].map((li) => li.innerText.replace(/\\s+/g, ' ').trim())"
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(300),
            E("rows", probe),
            E("more", "(document.querySelector('.hm-studying .hm-more') || {}).textContent"),
            E("boxes", BOXES),
        ],
        init=app(student(paths=more), NEEDS),
    )
    v = out["by"]
    assert v["rows"] == [
        "20% Economics Module 2 · Demand curves",
        "0% History Module 1 · Reading: causes",
        "– Placement prep Daily drills · Mock test 3",
    ]
    assert len(v["rows"]) == 3 and v["more"] == "+3 more"
    assert all(filled for _, filled in v["boxes"])
    out = run(tmp_path, url, [until(HOME), wait(300), E("boxes", BOXES)], init=app(bare, NEEDS))
    names = [n for n, _ in out["by"]["boxes"]]
    assert (
        names == ["hm-due", "hm-kept", "hm-grew"] and "hm-studying" not in names
    )  # no plan, no person, no idea, no week: no box for them


def test_start_review_is_the_first_thing_in_the_due_tile_a_44_px_filled_button_in_view_on_a_phone_and_a_desk(
    tmp_path, url
):
    probe = "(() => { const b = document.querySelector('.hm-due .hm-start'), r = b.getBoundingClientRect(), s = getComputedStyle(b); return [Math.round(r.height), s.fontWeight, Math.round(r.bottom), b.previousElementSibling.classList.contains('hm-big'), s.backgroundColor]; })()"
    for w, h in ((390, 844), (1440, 900)):
        out = run(
            tmp_path,
            url + "&sky=day",
            [until(HOME), wait(400), E("b", probe)],
            init=app(student(), NEEDS + ASKED),
            width=w,
            height=h,
        )
        height, weight, bottom, after_count, fill = out["by"]["b"]
        assert (
            height >= 44
            and int(weight) == 600
            and bottom < h
            and after_count is True
            and fill != "rgba(0, 0, 0, 0)"
        ), (w, out["by"]["b"])


def test_a_weekly_title_reads_this_week_with_its_dates_beside_it_and_a_long_title_never_widens_a_phone(
    tmp_path, url
):
    d = student()
    pages = list(d["pages"])
    pages[0] = {
        **pages[0],
        "title": "Week 50 of 2026 (7 Dec to 13 Dec 2026)",
    }  # the week of TODAY (12 Dec)
    pages[1] = {**pages[1], "title": "x" * 90}  # one word with no break, kept lately too
    pages[2] = {**pages[2], "kind": "person", "title": "p" * 90, "updated": TODAY}
    d["pages"] = pages
    d["paths"] = [{**d["paths"][0], "title": "S" * 90}, *d["paths"][1:]]
    d["resurface"] = [
        {"id": pages[3]["id"], "title": "r" * 90, "kind": "note", "summary": "m" * 90}
    ]
    probe = "[document.querySelector('.hm-kept-item[data-main] .hm-open').textContent, document.querySelector('.hm-kept-item[data-main] .hm-dates').textContent, document.documentElement.scrollWidth, [...document.querySelectorAll('#home *')].filter((e) => e.scrollWidth > e.clientWidth + 1 && e.clientWidth > 0).slice(0, 8).map((e) => e.tagName + '.' + e.className + ':' + e.scrollWidth + '>' + e.clientWidth)]"
    out = run(
        tmp_path,
        url + "&sky=day",
        [until(HOME), wait(400), E("p", probe)],
        init=app(d, NEEDS + ASKED),
        width=390,
        height=844,
    )
    title, dates, width, wide = out["by"]["p"]
    assert title == "This week" and dates == "7 Dec to 13 Dec 2026" and width <= 390, wide


# ---- review fixes (W1): one duration, an honest button, AI activity, initials, rings, the Needs keys ----


def test_the_lead_and_the_review_button_show_the_same_minutes_and_the_button_says_it_copies(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E("lead", "document.querySelector('.ks-lead').textContent"),
            E(
                "btn",
                "document.querySelector('.hm-due .hm-start').innerText.replace(/\\s+/g, ' ').trim()",
            ),
            E("icon", "!!document.querySelector('.hm-due .hm-start svg')"),
            E("cap", "document.querySelector('#due-cap').textContent"),
        ],
        init=app(student(), NEEDS),
    )
    v = out["by"]
    mins = re.search(r"About (\d+) minutes", v["lead"]).group(1)
    assert v["btn"] == "Start review"  # the caption sits under the button, never inside it
    assert v["cap"] == f"/keepfold review · paste in Claude ({mins} min)"
    assert v["lead"].endswith("in all. 4 items need your approval.") and v["icon"] is True
    assert out["errors"] == [] and out["csp"] == []


def test_ai_activity_names_apps_in_plain_words_with_two_letter_monograms_and_the_last_handoff(
    tmp_path, url
):
    xray = """
    const call = (ts) => ({ ts, tool: 'keepfold_recall', served: [{ block: 'pages', items: [{ id: 'notes/limits', kind: 'page', title: 'Limits and continuity' }] }] });
    window.__stub['/api/xray'] = { clients: [
      { client: 'local-agent-mode-keepfold', calls: [call('2026-12-12T11:20:00')] },
      { client: 'Claude Code', calls: [call('2026-12-12T09:05:00')] },
    ] };
    """
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E("h", "document.querySelector('#asked-h').textContent"),
            E(
                "who",
                "[...document.querySelectorAll('.hm-ask .t-label')].map((e) => e.textContent)",
            ),
            E("mono", "[...document.querySelectorAll('.hm-ai')].map((e) => e.textContent)"),
            E(
                "health",
                "[...document.querySelectorAll('.hm-health li')].map((e) => e.textContent.split(' · ')[0])",
            ),
            E("link", "document.querySelector('.hm-asked a').getAttribute('href')"),
        ],
        init=app(student(), NEEDS + xray),
    )
    v = out["by"]
    assert v["h"] == "AI activity" and v["link"] == "/manage#xray"
    assert v["who"][0].startswith("Keepfold local agent asked") and v["who"][1].startswith(
        "Claude Code asked"
    )
    assert v["mono"] == ["KL", "CC"] and v["health"] == ["Keepfold local agent", "Claude Code"]
    assert out["errors"] == [] and out["csp"] == []


def test_people_wear_two_letter_initials_and_an_empty_ring_reads_zero_percent(tmp_path, url):
    d = student()
    pages = [dict(p) for p in d["pages"]]
    for p, name in zip(pages[:3], ("Asha Devi", "Anil Nair", "Arun"), strict=True):
        p.update(kind="person", title=name, updated=TODAY)
    d["pages"] = pages
    d["paths"][0]["current"]["step"] = (
        "Maths (Unit 1, with a very long aside that never closes the bracket at all"
    )
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E("faces", "[...document.querySelectorAll('.hm-face')].map((e) => e.textContent)"),
            E("rings", "[...document.querySelectorAll('.hm-pct b')].map((e) => e.textContent)"),
            E(
                "rows",
                "[...document.querySelectorAll('.hm-studying li')].map((li) => li.innerText)",
            ),
        ],
        init=app(d, NEEDS),
    )
    v = out["by"]
    assert v["faces"][:3] == ["AD", "AN", "AR"] and len(set(v["faces"])) == len(v["faces"])
    assert all(r.endswith("%") or r == "–" for r in v["rings"]) and v["rings"]
    for row in v["rows"]:
        assert row.count("(") == row.count(")"), row
    assert out["errors"] == [] and out["csp"] == []


def test_y_n_and_s_answer_the_needs_you_card_unless_a_field_has_the_key(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E(
                "keys",
                "[...document.querySelectorAll('.hm-acts .hm-kbd')].map((e) => e.textContent)",
            ),
            E("guess", "document.querySelector('.hm-guess').textContent"),
            key("s", "KeyS", 83),
            wait(500),
            E("after_s", "document.querySelector('.hm-needs-h').textContent"),
            click(".ks-dock-input"),
            key("y", "KeyY", 89),
            wait(300),
            E("typed", "window.__posts.length"),
            {"op": "eval", "js": "document.activeElement.blur(); 1"},
            key("y", "KeyY", 89),
            wait(500),
            E("posted", "window.__posts.map((p) => p[0])"),
        ],
        init=app(student(), NEEDS),
    )
    v = out["by"]
    assert v["keys"] == ["S", "N", "Y"] and "not confirmed by you" in v["guess"]
    assert v["typed"] == 0 and len(v["posted"]) == 1
    assert out["errors"] == [] and out["csp"] == []


# ---- the backup line: one quiet line, only when the app says no backup exists ----


@pytest.mark.parametrize("edition", ["student", "personal"])
def test_home_shows_the_no_backup_line_only_when_the_app_sends_it(tmp_path, url, edition):
    shot = os.environ.get("KEEPFOLD_SHOTS")
    steps = [until(HOME), wait(300)]
    if shot:
        Path(shot).mkdir(parents=True, exist_ok=True)
        steps.append({"op": "shot", "path": str(Path(shot) / f"home-backup-{edition}.png")})
    steps.append(
        E("line", "[...document.querySelectorAll('.hm-backup')].map((p) => p.textContent)")
    )
    make = student if edition == "student" else memory
    out = run(
        tmp_path, url, steps, init=app(make(no_backup="keepfold backup setup"), NEEDS + ASKED)
    )
    assert out["by"]["line"] == ["No backup yet. keepfold backup setup"]
    out = run(tmp_path, url, steps[:2] + [steps[-1]], init=app(make(), NEEDS + ASKED))
    assert out["by"]["line"] == []
