# ruff: noqa: E501, F811
"""The dashboard Study page in the real browser: the source rules, the overview and the path page.
Part 1 of 2; the shared setup is in _web_dash_study_helpers.py."""

import re
from pathlib import Path

import pytest
from _web_dash_helpers import (  # noqa: F401  (a fixture)
    E,
    clean,
    run,
    url,
)
from _web_dash_study_helpers import (
    COPIED,
    H1,
    LEAD,
    NO_SCROLL,
    SKY,
    STUDY,
    TILES,
    app,
    at,
    civics,
    placement,
    political,
    study,
    text,
)
from _web_shell_helpers import click, until, wait
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


ROOT = Path(__file__).resolve().parents[1]


SRC = ROOT / "web" / "src" / "dash" / "study"


CARDS = "[...document.querySelectorAll('#view-study .st4-path')].map((c) => [c.querySelector('.st4-path-t').textContent, [...c.querySelectorAll('.st4-path-d > span')].map((s) => s.textContent), c.querySelector('a').getAttribute('href'), c.dataset.ended || null, (c.querySelector('.st4-steps') || {getAttribute: () => null}).getAttribute('aria-label')])"


# in the live app a "start a path" button opens the form (NewPath.tsx); its second button copies the prompt and closes
COPY_INSTEAD = [
    until("!!document.querySelector('.st4-np')"),
    click(".st4-np .st4-np-btns .k-btn:nth-child(2)"),
    until("!document.querySelector('.st4-np')"),
]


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


def test_the_review_dialog_stacks_with_the_other_dialogs_and_no_streak_is_drawn():
    css = (SRC / "study.css").read_text(encoding="utf-8")
    assert (
        "--z-dialog" in css and "--z-sheet" not in css
    )  # a dialog over the review must sort above it
    assert "streak" not in "".join(p.read_text(encoding="utf-8") for p in SRC.glob("*.ts*")).lower()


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
            E("h1px", "getComputedStyle(document.querySelector('#h-study')).fontSize"),
            E("lead", LEAD),
            E(
                "primary",
                "[...document.querySelectorAll('#view-study .k-btn[data-variant=primary]')].map((b) => b.textContent.trim())",
            ),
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
    assert v["h1px"] == "36px"  # one title size on every top-level page
    assert v["primary"] == ["Start review"]  # the one ember: Start explaining is a secondary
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
            "1 company · 4 concepts · 1 due now",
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
        v["sub"] == "Phase 2 sprint · No steps yet · Next: Acme online test in 3 days"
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
            E("back", "document.querySelector('.ks-back').textContent"),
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
        v["gauge"].startswith("50% solid|15|2 of 4 concepts solid") and "Start review" in v["gauge"]
    )
    assert v["where"] == [
        "Where you are Phase 2 sprint · No steps yet Steps come from your chats. Next test: Acme online test in 3 days, 50% ready Last studied yesterday · 1 due now Copy a prompt to add the steps"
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
    assert v["rows"] == [  # weakest first; each row ends with its "Not sure / Skip for now" control
        "Paging Not started Not sure / Skip for now",
        "Deadlocks Learning Due today Not sure / Skip for now",
        "Scheduling Solid Due 20 Dec Not sure / Skip for now",
    ]
    assert (
        v["week"]
        == ["This week on this path 77 min this week 10 25 18 7 12 5 Mon Tue Wed Thu Fri Sat Sun"]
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
            click(".ks-back"),
            until("!!document.querySelector('#view-study .st4-paths')"),
            E(
                "after",
                f"[location.hash, {H1}, document.querySelectorAll('#view-study .ks-back').length, document.activeElement.id]",
            ),
            {"op": "eval", "js": "location.hash = '#study/nope'; 1"},
            wait(200),
            E(
                "nope",
                f"[document.querySelectorAll('#view-study .st4-path').length, document.querySelectorAll('#view-study .ks-back').length, {H1}]",
            ),
            {"op": "eval", "js": "location.hash = '#study/%E0%A4%A'; 1"},  # a bad escape
            wait(200),
            E("bad", "document.querySelectorAll('#view-study .st4-path').length"),
        ],
        init=app(),
    )
    v = out["by"]
    assert "ks-back" not in v["overview_first"]  # the overview has no back link
    assert v["first"] == "ks-back|#study"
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
