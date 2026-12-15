# ruff: noqa: E501, F811
"""W3d-you: R9 About you (web/src/screens/about.tsx) and R10 Business (web/src/screens/business.tsx) in the React build, in a real
headless Chrome or Edge under the app's CSP. Ports INVENTORY R9's old test (test_app_js.py :3551, now with aria-checked on the edition
chips and btn-primary for the old `btn lit`) and R10's (:760, the rail shows Business only for the business edition). test_edition.py and
test_home_picks.py cover the routes and stay as they are. Same driver and helpers as test_web_browse.py; skipped without node 22+ or a
Chromium browser."""

import json
import os
import re
from pathlib import Path

import pytest
from a11y_harness import check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_browse import POSTS, clean, press, run, typ, wt
from test_web_shell import (  # noqa: F401  (url and live are fixtures)
    READY,
    STUB,
    TOASTS,
    click,
    ev,
    key,
    live,
    run_page,
    until,
    url,
    wait,
)
from test_web_status import REC, stub

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src"
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3dyou-shots"))

HOSTILE = "<img src=x onerror=alert(1)> [[secret-page]] ![x](http://e.x/a.png) [l](http://e.x)"
ABOUT = {
    "picks": ["student"],
    "edition": "student",
    "goals": [
        {"id": "g1", "text": "Clear the GATE exam by Feb 2027"},
        {"id": "g2", "text": HOSTILE},
    ],
    "max_chars": 200,
    "playbooks": [
        {"id": "p1", "title": "One", "summary": "First summary.", "ticked": True},
        {"id": "p2", "title": HOSTILE, "summary": "Second <b>summary</b>.", "ticked": False},
    ],
}
NO_GOALS = {**ABOUT, "goals": []}
BIZ = {"edition": "business", "installed": True, "join": False, "choice": None, "root": "D:\\Team"}

READY_A = "!!document.querySelector('#s-about [data-state=ready]')"
READY_B = "!!document.querySelector('#s-business [data-state=ready]')"
BOARDS = "[...document.querySelectorAll('main h2')].map((h) => h.textContent)"
RAIL = "[...document.querySelectorAll('.rail a')].map((a) => a.textContent.trim())"


# the buttons the page draws as the board's primary: the old `btn lit`
def chip(text: str) -> dict:
    """Click an edition chip (a radio) by its words."""
    return run(
        f"[...document.querySelectorAll('#about-edition [role=radio]')].find((x) => x.textContent === {json.dumps(text)}).click(); 0"
    )


LIT = "[...document.querySelectorAll('#s-about .btn-primary')].map((b) => b.textContent)"


def setup(about=None, **routes) -> list[str]:
    init = [
        STUB,
        stub("/api/about", about if about is not None else ABOUT),
        stub("/api/business", BIZ),
        stub("/api/job", {"job": None}),
        stub("/api/playbooks/copy", {"ok": True}),
        stub("/api/about/edition", {"edition": "personal"}),
        stub("/api/about/picks", {"picks": ["student", "learning"]}),
    ]
    init += [stub(k, r) for k, r in routes.items()]
    return init + [REC]


def page(tmp_path, url, init, steps, section="about", **cfg) -> dict:
    out = run_page(
        tmp_path,
        url + "#" + section,
        [READY, until(READY_A if section == "about" else READY_B, 8000), *steps],
        init=init,
        limit=150,
        **cfg,
    )
    out["v"] = out["vals"][2:]
    return out


# ---- R9: the saves are quiet until their board has edits (test_app_js :3551) ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_about_you_saves_are_quiet_until_their_board_has_edits(tmp_path, url):
    """Each board's Save is quiet on load; an edit on one board makes only that board's button primary; undoing it or saving makes it quiet.
    The edition chips are a radio group (aria-checked, not aria-pressed)."""
    about = {
        **ABOUT,
        "goals": [],
        "playbooks": ABOUT["playbooks"][:1]
        + [{"id": "p2", "title": "Two", "summary": "s", "ticked": False}],
    }
    out = page(
        tmp_path,
        url,
        setup(about),
        [
            ev(BOARDS),
            ev(
                "[...document.querySelectorAll('#s-about .board-band button, #s-about .srow-acts button')].map((b) => [b.textContent, b.className.replace(/ ?abt-save/, '')])"
            ),
            ev(LIT),
            click("#about-pick-learning"),
            ev(LIT),
            click("#about-pick-learning"),
            ev(LIT),
            ev(
                "[...document.querySelectorAll('#about-edition [role=radio]')].map((r) => [r.textContent, r.getAttribute('aria-checked'), r.hasAttribute('aria-pressed')])"
            ),
            chip("My own life and work"),
            ev(LIT),
            ev("document.querySelector('#about-ed-what').textContent"),
            chip("Studying"),
            ev(LIT),
            typ("#about-goal-new", "Pass OS"),
            ev(LIT),
            typ("#about-goal-new", " "),
            ev(LIT),
            run("document.querySelectorAll('#about-playbooks [role=checkbox]')[1].click(); 0"),
            ev(LIT),
            press("#about-playbooks", "Copy ticked playbooks"),
            wt("(" + TOASTS + ").includes('Copied 2 playbooks.')") | {"skip": True},
            wait(300),
            ev(LIT),
            ev(POSTS),
        ],
    )
    clean(out)
    (
        boards,
        buttons,
        load,
        pick,
        unpick,
        radios,
        edition,
        what,
        back,
        goal,
        blank,
        tick,
        after,
        posts,
    ) = out["v"]
    assert boards == [
        "What you use Keepfold for",
        "What brings you here",
        "Your goals",
        "Starter playbooks",
    ]
    assert buttons == [
        ["Save", "btn btn-quiet"],
        ["Save picks", "btn btn-quiet"],
        ["Add goal", "btn btn-secondary"],
        ["Copy ticked playbooks", "btn btn-secondary"],
    ]
    assert load == [] and pick == ["Save picks"] and unpick == []
    assert radios == [
        ["Studying", "true", False],
        ["My own life and work", "false", False],
        ["My team or company", "false", False],
    ]
    assert edition == ["Save"] and what.startswith("One memory for every AI app")
    assert back == [] and goal == ["Add goal"] and blank == []
    assert tick == ["Copy ticked playbooks"]
    assert (
        after == []
        and [p[0] for p in posts] == ["/api/playbooks/copy"] * 2
        and [p[1] for p in posts] == [{"id": "p1"}, {"id": "p2"}]
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_saving_a_new_edition_shows_and_hides_the_rail_business_item(tmp_path, url):
    """Saving Business shows the rail item, saving Personal hides it (setEdition); the toast is today's; the post is today's."""
    out = page(
        tmp_path,
        url,
        setup(
            about=ABOUT,
            **{
                "/api/about/edition": {"edition": "business"},
                "/api/business": biz(edition="student"),
            },
        ),
        [
            ev(RAIL),
            chip("My team or company"),
            click("#about-edition .board-band button"),
            wt("(" + TOASTS + ").includes('Saved. Home changes the next time you open it.')"),
            wait(500),
            ev(RAIL),
            ev(POSTS),
            ev(LIT),
            run("window.__stub['/api/about/edition'] = {edition: 'student'}; 0"),
            chip("Studying"),
            click("#about-edition .board-band button"),
            wait(500),
            ev(RAIL),
        ],
    )
    clean(out)
    before, after, posts, lit, hidden = out["v"]
    assert "Business" not in before and "Business" in after and "Business" not in hidden
    assert posts == [["/api/about/edition", {"edition": "business"}]] and lit == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_picks_save_and_the_goals_edit_retire_and_add(tmp_path, url):
    """Save picks posts the picks and quiets; Edit swaps the goal for #about-goal-edit with focus in it; Save posts revise and focus returns
    to that goal's Edit; Cancel does the same; Retire posts retire; Add goal posts add, Enter adds, an Enter while composing does not."""
    new = {"goals": [{"id": "g1", "text": "Clear it"}, {"id": "g2", "text": "b"}]}
    out = page(
        tmp_path,
        url,
        setup(ABOUT, **{"/api/about/goal": new}),
        [
            click("#about-pick-learning"),
            press("#about-picks", "Save picks"),
            wt("(" + TOASTS + ").includes('Saved.')"),
            wait(300),
            ev(LIT),
            press("#about-goals", "Edit"),
            wt("!!document.querySelector('#about-goal-edit')"),
            ev(
                "[document.activeElement.id, document.querySelector('#about-goal-edit').value, document.querySelector('#about-goal-edit').maxLength]"
            ),
            typ("#about-goal-edit", "Clear it"),
            press("#about-goals", "Save"),
            wt("!document.querySelector('#about-goal-edit')"),
            wait(300),
            ev(
                "[document.activeElement.textContent, document.activeElement.closest('.srow').textContent]"
            ),
            press("#about-goals", "Edit"),
            wt("!!document.querySelector('#about-goal-edit')"),
            press("#about-goals", "Cancel"),
            wt("!document.querySelector('#about-goal-edit')"),
            wait(300),
            ev("document.activeElement.textContent"),
            press("#about-goals", "Retire"),
            wt("(" + TOASTS + ").includes('Goal retired.')"),
            run(
                "window.__stub['/api/about/goal'] = {goals: [{id: 'g1', text: 'Clear it'}, {id: 'g2', text: 'b'}, {id: 'g3', text: 'New'}]}; 0"
            ),
            typ("#about-goal-new", "New"),
            key("Enter", "Enter", 13),
            wt("(" + TOASTS + ").includes('Goal added.')"),
            wait(300),
            ev("document.querySelector('#about-goal-new').value"),
            run("window.__n = window.__posts.length; 0"),
            typ("#about-goal-new", "Composing"),
            run(
                "document.querySelector('#about-goal-new').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', isComposing: true, bubbles: true, cancelable: true})); 0"
            ),
            wait(300),
            ev("window.__posts.length === window.__n"),
            ev(POSTS),
        ],
    )
    clean(out)
    lit, edit, focus_save, focus_cancel, field, composing, posts = [
        out["v"][i] for i in (0, 1, 2, 3, 4, 5, 6)
    ]
    assert lit == []
    assert edit == ["about-goal-edit", "Clear the GATE exam by Feb 2027", 200]
    assert focus_save[0] == "Edit" and "Clear it" in focus_save[1] and focus_cancel == "Edit"
    assert field == "" and composing is True
    assert [p[0] for p in posts[:1]] == ["/api/about/picks"] and posts[0][1] == {
        "picks": ["student", "learning"]
    }
    assert ["/api/about/goal", {"op": "revise", "id": "g1", "text": "Clear it"}] in posts
    assert ["/api/about/goal", {"op": "retire", "id": "g1"}] in posts and [
        "/api/about/goal",
        {"op": "add", "text": "New"},
    ] in posts


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_goals_and_note_text_is_only_text(tmp_path, url):
    """'No goals yet.' in ink-soft; goal text and playbook titles and summaries are set as text: no element, link or image comes out of them."""
    out = page(
        tmp_path,
        url,
        setup(NO_GOALS),
        [ev("document.querySelector('#about-goals').textContent.includes('No goals yet.')")],
    )
    clean(out)
    assert out["v"][0] is True
    out = page(
        tmp_path,
        url,
        setup(ABOUT),
        [
            ev(
                "[document.querySelectorAll('#s-about img, #s-about a, #s-about .srow b b, #s-about .srow-detail b').length, document.querySelector('#about-goals').textContent.includes('<img src=x onerror=alert(1)>')]"
            ),
            ev(
                "[...document.querySelectorAll('#about-playbooks .srow')].map((r) => [r.querySelector('.srow-label b').textContent, r.querySelector('.srow-detail').textContent])"
            ),
        ],
    )
    clean(out)
    assert out["v"][0] == [0, True]
    assert out["v"][1] == [["One", "First summary."], [HOSTILE, "Second <b>summary</b>."]]


# ---- R10: the Business screen ----


def biz(**kw) -> dict:
    return {**BIZ, **kw}


NOT_INSTALLED = biz(installed=False)
JOIN = biz(join=True)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_business_not_installed_disables_the_buttons_with_the_first_row_as_their_reason(
    tmp_path, url
):
    out = page(
        tmp_path,
        url,
        setup(**{"/api/business": NOT_INSTALLED}),
        [
            ev("[...document.querySelectorAll('#biz-team .srow-label')].map((l) => l.textContent)"),
            ev(
                "[...document.querySelectorAll('#biz-team .btn')].map((b) => [b.textContent, b.disabled, b.getAttribute('aria-describedby')])"
            ),
            ev(
                "document.querySelector('#biz-need .state svg') !== null && document.querySelector('#biz-need .state svg circle:nth-of-type(2)') === null"
            ),
            ev("document.getElementById('biz-need-d').textContent"),
            ev("document.querySelector('#biz-url')"),
        ],
        section="business",
    )
    clean(out)
    labels, buttons, half, reason, fields = out["v"]
    assert labels == [
        "The team server is a separate package",
        "Run the team server on this computer",
        "Join a team",
        "Just me for now",
    ]
    assert buttons == [
        ["Set up the team server", True, "biz-need-d"],
        ["Join", True, "biz-need-d"],
        ["Just me for now", False, None],
    ]
    assert (
        half is True
        and reason.startswith("The business package (keepfold-business) is not on this computer.")
        and fields is None
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_business_join_is_coming_in_this_release_until_d_join(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(),
        [
            ev(
                "[document.querySelector('#biz-join .srow-detail').textContent, document.querySelectorAll('#biz-join button').length, document.querySelector('#biz-url')]"
            ),
            ev(BOARDS),
        ],
        section="business",
    )
    clean(out)
    assert out["v"][0] == ["Coming in this release.", 0, None] and out["v"][1] == ["Your team"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_join_fields_keep_their_values_across_a_redraw_and_join_posts_them(tmp_path, url):
    """Three labelled fields (the fingerprint in code text) with no Enter handler; the values survive leaving and coming back (BIZ)."""
    out = page(
        tmp_path,
        url,
        setup(**{"/api/business": JOIN, "/api/business/join": {"job": True}}),
        [
            ev(
                "[...document.querySelectorAll('#biz-team .biz-fields label')].map((l) => [l.htmlFor, l.textContent])"
            ),
            ev(
                "getComputedStyle(document.querySelector('#biz-fingerprint')).fontFamily.toLowerCase().includes('mono') || getComputedStyle(document.querySelector('#biz-fingerprint')).fontFamily.toLowerCase().includes('consolas')"
            ),
            typ("#biz-url", "team.example.com:8443"),
            typ("#biz-code", "abcd-1234"),
            typ("#biz-fingerprint", "AA:BB:CC"),
            key("Enter", "Enter", 13),
            wait(200),
            ev("window.__posts.length"),
            run("location.hash = '#about'; 0"),
            wt("!!document.querySelector('#about-picks')"),
            run("location.hash = '#business'; 0"),
            wt("!!document.querySelector('#biz-url')"),
            ev(
                "['#biz-url', '#biz-code', '#biz-fingerprint'].map((s) => document.querySelector(s).value)"
            ),
            press("#biz-join", "Join"),
            wt("window.__posts.some((p) => p[0] === '/api/business/join')"),
            ev(POSTS),
        ],
        section="business",
    )
    clean(out)
    labels, mono, enter_posts, values, posts = out["v"]
    assert labels == [
        ["biz-url", "Team address"],
        ["biz-code", "Code"],
        ["biz-fingerprint", "Fingerprint"],
    ]
    assert mono is True and enter_posts == 0
    assert values == ["team.example.com:8443", "abcd-1234", "AA:BB:CC"]
    assert posts == [
        [
            "/api/business/join",
            {"url": "team.example.com:8443", "code": "abcd-1234", "fingerprint": "AA:BB:CC"},
        ]
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_server_confirms_first_and_solo_posts_toasts_and_reloads(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(**{"/api/business/server": {"job": True}, "/api/business/solo": {"choice": "solo"}}),
        [
            press("#biz-server", "Set up the team server"),
            wt("!!document.querySelector('.dialog')"),
            wait(300),
            ev(
                "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent, document.querySelector('#confirm-ok').textContent, window.__posts.length]"
            ),
            click("#confirm-ok"),
            wt("window.__posts.some((p) => p[0] === '/api/business/server')"),
            ev("window.__urls.filter((u) => u === 'GET /api/business').length"),
            press("#biz-solo", "Just me for now"),
            wt("(" + TOASTS + ").includes('Saved.')"),
            wait(400),
            ev("window.__urls.filter((u) => u === 'GET /api/business').length"),
            ev(POSTS),
        ],
        section="business",
    )
    clean(out)
    dialog, before, after, posts = out["v"]
    assert dialog == [
        "Run the team server here?",
        "Keepfold will make D:\\Team, start the team server on this computer and show the link that sets up the first admin.",
        "Set up",
        0,
    ]
    assert after == before + 1 and posts == [
        ["/api/business/server", {}],
        ["/api/business/solo", {}],
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    ("choice", "word"), [("server", "Set up"), ("joined", "Joined"), ("solo", "Chosen")]
)
def test_the_chosen_path_shows_the_filled_glyph_and_its_word(tmp_path, url, choice, word):
    out = page(
        tmp_path,
        url,
        setup(**{"/api/business": biz(choice=choice)}),
        [
            ev(
                "[...document.querySelectorAll('#biz-team .state')].map((s) => [s.closest('.srow').id, s.textContent, s.querySelector('svg circle:nth-of-type(2)') !== null])"
            ),
            ev("window.__stub; 0"),
        ],
        section="business",
    )
    clean(out)
    mark = {"server": "biz-server", "joined": "biz-join", "solo": "biz-solo"}[choice]
    assert out["v"][0] == [[mark, word, True]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("edition", ["student", "personal", "business"])
def test_the_rail_shows_business_only_for_the_business_edition(tmp_path, url, edition):
    """test_app_js :760's nav groups, as the rail and the More sheet hold them: Business only when /api/business says business."""
    out = page(
        tmp_path,
        url,
        setup(**{"/api/business": biz(edition=edition)}),
        [
            wait(500),
            ev(RAIL),
            {"op": "viewport", "w": 600, "h": 800},
            until("!!document.querySelector('.tabbar')"),
            click(".tabbar button[aria-haspopup='dialog']"),
            until("!!document.querySelector('#more-sheet')"),
            wait(300),
            ev("[...document.querySelectorAll('#more-sheet a')].map((o) => o.textContent.trim())"),
        ],
        section="business",
    )
    clean(out)
    rail, select = out["v"][0], out["v"][3]
    assert ("Business" in rail) == (edition == "business") and ("Business" in select) == (
        edition == "business"
    )


# ---- accessibility, motion, the source and the shots ----

STATES = {
    "about": (setup(), READY_A, "about"),
    "about-no-goals": (setup(NO_GOALS), READY_A, "about"),
    "business-not-installed": (setup(**{"/api/business": NOT_INSTALLED}), READY_B, "business"),
    "business-coming": (setup(), READY_B, "business"),
    "business-join": (setup(**{"/api/business": JOIN}), READY_B, "business"),
    "business-chosen": (setup(**{"/api/business": biz(choice="joined")}), READY_B, "business"),
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(STATES))
def test_every_state_passes_the_accessibility_harness(tmp_path, url, state):
    init, ready, section = STATES[state]
    report = check_a11y(url + "#" + section, tmp_path, ready_js=ready, init=init)
    assert report["problems"] == [], report["problems"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_goal_editing_row_passes_the_harness(tmp_path, url):
    go = "document.querySelector('#s-about .srow-acts button').click(); new Promise((r) => setTimeout(r, 300))"
    report = check_a11y(url + "#about", tmp_path, ready_js=READY_A, init=setup(), setup=go)
    assert report["problems"] == [], report["problems"]


ANIMS = "document.getAnimations().map((a) => a.animationName || a.transitionProperty || a.constructor.name)"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_under_reduced_motion_no_animation_runs_after_any_action(tmp_path, url):
    init = setup(
        **{
            "/api/about/edition": {"edition": "business"},
            "/api/about/goal": {"goals": []},
            "/api/business": biz(edition="student"),
        }
    )
    none = ev(ANIMS)
    out = page(
        tmp_path,
        url,
        init,
        [
            chip("My team or company"),
            wait(400),
            none,
            click("#about-edition .board-band button"),
            wt("(" + TOASTS + ").includes('Saved. Home changes the next time you open it.')"),
            wait(500),
            none,
            click("#about-pick-learning"),
            wait(400),
            none,
            press("#about-goals", "Edit"),
            wait(400),
            none,
            press("#about-goals", "Cancel"),
            wait(400),
            none,
            run("location.hash = '#business'; 0"),
            wt("!!document.querySelector('#s-business [data-state=ready]')"),
            wait(500),
            none,
        ],
        reduced=True,
    )
    clean(out)
    lists = [x for x in out["v"] if isinstance(x, list)]
    assert lists and all(x == [] for x in lists), lists


def test_the_sources_have_no_html_sinks_no_second_fetch_and_no_middle_dots():
    files = (SRC / "screens" / "about.tsx", SRC / "screens" / "business.tsx", SRC / "about.css")
    for f in files:
        t = f.read_text(encoding="utf-8")
        for bad in (
            "innerHTML",
            "dangerouslySetInnerHTML",
            "eval(",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "<style",
            'style="',
            "transition: none",
            "console.",
            "localStorage",
            "XMLHttpRequest",
            "<Row ",
            "fetch(",
            "http://",
            "https://",
        ):
            assert bad not in t, (f.name, bad)
        for ch in ("·", "→", "↻", "•"):
            assert ch not in t, (f.name, repr(ch))
    t = (SRC / "screens" / "about.tsx").read_text(encoding="utf-8")
    assert "api(" not in t and "post(" in t and "putSection" in t and "<SettingsRow" in t
    assert "about:" in (SRC / "screens.ts").read_text(encoding="utf-8") and "business:" in (
        SRC / "screens.ts"
    ).read_text(encoding="utf-8")
    css = re.sub(r"/\*.*?\*/", "", (SRC / "about.css").read_text(encoding="utf-8"), flags=re.DOTALL)
    assert "#" not in css and "!important" not in css


SHOT_STATES = {
    "about": (setup(), READY_A, "about", []),
    "about-editing": (
        setup(),
        READY_A,
        "about",
        [
            click("#s-about .srow-acts button"),
            until("!!document.querySelector('#about-goal-edit')") | {"skip": True},
        ],
    ),
    "about-no-goals": (setup(NO_GOALS), READY_A, "about", []),
    "business-not-installed": (setup(**{"/api/business": NOT_INSTALLED}), READY_B, "business", []),
    "business-join": (setup(**{"/api/business": JOIN}), READY_B, "business", []),
    "business-chosen": (setup(**{"/api/business": biz(choice="joined")}), READY_B, "business", []),
    "business-coming": (setup(), READY_B, "business", []),
}


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(SHOT_STATES))
def test_screenshots(tmp_path, url, state):
    SHOTS.mkdir(parents=True, exist_ok=True)
    init, _ready, section, pre = SHOT_STATES[state]
    steps = list(pre)
    for scheme in ("light", "dark"):
        for w, h in ((1440, 2400), (320, 6000)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(500),
                {"op": "shot", "path": str(SHOTS / f"{state}-{scheme}-{w}.png")},
            ]
    out = page(tmp_path, url, init, steps, section=section)
    clean(out)
