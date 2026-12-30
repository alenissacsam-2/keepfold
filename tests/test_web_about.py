# ruff: noqa: E501, F811
"""W3d-you: About you (web/src/screens/about.tsx) and Business (web/src/screens/business.tsx) in the React build, in a real
headless Chrome or Edge under the app's CSP. Ports the old test (test_app_js.py :3551, now with aria-checked on the edition
chips and btn-primary for the old `btn lit`) and's (:760, the rail shows Business only for the business edition). test_edition.py and
test_home_picks.py cover the routes and stay as they are. Same driver and helpers as _web_browse_helpers.py; skipped without node 22+ or a
Chromium browser."""

import json
import os
import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from _web_browse_helpers import POSTS, clean, press, run, typ, wt
from _web_shell_helpers import (  # noqa: F401  (url and live are fixtures)
    READY,
    STUB,
    TOASTS,
    click,
    ev,
    key,
    live,
    run_page,
    until,
    until_skip,
    url,
    wait,
)
from _web_status_helpers import REC, stub
from a11y_harness import check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)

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
HOW = [
    {
        "id": "design-an-app",
        "title": HOSTILE,
        "task": "",
        "page": True,
        "runs": 33,
        "tools": ["skill:impeccable"],
        "seen": [
            {"name": "skill:impeccable", "uses": 13, "runs": 33},
            {"name": "skill:brainstorming", "uses": 12, "runs": 33},
        ],
        "offer": ["skill:brainstorming"],
    },
    {
        "id": "unfiled:clear inbox",
        "title": "",
        "task": "clear <b>my</b> inbox [[secret-page]]",
        "page": False,
        "runs": 3,
        "tools": [],
        "seen": [{"name": "mcp:tidy", "uses": 3, "runs": 3}],
        "offer": [],
    },
]
ABOUT_HOW = {**ABOUT, "how": HOW}
CONFIRMED = [{**HOW[0], "tools": ["skill:impeccable", "skill:brainstorming"], "offer": []}, HOW[1]]
BIZ = {"edition": "business", "installed": True, "join": False, "choice": None, "root": "D:\\Team"}

READY_A = "!!document.querySelector('#s-about [data-state=ready]')"
READY_B = "!!document.querySelector('#s-business [data-state=ready]')"
BOARDS = "[...document.querySelectorAll('main h2')].map((h) => h.textContent)"
# the pages the Vault & Settings home lists (Business only for the business edition), read from there and back to About you
RAIL = (
    "(async () => { location.hash = '#settings'; await new Promise((r) => setTimeout(r, 900));"
    " const names = [...document.querySelectorAll('.sh-title')].map((e) => e.textContent.trim());"
    " location.hash = '#settings/about'; await new Promise((r) => setTimeout(r, 900)); return names; })()"
)


# the buttons the page draws as the board's primary: the old `btn lit`
def chip(text: str) -> dict:
    """Click an edition chip (a radio) by its words."""
    return run(
        f"[...document.querySelectorAll('#about-edition [role=radio]')].find((x) => x.textContent === {json.dumps(text)}).click(); 0"
    )


LIT = "[...document.querySelectorAll('#s-about .k-btn[data-variant=primary]')].map((b) => b.textContent)"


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


# the picks live in a fold under the edition cards: open it before a pick is clicked
OPEN_PICKS = [click("#about-edition .st-more"), wait(300)]


# ---- the saves are quiet until their board has edits (test_app_js :3551) ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_about_you_saves_are_quiet_until_their_board_has_edits(tmp_path, url):
    """The edition and the picks apply at once (no Save button); only the goal field and the playbook ticks wake their buttons.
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
                "[...document.querySelectorAll('#s-about .st-head button, #s-about .kr-acts button')].map((b) => [b.textContent, b.dataset.variant])"
            ),
            ev(LIT),
            *OPEN_PICKS,
            click("#about-pick-learning"),
            ev(LIT),
            click("#about-pick-learning"),
            ev(LIT),
            ev(
                "[...document.querySelectorAll('#about-edition [role=radio]')].map((r) => [r.textContent, r.getAttribute('aria-checked'), r.hasAttribute('aria-pressed')])"
            ),
            chip("Keepfold Personal"),
            ev(LIT),
            ev("document.querySelector('#about-ed-what').textContent"),
            chip("Keepfold Tutor"),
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
        "Your goals",
        "Then and now",
        "How I work",
        "Starter playbooks",
    ]
    assert buttons == [
        ["Add goal", "secondary"],
        ["Copy ticked playbooks", "secondary"],
    ]
    assert load == [] and pick == [] and unpick == []  # a pick applies at once: no Save button
    assert radios == [
        ["Keepfold Tutor", "true", False],
        ["Keepfold Personal", "false", False],
        ["Keepfold Teams", "false", False],
    ]
    assert edition == [] and what.startswith("One brain every AI app")
    assert back == [] and goal == ["Add goal"] and blank == []
    assert tick == ["Copy ticked playbooks"]
    assert after == [] and [p for p in posts if p[0] == "/api/playbooks/copy"] == [
        ["/api/playbooks/copy", {"id": "p1"}],
        ["/api/playbooks/copy", {"id": "p2"}],
    ]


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
            chip("Keepfold Teams"),
            wt("(" + TOASTS + ").includes('Saved. Your screens now match.')"),
            wait(500),
            ev(LIT),
            ev(RAIL),
            ev(POSTS),
            run("window.__stub['/api/about/edition'] = {edition: 'student'}; 0"),
            chip("Keepfold Tutor"),
            wait(500),
            ev(RAIL),
        ],
    )
    clean(out)
    before, lit, after, posts, hidden = out["v"]
    assert (
        "Keepfold Teams" not in before
        and "Keepfold Teams" in after
        and "Keepfold Teams" not in hidden
    )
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
            *OPEN_PICKS,
            click("#about-pick-learning"),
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
                "[document.activeElement.textContent, document.activeElement.closest('.kr-row').textContent]"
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
                "[document.querySelectorAll('#s-about img, #s-about .body a, #s-about .kr-row b b, #s-about .kr-detail b').length, document.querySelector('#about-goals').textContent.includes('<img src=x onerror=alert(1)>')]"
            ),
            ev(
                "[...document.querySelectorAll('#about-playbooks .kr-row')].map((r) => [r.querySelector('.kr-label b').textContent, r.querySelector('.kr-detail').textContent])"
            ),
        ],
    )
    clean(out)
    assert out["v"][0] == [0, True]
    assert out["v"][1] == [["One", "First summary."], [HOSTILE, "Second <b>summary</b>."]]


# ---- How I work (T8) ----

HOW_ROWS = "[...document.querySelectorAll('#about-how .kr-row')].map((r) => r.textContent)"
HOW_BUTTONS = "[...document.querySelectorAll('#about-how .k-btn')].map((b) => [b.textContent, b.getAttribute('aria-label')])"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_how_i_work_says_when_it_is_empty(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(),
        [
            ev(
                "[document.querySelector('#about-how .st-empty').textContent, document.querySelectorAll('#about-how .k-btn').length]"
            )
        ],
    )
    clean(out)
    assert out["v"][0] == ["This fills in as your AI apps log the skills they use.", 0]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_how_i_work_shows_the_kinds_with_counts_and_text_only(tmp_path, url):
    """Each kind: its tools list, the observed counts (13 of 33) and the actions its row offers; a kind with no playbook has none to edit.
    The title, task words and tool names are set as text: no element, link or image comes out of them."""
    out = page(
        tmp_path,
        url,
        setup(ABOUT_HOW),
        [
            ev(HOW_ROWS),
            ev(HOW_BUTTONS),
            ev(
                "[document.querySelectorAll('#about-how img, #about-how a, #about-how .kr-label b b, #about-how .kr-detail b').length, document.querySelector('#about-how').textContent.includes('<b>my</b> inbox')]"
            ),
            ev("document.querySelector('#about-how input').getAttribute('aria-label')"),
        ],
    )
    clean(out)
    rows, buttons, safe, label = out["v"]
    assert (
        rows[0].startswith(HOSTILE)
        and "Seen in past runs: impeccable 13 of 33, brainstorming 12 of 33." in rows[0]
    )
    assert (
        rows[1] == "impeccableRemove"
        and rows[2] == "Add tool"
        and rows[3].startswith("clear <b>my</b> inbox")
    )
    assert "No playbook covers this yet." in rows[3] and "mcp:tidy 3 of 3" in rows[3]
    assert [b[0] for b in buttons] == ["Use these tools", "Remove", "Add tool"]
    assert buttons[2][1] == f"Add tool to {HOSTILE}"
    assert buttons[0][1] == f"Use these tools for {HOSTILE}"
    assert safe == [0, True] and label == f"Add a tool to {HOSTILE}"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_how_i_work_posts_confirm_remove_and_add_and_redraws_from_the_answer(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(ABOUT_HOW, **{"/api/playbooks/how": {"how": CONFIRMED}}),
        [
            press("#about-how", "Use these tools"),
            wt("(" + TOASTS + ").includes('Saved.')"),
            wait(300),
            ev(HOW_ROWS),
            press("#about-how", "Remove"),
            wt("window.__posts.length === 2"),
            typ("#about-how input", "mcp:figma"),
            key("Enter", "Enter", 13),
            wt("window.__posts.length === 3"),
            wait(300),
            ev("document.querySelector('#about-how input').value"),
            ev(POSTS),
        ],
    )
    clean(out)
    rows, field, posts = out["v"]
    assert rows[1:3] == [
        "impeccableRemove",
        "brainstormingRemove",
    ] and "Use these tools" not in " ".join(rows)
    assert field == ""
    assert posts == [
        ["/api/playbooks/how", {"id": "design-an-app", "op": "confirm"}],
        ["/api/playbooks/how", {"id": "design-an-app", "op": "remove", "name": "skill:impeccable"}],
        ["/api/playbooks/how", {"id": "design-an-app", "op": "add", "name": "mcp:figma"}],
    ]


# ---- Starter packs: look first, then Add; Remove asks first ----


def pack(pid, title, added, outline=("Plan part",)):
    return {
        "id": pid,
        "title": title,
        "summary": "Summary of " + title,
        "added": added,
        "pages": [
            {
                "id": pid + "-plan",
                "kind": "track",
                "title": title + " plan",
                "summary": "s",
                "outline": list(outline),
            },
            {
                "id": pid + "-note",
                "kind": "note",
                "title": title + " note",
                "summary": "s",
                "outline": [],
            },
        ],
    }


STARTERS = [
    pack("placement-prep", "Placement prep", False, ("Aptitude and reasoning", "Resume")),
    pack("college-semester", "College semester", True),
]
ABOUT_STARTERS = {**ABOUT, "starters": STARTERS}
PACK_ROWS = "[...document.querySelectorAll('#about-starters .kr-row')].map((r) => [r.querySelector('.kr-label b').textContent, [...r.querySelectorAll('.kr-acts button')].map((b) => b.textContent)])"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_starter_packs_preview_first_then_add_and_remove_asks(tmp_path, url):
    added = [{**STARTERS[0], "added": True}, STARTERS[1]]
    out = page(
        tmp_path,
        url,
        setup(
            ABOUT_STARTERS,
            **{
                "/api/starters/add": {"added": ["a"], "skipped": [], "starters": added},
                "/api/starters/remove": {"removed": ["a"], "kept": [], "starters": STARTERS},
            },
        ),
        [
            ev(PACK_ROWS),
            ev(POSTS),
            click("#about-starters .st-more"),
            wt("!!document.querySelector('#about-st-placement-prep')"),
            ev("document.querySelector('#about-st-placement-prep').innerText"),
            ev(POSTS),
            press("#about-starters", "Add"),
            wt(
                "("
                + TOASTS
                + ").includes('Added \u201cPlacement prep\u201d. Find it in your notes.')"
            ),
            wait(300),
            ev(PACK_ROWS),
            press("#about-starters", "Remove"),
            wt("!!document.querySelector('.dialog')"),
            ev("[document.querySelector('.dialog-title').textContent, window.__posts.length]"),
            click("#confirm-ok"),
            wt("window.__posts.length === 2"),
            ev(POSTS),
        ],
    )
    clean(out)
    first, nothing, shown, still, after_add, dialog, posts = out["v"]
    assert first == [["Placement prep", ["Add"]], ["College semester", ["Remove"]]]
    assert nothing == [] and still == []  # looking at a pack posts nothing
    assert (
        "Placement prep plan: Aptitude and reasoning, Resume" in shown
        and "Placement prep note" in shown
    )
    assert after_add[0] == ["Placement prep", ["Remove"]]
    assert dialog == ["Remove \u201cPlacement prep\u201d?", 1]
    assert posts == [
        ["/api/starters/add", {"id": "placement-prep"}],
        ["/api/starters/remove", {"id": "placement-prep"}],
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_starter_panel_when_the_app_sends_no_packs(tmp_path, url):
    out = page(tmp_path, url, setup(), [ev("!!document.querySelector('#about-starters')")])
    clean(out)
    assert out["v"] == [False]


# ---- the Business screen ----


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
            ev("[...document.querySelectorAll('#biz-team .kr-label')].map((l) => l.textContent)"),
            ev(
                "[...document.querySelectorAll('#biz-team .k-btn')].map((b) => [b.textContent, b.disabled, b.getAttribute('aria-describedby')])"
            ),
            ev(
                "document.querySelector('#biz-need .k-state svg') !== null && document.querySelector('#biz-need .k-state svg circle:nth-of-type(2)') === null"
            ),
            ev("document.getElementById('biz-need-d').textContent"),
            ev("document.querySelector('#biz-url')"),
        ],
        section="business",
    )
    clean(out)
    labels, buttons, half, reason, fields = out["v"]
    assert labels == [
        "The keepfold-business package is missing",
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
        and reason.startswith("The team server comes from a separate package, keepfold-business,")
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
                "[document.querySelector('#biz-join .kr-detail').textContent, document.querySelectorAll('#biz-join button').length, document.querySelector('#biz-url')]"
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
            wt("!!document.querySelector('#about-edition')"),
            run("location.hash = '#business'; 0"),
            wt("!!document.querySelector('#biz-url')"),
            ev(
                "['#biz-url', '#biz-code', '#biz-fingerprint'].map((s) => document.querySelector(s).value)"
            ),
            press(".biz-fields", "Join"),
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
                "[...document.querySelectorAll('#biz-team .k-state')].map((s) => [s.closest('.kr-row').id, s.textContent, s.querySelector('svg circle:nth-of-type(2)') !== null])"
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
def test_vault_and_settings_lists_business_only_for_the_business_edition(tmp_path, url, edition):
    """The pages Vault & Settings lists: Business only when /api/business says business."""
    out = page(
        tmp_path,
        url,
        setup(**{"/api/business": biz(edition=edition)}),
        [
            wait(500),
            ev(RAIL),
        ],
        section="business",
    )
    clean(out)
    assert ("Keepfold Teams" in out["v"][0]) == (edition == "business")


# ---- accessibility, motion, the source and the shots ----

STATES = {
    "about": (setup(), READY_A, "about"),
    "about-no-goals": (setup(NO_GOALS), READY_A, "about"),
    "about-how": (setup(ABOUT_HOW), READY_A, "about"),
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
    go = "document.querySelector('#s-about .kr-acts button').click(); new Promise((r) => setTimeout(r, 300))"
    report = check_a11y(url + "#about", tmp_path, ready_js=READY_A, init=setup(), setup=go)
    assert report["problems"] == [], report["problems"]


ANIMS = "document.getAnimations().filter((a) => !/^edge-[tb]$/.test(a.animationName || '')).filter((a) => !a.effect || !a.effect.getKeyframes().every((k) => Object.keys(k).every((p) => /^(offset|easing|composite|computedOffset|opacity|backgroundColor|color|borderColor|outlineColor|fill|stroke)$/.test(p)))).map((a) => a.animationName || a.transitionProperty || a.constructor.name)"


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
            chip("Keepfold Teams"),
            wait(400),
            none,
            wt("(" + TOASTS + ").includes('Saved. Your screens now match.')"),
            wait(500),
            none,
            *OPEN_PICKS,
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
    files = (
        SRC / "screens" / "about.tsx",
        SRC / "screens" / "how.tsx",
        SRC / "screens" / "business.tsx",
        SRC / "about.css",
    )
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
            click("#s-about .kr-acts button"),
            until("!!document.querySelector('#about-goal-edit')") | {"skip": True},
        ],
    ),
    "about-no-goals": (setup(NO_GOALS), READY_A, "about", []),
    "about-how": (setup(ABOUT_HOW), READY_A, "about", []),
    "business-not-installed": (setup(**{"/api/business": NOT_INSTALLED}), READY_B, "business", []),
    "business-join": (setup(**{"/api/business": JOIN}), READY_B, "business", []),
    "business-chosen": (setup(**{"/api/business": biz(choice="joined")}), READY_B, "business", []),
    "business-coming": (setup(), READY_B, "business", []),
    "about-starters": (
        setup(ABOUT_STARTERS),
        READY_A,
        "about",
        [
            click("#about-starters .st-more"),
            until("!!document.querySelector('#about-st-placement-prep')") | {"skip": True},
        ],
    ),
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


# ---- the first panels end with room under their last line; the head is as high with a back link ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_first_panels_keep_room_under_their_last_line_and_the_back_link_sits_in_the_top_row(
    tmp_path, url
):
    """N2: the line under the three choice cards and the fold of the picks end with space before the panel edge, so nothing is cut
    at it. N6: the back link is the top row's own item (a row of one height), so the title does not jump when it shows."""
    out = page(
        tmp_path,
        url,
        setup(),
        [
            ev(
                "['#about-edition'].map((s) => { const p = document.querySelector(s); const l = p.lastElementChild; return [parseFloat(getComputedStyle(l).paddingBottom), p.getBoundingClientRect().bottom - l.getBoundingClientRect().bottom]; })"
            ),
            ev(
                "[!!document.querySelector('.ks-head > .ks-top > .ks-back'), document.querySelector('.ks-back').getBoundingClientRect().height <= document.querySelector('.ks-top').getBoundingClientRect().height, document.querySelector('.ks-head > .ks-back')]"
            ),
        ],
    )
    clean(out)
    rooms, head = out["v"]
    assert all(pad >= 16 and abs(gap) < 0.5 for pad, gap in rooms), (
        rooms
    )  # the room is the last line's own padding, inside the panel (a gap under 0.5 px is float noise)
    assert head == [True, True, None]  # inside the row, no taller than it


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_new_goal_field_has_a_visible_label_and_takes_the_row_and_the_picks_are_a_closed_fold_under_the_cards(
    tmp_path, url
):
    """U2-18: the add-goal field is labelled "New goal" (a visible label, not only an aria-label) and as wide as its row lets it be, so its
    placeholder is not cut; "What brings you here" is a closed fold under the edition cards, not a second panel."""
    out = page(
        tmp_path,
        url,
        setup(ABOUT),
        [
            ev(
                "(() => { const i = document.querySelector('#about-goal-new'); return [i.labels[0].textContent, i.getAttribute('aria-label'), i.scrollWidth <= i.clientWidth, Math.round(i.getBoundingClientRect().width)]; })()"
            ),
            ev(
                "[...document.querySelectorAll('#about-edition .st-more')].map((b) => [b.textContent, b.getAttribute('aria-expanded')])"
            ),
            ev("document.querySelector('#about-pick-learning')"),
        ],
    )
    clean(out)
    field, fold, chip_ = out["v"]
    assert field[:3] == ["New goal", None, True]
    assert field[3] > 300  # not the 219 px it had inside a shrunk grid cell
    assert fold == [["What brings you here", "false"]]
    assert chip_ is None  # closed: the chips are not drawn until it opens


# ---- Then and now (B2-036) ----

THEN = {
    "day": "2026-09-01",
    "today": "2026-12-05",
    "first": "2026-06-10",
    "gone": [
        {
            "page": "profile",
            "id": "c-aaaaa",
            "text": HOSTILE,
            "until": "2026-09-01",
            "now": "I live in Bengaluru",
        }
    ],
    "added": [
        {"page": "goals", "id": "c-bbbbb", "text": "Clear the GATE exam", "since": "2026-10-15"}
    ],
    "moved": [
        {"id": "two-pointers", "title": "Two pointers", "then": "not_started", "now": "learning"}
    ],
    "started": [{"kind": "project", "id": "mess-app", "title": "Mess app", "day": "2026-10-01"}],
    "journal": ["Moved into the PG"],
    "more": {"added": 3},
}
URLS = "window.__thenUrls = []; { const f = window.fetch; window.fetch = (u, o) => { window.__thenUrls.push(String(u)); return f(u, o); }; } 0"
THEN_READY = "!!document.querySelector('#about-then .abt-then-sec')"
THEN_TEXT = "document.querySelector('#about-then .abt-then-out').innerText"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_then_and_now_lists_what_changed_for_a_month_end_and_a_picked_day(tmp_path, url):
    """Twelve month-end chips and a date field ask /api/then?day=; the four lists, the journal line and the overflow count are drawn,
    and note text is only text."""
    last_month_end = (date.today().replace(day=1) - timedelta(days=1)).isoformat()
    out = page(
        tmp_path,
        url,
        [*setup(ABOUT, **{"/api/then": THEN}), URLS],
        [
            ev("document.querySelectorAll('#about-then .k-chip').length"),
            click("#about-then .k-chip"),
            until_skip(THEN_READY, 4000),
            ev(THEN_TEXT),
            ev("document.querySelectorAll('#about-then img, #about-then a, #about-then b').length"),
            ev("document.querySelector('#about-then .k-chip').getAttribute('aria-pressed')"),
            typ("#about-then-day", "2026-09-01"),
            wait(300),
            ev("window.__thenUrls.filter((u) => u.includes('/api/then'))"),
        ],
    )
    clean(out)
    chips, text, hostile, pressed, urls = out["v"]
    assert chips == 12 and pressed == "true" and hostile == 0
    for want in (
        "Held then, gone now",
        HOSTILE,
        "Now I live in Bengaluru",
        "Added since",
        "Clear the GATE exam",
        "… and 3 more",
        "Two pointers",
        "Not started to Learning",
        "Started since",
        "Mess app",
        "Your journal that day",
        "Moved into the PG",
    ):
        assert want in text, want
    assert urls == [f"/api/then?day={last_month_end}", "/api/then?day=2026-09-01"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_then_and_now_says_when_nothing_was_known_and_shows_a_refusal(tmp_path, url):
    empty = {
        **THEN,
        "first": None,
        "gone": [],
        "added": [],
        "moved": [],
        "started": [],
        "journal": [],
        "more": {},
    }
    out = page(
        tmp_path,
        url,
        setup(ABOUT, **{"/api/then": empty}),
        [
            click("#about-then .k-chip"),
            until_skip(
                "document.querySelector('#about-then .abt-then-out').innerText.includes('did not know')",
                4000,
            ),
            ev(THEN_TEXT),
            ev(
                "window.__stub['/api/then'] = {status: 400, json: {error: 'That day has not come yet.'}}; 0"
            )
            | {"skip": True},
            click("#about-then .k-chip:nth-child(2)"),
            until_skip("!!document.querySelector('#about-then [role=alert]')", 4000),
            ev("document.querySelector('#about-then [role=alert]').textContent"),
        ],
    )
    clean(out)
    assert "Keepfold did not know you yet on that day." in out["v"][0]
    assert out["v"][1] == "That day has not come yet."
