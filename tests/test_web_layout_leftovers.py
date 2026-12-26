# ruff: noqa: E501, F811
"""Four layout leftovers, each measured in the real browser in English, Hindi and Malayalam: the reader sheet leaves the
dock whole, the hero line never sits under the update notice (phone), no Welcome step-1 row overflows its box, and the
Connect paste block scrolls inside itself, never the page sideways."""

import json

import pytest
from _web_connect_helpers import connect_payload, cpage
from _web_dash_helpers import STUB, E, U, run, serve, url  # noqa: F401  (url: a fixture)
from _web_dash_library_helpers import app, lib_home
from _web_setup_helpers import act, base, wg_page, wg_variant  # noqa: F401  (base: a fixture)
from _web_shell_helpers import ANIMS_DONE, UP, click, until, until_skip, wait
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]
HERO_HIT = "['#view-home h1', '#view-home .ks-lead'].map((s) => { const e = document.querySelector(s), r = e.getBoundingClientRect(), h = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !!h && e.contains(h); })"
LANGS = ["en", "hi", "ml"]
PAGE_WIDE = "document.scrollingElement.scrollWidth <= innerWidth"
OPEN_ALL = "document.querySelectorAll('.cn-what .st-more').forEach((b) => b.click()); 0"
WIDE = "[...document.querySelectorAll('#main *')].filter((e) => e.checkVisibility() && e.getBoundingClientRect().right > innerWidth + 0.5).map((e) => e.tagName + '.' + e.className).slice(0, 8)"
BOX = "(e) => { const r = e.getBoundingClientRect(); return { l: r.left, t: r.top, r: r.right, b: r.bottom }; }"


@pytest.fixture
def manage(live):
    return UP % (live.port, live.token)


@pytest.fixture
def lang(request, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_LANG", request.param)
    return request.param


@pytest.mark.parametrize("lang", LANGS, indirect=True)
def test_the_reader_stops_above_the_dock_and_the_dock_stays_whole(tmp_path, url, lang):
    out = run(
        tmp_path,
        url,
        [
            until("!!document.querySelector('#home .hm-kept .hm-open')", 15000),
            wait(500),
            click("#home .hm-kept .hm-open"),
            U("open", "!!document.querySelector('#reader')"),
            wait(700),
            E(
                "m",
                f"(() => {{ const box = {BOX}, r = document.querySelector('#reader'), d = document.querySelector('.ks-dock'), b = d.getBoundingClientRect(),"
                " top = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);"
                " return { reader: box(r), dock: box(d), hit: !!top && d.contains(top) }; })()",
            ),
        ],
        init=app(lib_home()),
        width=1280,
        height=800,
    )
    m = out["by"]["m"]
    assert m["reader"]["b"] <= m["dock"]["t"], m  # the sheet ends above the dock
    assert m["hit"] is True, m  # and the dock is what a click at its centre reaches


@pytest.mark.parametrize("lang", LANGS, indirect=True)
def test_the_hero_line_never_sits_under_the_update_notice_on_a_phone(tmp_path, url, lang):
    inst = {"v": "v1", "private": False, "update": {"version": "1.2.3", "mode": "installer"}}
    out = run(
        tmp_path,
        url,
        [
            until("!!document.querySelector('#view-home h1')", 15000),
            U("chip", "!!document.querySelector('#view-home .ks-update')", 8000),
            wait(500),
            E("m", HERO_HIT),
        ],
        init=app(lib_home(), "window.__stub['/api/home/version'] = " + json.dumps(inst) + ";"),
        width=375,
        height=812,
    )
    assert out["by"]["m"] == [True, True], out["by"][
        "m"
    ]  # what sits at the middle of the greeting and of the line under it is that text itself


# step 1 of the welcome guide: every row of the step fits its box
ROWS = "(() => [...document.querySelectorAll('#welcome *')].filter((e) => e.clientWidth > 0 && e.scrollWidth > e.clientWidth && getComputedStyle(e).overflowX === 'visible' ? e.scrollWidth > e.clientWidth : false).map((e) => e.tagName + '.' + e.className + ' ' + e.scrollWidth + '>' + e.clientWidth))()"


@pytest.mark.parametrize("width", [1280, 375])
@pytest.mark.parametrize("lang", LANGS, indirect=True)
def test_no_row_of_welcome_step_one_overflows_its_box(tmp_path, manage, base, lang, width):
    out = wg_page(
        tmp_path,
        manage,
        wg_variant(base, vault=1),
        [
            wait(500),
            until_skip(ANIMS_DONE),
            {"op": "eval", "js": ROWS},
        ],  # the slide-in is a 12 px translate: it is over before a row is measured
        cfg={"width": width, "height": 800},
    )
    assert out["v"][0] == [], out["v"][0]


@pytest.mark.parametrize("lang", LANGS, indirect=True)
def test_the_connect_paste_block_scrolls_inside_itself_never_the_page_sideways(
    tmp_path, manage, lang
):
    long = "https://example.com/" + "a-very-long-path-with-no-break/" * 4
    out = cpage(
        tmp_path,
        manage,
        connect_payload(instructions="Use Keepfold at the start of every chat. " + long),
        [
            wait(300),
            act(OPEN_ALL),
            wait(600),
            E("page", PAGE_WIDE),
            E("wide", WIDE),
        ],
        width=375,
        height=812,
    )
    assert out["v"] == [True, []], out["v"]
