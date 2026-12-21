# ruff: noqa: E501, F811
"""The dashboard's Study tab (web/src/dash/study), live (the page at /, under the app's CSP) and as a snapshot (a file under
the hash-only CSP), in a real headless Chrome or Edge driven by tests/shell_driver.cjs. The app's answers are stubbed in the page
(window.__stub), so nothing real runs. Skipped without node 22+ or a Chromium browser. The pure numbers (scenario order, ring and
bar values) are web/scripts/study.test.mjs; here: the page draws them, hostile text stays text, the snapshot calls nothing."""

import json
import os
import re
from pathlib import Path

import pytest
from a11y_harness import check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_dash import STUB, E, _now_iso, _snap, clean, home_data, run, serve, url  # noqa: F401  (url is a fixture)
from test_web_dash_home import APP
from test_web_shell import click, until, until_skip, wait
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src" / "dash" / "study"
TODAY = "2026-12-12"  # a Saturday: its week starts on Monday 7 Dec
HOSTILE = "<img src=x onerror=alert(1)> [[notes/limits]] <script>alert(2)</script>"
# a quiet sky, so the shots and the colours do not depend on the hour the test runs
SKY = "&sky=day"


def node(id, domain, r=None, due=None):
    return {
        "id": id,
        "kind": "concept",
        "title": id,
        "domain": domain,
        "r": r,
        "next_due": due,
        "state": "learning",
    }


def study(**over) -> dict:
    exam = {
        "id": "assess/os",
        "company": "Operating systems",
        "kind": "exam",
        "date": "2026-12-15",
        "days_left": 3,
        "outcome": "pending",
        "domains": ["Systems", "Networks"],
        "readiness": {
            "solid": 3,
            "total": 6,
            "share": 0.77,
            "before": 0.64,
            "forecast": None,
            "calibrating": None,
        },
    }
    mock = {
        "id": "assess/job",
        "company": "Acme",
        "kind": "interview",
        "date": "2026-12-21",
        "days_left": 9,
        "outcome": "pending",
        "domains": [],
        "readiness": {
            "solid": 0,
            "total": 0,
            "share": None,
            "before": None,
            "forecast": None,
            "calibrating": None,
        },
    }
    base = {
        "day": TODAY,
        "studies": True,
        "assessments": [exam, mock],
        "applications": [
            {
                "id": "apps/acme",
                "title": "Acme",
                "stage_word": "Interview",
                "why": None,
                "eligibility": None,
            }
        ],
        "today": [
            {
                "kind": "unchecked",
                "id": "c/paging",
                "title": "Paging",
                "state": "learning",
                "why": "Taught today, not yet checked",
            }
        ],
        "counts": {
            "solid": 3,
            "learning": 1,
            "needs_refresh": 0,
            "unverified": 0,
            "not_started": 4,
        },
        "graph": {
            "nodes": [
                {"id": "d/sys", "kind": "domain", "title": "Systems"},
                {"id": "d/net", "kind": "domain", "title": "Networks"},
                node("c/a", "d/sys", 0.9, "2026-12-20"),
                node("c/b", "d/sys", 0.5, "2026-12-12"),
                node("c/c", "d/sys"),
                node("c/d", "d/net", 0.8),
                node("c/e", "d/net", 0.6),
            ],
            "links": [],
        },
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
                "title": "Inode maths",
                "count": 1,
                "last_day": "2026-12-09",
                "status": "open",
            },
            {
                "id": "mistakes/m3",
                "title": "Closed one",
                "count": 1,
                "last_day": "2026-12-01",
                "status": "resolved",
            },
        ],
        "history": {
            "weeks": [],
            "assessments": [],
            "mistakes": {"opened": 2, "resolved": 1},
            "days": [
                {"day": f"2026-12-{d:02d}", "answers": a}
                for d, a in zip(range(7, 14), [4, 8, 6, 3, 5, 2, 0], strict=True)
            ],
        },
        "first_run": False,
        "plan_cleared": False,
        "leeches": [],
    }
    return home_data(**{**base, **over})


def app(home=None, extra="") -> list:
    return [STUB, serve(home if home is not None else study()) + APP + extra]


READY = "!document.querySelector('#view-study').hidden && !!document.querySelector('#view-study .st4-tile')"
STUDY = [{"op": "eval", "js": "location.hash = '#study'; 1"}, until(READY)]
CHIPS = "[...document.querySelectorAll('#view-study .st4-chiprow button')].map((b) => [b.textContent, b.getAttribute('aria-pressed'), b.getAttribute('aria-disabled')])"
TILES = "[...document.querySelectorAll('#view-study .st4 [data-k]')].map((e) => e.dataset.k)"


# ---- no browser: the source ----


def test_the_study_source_has_no_html_sink_no_fetch_and_no_old_paper_look():
    sinks = re.compile(
        r"dangerouslySetInnerHTML|innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\s*\(|new Function|console\."
    )
    files = list(SRC.glob("*.ts*")) + list(SRC.glob("*.css"))
    assert {p.name for p in files} >= {
        "Study.tsx",
        "Gauge.tsx",
        "model.ts",
        "scenario.ts",
        "study.css",
    }
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert (
            not sinks.search(text)
            and "fetch(" not in text
            and "XMLHttpRequest" not in text
            and 'style="' not in text
        ), p.name
        assert (
            "<a " not in text
            and "<img" not in text
            and "<Board" not in text
            and '"board' not in text
            and ".board" not in text
        ), p.name  # no link or image of note text; no paper Board


# ---- the page draws the numbers ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_page_opens_on_the_exam_with_the_gauge_topics_week_and_mistakes(tmp_path, url):
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            E("h1", "document.querySelector('#view-study h1').textContent"),
            E("lead", "document.querySelector('#view-study .ks-lead').textContent"),
            E("chips", CHIPS),
            E("tiles", TILES),
            E(
                "gauge",
                "document.querySelector('.st4-dial').getAttribute('aria-label') + '|' + document.querySelectorAll('.st4-tick[data-lit]').length",
            ),
            E("trend", "document.querySelector('.st4-trend').innerText"),
            E(
                "topics",
                "[...document.querySelectorAll('.st4-trow')].map((r) => r.innerText.replace(/\\s+/g, ' ').trim())",
            ),
            E(
                "hot",
                "[...document.querySelectorAll('.st4-trow .k-ring')].map((r) => !!r.dataset.hot)",
            ),
            E(
                "bars",
                "[...document.querySelectorAll('.st4-week .k-bars-row b')].map((b) => [b.style.height, !!b.dataset.lit])",
            ),
            E(
                "miss",
                "[...document.querySelectorAll('.st4-miss li')].map((r) => r.innerText.replace(/\\s+/g, ' ').trim())",
            ),
            E("dock", "document.querySelector('.ks-dock input').placeholder"),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["h1"] == "Operating systems" and v["lead"].startswith("In 3 days")
    assert v["chips"] == [
        ["Exam", "true", None],
        ["Interview", "false", None],
        ["Explain it back", "false", None],
    ]
    assert v["tiles"] == ["gauge", "topics", "week", "mistakes"]
    assert v["gauge"] == "77% ready|23"
    assert (
        "Up from 64% a week ago." in v["trend"]
        and "+13" in v["trend"]
        and "Copy review prompt" in v["trend"]
    )
    assert v["topics"] == ["Networks 70%", "Systems Needs you most Due today 47%"] and v["hot"] == [
        False,
        True,
    ]
    assert (
        v["bars"][5] == ["25%", True]
        and v["bars"][1] == ["100%", False]
        and sum(1 for b in v["bars"] if b[1]) == 1
        and len(v["bars"]) == 7
    )
    assert (
        [m.split(" ")[0] for m in v["miss"]] == ["Belady", "Inode"]
        and "missed twice" in v["miss"][0]
        and "missed once" in v["miss"][1]
    )
    assert v["dock"] == "Ask for a quiz, or explain a topic back"
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_chip_changes_what_comes_first_and_a_chip_without_data_says_why(tmp_path, url):
    quiet = study(assessments=[], applications=[], today=[])
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            click("#view-study .st4-chiprow button:nth-child(4)"),
            wait(150),
            E(
                "explain",
                f"[document.querySelector('#view-study h1').textContent, {TILES}, {CHIPS}]",
            ),
            click("#view-study .st4-chiprow button:nth-child(3)"),
            wait(150),
            E("interview", f"[document.querySelector('#view-study h1').textContent, {TILES}]"),
        ],
        init=app(),
    )
    v = out["by"]
    assert (
        v["explain"][0] == "Explain it back"
        and v["explain"][1][0] == "explain"
        and v["explain"][2][2][1] == "true"
    )
    assert v["interview"] == ["Acme", ["gauge", "apps", "mistakes", "week"]]
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            E("chips", CHIPS),
            click("#view-study .st4-chiprow button:nth-child(2)"),
            wait(150),
            E("why", "document.querySelector('#st4-why').textContent"),
            E("h1", "document.querySelector('#view-study h1').textContent"),
            E("gauge", "document.querySelector('.st4-dial').getAttribute('aria-label')"),
        ],
        init=app(quiet),
    )
    v = out["by"]
    assert [c[2] for c in v["chips"]] == ["true", "true", "true"] and all(
        c[1] == "false" for c in v["chips"]
    )
    assert (
        v["why"].startswith("No test with a date yet")
        and v["h1"] == "Study"
        and v["gauge"]
        == "3 of 8 solid"  # no test: the count of concepts solid out of all, not a small percent
    )
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_hostile_text_in_titles_domains_and_mistakes_renders_as_text(tmp_path, url):
    h = study(
        assessments=[{**study()["assessments"][0], "company": HOSTILE, "domains": [HOSTILE]}],
        graph={
            "nodes": [{"id": "d/x", "kind": "domain", "title": HOSTILE}, node("c/x", "d/x", 0.5)],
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
        today=[
            {
                "kind": "unchecked",
                "id": "c/x",
                "title": HOSTILE,
                "state": "learning",
                "why": HOSTILE,
            }
        ],
    )
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            E(
                "counts",
                "[document.querySelectorAll('#view-study img, #view-study script, #view-study a').length, document.querySelector('#view-study h1').textContent]",
            ),
            E("topic", "document.querySelector('.st4-name [data-user-content]').textContent"),
            E("miss", "document.querySelector('.st4-miss [data-user-content]').textContent"),
            click("#view-study .st4-chiprow button:nth-child(4)"),
            wait(150),
            E(
                "explain",
                "[document.querySelectorAll('#view-study img, #view-study script, #view-study a').length, document.querySelector('.st4-explain [data-user-content]').textContent]",
            ),
            E("fired", "window.__fired || null"),
        ],
        init=app(h, "window.alert = () => { window.__fired = true; };"),
    )
    v = out["by"]
    assert v["counts"] == [0, HOSTILE] and v["topic"] == HOSTILE and v["miss"] == HOSTILE
    assert v["explain"] == [0, HOSTILE] and v["fired"] is None
    clean(out)


@pytest.mark.perf  # a timing: run alone with -m perf (under load a headless Chrome is slow)
@pytest.mark.xdist_group("browser")
def test_a_chip_press_paints_within_the_200_ms_interaction_budget(tmp_path, url):
    watch = "window.__inp = 0; new PerformanceObserver((l) => { for (const e of l.getEntries()) window.__inp = Math.max(window.__inp, e.duration); }).observe({ type: 'event', durationThreshold: 16 }); 1"
    # a software-rendered headless Chrome rasters the first frames for up to a second (a hover that lands then waits for it, on
    # any page): the budget is for the press, so arm the watch once the frames are steady
    steady = "new Promise((r) => { let last = performance.now(), calm = 0; (function f(t) { calm = t - last > 50 ? 0 : calm + (t - last); last = t; calm >= 500 ? r(true) : requestAnimationFrame(f); })(last); })"
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            until_skip(steady, 10000),
            {"op": "eval", "js": watch},
            click("#view-study .st4-chiprow button:nth-child(4)"),
            wait(300),
            click("#view-study .st4-chiprow button:nth-child(2)"),
            wait(300),
            E("inp", "window.__inp"),
        ],
        init=app(),
    )
    assert out["by"]["inp"] < 200, out["by"]["inp"]


# ---- the snapshot ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_draws_the_page_with_zero_api_requests_and_no_dock(tmp_path):
    f = _snap(tmp_path, study(as_of=_now_iso(), day=TODAY), "study.html")
    out = run(
        tmp_path,
        f + "?sky=day",
        [
            until("!!document.querySelector('#view-home h1')"),
            *STUDY,
            E(
                "s",
                f"[{TILES}, document.querySelectorAll('.st4-tick[data-lit]').length, document.querySelectorAll('.ks-dock').length, document.querySelectorAll('.st4-week .k-bars-row b').length]",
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
        v["s"] == [["gauge", "topics", "week", "mistakes"], 23, 0, 7]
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


def _ready(name, sel):
    return f"(location.hash !== '#{name}' && (location.hash = '#{name}'), !document.querySelector('#view-{name}').hidden && !!document.querySelector({json.dumps(sel)}))"


R_STUDY = _ready("study", ".st4-tile")
CASES = [
    ("exam", {}, None),
    (
        "explain",
        {},
        "document.querySelector('#view-study .st4-chiprow button:nth-child(4)').click()",
    ),
    (
        "interview",
        {},
        "document.querySelector('#view-study .st4-chiprow button:nth-child(3)').click()",
    ),
    (
        "nothing-to-study",
        {"assessments": [], "applications": [], "today": [], "mistakes": []},
        None,
    ),
]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("name, over, setup", CASES, ids=[c[0] for c in CASES])
def test_the_page_passes_the_accessibility_harness(tmp_path, live, monkeypatch, name, over, setup):
    report = check_a11y(
        _serve(live, monkeypatch, study(**over)), tmp_path, ready_js=R_STUDY, setup=setup
    )
    assert report["problems"] == [], (name, report["problems"])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_passes_the_accessibility_harness(tmp_path):
    f = _snap(tmp_path, study(as_of=_now_iso(), day=TODAY), "a11y.html")
    report = check_a11y(f + "?sky=day", tmp_path, ready_js=R_STUDY)
    assert report["problems"] == [], report["problems"]


# ---- the screenshots (KEEPFOLD_SHOTS=<folder>): every sky at 1440x900, day and night at 390x844, the reduced-transparency and forced-colors passes ----

PASSES = {
    "dawn-1440": ("dawn", 1440, 900, []),
    "day-1440": ("day", 1440, 900, []),
    "dusk-1440": ("dusk", 1440, 900, []),
    "night-1440": ("night", 1440, 900, []),
    "day-390": ("day", 390, 844, []),
    "night-390": ("night", 390, 844, []),
    "reduced-transparency-1440": ("day", 1440, 900, [("prefers-reduced-transparency", "reduce")]),
    "forced-colors-1440": ("day", 1440, 900, [("forced-colors", "active")]),
    "reduced-motion-1440": ("day", 1440, 900, [("prefers-reduced-motion", "reduce")]),
}


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    for name, (sky, w, h, feats) in PASSES.items():
        for scenario, nth in (("exam", 2), ("explain", 4), ("interview", 3)):
            if scenario != "exam" and name not in ("day-1440", "night-390"):
                continue
            steps = [
                {"op": "media", "features": [{"name": n, "value": v} for n, v in feats]},
                {"op": "viewport", "w": w, "h": h},
                *STUDY,
                click(f"#view-study .st4-chiprow button:nth-child({nth})"),
                wait(500),
                {"op": "eval", "js": "window.scrollTo(0, 0); 1"},
                {"op": "shot", "path": str(d / f"study-{scenario}-{name}.png")},
            ]
            out = run(tmp_path, url + f"&sky={sky}", steps, init=app())
            assert out["errors"] == [], (name, out["errors"])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_live_delta_redraws_in_place_keeping_the_focused_chip(tmp_path, url):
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
                "window.__chip = document.querySelector('#view-study .st4-chiprow button:nth-child(3)'); window.__chip.focus(); 1",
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
                "[document.activeElement === window.__chip, window.__chip.isConnected, document.querySelectorAll('.st4-week .k-bars-row b').length]",
            ),
        ],
        init=app(),
    )
    assert out["by"]["same"] == [True, True, 7]
    clean(out)


# ---- your subjects: the plans going at once ----

SUBJECTS = [
    {
        "id": "history",
        "title": "History",
        "step": {"n": 1, "of": 6},
        "summary": None,
        "last_day": None,
        "started": TODAY,
        "due": 0,
    },
    {
        "id": "economics",
        "title": "Economics",
        "step": {"n": 2, "of": 5},
        "summary": None,
        "last_day": TODAY,
        "started": "2026-12-01",
        "due": 3,
    },
    {
        "id": "prep",
        "title": HOSTILE,
        "step": None,
        "summary": "Daily drills, then mocks.",
        "last_day": "2026-12-10",
        "started": "2026-11-20",
        "due": 0,
    },
    {
        "id": "bare",
        "title": "Bare plan",
        "step": None,
        "summary": None,
        "last_day": None,
        "started": "2026-12-05",
        "due": 0,
    },
]
CARDS = "[...document.querySelectorAll('#view-study .st4-subj')].map((c) => [c.querySelector('.st4-subj-t').textContent, (c.querySelector('.st4-subj-step') || {}).textContent || null, c.querySelector('.st4-subj-meta').textContent, !!c.querySelector('.k-ring')])"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_study_page_shows_every_plan_as_a_card_side_by_side_with_a_ring_only_when_it_has_modules(
    tmp_path, url
):
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            E("cards", CARDS),
            E("label", "document.querySelector('#st4-subj-h').textContent"),
            E(
                "row",
                "getComputedStyle(document.querySelector('.st4-subj-row')).gridTemplateColumns.split(' ').length",
            ),
            E(
                "tops",
                "new Set([...document.querySelectorAll('.st4-subj')].slice(0, 3).map((c) => Math.round(c.getBoundingClientRect().top))).size",
            ),
        ],
        init=app(study(subjects=SUBJECTS)),
    )
    v = out["by"]
    assert v["cards"] == [
        ["History", "Module 1 of 6", "Started today", True],
        ["Economics", "Module 2 of 5", "Studied today · 3 due", True],
        [
            HOSTILE,
            "Daily drills",
            "Last studied 10 Dec",
            False,
        ],  # no modules: the summary's first clause stands in, and no ring
        ["Bare plan", None, "Started 5 Dec", False],  # no modules and no summary: never "0 of 0"
    ]
    assert (
        v["label"] == "Your subjects, studied side by side" and v["tops"] == 1
    )  # the first three stand on one row
    assert out["errors"] == [] and out["csp"] == []
    one = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            E("label", "document.querySelector('#st4-subj-h').textContent"),
            E("n", "document.querySelectorAll('.st4-subj').length"),
        ],
        init=app(study(subjects=SUBJECTS[:1])),
    )
    assert one["by"]["label"] == "Your subject" and one["by"]["n"] == 1
    none = run(
        tmp_path,
        url + SKY,
        [*STUDY, E("n", "document.querySelectorAll('.st4-subjects').length")],
        init=app(study()),
    )
    assert none["by"]["n"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_on_a_phone_the_subject_cards_wrap_two_across_and_nothing_widens_the_page(tmp_path, url):
    long = [{**SUBJECTS[0], "title": "H" * 80}, *SUBJECTS[1:]]
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            E(
                "cols",
                "getComputedStyle(document.querySelector('.st4-subj-row')).gridTemplateColumns.split(' ').length",
            ),
            E("w", "document.documentElement.scrollWidth"),
        ],
        init=app(study(subjects=long)),
        width=390,
        height=844,
    )
    assert out["by"]["cols"] == 2 and out["by"]["w"] <= 390


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_applications_never_show_a_raw_slug_and_an_untested_study_page_counts_what_is_solid_and_an_empty_week_names_the_next_step(
    tmp_path, url
):
    apps = [
        {
            "id": "accenture-2026",
            "title": "accenture-2026",
            "stage_word": "Applied",
            "why": None,
            "eligibility": None,
        },
        {
            "id": "a2",
            "title": "IDFC First",
            "stage_word": "Interview",
            "why": None,
            "eligibility": None,
        },
    ]
    quiet = study(
        assessments=[],
        applications=apps,
        history={
            "weeks": [],
            "assessments": [],
            "mistakes": {"opened": 0, "resolved": 0},
            "days": [{"day": f"2026-12-{d:02d}", "answers": 0} for d in range(7, 14)],
        },
    )
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            E(
                "apps",
                "[...document.querySelectorAll('.st4-apps li .st4-mname')].map((s) => s.textContent)",
            ),
            E("gauge", "document.querySelector('.st4-dial').getAttribute('aria-label')"),
            E("big", "document.querySelector('.st4-num b').textContent"),
            E(
                "week",
                "[document.querySelector('.st4-week').textContent, document.querySelectorAll('.st4-week .k-bars-row').length]",
            ),
        ],
        init=app(quiet),
    )
    v = out["by"]
    assert v["apps"] == ["Accenture 2026", "IDFC First"]
    assert v["gauge"] == "3 of 8 solid" and v["big"] == "3 / 8"
    assert v["week"] == [
        "This weekNo answers yet this week. Start a review to put the first bar up.",
        0,
    ]  # one line, no empty axes


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_subject_cards_pass_the_accessibility_harness_day_and_night_contrast_included(
    tmp_path, live, monkeypatch
):
    report = check_a11y(
        _serve(live, monkeypatch, study(subjects=SUBJECTS)), tmp_path, ready_js=R_STUDY
    )
    assert report["problems"] == [], report["problems"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_applications_show_stage_pills_view_all_and_the_interview_chip_copies_a_mock_prompt(
    tmp_path, url
):
    apps = [
        {
            "id": f"a{i}",
            "title": f"Firm {i}",
            "stage": st,
            "stage_word": w,
            "why": None,
            "eligibility": None,
        }
        for i, (st, w) in enumerate(
            [("interview", "2 rounds"), ("oa", "OA"), ("applied", "Applied")]
            + [("applied", "Applied")] * 5
        )
    ]
    sub = [
        {**SUBJECTS[0], "step": None, "summary": "Unit drills (week 1, part"},
        SUBJECTS[1],
    ]
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            click("#view-study .st4-chiprow button:nth-child(3)"),
            E("for", "document.querySelector('.st4-for').textContent"),
            E("btn", "document.querySelector('.st4-start').innerText.replace(/\\s+/g, ' ')"),
            E("pills", "[...document.querySelectorAll('.st4-pill')].map((p) => p.dataset.stage)"),
            E("n", "document.querySelectorAll('.st4-alist li').length"),
            E("all", "document.querySelector('.st4-all').textContent"),
            E(
                "cols",
                "getComputedStyle(document.querySelector('.st4-subj-row')).gridTemplateColumns.split(' ').length",
            ),
            E(
                "steps",
                "[...document.querySelectorAll('.st4-subj-step')].map((e) => e.textContent)",
            ),
        ],
        init=app(study(applications=apps, subjects=sub)),
    )
    v = out["by"]
    assert v["for"] == "Studying for:"
    assert v["btn"] == "Copy mock prompt /keepfold mock · paste in Claude"
    assert v["pills"][:3] == ["interview", "oa", "applied"] and v["n"] == 6
    assert v["all"] == "View all 8" and v["cols"] == 2
    assert all("(" not in x for x in v["steps"] if x)
    clean(out)
