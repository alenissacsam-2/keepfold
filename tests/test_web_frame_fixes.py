# ruff: noqa: E501, F811
"""The frame fixes of the main-screens audit (xui1), each measured in a real headless browser: the update chip
lives in the page head (nothing moves when it arrives), the announcer never widens a phone page, the phone tab
bar (Home, Brain, +, Chat, More; last in the markup; a neutral + under a page with its own primary), the theme
control's 44 px targets, the dock's named key, the toast's body, and small Indic text."""

import pytest
from _web_dash_helpers import READY, STUB, E, U, clean, home_data, page, run, serve, url  # noqa: F401  (url: a fixture)
from _web_shell_helpers import MOD, click, wait
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]
PHONE = {"width": 375, "height": 812}
UPDATE = {"v": "v1", "private": False, "update": {"version": "1.2.3", "mode": "pip"}}


def test_the_update_chip_sits_in_the_page_head_says_how_to_update_and_leaves_no_notice_row(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            READY,
            U("chip", "!!document.querySelector('#view-home .ks-update')", 8000),
            wait(400),
            E(
                "m",
                "(() => { const c = document.querySelector('#view-home .ks-update'); return [c.textContent.trim(), !!c.closest('.ks-pills'), !!document.querySelector('#notices')]; })()",
            ),
        ],
        init=[STUB, serve(version=UPDATE)],
    )
    text, in_pills, notice = out["by"]["m"]
    assert text == "How to update" and in_pills and not notice, out["by"]["m"]
    clean(out)


def test_the_hero_does_not_move_when_the_update_chip_arrives(tmp_path, url):
    # the same page with and without an update: the greeting sits at the same height
    tops = []
    for version in ({"v": "v1", "private": False, "update": None}, UPDATE):
        out = run(
            tmp_path,
            url,
            [
                READY,
                wait(1500),
                E(
                    "h1",
                    "Math.round(document.querySelector('#view-home h1').getBoundingClientRect().top)",
                ),
            ],
            init=[STUB, serve(version=version)],
        )
        tops.append(out["by"]["h1"])
    assert tops[0] == tops[1], tops


def test_a_long_live_region_sentence_does_not_widen_a_phone_page(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            READY,
            E("before", "document.documentElement.scrollWidth"),
            E(
                "say",
                "(document.querySelector('#announce').textContent = 'Copied /keepfold review. Paste it into Claude or another AI app to start. '.repeat(3), 1)",
            ),
            wait(200),
            E("after", "document.documentElement.scrollWidth"),
            E("overflow", "getComputedStyle(document.querySelector('.visually-hidden')).overflow"),
        ],
        init=page(),
        **PHONE,
    )
    assert out["by"]["after"] == out["by"]["before"] and out["by"]["overflow"] == "hidden"


@pytest.mark.parametrize("edition", ["student", "personal"])
def test_the_phone_tabs_are_home_brain_plus_chat_more_and_study_leads_the_more_sheet(
    tmp_path, url, edition
):
    out = run(
        tmp_path,
        url,
        [
            READY,
            E(
                "tabs",
                "[...document.querySelectorAll('.ks-tabs > .ks-tab, .ks-tabs > .ks-keep')].map((e) => e.getAttribute('aria-label') || e.textContent.trim())",
            ),
            E(
                "last",
                "!!(document.querySelector('main').compareDocumentPosition(document.querySelector('.ks-tabs')) & Node.DOCUMENT_POSITION_FOLLOWING)",
            ),
            click(".ks-tab[aria-haspopup]"),
            U("sheet", "!!document.querySelector('.ks-sheet .ks-item')"),
            E(
                "rows",
                "[...document.querySelectorAll('.ks-sheet .ks-item')].map((e) => e.textContent.trim())",
            ),
            E(
                "themes",
                "[...document.querySelectorAll('.ks-sheet .ks-theme button')].map((b) => [b.offsetWidth, b.offsetHeight])",
            ),
        ],
        init=[STUB, serve(home=home_data(edition=edition))],
        **PHONE,
    )
    by = out["by"]
    assert by["tabs"] == ["Home", "Brain", "Keep a thought", "Chat", "More"] and by["last"] is True
    assert (by["rows"][0] == "Study") is (edition == "student") and "Chat" not in by["rows"]
    assert by["themes"] == [[44, 44]] * 3  # a thumb's target in the sheet
    clean(out)


def test_the_phone_plus_is_neutral_glass_while_the_page_has_its_own_primary_button(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            READY,
            wait(500),
            E("alone", "getComputedStyle(document.querySelector('.ks-keep')).backgroundColor"),
            E(
                "add",
                "(() => { const b = document.createElement('button'); b.className = 'k-btn'; b.dataset.variant = 'primary'; b.textContent = 'Go'; document.querySelector('#view-home').append(b); return 1; })()",
            ),
            wait(200),
            E("with", "getComputedStyle(document.querySelector('.ks-keep')).backgroundColor"),
            E("glyph", "getComputedStyle(document.querySelector('.ks-keep')).color"),
        ],
        init=page(),
        **PHONE,
    )
    by = out["by"]
    assert by["alone"] != by["with"] and by["glyph"] != by["with"], (
        by
    )  # ember alone; neutral glass once the page has a primary


def test_the_dock_plus_names_its_key_and_shows_it_in_a_tip(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            READY,
            E("name", "document.querySelector('.ks-plus').getAttribute('aria-label')"),
            {"op": "move", "sel": ".ks-plus"},
            U("tip", "!!document.querySelector('.tip')", 4000),
            E("tip", "document.querySelector('.tip').textContent"),
        ],
        init=page(),
    )
    assert out["by"]["name"] == out["by"]["tip"] == f"Keep this, {MOD}+Enter"


@pytest.fixture
def hindi(monkeypatch):
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")


def test_hindi_labels_are_a_px_larger_than_the_latin_13_and_a_half(tmp_path, hindi, url):
    out = run(
        tmp_path,
        url,
        [
            READY,
            wait(800),
            E("px", "parseFloat(getComputedStyle(document.querySelector('.t-label')).fontSize)"),
        ],
        init=page(),
    )
    assert out["by"]["px"] >= 14.5


def test_the_sources_hold_the_phone_job_line_and_the_toast_margins():
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "web" / "src"
    base = (src / "base.css").read_text(encoding="utf-8")
    assert (
        ".job-cancel-label" in base and "text-overflow: ellipsis" in base
    )  # one line, Cancel an icon
    assert (
        ".toasts { left: 12px; right: 12px; width: auto; }" in base
    )  # a 12 px margin, not the screen edge
    assert (
        "overflow: hidden; white-space: nowrap; clip-path: inset(50%)" in base
    )  # .visually-hidden
    assert "toasts" not in (src / "dash" / "dash.css").read_text(
        encoding="utf-8"
    )  # the old full-bleed rule is gone
