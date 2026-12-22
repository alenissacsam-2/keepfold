# ruff: noqa: E501, F811
"""The dashboard's Study tab (web/src/dash/study), organised by learning path: the overview (path cards and the tiles about the
learner) and a path's page (#study/<id>), live (the page at /, under the app's CSP) and as a snapshot (a file under the hash-only
CSP), in a real headless Chrome or Edge driven by tests/shell_driver.cjs. The app's answers are stubbed in the page
(window.__stub), so nothing real runs. Skipped without node 22+ or a Chromium browser. The pure numbers (counts, where you are,
companies) are web/scripts/study.test.mjs; here: the page draws them at desktop and phone widths, every action copies the exact
prompt, hostile text stays text, the snapshot calls nothing."""

import json
import os
import re
from pathlib import Path

import pytest
from a11y_harness import check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_dash import PAGES, STUB, E, _now_iso, _snap, clean, home_data, run, serve, url  # noqa: F401  (url is a fixture)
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
CARDS = "[...document.querySelectorAll('#view-study .st4-path')].map((c) => [c.querySelector('.st4-path-t').textContent, [...c.querySelectorAll('.st4-path-d > span')].map((s) => s.textContent), c.querySelector('a').getAttribute('href'), c.dataset.ended || null, (c.querySelector('.st4-steps') || {getAttribute: () => null}).getAttribute('aria-label')])"
COPIED = "window.__copied.slice()"
# in the live app a "start a path" button opens the form (NewPath.tsx); its second button copies the prompt and closes
COPY_INSTEAD = [
    until("!!document.querySelector('.st4-np')"),
    click(".st4-np .st4-np-btns .k-btn:nth-child(2)"),
    until("!document.querySelector('.st4-np')"),
]
NO_SCROLL = "document.documentElement.scrollWidth <= window.innerWidth"


def text(sel: str) -> str:
    return f"[...document.querySelectorAll({json.dumps(sel)})].map((e) => e.innerText.replace(/\\s+/g, ' ').trim())"


# ---- no browser: the source ----


def test_the_study_source_has_no_html_sink_no_fetch_no_note_link_and_no_old_scenario_chips():
    sinks = re.compile(
        r"dangerouslySetInnerHTML|innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\s*\(|new Function|console\."
    )
    files = list(SRC.glob("*.ts*")) + list(SRC.glob("*.css"))
    assert {p.name for p in files} >= {
        "Study.tsx",
        "PathCard.tsx",
        "PathDetail.tsx",
        "Tiles.tsx",
        "pathwords.ts",
        "paths.ts",
        "Gauge.tsx",
        "model.ts",
        "study.css",
    }
    assert "scenario.ts" not in {
        p.name for p in files
    }  # the chosen path is the address (route.ts), not a store of chips
    for p in files:
        src = p.read_text(encoding="utf-8")
        assert (
            not sinks.search(src)
            and "fetch(" not in src
            and "XMLHttpRequest" not in src
            and 'style="' not in src
        ), p.name
        assert (
            "<img" not in src
            and "<Board" not in src
            and '"board' not in src
            and ".board" not in src
        ), p.name  # no image of note text; no paper Board
        assert "st4-chiprow" not in src and "Studying for" not in src, p.name
        # the only links are the back link and the path cards, and each goes to #study: never an address from note text
        for tag in re.findall(r"<a\s[^>]*>", src):
            assert 'href="#study"' in tag or "href={pathHref(p.id)}" in tag, (p.name, tag)


# ---- the overview ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_overview_lists_the_paths_as_links_active_first_and_dims_the_finished_one(
    tmp_path, url
):
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            E("h1", H1),
            E("lead", LEAD),
            E("cards", CARDS),
            E(
                "rings",
                "[...document.querySelectorAll('#view-study .st4-path .k-ring')].map((r) => r.getAttribute('aria-label'))",
            ),
            E(
                "list",
                "[document.querySelector('#view-study .st4-path-list').tagName, document.querySelectorAll('#view-study .st4-path-list > li > a').length]",
            ),
            E("tiles", TILES),
            E(
                "chips",
                "document.querySelectorAll('#view-study .st4-chiprow, #view-study .st4-subjects').length",
            ),
            E("dock", "document.querySelector('.ks-dock input').placeholder"),
            E(
                "two",
                "[...document.querySelectorAll('#view-study .st4-path')].slice(0, 3).map((c) => Math.round(c.getBoundingClientRect().top))",
            ),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["h1"] == "Study" and v["lead"] == "5 paths. Next test in 3 days."
    assert [c[0] for c in v["cards"]] == [
        "Placement prep",
        "Civics syllabus",
        "Coursework",
        "Political mind master syllabus",
        "Old sprint",
    ]  # going ones by last study day then title, the finished one last
    assert v["cards"][0] == [
        "Placement prep",
        [
            "Phase 2 sprint · No steps yet",
            "Next: Acme online test in 3 days",
            "1 company · 4 concepts · 1 due today",
            "3-day streak",
        ],
        "#study/placement",
        None,
        "21 of 177 steps ticked",
    ]
    assert (
        v["cards"][1][1] == ["Week 3", "Last studied 10 Dec", "2 concepts"]
        and v["cards"][1][4] == "3 of 12 steps ticked"
    )
    assert (
        v["cards"][2][1] == ["Next: End-sem exam in 9 days", "1 concept"]
        and v["cards"][2][4] is None
    )  # no phases: no where line, no steps bar
    assert v["cards"][3][1] == ["No steps yet", "Not studied yet", "No concepts yet"]
    assert (
        v["cards"][4][1] == ["Finished 14 Nov", "Last studied 14 Nov", "No concepts yet"]
        and v["cards"][4][3] == "true"
    )
    assert [c[3] for c in v["cards"][:4]] == [None] * 4
    assert v["rings"][0] == "50% solid" and v["list"] == ["UL", 5]
    assert v["tiles"] == ["explain", "mistakes", "week"] and v["chips"] == 0
    assert v["dock"] == "Ask for a quiz, or explain a topic back"
    assert len(set(v["two"])) == 1  # the first three stand on one row at 1280
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_overview_tiles_about_the_learner_keep_their_numbers_and_copy_their_prompts(
    tmp_path, url
):
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            E("miss", text("#view-study .st4-miss li")),
            E(
                "bars",
                "[...document.querySelectorAll('.st4-week .k-bars-row b')].map((b) => [b.style.height, !!b.dataset.lit])",
            ),
            E("explain", text("#view-study .st4-explain li")),
            click("#view-study .st4-miss li button.k-btn"),
            click("#view-study .st4-explain li button.k-btn"),
            click("#view-study .st4-explain > .k-btn"),
            click(
                "#view-study .st4-new"
            ),  # live: the form opens; its other button copies the prompt
            *COPY_INSTEAD,
            E("copied", COPIED),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["miss"] == ["Belady anomaly missed twice Retry"] and v["explain"] == [
        "Paging Taught, not yet checked Explain"
    ]
    assert v["bars"][5] == ["25%", True] and v["bars"][1] == ["100%", False] and len(v["bars"]) == 7
    assert v["copied"] == [
        "/keepfold learn mistakes/m1",
        "/keepfold learn c/paging",
        "/keepfold learn",
        "/keepfold plan",
    ]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_with_no_path_the_page_says_so_and_three_buttons_copy_the_three_ways_to_start(
    tmp_path, url
):
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            E("lead", LEAD),
            E("btns", text("#view-study .st4-none-yet .k-btn")),
            E(
                "start",
                "document.querySelectorAll('#view-study .st4-new, #view-study .st4-path').length",
            ),
            click("#view-study .st4-none-yet .k-btn:nth-child(1)"),
            *COPY_INSTEAD,
            click("#view-study .st4-none-yet .k-btn:nth-child(2)"),
            *COPY_INSTEAD,
            click("#view-study .st4-none-yet .k-btn:nth-child(3)"),
            *COPY_INSTEAD,
            E("copied", COPIED),
        ],
        init=app(study(paths=[])),
    )
    v = out["by"]
    assert v["lead"] == "No learning path yet." and v["start"] == 0
    assert v["btns"] == ["Start placement prep", "Follow a syllabus", "Learn something new"]
    assert v["copied"] == ["/keepfold plan placement", "/keepfold plan syllabus", "/keepfold plan"]
    clean(out)
    # an older dashboard sends no `paths` at all: the same empty page
    old = {k: v for k, v in study().items() if k != "paths"}
    out = run(tmp_path, url + SKY, [*STUDY, E("lead", LEAD)], init=app(old))
    assert out["by"]["lead"] == "No learning path yet."


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_on_a_phone_the_paths_are_full_width_rows_with_a_chevron_and_the_learner_tiles_fold(
    tmp_path, url
):
    long = [{**political(), "title": "H" * 80}, placement(), civics()]
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            E(
                "cols",
                "getComputedStyle(document.querySelector('.st4-path-list')).gridTemplateColumns.split(' ').length",
            ),
            E(
                "rows",
                "[...document.querySelectorAll('.st4-path')].map((c) => Math.round(c.getBoundingClientRect().width))",
            ),
            E(
                "chev",
                "[...document.querySelectorAll('.st4-path')].map((c) => getComputedStyle(c.querySelector('.st4-path-chev')).display)",
            ),
            E(
                "hidden",
                "[getComputedStyle(document.querySelector('.st4-path-m')).display, document.querySelectorAll('.st4-steps').length && getComputedStyle(document.querySelector('.st4-steps')).display]",
            ),
            E(
                "sub",
                "[...document.querySelector('.st4-path-d').children].filter((s) => getComputedStyle(s).display !== 'none').map((s, i) => (i ? getComputedStyle(s, '::before').content.slice(1, -1) : '') + s.textContent).join('')",
            ),
            E(
                "folds",
                "[...document.querySelectorAll('#view-study details.st4-fold')].map((d) => [d.querySelector('summary').textContent, d.open])",
            ),
            E("noscroll", NO_SCROLL),
            click("#view-study details.st4-fold summary"),
            E(
                "open",
                "[...document.querySelectorAll('#view-study details.st4-fold')].map((d) => d.open)",
            ),
            E(
                "tile",
                "!!document.querySelector('#view-study details.st4-fold[open] .st4-explain li') && getComputedStyle(document.querySelector('#view-study details.st4-fold .st4-lab')).display",
            ),
            E("new", "document.querySelector('.st4-new').getBoundingClientRect().width > 300"),
        ],
        init=app(study(paths=long)),
        width=390,
        height=844,
    )
    v = out["by"]
    assert v["cols"] == 1 and len(set(v["rows"])) == 1 and v["rows"][0] > 330
    assert v["chev"] == ["block"] * 3 and v["hidden"] == ["none", "none"]
    assert (
        v["sub"]
        == "Phase 2 sprint · No steps yet · Next: Acme online test in 3 days · 3-day streak"
    )  # where and next on one line, the counts left to the page
    assert v["folds"] == [
        ["To explain back (1)", False],
        ["Mistakes to retry (1)", False],
        ["This week", False],
    ]
    assert (
        v["open"] == [True, False, False]
        and v["tile"] == "none"
        and v["noscroll"] is True
        and v["new"] is True
    )
    clean(out)


# ---- a path's page ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_card_opens_the_path_page_with_its_gauge_where_phases_companies_and_concepts(
    tmp_path, url
):
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            click("#view-study .st4-path:first-child a"),
            until("!!document.querySelector('#view-study .st4-d')"),
            E("hash", "location.hash"),
            E("h1", H1),
            E("lead", LEAD),
            E(
                "focus",
                "[document.activeElement.id, getComputedStyle(document.activeElement).outlineStyle]",
            ),
            E(
                "gauge",
                "document.querySelector('.st4-dial').getAttribute('aria-label') + '|' + document.querySelectorAll('.st4-tick[data-lit]').length + '|' + document.querySelector('.st4-trend').innerText.replace(/\\s+/g, ' ')",
            ),
            E("where", text("#view-study .st4-where")),
            E("phases", text("#view-study .st4-phases li")),
            E("comp", text("#view-study .st4-cgroup li")),
            E(
                "pill",
                "[...document.querySelectorAll('#view-study .st4-comp .st4-pill')].map((p) => [p.textContent, p.dataset.stage])",
            ),
            E(
                "past",
                "[document.querySelector('.st4-past summary').textContent, document.querySelector('.st4-past').open]",
            ),
            E("groups", text("#view-study .st4-group > summary")),
            E(
                "stack",
                "[...document.querySelectorAll('#view-study .st4-stack')].map((s) => s.getAttribute('aria-label'))",
            ),
            E("rows", text("#view-study .st4-group[open] li")),
            E("week", text("#view-study .st4-week")),
            E("back", "document.querySelector('.st4-back').textContent"),
            E(
                "sections",
                "[...document.querySelectorAll('#view-study .st4-d [data-k]')].map((e) => e.dataset.k)",
            ),
        ],
        init=app(),
    )
    v = out["by"]
    assert (
        v["hash"] == "#study/placement"
        and v["h1"] == "Placement prep"
        and v["lead"] == "Phase 2 sprint. 15 days to its deadline."
    )
    assert v["focus"] == [
        "h-study",
        "none",
    ]  # a new page: focus on its heading, with no box round it
    assert (
        v["gauge"].startswith("50% solid|15|2 of 4 concepts solid")
        and "Copy review prompt" in v["gauge"]
    )
    assert v["where"] == [
        "Where you are Phase 2 sprint · No steps yet Steps come from your chats. Next test: Acme online test in 3 days, 50% ready Last studied yesterday · 1 due today Copy a prompt to add the steps"
    ]
    assert (
        v["phases"]
        == [
            "1 Phase 1 sprint Ended 10 Nov · 21 of 177 steps ticked",  # an ended phase: one line, its end first
            "2 Phase 2 sprint No steps yet Now",
        ]
    )
    assert v["comp"] == [
        "Acme OA 1 concept OA in 3 days · Interview: Waiting for result "
        "Asked: Heaps Last note: Asked <b>heaps</b> Acme online test in 3 days Copy mock prompt"
    ]  # the note is text, never markup
    assert v["pill"] == [["OA", "oa"], ["Rejected", "rejected"]] and v["past"] == [
        "Done 1",
        False,
    ]
    assert v["groups"] == ["Systems 1 of 3 solid", "Networks 1 of 1 solid"]
    assert v["stack"][0] == "1 solid, 1 learning, 1 not started"
    assert v["rows"] == [
        "Paging Not started",
        "Deadlocks Learning Due today",
        "Scheduling Solid Due 20 Dec",
    ]  # weakest first
    assert (
        v["week"]
        == ["This week on this path 77 min this week 3-day streak Mon Tue Wed Thu Fri Sat Sun"]
        and v["back"] == "Study"
    )
    assert v["sections"] == ["gauge", "where", "phases", "companies", "concepts", "week"]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_back_link_is_the_first_focus_stop_and_leads_home_and_an_unknown_path_shows_the_overview(
    tmp_path, url
):
    first = "(() => { const f = [...document.querySelectorAll('#view-study a[href], #view-study button, #view-study input, #view-study summary, #view-study [tabindex=\"0\"]')].filter((e) => e.getClientRects().length); return f[0].className + '|' + f[0].getAttribute('href'); })()"
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            E("overview_first", first),
            *at("civics"),
            E("first", first),
            click(".st4-back"),
            until("!!document.querySelector('#view-study .st4-paths')"),
            E(
                "after",
                f"[location.hash, {H1}, document.querySelectorAll('#view-study .st4-back').length, document.activeElement.id]",
            ),
            {"op": "eval", "js": "location.hash = '#study/nope'; 1"},
            wait(200),
            E(
                "nope",
                f"[document.querySelectorAll('#view-study .st4-path').length, document.querySelectorAll('#view-study .st4-back').length, {H1}]",
            ),
            {"op": "eval", "js": "location.hash = '#study/%E0%A4%A'; 1"},  # a bad escape
            wait(200),
            E("bad", "document.querySelectorAll('#view-study .st4-path').length"),
        ],
        init=app(),
    )
    v = out["by"]
    assert "st4-back" not in v["overview_first"]  # the overview has no back link
    assert v["first"] == "st4-back t-raw|#study"
    assert v["after"] == ["#study", "Study", 0, "h-study"]
    assert v["nope"] == [5, 0, "Study"] and v["bad"] == 5
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_plan_path_has_no_companies_shows_its_next_step_and_a_path_with_no_steps_copies_a_prompt_to_add_them(
    tmp_path, url
):
    out = run(
        tmp_path,
        url + SKY,
        [
            *at("civics"),
            E("h1", H1),
            E("lead", LEAD),
            E(
                "sections",
                "[...document.querySelectorAll('#view-study .st4-d [data-k]')].map((e) => e.dataset.k)",
            ),
            E("where", text("#view-study .st4-where")),
            E("phases", text("#view-study .st4-phases li")),
            E("add", "document.querySelectorAll('#view-study .st4-add').length"),
            *at("political-mind"),
            E("empty", text("#view-study .st4-where")),
            E("empty_gauge", text("#view-study .st4-empty")),
            click("#view-study .st4-add"),
            *at("old-sprint"),
            E(
                "done",
                f"[{H1}, {LEAD}, {text('#view-study .st4-where')}, document.querySelectorAll('#view-study .st4-add').length]",
            ),
            E("copied", COPIED),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["h1"] == "Civics syllabus" and v["lead"] == "2 concepts."
    assert v["sections"] == [
        "gauge",
        "where",
        "phases",
        "concepts",
    ]  # a plan has no companies, and this one has no answers to draw a week from
    assert (
        v["where"]
        == ["Where you are Week 3 Next step: Read chapter 4 · 8 more steps Last studied 10 Dec"]
        and v["add"] == 0
    )
    assert v["phases"] == ["1 Civics syllabus Week 3 · 3 of 12 steps ticked Now"]
    assert v["empty"] == [
        "Where you are No steps yet Steps come from your chats. Not studied yet Copy a prompt to add the steps"
    ]
    assert v["empty_gauge"][0].startswith("Concepts No concepts yet.")
    assert (
        v["done"][0] == "Old sprint" and v["done"][1] == "Finished 14 Nov." and v["done"][3] == 0
    )  # a finished path offers no add-steps prompt
    assert v["copied"] == ["/keepfold plan political-mind"]
    clean(out)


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
        "Where you are No sprint yet Next test: Acme online test in 3 days, 50% ready Last studied yesterday · 1 due today"
    ]
    assert (
        v["lead"] == "1 company · 4 concepts · 1 due today."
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
        "Paging Not started",
        "Deadlocks Learning Due today",
    ]  # not solid, weakest first
    assert v["due"] == ["Deadlocks Learning Due today"]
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
    inert = "[document.querySelectorAll('#view-study img, #view-study script, #view-study iframe').length, [...document.querySelectorAll('#view-study a')].filter((a) => !a.getAttribute('href').startsWith('#study')).length]"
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
            click(".st4-back"),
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
        ]
        out = run(tmp_path, url + SKY, steps, init=app())
        assert out["errors"] == [], (name, out["errors"])
