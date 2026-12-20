# ruff: noqa: E501, F811
"""The dashboard's Ideas and Study tabs in the React build (web/src/dash/ideas, web/src/dash/study),
live (the page at /, under the app's CSP) and as a snapshot (a file under the hash-only CSP), in a real
headless Chrome or Edge driven by tests/shell_driver.cjs. They port the old dashboard's tests (test_dashboard_js.py
:547 :750 :955 :1341). Skipped without node 22+ or a Chromium browser. The app's answers are stubbed in the page
(window.__stub), so nothing real runs."""

import json
import os
import re
from pathlib import Path

import pytest
from a11y_harness import check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_dash import STUB, E, _now_iso, _snap, clean, home_data, run, serve, url  # noqa: F401  (url is a fixture)
from test_web_dash_home import APP, BODIES, SETV, TOAST
from test_web_shell import click, key, until, wait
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


def app(home=None, extra="") -> list:
    return [STUB, serve(home if home is not None else ready()) + APP + extra]


def tab(name):
    return [
        {"op": "eval", "js": f"location.hash = '#{name}'; 1"},
        until(
            f"!document.querySelector('#view-{name}').hidden && !!document.querySelector('#view-{name} .board, #view-{name} .st-tiles')"
        ),
    ]


IDEAS, STUDY = tab("ideas"), tab("study")
BUS = "window.__bus = []; for (const n of ['kf:brain-hover', 'kf:brain-show', 'kf:brain-state']) document.addEventListener(n, (e) => window.__bus.push([n.slice(9), e.detail])); 1"
READER = "document.body.dataset.reader || null"
ENTER = key("Enter", "Enter", 13)
TXT = "document.querySelector('#view-%s').innerText"


# ---- no browser: the bundle and the source ----


def test_no_d3_and_no_html_sink_in_the_bundle_and_the_new_source():
    js = (WEB / "dash.js").read_text(encoding="utf-8")
    assert not re.search(r"scaleUtc|scaleBand|d3-scale|d3-array|d3-selection|d3\.v7|d3js", js)
    sinks = re.compile(
        r"dangerouslySetInnerHTML|innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\s*\(|new Function|console\."
    )
    files = [p for d in ("study",) for p in (SRC / d).glob("*.ts*")]  # Ideas moved to a Home card
    assert len(files) == 2
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert (
            not sinks.search(text)
            and "·" not in text
            and 'style="' not in text
            and "<style" not in text
            and "fetch(" not in text
            and "XMLHttpRequest" not in text
        ), p.name
    assert "·" not in (SRC / "ideas.css").read_text(encoding="utf-8")


# ---- 1. Ideas ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_ideas_has_group_headings_since_and_due_lines_ids_only_prompts_and_hover_lights_the_brain(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            {"op": "viewport", "w": 1300, "h": 900},
            *IDEAS,
            {"op": "eval", "js": BUS},
            E("h1", "document.querySelector('#view-ideas h1').textContent"),
            E(
                "heads",
                "[...document.querySelectorAll('#view-ideas h2')].map((h) => h.textContent)",
            ),
            E("groups", "[...document.querySelectorAll('#bi-loops h3')].map((h) => h.textContent)"),
            E(
                "chips",
                "[...document.querySelectorAll('#bi-loops .code, #bi-loops .kind')].map((e) => e.className + e.textContent)",
            ),
            E(
                "rows",
                "[...document.querySelectorAll('#bi-loops .brow')].map((r) => r.querySelector('.brow-ttl').textContent + '|' + (r.querySelector('.brow-sub')?.textContent || ''))",
            ),
            E(
                "follow",
                "[document.querySelector('#bi-follow .brow-ttl').textContent, document.querySelector('#bi-follow .brow-sub').textContent]",
            ),
            E(
                "back",
                "[document.querySelector('#bi-back .brow-ttl').textContent, document.querySelector('#bi-back .brow-sub').textContent]",
            ),
            E(
                "recent",
                "[...document.querySelectorAll('#bi-recent .brow-ttl')].map((r) => r.textContent)",
            ),
            E(
                "layout",
                "(() => { const r = (s) => document.querySelector(s).getBoundingClientRect(); return [r('#bi-loops').right <= r('#bi-follow').left + 1, r('#bi-follow').bottom <= r('#bi-back').top + 1, r('#bi-recent').top >= r('#bi-loops').bottom - 1, Math.round(r('#bi-loops').width / r('#bi-follow').width * 10) / 10]; })()",
            ),
            E(
                "acts",
                "[...document.querySelector('#bi-loops .hrow').querySelectorAll('button')].map((b) => b.getAttribute('aria-label')).filter(Boolean)",
            ),
            click("#bi-loops .hrow button[aria-label='Copy prompt']"),
            until("window.__copied.length > 0"),
            E("copied", "window.__copied"),
            {"op": "move", "sel": "#bi-loops .hrow"},
            E("hover", "window.__bus"),
            click("#bi-loops .brow-ttl"),
            E("reader", READER),
            key("Escape", "Escape", 27),
            until(
                "!document.querySelector('#reader')"
            ),  # the reader covers the loops board's buttons
            click("#bi-loops .hrow button[aria-label='Show in brain']"),
            E("bus", "window.__bus.filter((b) => b[0] === 'show')"),
            {"op": "viewport", "w": 900, "h": 900},
            wait(300),
            E(
                "stack",
                "(() => { const r = (s) => document.querySelector(s).getBoundingClientRect(); return r('#bi-follow').top >= r('#bi-loops').bottom - 2 && r('#bi-back').top >= r('#bi-follow').bottom - 2; })()",
            ),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["h1"] == "Ideas and loops" and v["heads"] == [
        "Open loops",
        "Decisions to revisit",
        "Back on your mind",
        "Recent ideas",
        "Notes from the last 30 days",
    ]
    assert v["groups"] == ["Commitments", "Questions", "Ideas", "Other"] and v["chips"] == []
    assert (
        v["rows"][0] == "Ship the parser|Since 3 DecDue 15 Decv1 only"
        and v["rows"][1].startswith("Why is it slow|Since 1 Dec")
        and v["rows"][3] == "Something else|Due 1 Dec"
    )
    assert v["follow"] == ["Limits and continuity", "Revisit on 20 Dec"] and v["back"] == [
        "An old idea",
        "From Mar 2026Worth another look.",
    ]
    assert v["recent"] == ["A permanent note", "A fresh idea"]  # last 30 days only, newest first
    assert v["layout"] == [True, True, True, 1.4] and v["stack"] is True
    assert v["acts"] == ["Copy prompt", "Show in brain", "Focus"]
    assert (
        v["copied"] == ["Let's work on the open loop [[loops/ship]] from Keepfold."]
        and "Ship the parser" not in v["copied"][0]
    )
    assert (
        ["hover", "loops/ship"] in v["hover"]
        and v["bus"] == [["show", "loops/ship"]]
        and v["reader"] == "loops/ship"
    )
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_ideas_empty_boards_say_their_sentences(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            *IDEAS,
            E(
                "empty",
                "[...document.querySelectorAll('#view-ideas .hempty')].map((p) => p.textContent)",
            ),
        ],
        init=app(ready(loops=[], follow_ups=[], resurface=[], pages=[])),
    )
    assert out["by"]["empty"] == [
        "No open loops. Say 'remind me to…' in any Claude chat.",
        "No decisions waiting for a second look. A decision with a review date shows up here when it is due.",
        "Nothing coming back today. Old ideas and decisions return here when they are due another look.",
        'No new ideas in the last 30 days. Say "note this idea" in any Claude chat.',
    ]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_list_that_held_rows_and_empties_says_its_quiet_line_not_the_first_use_one(tmp_path, url):
    delta = {
        "v": "v2",
        "full": False,
        "sections": {"loops": [], "follow_ups": [], "resurface": [], "mistakes": []},
    }
    out = run(
        tmp_path,
        url,
        [
            {"op": "viewport", "w": 1300, "h": 900},
            *IDEAS,
            E(
                "flip",
                f"window.__stub['/api/home/version'] = {{ v: 'v2', private: false, update: null }}; window.__stub['/api/home/delta'] = {json.dumps(delta)}; 1",
            ),
            until("!!document.querySelector('#bi-loops .hempty')", 8000),
            E(
                "ideas",
                "['#bi-loops', '#bi-follow', '#bi-back'].map((b) => document.querySelector(b + ' .hempty').textContent)",
            ),
            *STUDY,
            until("!!document.querySelector('#view-study .hempty')", 8000),
            E(
                "study",
                "[...document.querySelectorAll('#view-study .hempty')].map((p) => p.textContent)",
            ),
        ],
        init=app(),
    )
    assert out["by"]["ideas"] == [
        "All loops closed. Nothing open now.",
        "No decisions left to revisit.",
        "That was the last one for today.",
    ]
    assert "All mistakes fixed. None open now." in out["by"]["study"]
    clean(out)


# ---- 2. the sprint rows, and no middle dot anywhere ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_sprint_rows_are_split_and_no_middle_dot_shows_on_either_tab(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            *STUDY,
            E(
                "sprint",
                "[...document.querySelectorAll('#b-sprint .brow')].map((r) => [r.querySelector('.brow-ttl').textContent, [...r.querySelectorAll('.sub-bit')].map((b) => b.textContent)])",
            ),
            E("study", TXT % "study"),
            *IDEAS,
            E("ideas", TXT % "ideas"),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["sprint"] == [
        ["Sprint", ["Next: Read chapter 2", "3 done, 5 left"]],
        ["All done plan", ["All steps done", "4 done, 0 left"]],
    ]
    assert " · " not in v["study"] and "·" not in v["ideas"] and "·" not in v["study"]
    clean(out)


# ---- 3. the state tiles ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_each_state_tile_opens_the_brain_on_the_2d_map_with_exactly_that_state_chip_on(
    tmp_path, url
):
    steps = [
        *STUDY,
        {"op": "eval", "js": BUS},
        E(
            "tiles",
            "[document.querySelector('.st-tiles').getAttribute('role'), document.querySelector('.st-tiles').getAttribute('aria-label'), [...document.querySelectorAll('.st-tile')].map((t) => t.textContent), [...document.querySelectorAll('.st-tile')].map((t) => getComputedStyle(t.querySelector('.st-n')).fontSize)]",
        ),
    ]
    for s in ("needs_refresh", "solid"):
        steps += [
            click(f".st-tile[data-state={s}]"),
            until(
                "!document.querySelector('#view-brain').hidden && !!document.querySelector('#bstates')"
            ),
            E(
                f"v_{s}",
                "[document.querySelector('[data-view=\"2d\"]').getAttribute('aria-pressed'), [...document.querySelectorAll('#bstates button')].filter((b) => b.getAttribute('aria-pressed') === 'true').map((b) => b.textContent.trim())]",
            ),
            E(f"w_{s}", "location.hash"),
            *STUDY,
        ]
    out = run(tmp_path, url, steps, init=app())
    v = out["by"]
    assert (
        v["tiles"][:2] == ["group", "Concepts by state"]
        and v["tiles"][2]
        == [
            "Solid4concepts, show on the 2D map",
            "Learning3concepts, show on the 2D map",
            "Needs refresh2concepts, show on the 2D map",
            "Unverified1concepts, show on the 2D map",
            "Not started6concepts, show on the 2D map",
        ]
        and set(v["tiles"][3]) == {"31px"}
    )
    assert (
        v["v_needs_refresh"] == ["true", ["Needs refresh"]]
        and v["v_solid"] == ["true", ["Solid"]]
        and v["w_solid"] == "#brain"
    )
    clean(out)


# ---- 4. the leech line and tag ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_leech_line_opens_the_first_leech_and_its_row_is_tagged_keeps_slipping(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            *STUDY,
            E("line", "document.querySelector('.st-leech').textContent"),
            E(
                "tags",
                "[...document.querySelectorAll('#st-plan .kind')].map((t) => [t.textContent, t.title])",
            ),
            E("groups", "[...document.querySelectorAll('#st-plan h3')].map((h) => h.textContent)"),
            E("row", "[...document.querySelectorAll('#st-plan .hrow')].map((r) => r.textContent)"),
            click(".st-leech .linkbtn"),
            E("reader", READER),
        ],
        init=app(),
    )
    v = out["by"]
    assert (
        v["line"] == "2 concepts keep slipping: simplify their notes."
        and v["reader"] == "notes/limits"
    )
    assert v["tags"] == [
        ["Keeps slipping", "Taught, not yet checked"],
        ["Keeps slipping", "Due for refresh"],
    ]
    assert (
        v["groups"] == ["Taught, not yet checked", "Refresh"]
        and v["row"][0].startswith("Learning")
        and "Limits and continuity" in v["row"][0]
    )
    one = run(
        tmp_path,
        url,
        [*STUDY, E("line", "document.querySelector('.st-leech').textContent")],
        init=app(ready(leeches=[{"id": "notes/limits"}])),
    )
    assert one["by"]["line"] == "1 concept keeps slipping: simplify its note."
    clean(out)


# ---- 5. the readiness meter and the three forecasts ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_readiness_meter_has_a_label_and_a_value_and_the_forecast_has_three_variants(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            {"op": "viewport", "w": 1300, "h": 900},
            *STUDY,
            E(
                "cards",
                "[...document.querySelectorAll('.st-assess')].map((c) => [c.querySelector('.st-h3').textContent, c.querySelector('.brow-sub').textContent, c.querySelector('.meter')?.getAttribute('role') || null, c.querySelector('.meter')?.getAttribute('aria-label') || null, c.querySelector('.meter-v')?.textContent || null, [...c.querySelectorAll('.body-sub, .st-body .brow-sub')].map((s) => s.textContent), [...c.querySelectorAll('.chip-region')].map((s) => s.textContent), c.querySelector('.btn').textContent])",
            ),
            E(
                "geo",
                "(() => { const m = document.querySelector('.meter'); return [getComputedStyle(m).height, getComputedStyle(m).borderTopWidth, document.querySelector('.meter-f').style.width, getComputedStyle(document.querySelector('.meter-f')).backgroundColor === getComputedStyle(document.body).color]; })()",
            ),
            click(".st-assess .btn"),
            until("window.__copied.length > 0"),
            E("copied", "window.__copied"),
            E(
                "meta",
                "[...document.querySelectorAll('#st-coming .st-errs, #b-apps .brow')].map((e) => e.textContent)",
            ),
        ],
        init=app(),
    )
    v = out["by"]
    c = v["cards"]
    assert c[0][:5] == [
        "DSA, test",
        "In 3 days, 15 Dec",
        "img",
        "62% of the test's weight solid, 5 of 8 topics",
        "Ready 62%",
    ] and c[0][5] == [
        "62% of the test's weight solid, 5 of 8 topics",
        "Forecast recall on 15 Dec: 78%",
    ]
    assert c[0][6] == ["Maths"] and c[0][7] == "Copy mock prompt"
    assert (
        c[1][0] == "Google, interview"
        and c[1][4] == "Ready 25%"
        and c[1][5][1] == "Forecast after 20 checked reviews (3 so far)"
    )
    assert c[2][5][1] == "Forecast still calibrating: not yet better than a guess"
    assert (
        c[3][1] == "Date not set" and c[3][5] == ["No tested topics recorded"] and c[3][2] is None
    )
    assert v["geo"][:3] == ["6px", "1px", "62%"] and v["geo"][3] is True
    assert v["copied"] == ["/keepfold mock assess/dsa"]
    assert (
        v["meta"][1] == "Where test marks went: Timeouts (2), Off by one (1)"
        and "Applied" in v["meta"][0]
        and "Eligibility unknown: no CGPA" in v["meta"][0]
    )
    clean(out)


# ---- 6. the bar chart ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_chart_has_8_bars_a_summary_a_numbers_table_and_data_slot_1_in_light_and_dark(
    tmp_path, url
):
    dark = {"op": "media", "features": [{"name": "prefers-color-scheme", "value": "dark"}]}
    light = {"op": "media", "features": [{"name": "prefers-color-scheme", "value": "light"}]}
    fill = "getComputedStyle(document.querySelector('.wk-bar')).fill"
    out = run(
        tmp_path,
        url,
        [
            {"op": "viewport", "w": 1300, "h": 900},
            light,
            *STUDY,
            until("document.querySelectorAll('.wk-lab').length === 8"),
            wait(200),
            E(
                "svg",
                "(() => { const s = document.querySelector('.wk svg'); return [s.getAttribute('role'), s.getAttribute('aria-label'), document.querySelectorAll('.wk-bar').length, document.querySelectorAll('.wk-lab').length, [...document.querySelectorAll('.wk-top')].map((t) => t.textContent), document.querySelectorAll('.wk-bar[tabindex], .wk svg [tabindex]').length, document.querySelectorAll('.wk line').length]; })()",
            ),
            E(
                "h2",
                "[...document.querySelectorAll('#view-study h2')].map((h) => h.textContent).includes('Answers per week (graded, last 8 weeks)')",
            ),
            E("closed", "document.querySelector('.wk-nums').open"),
            E("light", fill),
            dark,
            wait(200),
            E("dark", fill),
            light,
            wait(400),
            {"op": "move", "sel": ".wk g:nth-of-type(5) .wk-hit"},
            wait(150),
            E(
                "tip",
                "[!!document.querySelector('.ctip'), document.querySelector('.ctip')?.textContent, document.querySelector('.ctip')?.getAttribute('aria-hidden')]",
            ),
            click(".wk-nums summary"),
            E("open", "document.querySelector('.wk-nums').open"),
            E(
                "table",
                "[[...document.querySelectorAll('.wk-nums tbody tr')].map((r) => [r.querySelector('th').textContent, +r.querySelector('td').textContent]), [...document.querySelectorAll('.wk-nums thead th')].map((t) => t.textContent)]",
            ),
        ],
        init=app(),
    )
    v = out["by"]
    assert (
        v["svg"][0] == "img"
        and v["svg"][1].startswith("Graded answers per week, last 8 weeks: 19 Oct 0, 26 Oct 3")
        and v["svg"][1].endswith("7 Dec 9")
    )
    assert v["svg"][2:] == [
        7,
        8,
        ["12"],
        0,
        1,
    ]  # a zero week draws no bar; only the tallest bar's value; one rule
    assert (
        v["h2"] is True
        and v["closed"] is False
        and v["open"] is True
        and v["tip"] == [True, "Week of 16 Nov: 12 answers", "true"]
    )
    assert (
        v["table"][1] == ["Week", "Answers"]
        and [r[1] for r in v["table"][0]] == [w["answers"] for w in WEEKS]
        and v["table"][0][0][0] == "19 Oct"
    )
    assert (
        v["light"] == "rgb(61, 115, 182)" and v["dark"] == "rgb(98, 149, 212)"
    )  # #3d73b6 and #6295d4: data slot 1
    clean(out)


# ---- 7. the assessment outcomes ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_each_assessment_outcome_is_a_glyph_and_a_word_and_the_mistake_stats_and_mirror_read(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            *STUDY,
            E(
                "out",
                "[...document.querySelectorAll('#b-hist .state')].map((s) => [s.textContent, s.querySelector('[aria-hidden]').textContent])",
            ),
            E("row", "document.querySelector('#b-hist .brow').textContent"),
            E("stats", "[...document.querySelectorAll('.st-stat')].map((s) => s.textContent)"),
            E(
                "mirror",
                "[...document.querySelectorAll('.st-pad .st-p')].map((p) => p.textContent)",
            ),
            E(
                "mistakes",
                "[...document.querySelectorAll('#view-study .brow')].filter((r) => r.textContent.includes('⚑')).map((r) => [r.textContent, r.querySelector('[aria-hidden]').textContent])",
            ),
        ],
        init=app(),
    )
    v = out["by"]
    assert [o[0] for o in v["out"]] == [
        "✓Passed",
        "✗Failed",
        "…Pending",
        "◷Waiting for the result",
        "?Unknown",
    ]
    assert "Pass" in v["row"] and "Score 80" in v["row"] and "1 Nov 2026" in v["row"]
    assert v["stats"] == ["7Opened", "5Resolved"]
    assert v["mirror"][1:] == [
        "When you said 1, you were right 1 of 3 times",
        "When you said 4: not enough answers yet (2)",
    ]
    assert v["mistakes"][0][0].startswith("⚑Sign of the limit3 open") and len(v["mistakes"]) == 1
    empty = run(
        tmp_path,
        url,
        [
            *STUDY,
            E(
                "e",
                "[...document.querySelectorAll('#view-study .hempty, #view-study .st-p')].map((p) => p.textContent)",
            ),
        ],
        init=app(
            ready(
                assessments=[],
                unsettled=[],
                mistakes=[],
                confidence=[],
                history={
                    "weeks": WEEKS,
                    "assessments": [],
                    "mistakes": {"opened": 0, "resolved": 0},
                },
                today=[],
                leeches=[],
            )
        ),
    )
    assert empty["by"]["e"] == [
        "Nothing planned yet. Run /keepfold in Claude to pick what to learn next.",
        "Nothing scheduled. Tell any Claude chat about a test and its date.",
        "No open mistakes. A wrong answer in a graded check shows up here until it is fixed.",
        "No assessments yet. Tell any Claude chat about a test and its date.",
        'No answers with a "how sure" (1-4) yet. Say how sure you are when you answer in /keepfold review.',
    ]
    clean(out)


# ---- 8. settle, live only ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_settle_posts_the_same_body_as_home_live_and_the_snapshot_has_no_settle_buttons(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            *STUDY,
            E("setv", SETV + " window.__setv = setv; 1"),
            E(
                "row",
                "[document.querySelector('#st-coming .settle .brow-ttl').textContent, document.querySelector('#st-coming .settle .brow-sub').textContent]",
            ),
            click("#st-coming button[aria-label='Passed: Old test']"),
            until(f"({TOAST}) === 'Saved: Old test passed.'"),
            E("bodies", BODIES),
        ],
        init=app(),
    )
    assert out["by"]["row"] == ["Old test", "date passed, 10 Dec"] and out["by"]["bodies"] == [
        ["settle", {"id": "assess/old", "outcome": "pass"}]
    ]
    clean(out)
    snap = run(
        tmp_path,
        _snap(tmp_path, ready(as_of=_now_iso(), day=TODAY), "settle.html"),
        [
            until("!!document.querySelector('#view-home h1')"),
            *STUDY,
            E(
                "s",
                "[document.querySelectorAll('#st-coming .settle').length, document.querySelectorAll('#st-coming .settle button').length]",
            ),
        ],
        init=[STUB],
    )
    assert snap["by"]["s"][1] == 0 and snap["by"]["s"][0] == 1


# ---- 9. Study is absent for a personal edition ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_study_is_absent_for_a_personal_edition_and_its_digit_key_is_skipped(tmp_path, url):
    out = run(
        tmp_path,
        url + "#study",
        [
            until("!!document.querySelector('[role=tab]')"),
            E("tabs", "[...document.querySelectorAll('[role=tab]')].map((t) => t.textContent)"),
            E("panel", "!!document.querySelector('#view-study')"),
            E("hash", "location.hash"),
            key("7", "Digit7", 55),
            E("seven", "document.querySelector('[role=tab][aria-selected=true]').textContent"),
            key("6", "Digit6", 54),
            until("!document.querySelector('#view-ideas').hidden"),
            E("six", "document.querySelector('#view-ideas h1').textContent"),
        ],
        init=[STUB, serve(ready(edition="personal"))],
    )
    v = out["by"]
    assert (
        v["tabs"] == ["Home", "Brain", "Library", "You", "Timeline", "Ideas", "Help"]
        and v["panel"] is False
        and v["hash"] == "#home"
    )
    assert v["seven"] == "Help" and v["six"] == "Ideas and loops"
    clean(out)


# ---- 10. a live delta keeps the open details and the focus ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_live_delta_redraws_in_place_keeping_the_open_numbers_and_the_focused_tile(tmp_path, url):
    delta = {
        "v": "v2",
        "full": False,
        "sections": {
            "counts": {
                "solid": 9,
                "learning": 3,
                "needs_refresh": 2,
                "unverified": 1,
                "not_started": 6,
            }
        },
    }
    out = run(
        tmp_path,
        url,
        [
            {"op": "viewport", "w": 1300, "h": 900},
            *STUDY,
            click(".wk-nums summary"),
            E("open", "document.querySelector('.wk-nums').open"),
            E(
                "focus",
                "window.__tile = document.querySelector('.st-tile[data-state=learning]'); window.__tile.focus(); window.__det = document.querySelector('.wk-nums'); 1",
            ),
            E(
                "flip",
                f"window.__stub['/api/home/version'] = {{ v: 'v2', private: false, update: null }}; window.__stub['/api/home/delta'] = {json.dumps(delta)}; 1",
            ),
            until(
                "document.querySelector('.st-tile[data-state=solid] .st-n').textContent === '9'",
                8000,
            ),
            E(
                "same",
                "[document.querySelector('.wk-nums').open, document.querySelector('.wk-nums') === window.__det, document.activeElement === window.__tile, document.querySelector('.st-tile[data-state=learning]') === window.__tile]",
            ),
        ],
        init=app(),
    )
    assert out["by"]["open"] is True and out["by"]["same"] == [True, True, True, True]
    clean(out)


# ---- untrusted text ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_hostile_text_in_titles_steps_domains_and_loops_renders_as_text(tmp_path, url):
    h = ready(
        loops=[{"id": "loops/x", "title": HOSTILE, "loop_type": "idea", "summary": HOSTILE}],
        plans=[{"id": "tracks/x", "title": HOSTILE, "next": [HOSTILE], "done": 0, "left": 1}],
        assessments=[
            {
                "id": "assess/x",
                "company": HOSTILE,
                "kind": "test",
                "date": "2026-12-15",
                "days_left": 3,
                "outcome": "pending",
                "domains": [HOSTILE],
                "readiness": {
                    "solid": 1,
                    "total": 2,
                    "share": None,
                    "forecast": None,
                    "calibrating": None,
                },
            }
        ],
        applications=[
            {
                "id": "apps/x",
                "title": HOSTILE,
                "stage_word": HOSTILE,
                "why": None,
                "eligibility": None,
            }
        ],
    )
    out = run(
        tmp_path,
        url,
        [
            *IDEAS,
            E(
                "ideas",
                "[document.querySelectorAll('#view-ideas img, #view-ideas script, #view-ideas a').length, document.querySelector('#bi-loops .brow-ttl').textContent, document.querySelector('#bi-loops .brow-sub').textContent]",
            ),
            *STUDY,
            E(
                "study",
                "[document.querySelectorAll('#view-study img, #view-study script, #view-study a').length, document.querySelector('#b-sprint .brow-ttl').textContent, document.querySelector('.st-assess .st-h3').textContent, document.querySelector('.st-assess .chip-region').textContent]",
            ),
            E("fired", "window.__fired || null"),
        ],
        init=app(h, "window.alert = () => { window.__fired = true; };"),
    )
    v = out["by"]
    assert (
        v["ideas"] == [0, HOSTILE, HOSTILE]
        and v["study"][0] == 0
        and v["study"][1] == HOSTILE
        and v["study"][2].startswith(HOSTILE)
        and v["study"][3] == HOSTILE
        and v["fired"] is None
    )
    clean(out)


# ---- 11. the accessibility harness ----


def _serve(live, monkeypatch, home):
    monkeypatch.setitem(live.get, "/api/home", lambda *_: home)
    monkeypatch.setitem(
        live.get, "/api/home/version", lambda *_: {"v": "v1", "private": False, "update": None}
    )
    return f"http://127.0.0.1:{live.port}/?t={live.token}"


def _ready(name, sel):
    return f"(location.hash !== '#{name}' && (location.hash = '#{name}'), !document.querySelector('#view-{name}').hidden && !!document.querySelector({json.dumps(sel)}))"


R_IDEAS, R_STUDY = _ready("ideas", "#bi-loops"), _ready("study", ".st-tiles")
NUMBERS = "document.querySelector('.wk-nums summary').click()"
CASES = [
    ("ideas", {}, R_IDEAS, None),
    ("ideas-empty", {"loops": [], "follow_ups": [], "resurface": [], "pages": []}, R_IDEAS, None),
    ("study", {}, R_STUDY, None),
    ("study-numbers", {}, R_STUDY, NUMBERS),
    ("study-first-run", {"today": [], "leeches": [], "first_run": True}, R_STUDY, None),
    ("study-done", {"today": [], "leeches": [], "plan_cleared": True}, R_STUDY, None),
]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("name, over, ready_js, setup", CASES, ids=[c[0] for c in CASES])
def test_both_tabs_pass_the_accessibility_harness(
    tmp_path, live, monkeypatch, name, over, ready_js, setup
):
    report = check_a11y(
        _serve(live, monkeypatch, ready(over)), tmp_path, ready_js=ready_js, setup=setup
    )
    assert report["problems"] == [], (name, report["problems"])


# ---- 12. the snapshot ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_renders_both_tabs_with_zero_api_requests(tmp_path):
    f = _snap(tmp_path, ready(as_of=_now_iso(), day=TODAY), "ideas.html")
    out = run(
        tmp_path,
        f,
        [
            until("!!document.querySelector('#view-home h1')"),
            *IDEAS,
            E(
                "i",
                "[document.querySelectorAll('#view-ideas .board').length, document.querySelector('#view-ideas h1').textContent]",
            ),
            *STUDY,
            E(
                "s",
                "[document.querySelectorAll('#view-study .board').length, document.querySelectorAll('.st-tile').length, document.querySelectorAll('.wk-bar').length]",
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
        v["i"][0] >= 4
        and v["i"][1] == "Ideas and loops"
        and v["s"][0] >= 8
        and v["s"][1:] == [5, 7]
        and v["calls"] == []
        and v["resources"] == []
    )
    assert out["errors"] == [] and out["csp"] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_passes_the_accessibility_harness_on_both_tabs(tmp_path):
    f = _snap(tmp_path, ready(as_of=_now_iso(), day=TODAY), "a11y.html")
    for r in (R_IDEAS, R_STUDY):
        report = check_a11y(f, tmp_path, ready_js=r)
        assert report["problems"] == [], (r, report["problems"])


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
    scroll = lambda t: (  # noqa: E731
        f"(() => {{ window.scrollTo(0, 0); const e = {json.dumps(t)} && document.querySelector({json.dumps(t)}); if (e) {{ e.scrollIntoView({{ block: 'start' }}); window.scrollBy(0, -72); }} return 1; }})()"
    )
    states = {
        "ideas": (ready(), IDEAS, None),
        "ideas-recent": (ready(), IDEAS, "#bi-recent"),
        "ideas-empty": (ready(loops=[], follow_ups=[], resurface=[], pages=[]), IDEAS, None),
        "study": (ready(), STUDY, None),
        "study-coming": (ready(), STUDY, "#st-coming"),
        "study-first-run": (ready(today=[], leeches=[], first_run=True), STUDY, None),
        "study-done": (ready(today=[], leeches=[], plan_cleared=True), STUDY, None),
        "study-chart": (ready(), STUDY, ".wk"),
        "study-numbers": (ready(), [*STUDY, click(".wk-nums summary"), wait(150)], ".wk"),
        "study-history": (ready(), STUDY, "#b-hist"),
    }
    for name, (home, pre, target) in states.items():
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
        out = run(tmp_path, url, steps, init=app(home))
        assert out["errors"] == [], (name, out["errors"])
    clean(out)
