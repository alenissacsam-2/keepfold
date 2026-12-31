# ruff: noqa: E501, F811
"""The dashboard Study page in the real browser: path kinds, concepts, hostile text, snapshot and a11y.
Part 2 of 2; the shared setup is in _web_dash_study_helpers.py."""

import json
import os
from pathlib import Path

import pytest
from _web_dash_helpers import (  # noqa: F401  (a fixture)
    STUB,
    E,
    _now_iso,
    _snap,
    clean,
    run,
    url,
)
from _web_dash_study_helpers import (
    ACME_OA,
    COPIED,
    H1,
    LEAD,
    NO_SCROLL,
    READY,
    SKY,
    STUDY,
    TILES,
    TODAY,
    _phase,
    app,
    at,
    cnode,
    coursework,
    placement,
    study,
    text,
)
from _web_shell_helpers import click, until, until_skip, wait
from a11y_harness import check_a11y
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


HOSTILE = "<img src=x onerror=alert(1)> [[notes/limits]] <script>alert(2)</script>"


def courses_path(
    **over,
) -> dict:  # the coursework path with its courses (credits, grade, attendance, marks)
    def attendance(held, attended, share, can_miss, need):
        return {
            "held": held,
            "attended": attended,
            "share": share,
            "can_miss": can_miss,
            "need": need,
        }

    return coursework() | {
        "sgpa": 8.36,
        "courses": [
            {
                "id": "os",
                "title": "Operating systems",
                "credits": 4,
                "grade": "A+",
                "points": 9,
                "attendance": attendance(40, 34, 0.85, 5, 0),
                "marks": [
                    {"id": "m1", "title": "Mid-term", "score": 18, "max": 20, "share": 0.9},
                    {"id": "m2", "title": "Quiz", "score": 7.5, "max": None, "share": None},
                ],
            },
            {
                "id": "maths",
                "title": HOSTILE,
                "credits": 3,
                "grade": 7.5,
                "points": 7.5,
                "attendance": attendance(40, 28, 0.7, 0, 8),
                "marks": [],
            },
            {
                "id": "seminar",
                "title": "Seminar",
                "credits": None,
                "grade": None,
                "points": None,
                "attendance": attendance(40, 30, 0.75, 0, 0),
                "marks": [],
            },
        ],
        **over,
    }


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_coursework_path_lists_its_courses_with_sgpa_attendance_grade_and_marks(tmp_path, url):
    h = study(paths=[courses_path()])
    out = run(
        tmp_path,
        url + SKY,
        [
            *at("coursework"),
            E(
                "sections",
                "[...document.querySelectorAll('#view-study .st4-d [data-k]')].map((e) => e.dataset.k)",
            ),
            E("sgpa", text("#view-study .st4-sgpa")),
            E("rows", text("#view-study .st4-courses li")),
            E(
                "injected",
                "document.querySelectorAll('#view-study .st4-courses img, #view-study .st4-courses script').length",
            ),
            E("noscroll", NO_SCROLL),
        ],
        init=app(h),
    )
    v = out["by"]
    assert v["sections"] == ["gauge", "where", "courses", "concepts"]  # no answers: no week
    assert v["sgpa"] == ["SGPA 8.36"]
    assert v["rows"][0] == (
        "Operating systems Grade A+ Credits: 4 · Attendance 85% · Can miss 5 more Mid-term 18/20 · Quiz 7.5"
    )
    assert v["rows"][1] == (
        f"{HOSTILE} Grade 7.5 Credits: 3 · Attendance 70% · Needs 8 classes in a row to reach 75%"
    )
    assert v["rows"][2] == "Seminar Attendance 75% · No class to spare"
    assert v["injected"] == 0  # hostile text stays text
    assert v["noscroll"] is True
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_on_a_phone_a_seg_picks_courses_phases_or_concepts_on_a_coursework_path(tmp_path, url):
    out = run(
        tmp_path,
        url + SKY,
        [
            *at("coursework"),
            E(
                "seg",
                "[...document.querySelectorAll('#view-study .st4-d > .k-seg button')].map((b) => b.textContent)",
            ),
            E(
                "shown",
                "[...document.querySelectorAll('#view-study .st4-d [data-k]')].map((e) => e.dataset.k)",
            ),
            E("noscroll", NO_SCROLL),
        ],
        init=app(study(paths=[courses_path()])),
        width=390,
        height=844,
    )
    v = out["by"]
    assert v["seg"] == ["Courses", "Concepts"] and v["shown"] == ["gauge", "where", "courses"]
    assert v["noscroll"] is True
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_placement_path_with_no_tracks_says_no_sprint_yet_and_every_action_copies_its_exact_prompt(
    tmp_path, url
):
    bare = placement(phases=[], current=None, deadline=None, days_left=None)
    out = run(
        tmp_path,
        url + SKY,
        [
            *at("placement"),
            E("phases", text("#view-study .st4-phases")),
            E("where", text("#view-study .st4-where")),
            E("lead", LEAD),
            click("#view-study .st4-nosprint .k-btn"),
            click("#view-study .st4-gauge .k-btn"),
            click("#view-study .st4-comp .k-btn"),
            E(
                "mock",
                "document.querySelector('#view-study .st4-comp .k-btn').getAttribute('aria-label')",
            ),
            E("copied", COPIED),
        ],
        init=app(study(paths=[bare])),
    )
    v = out["by"]
    assert v["phases"] == ["Phases No sprint yet. Copy a prompt to add the steps"]
    assert v["where"] == [
        "Where you are No sprint yet Next test: Acme online test in 3 days, 50% ready Last studied yesterday · 1 due now"
    ]
    assert (
        v["lead"] == "1 company · 4 concepts · 1 due now."
        and v["mock"] == "Copy mock prompt for Acme"
    )
    assert v["copied"] == [
        "/keepfold plan placement",
        "/keepfold review",
        "/keepfold mock assess/acme-oa",
    ]
    clean(out)
    # every other prompt of the page: the going phase with no steps copies /keepfold plan <track id>
    out = run(
        tmp_path,
        url + SKY,
        [*at("placement"), click("#view-study .st4-add"), E("copied", COPIED)],
        init=app(),
    )
    assert out["by"]["copied"] == ["/keepfold plan sprint-two"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_concepts_view_switches_by_topic_left_and_due_and_a_row_opens_the_reader(tmp_path, url):
    rows = "[...document.querySelectorAll('#view-study .st4-concepts li')].map((e) => e.innerText.replace(/\\s+/g, ' ').trim())"
    out = run(
        tmp_path,
        url + SKY,
        [
            *at("placement"),
            E(
                "seg",
                "[...document.querySelectorAll('#view-study .st4-concepts .k-seg button')].map((b) => [b.textContent, b.getAttribute('aria-checked')])",
            ),
            click("#view-study .st4-concepts .k-seg button:nth-child(2)"),
            wait(100),
            E("left", rows),
            click("#view-study .st4-concepts .k-seg button:nth-child(3)"),
            wait(100),
            E("due", rows),
            click("#view-study .st4-concepts .st4-crow"),
            until("!!document.querySelector('#reader')"),
            E("reader", "document.body.dataset.reader || !!document.querySelector('#reader')"),
            {
                "op": "eval",
                "js": "document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); 1",
            },
            wait(300),
            click("#view-study .st4-concepts .k-seg button:nth-child(1)"),
            E(
                "plain",
                "[...document.querySelectorAll('#view-study .st4-group li div.st4-crow')].length",
            ),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["seg"] == [["By topic", "true"], ["Left", "false"], ["Due", "false"]]
    assert v["left"] == [
        "Paging Not started Not sure / Skip for now",
        "Deadlocks Learning Due today Not sure / Skip for now",
    ]  # not solid, weakest first; each row ends with its "Not sure / Skip for now" control
    assert v["due"] == ["Deadlocks Learning Due today Not sure / Skip for now"]
    assert v["reader"] and v["plain"] == 3  # c/b has a page (a button); the others are plain rows
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_on_a_phone_the_path_page_stacks_and_a_seg_picks_phases_companies_or_concepts(
    tmp_path, url
):
    out = run(
        tmp_path,
        url + SKY,
        [
            *at("placement"),
            E(
                "seg",
                "[...document.querySelectorAll('#view-study > .dash .k-seg, #view-study .st4-d > .k-seg')].map((s) => [...s.querySelectorAll('button')].map((b) => b.textContent))",
            ),
            E(
                "shown",
                "[...document.querySelectorAll('#view-study .st4-d [data-k]')].map((e) => e.dataset.k)",
            ),
            E(
                "cols",
                "getComputedStyle(document.querySelector('.st4-d-top')).gridTemplateColumns.split(' ').length",
            ),
            E("noscroll1", NO_SCROLL),
            click("#view-study .st4-d > .k-seg button:nth-child(2)"),
            wait(100),
            E(
                "comp",
                "[...document.querySelectorAll('#view-study .st4-d [data-k]')].map((e) => e.dataset.k)",
            ),
            E("noscroll2", NO_SCROLL),
            click("#view-study .st4-d > .k-seg button:nth-child(3)"),
            wait(100),
            E(
                "conc",
                "[...document.querySelectorAll('#view-study .st4-d [data-k]')].map((e) => e.dataset.k)",
            ),
            E("noscroll3", NO_SCROLL),
            *at("coursework"),
            E("two", "[...document.querySelectorAll('#view-study .st4-d > .k-seg')].length"),
        ],
        init=app(),
        width=390,
        height=844,
    )
    v = out["by"]
    assert v["seg"] == [["Phases", "Companies", "Concepts"]] and v["cols"] == 1
    assert (
        v["shown"] == ["gauge", "where", "phases"]
        and v["comp"] == ["gauge", "where", "companies"]
        and v["conc"] == ["gauge", "where", "concepts", "week"]
    )
    assert v["noscroll1"] is v["noscroll2"] is v["noscroll3"] is True
    assert v["two"] == 0  # coursework has only concepts: nothing to pick
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_hostile_text_in_paths_phases_companies_and_concepts_renders_as_text(tmp_path, url):
    h = study(
        paths=[
            placement(
                title=HOSTILE,
                phases=[
                    _phase("sprint-two", HOSTILE, section=HOSTILE, done=1, left=2, next=HOSTILE)
                ],
                current={"phase": "sprint-two", "section": HOSTILE, "step": HOSTILE},
                companies=[
                    {
                        "company": HOSTILE,
                        "applications": [
                            {
                                "id": "a",
                                "title": HOSTILE,
                                "stage": "oa",
                                "stage_word": HOSTILE,
                                "why": None,
                            }
                        ],
                        "tests": ["assess/acme-oa"],
                        "concepts": ["c/a"],
                        "plans": [],
                        "closed": False,
                    }
                ],
                tests=[{**ACME_OA, "title": HOSTILE}],
            )
        ],
        graph={
            "nodes": [
                {"id": "d/x", "kind": "domain", "title": HOSTILE},
                {**cnode("c/a", "d/x", "learning", 0.5), "title": HOSTILE},
            ],
            "links": [],
        },
        mistakes=[
            {
                "id": "mistakes/x",
                "title": HOSTILE,
                "count": 1,
                "last_day": "2026-12-10",
                "status": "open",
            }
        ],
    )
    inert = "[document.querySelectorAll('#view-study img, #view-study script, #view-study iframe').length, [...document.querySelectorAll('#view-study a')].filter((a) => !/^(#study|[/]manage#egress)/.test(a.getAttribute('href'))).length]"
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            E(
                "card",
                f"[{inert}, document.querySelector('.st4-path-t').textContent, document.querySelector('.st4-path-l').textContent, document.querySelector('.st4-path-a').getAttribute('href')]",
            ),
            E("miss", "document.querySelector('.st4-miss [data-user-content]').textContent"),
            *at("placement"),
            E(
                "detail",
                f"[{inert}, {H1}, document.querySelector('.st4-where-main').textContent, document.querySelector('.st4-line-l [data-user-content]').textContent, document.querySelector('.st4-comp .st4-pill').textContent, document.querySelector('.st4-gtitle').textContent, document.querySelector('.st4-ctitle').textContent, document.querySelector('.st4-line-d').textContent]",
            ),
            E("fired", "window.__fired || null"),
        ],
        init=app(h, "window.alert = () => { window.__fired = true; };"),
    )
    v = out["by"]
    assert (
        v["card"][0] == [0, 0]
        and v["card"][1] == HOSTILE
        and HOSTILE in v["card"][2]
        and v["card"][3] == "#study/placement"
    )
    assert v["miss"] == HOSTILE
    d = v["detail"]
    assert (
        d[0] == [0, 0]
        and d[1] == HOSTILE
        and HOSTILE in d[2]
        and d[3] == HOSTILE
        and d[4]
        == "OA"  # the chip is the stage in words; the server's stage_word is no longer shown
        and d[5] == HOSTILE
        and d[6] == HOSTILE
        and HOSTILE in d[7]
    )
    assert v["fired"] is None
    clean(out)


@pytest.mark.perf  # a timing: run alone with -m perf (under load a headless Chrome is slow)
@pytest.mark.xdist_group("browser")
def test_opening_a_path_and_coming_back_paints_within_the_200_ms_interaction_budget(tmp_path, url):
    watch = "window.__inp = 0; new PerformanceObserver((l) => { for (const e of l.getEntries()) window.__inp = Math.max(window.__inp, e.duration); }).observe({ type: 'event', durationThreshold: 16 }); 1"
    # a software-rendered headless Chrome rasters the first frames for up to a second: the budget is for the press, so arm the watch once the frames are steady
    steady = "new Promise((r) => { let last = performance.now(), calm = 0; (function f(t) { calm = t - last > 50 ? 0 : calm + (t - last); last = t; calm >= 500 ? r(true) : requestAnimationFrame(f); })(last); })"
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            until_skip(steady, 10000),
            {"op": "eval", "js": watch},
            click("#view-study .st4-path:first-child a"),
            wait(300),
            click(".ks-back"),
            wait(300),
            E("inp", "window.__inp"),
        ],
        init=app(),
    )
    assert out["by"]["inp"] < 200, out["by"]["inp"]


# ---- the snapshot ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_draws_the_overview_and_a_path_page_with_zero_api_requests_and_no_dock(
    tmp_path,
):
    f = _snap(tmp_path, study(as_of=_now_iso(), day=TODAY), "study.html")
    out = run(
        tmp_path,
        f + "?sky=day",
        [
            until("!!document.querySelector('#view-home h1')"),
            *STUDY,
            E(
                "s",
                f"[{TILES}, document.querySelectorAll('#view-study .st4-path').length, document.querySelectorAll('.ks-dock').length, document.querySelectorAll('.st4-week .k-bars-row b').length]",
            ),
            *at("placement"),
            E(
                "d",
                f"[{H1}, document.querySelectorAll('.st4-tick[data-lit]').length, document.querySelectorAll('#view-study .st4-comp li').length]",
            ),
            wait(3600),
            E("calls", "window.__calls"),
            E(
                "resources",
                "performance.getEntriesByType('resource').map((r) => r.name).filter((n) => !n.startsWith('data:'))",
            ),
        ],
        init=[STUB],
    )
    v = out["by"]
    assert (
        v["s"] == [["explain", "mistakes", "week"], 5, 0, 7]
        and v["d"] == ["Placement prep", 15, 2]
        and v["calls"] == []
        and v["resources"] == []
    )
    assert out["errors"] == [] and out["csp"] == []


# ---- the accessibility harness ----


def _serve(live, monkeypatch, home):
    monkeypatch.setitem(live.get, "/api/home", lambda *_: home)
    monkeypatch.setitem(
        live.get, "/api/home/version", lambda *_: {"v": "v1", "private": False, "update": None}
    )
    return f"http://127.0.0.1:{live.port}/?t={live.token}{SKY}"


def _ready(hash_, sel):
    return f"(location.hash !== '#{hash_}' && (location.hash = '#{hash_}'), !document.querySelector('#view-study').hidden && !!document.querySelector({json.dumps(sel)}))"


R_OVERVIEW = _ready("study", "#view-study .st4-path, #view-study .st4-none-yet")


CASES = [
    ("overview", {}, R_OVERVIEW),
    ("no-path", {"paths": []}, R_OVERVIEW),
    ("placement", {}, _ready("study/placement", "#view-study .st4-d")),
    ("plan-with-steps", {}, _ready("study/civics", "#view-study .st4-d")),
    ("plan-no-steps", {}, _ready("study/political-mind", "#view-study .st4-d")),
    ("finished", {}, _ready("study/old-sprint", "#view-study .st4-d")),
    (
        "coursework-courses",
        {"paths": [courses_path()]},
        _ready("study/coursework", "#view-study .st4-d"),
    ),
]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("name, over, ready", CASES, ids=[c[0] for c in CASES])
def test_the_page_passes_the_accessibility_harness(tmp_path, live, monkeypatch, name, over, ready):
    report = check_a11y(_serve(live, monkeypatch, study(**over)), tmp_path, ready_js=ready)
    assert report["problems"] == [], (name, report["problems"])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_passes_the_accessibility_harness(tmp_path):
    f = _snap(tmp_path, study(as_of=_now_iso(), day=TODAY), "a11y.html")
    report = check_a11y(f + "?sky=day", tmp_path, ready_js=R_OVERVIEW)
    assert report["problems"] == [], report["problems"]


# ---- a live delta ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_live_delta_redraws_in_place_keeping_the_focused_card_link(tmp_path, url):
    days = [
        {"day": f"2026-12-{d:02d}", "answers": a}
        for d, a in zip(range(7, 14), [9, 1, 1, 1, 1, 1, 0], strict=True)
    ]
    delta = {
        "v": "v2",
        "full": False,
        "sections": {
            "history": {
                "weeks": [],
                "assessments": [],
                "mistakes": {"opened": 0, "resolved": 0},
                "days": days,
            }
        },
    }
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            E(
                "focus",
                "window.__card = document.querySelector('#view-study .st4-path a'); window.__card.focus(); 1",
            ),
            E(
                "flip",
                f"window.__stub['/api/home/version'] = {{ v: 'v2', private: false, update: null }}; window.__stub['/api/home/delta'] = {json.dumps(delta)}; 1",
            ),
            until(
                "document.querySelector('.st4-week .k-bars-row b').style.height === '100%'", 8000
            ),
            E(
                "same",
                "[document.activeElement === window.__card, window.__card.isConnected, document.querySelectorAll('.st4-week .k-bars-row b').length]",
            ),
        ],
        init=app(),
    )
    assert out["by"]["same"] == [True, True, 7]
    clean(out)


# ---- the screenshots (KEEPFOLD_SHOTS=<folder>): the overview and a path page, desktop and phone ----

SHOTS = {
    "overview-1280": (1280, 900, "study"),
    "detail-1280": (1280, 1500, "study/placement"),
    "overview-390": (390, 844, "study"),
    "detail-390": (390, 1700, "study/placement"),
}


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    for name, (w, h, where) in SHOTS.items():
        steps = [
            {"op": "viewport", "w": w, "h": h},
            {"op": "eval", "js": f"location.hash = '#{where}'; 1"},
            until(READY),
            wait(500),
            {"op": "eval", "js": "window.scrollTo(0, 0); 1"},
            {"op": "shot", "path": str(d / f"study-{name}.png")},
            # scrolled to the end: the last row must clear the floating ask bar or the tab bar
            {"op": "eval", "js": "window.scrollTo(0, document.documentElement.scrollHeight); 1"},
            wait(300),
            {"op": "shot", "path": str(d / f"study-{name}-end.png")},
        ]
        out = run(tmp_path, url + SKY, steps, init=app())
        assert out["errors"] == [], (name, out["errors"])


# ---- the RTL switcher: a coursework path on a phone with the segment's inline start on the right (KEEPFOLD_SHOTS=<folder>) ----


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshot_rtl_study_switcher(tmp_path, url):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    out = run(
        tmp_path,
        url + SKY,
        [
            *at("coursework"),
            {"op": "eval", "js": "document.documentElement.dir = 'rtl'; 1"},
            wait(500),
            {"op": "shot", "path": str(d / "study-rtl-switcher-390.png")},
        ],
        init=app(study(paths=[courses_path()])),
        width=390,
        height=844,
    )
    assert out["errors"] == []
