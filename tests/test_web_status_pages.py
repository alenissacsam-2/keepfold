# ruff: noqa: E501, F811
"""Status, What AI apps were told, the notes folder, About you, Business, Updates and What's new, in a real
headless Chrome or Edge under the app's CSP: the one problem line, the lifecycle chips, the Test recall tab, the missing-folder banner, the
spaces of a team, the three empty lines of a list, and a skeleton shaped like the final layout. Same driver and helpers as the screens' own
test files; skipped without node 22+ or a Chromium browser. KEEPFOLD_SHOTS=<folder> also writes the shots."""

import os
from pathlib import Path

import _web_status_helpers as ST
import _web_told_helpers as TD
import pytest
import test_web_about as AB
import test_web_folder as FO
from _web_shell_helpers import READY, click, ev, live, run_page, until, url, wait  # noqa: F401  (url and live are fixtures)
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)

pytestmark = pytest.mark.usefixtures("home", "fakes")
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/status-pages-shots"))
NEVER = "() => new Promise(() => {})"


def go(tmp_path, url, hash_, ready, init, steps, **cfg) -> dict:
    out = run_page(
        tmp_path,
        url + "#" + hash_,
        [READY, until(ready, 8000), *steps],
        init=init,
        limit=150,
        **cfg,
    )
    out["v"] = out["vals"][2:]
    TD.clean(out)
    return out


def running(name="Chat import", line="Reading 12 sessions"):
    return {
        "job": {
            "name": name,
            "section": "status",
            "running": True,
            "cancellable": True,
            "line": line,
            "seconds": 3,
            "error": None,
            "result": None,
            "progress": None,
        }
    }


# ---- Status: the problem line and the lifecycle chips ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_status_names_the_one_problem_and_shows_a_lifecycle_chip_per_import(tmp_path, url):
    p = ST.payload(rows=[ST.ROW_VAULT, ST.ROW_STALE, ST.ROW_OFF])
    out = go(
        tmp_path,
        url,
        "status",
        "!!document.querySelector('#computer')",
        ST.setup(p, ST.stub("/api/job", running())),
        [
            wait(800),
            ev("document.querySelector('#problem').textContent"),
            ev(
                "[...document.querySelectorAll('#work .kr-row')].map((r) => [r.id, r.querySelector('.st-life').textContent, r.querySelector('.kr-detail').textContent])"
            ),
            ev("[...document.querySelectorAll('.body > section h2')].map((h) => h.textContent)"),
        ],
    )
    problem, work, boards = out["v"]
    assert problem == "One thing needs you. Everything else on this computer is working."
    assert work[0] == ["work-job", "Forming", "Reading 12 sessions"]
    assert (
        work[1][0] == "work-history"
        and work[1][1] == "Delayed"
        and work[1][2].startswith("Last import ")
    )
    assert boards.index("This computer") < boards.index("Imports, clips and chats")


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_imports_card_has_a_first_use_line_whose_action_opens_browsing(tmp_path, url):
    out = go(
        tmp_path,
        url,
        "status",
        "!!document.querySelector('#work')",
        ST.setup(ST.payload(rows=[ST.ROW_VAULT])),
        [
            ev("document.querySelector('#problem').textContent"),
            ev(
                "[document.querySelector('#work .st-empty').dataset.kind, document.querySelector('#work .st-empty p').textContent, document.querySelector('#work .st-empty button').textContent]"
            ),
            click("#work .st-empty button"),
            until("location.hash === '#settings/browse'"),
        ],
    )
    assert out["v"][0] == "Everything on this computer is working."
    assert (
        out["v"][1][0] == "first"
        and out["v"][1][2] == "Open Browsing"
        and "Import browsing history under Browsing" in out["v"][1][1]
    )


# ---- the first answer: two cards shaped like the final layout ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_first_answer_is_a_skeleton_shaped_like_a_card(tmp_path, url):
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            until("!!document.querySelector('#s-status .st-skel')", 8000),
            wait(300),
            ev(
                "[...document.querySelectorAll('#s-status .st-skel .st-panel')].map((p) => [p.querySelectorAll('.st-head').length, p.querySelectorAll('.kr-row').length, p.closest('.st-skel').getAttribute('aria-hidden')])"
            ),
            ev("getComputedStyle(document.querySelector('.st-skel .k-bone')).animationName"),
        ],
        init=[ST.STUB, ST.fnstub("/api/status", NEVER), ST.stub("/api/job", {"job": None}), ST.REC],
        limit=150,
    )
    TD.clean(out)
    cards, anim = out["vals"][2:]
    assert (
        cards == [[1, 6, "true"]] and anim == "none"
    )  # Status draws one board of six rows (screens/skeleton.tsx); static bars, no shimmer (spec 3.15)


# ---- X-ray: the Test recall tab ----

RECALLED = {
    "hits": [
        {
            "id": "engines",
            "kind": "page",
            "title": "<b>Engines</b>",
            "score": 0.9812,
            "why": "Close in meaning to your question.",
        },
        {
            "title": "a private page",
            "kind": "page",
            "score": 0.4,
            "why": "Shares words with your question.",
        },
    ],
    "ms": 41,
    "keyword_only": False,
}
NOTHING = {"hits": [], "ms": 7, "keyword_only": False}
TAB = "[...document.querySelectorAll('#s-xray [role=tab]')].find((t) => t.textContent === 'Test recall').click(); 0"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_test_recall_ranks_with_score_and_why_and_toggles_memory(tmp_path, url):
    out = go(
        tmp_path,
        url,
        "xray",
        TD.READY_X,
        TD.setup(TD.VIEW, ST.stub("/api/xray/recall", RECALLED)),
        [
            ev(TAB),
            until("!!document.querySelector('#xray-recall')"),
            ev(
                "[document.querySelector('#xray-recall .st-empty').dataset.kind, document.querySelector('#xray-recall .st-empty').textContent]"
            ),
            TD.typ("#xray-recall-q", "car motor"),
            TD.enter(),
            until("!!document.querySelector('.r3-hits')"),
            ev(TD.POSTS),
            ev(
                "[...document.querySelectorAll('.r3-hits li')].map((l) => [l.querySelector('.r3-hit-t').textContent, l.querySelector('.r3-hit-score').textContent, l.querySelector('.r3-hit-why').textContent])"
            ),
            ev("document.querySelector('.r3-recall-head').textContent"),
            ev(
                "document.querySelectorAll('#xray-recall img, #xray-recall a, #xray-recall b').length"
            ),
            ev(
                "[...document.querySelectorAll('#xray-recall [role=radio]')].find((r) => r.textContent === 'Without memory').click(); 0"
            ),
            until("!document.querySelector('.r3-hits')"),
            ev("document.querySelector('.r3-without').textContent"),
            ev(
                "[...document.querySelectorAll('#xray-recall [role=radio]')].find((r) => r.textContent === 'With memory').click(); 0"
            ),
            until("!!document.querySelector('.r3-hits')"),
            ev(
                "[...document.querySelectorAll('#xray-recall button')].find((b) => b.textContent === 'Clear').click(); 0"
            ),
            until("!document.querySelector('.r3-hits')"),
            ev(
                "[document.querySelector('#xray-recall .st-empty').dataset.kind, document.querySelector('#xray-recall .st-empty').textContent]"
            ),
        ],
    )
    v = out["v"]  # the answers of every ev and until, in order
    first, posts, hits, head, sinks, without, cleared = v[2], v[5], v[6], v[7], v[8], v[11], v[16]
    assert first[0] == "first" and "ranked, with a score and the reason" in first[1]
    assert posts == [["/api/xray/recall", {"client": "claude-code", "query": "car motor"}]]
    assert hits == [
        ["<b>Engines</b>", "0.981", "Close in meaning to your question."],
        ["a private page", "0.400", "Shares words with your question."],
    ]
    assert (
        head.startswith("2 results for “car motor” as Claude Code, in 41 ms") and sinks == 0
    )  # text, never markup
    assert without.startswith("Without memory, Claude Code answers from the model alone")
    assert cleared[0] == "cleared"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_test_recall_with_no_hits_says_what_was_asked_and_how_to_widen_it(tmp_path, url):
    out = go(
        tmp_path,
        url,
        "xray",
        TD.READY_X,
        TD.setup(TD.EMPTY_VIEW, ST.stub("/api/xray/recall", NOTHING)),
        [
            ev(TAB),
            until("!!document.querySelector('#xray-recall')"),
            TD.typ("#xray-recall-q", "zebra"),
            click("#xray-recall .xline > .k-btn"),
            until("!!document.querySelector('.r3-recall-head')"),
            ev(
                "document.querySelector('#xray-recall .st-empty').dataset.kind + ' ' + document.querySelector('#xray-recall .st-empty').textContent"
            ),
            ev(TD.POSTS),
        ],
    )
    assert (
        out["v"][4]
        == "none Nothing in your notes matched “zebra” for Any other app. Try other words, or pick another app above."
    )
    assert out["v"][5] == [["/api/xray/recall", {"client": "", "query": "zebra"}]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_calls_yet_ends_in_its_next_action(tmp_path, url):
    out = go(
        tmp_path,
        url,
        "xray",
        "!!document.querySelector('#xray-none')",
        TD.setup(TD.EMPTY_VIEW),
        [
            ev("document.querySelector('#xray-none .st-empty p').textContent"),
            click("#xray-none .st-empty button"),
            until("location.hash === '#settings/connect'"),
        ],
    )
    assert (
        out["v"][0]
        == "When an AI app asks Keepfold about you, each call shows here. Connect one to see the first."
    )


# ---- the notes folder: a missing folder is an error with a way out ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_missing_notes_folder_says_what_happened_what_did_not_change_and_offers_the_fix(
    tmp_path, url
):
    gone = FO.vault(ok=False, exists=False, path="D:\\Notes\\Keepfold")
    out = run_page(
        tmp_path,
        url + "#vault",
        [
            READY,
            until("!!document.querySelector('#folder-missing')", 8000),
            ev(
                "[document.querySelector('#folder-missing').getAttribute('role'), document.querySelector('#folder-missing h2').textContent, document.querySelector('#folder-missing p').textContent, [...document.querySelectorAll('#folder-missing button')].map((b) => [b.textContent, b.dataset.variant])]"
            ),
            ev("getComputedStyle(document.querySelector('#folder-missing .st-alert')).color"),
            click("#folder-missing .k-btn[data-variant=primary]"),
            until("!!document.querySelector('#vault-change-path')"),
            ev("document.querySelector('#row-folder .k-state').textContent"),
        ],
        init=FO.setup(gone),
        limit=150,
    )
    TD.clean(out)
    role, title, text, buttons = out["vals"][2]
    assert role == "alert" and title == "Your notes folder is missing"
    assert (
        text
        == "Keepfold looked in D:\\Notes\\Keepfold and found nothing. Nothing was changed. The folder may have moved, or its drive may be unplugged."
    )
    assert buttons == [
        ["Choose the folder", "primary"],
        ["Check again", "secondary"],
    ]
    assert out["vals"][5] == "Not found"


# ---- Business: the spaces ----

SPACES = [
    {"id": "s1", "name": "Sales <i>2026</i>", "access": "owner", "notes": 120, "members": 4},
    {"id": "s2", "name": "Support", "access": "read", "notes": 1},
]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    ("biz", "says"),
    [
        (
            {"installed": False},
            "No spaces yet. Install the keepfold-business package, then set up the team server to make the first one.",
        ),
        (
            {"choice": "server"},
            "No spaces yet. Open the team page with the admin link the setup showed, and create the first space there.",
        ),
        (
            {"choice": "joined"},
            "No spaces are shared with you yet. Ask the team’s admin to add you to one.",
        ),
        ({}, "No spaces yet. Set up the team server or join a team, and its spaces show here."),
    ],
)
def test_business_spaces_empty_row_invites_the_next_step(tmp_path, url, biz, says):
    out = go(
        tmp_path,
        url,
        "business",
        AB.READY_B,
        AB.setup(**{"/api/business": {**AB.BIZ, **biz}}),
        [
            ev(
                "[document.querySelector('#biz-spaces .st-empty').dataset.kind, document.querySelector('#biz-spaces .st-empty').textContent]"
            ),
            ev("[...document.querySelectorAll('#biz-team h2')].map((h) => h.textContent)"),
        ],
    )
    assert out["v"][0] == ["first", says] and out["v"][1] == ["Your team"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_business_spaces_show_access_badges_and_counts_as_text(tmp_path, url):
    out = go(
        tmp_path,
        url,
        "business",
        AB.READY_B,
        AB.setup(**{"/api/business": {**AB.BIZ, "choice": "server", "spaces": SPACES}}),
        [
            ev(
                "[...document.querySelectorAll('#biz-spaces li')].map((l) => [l.querySelector('.sp-name').textContent, l.querySelector('.sp-count').textContent, l.querySelector('.sp-badge').textContent])"
            ),
            ev("document.querySelectorAll('#biz-spaces i').length"),
        ],
    )
    assert (
        out["v"][0]
        == [
            ["Sales <i>2026</i>", "120 notes, 4 members", "Owner"],
            ["Support", "1 note", "Can read"],
        ]
        and out["v"][1] == 0
    )


# ---- shots: KEEPFOLD_SHOTS=<folder> (default D:/tmp/pt/status-pages-shots), phone 390x844 at 3x in light and dark, and one desktop 1440x900 ----

STATUS = ST.payload(
    rows=[ST.ROW_VAULT, ST.ROW_STALE, ST.ROW_OFF], whats_new={"show": [ST.NEWS], "current": ST.NEWS}
)
SHOT_SCREENS = {
    "status": (
        "status",
        "!!document.querySelector('#computer')",
        ST.setup(STATUS, ST.stub("/api/job", running())),
        [],
    ),
    "xray": ("xray", TD.READY_X, TD.setup(TD.FULL), []),
    "recall": (
        "xray",
        TD.READY_X,
        TD.setup(TD.FULL, ST.stub("/api/xray/recall", RECALLED)),
        [
            ev(TAB),
            until("!!document.querySelector('#xray-recall')"),
            TD.typ("#xray-recall-q", "car motor"),
            click("#xray-recall .xline > .k-btn"),
            until("!!document.querySelector('.r3-hits')"),
        ],
    ),
    "vault": ("vault", "!!document.querySelector('#folder')", FO.setup(), []),
    "vault-missing": (
        "vault",
        "!!document.querySelector('#folder-missing')",
        FO.setup(FO.vault(ok=False, exists=False, path="D:\\Notes\\Keepfold")),
        [],
    ),
    "about": ("about", AB.READY_A, AB.setup(), []),
    "business": (
        "business",
        AB.READY_B,
        AB.setup(**{"/api/business": {**AB.BIZ, "choice": "server", "spaces": SPACES}}),
        [],
    ),
}


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("name", list(SHOT_SCREENS))
def test_screenshots_of_the_r3d_screens(tmp_path, url, name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    section, ready, init, pre = SHOT_SCREENS[name]
    base = [READY, until(ready, 8000), *pre, wait(600)]
    phone = list(base)
    for scheme in ("light", "dark"):
        for tag, w, h in (("phone", 390, 844), ("phone-tall", 390, 2400), ("phone375", 375, 2400)):
            phone += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(500),
                {"op": "shot", "path": str(SHOTS / f"{name}-{tag}-{scheme}.png")},
            ]
    TD.clean(run_page(tmp_path, url + "#" + section, phone, init=init, limit=150, dpr=3))
    desk = base + [
        {"op": "media", "features": [{"name": "prefers-color-scheme", "value": "light"}]},
        {"op": "viewport", "w": 1440, "h": 900},
        wait(500),
        {"op": "shot", "path": str(SHOTS / f"{name}-desktop-light.png")},
    ]
    TD.clean(run_page(tmp_path, url + "#" + section, desk, init=init, limit=150))


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_business_spaces_heading_sits_on_the_same_left_edge_as_the_rows_above_it(tmp_path, url):
    """U2-8: the Spaces heading is not flush on the panel edge: its left edge is the labels' own."""
    out = go(
        tmp_path,
        url,
        "business",
        AB.READY_B,
        AB.setup(**{"/api/business": {**AB.BIZ, "choice": "server", "spaces": SPACES}}),
        [
            ev(
                "[document.querySelector('#biz-spaces-h').getBoundingClientRect().left, document.querySelector('#biz-solo .kr-label').getBoundingClientRect().left, document.querySelector('#biz-spaces li .sp-name').getBoundingClientRect().left]"
            ),
        ],
    )
    heading, label, name = out["v"][0]
    assert heading == label == name
