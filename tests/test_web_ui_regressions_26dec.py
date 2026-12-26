# ruff: noqa: E501, F811
"""Four layout and count regressions a visual check found on 26 Dec, each measured in the real browser:
Wrap-up leaves no hole beside a short tile, a Needs card counts the set its headline counts, the welcome guide
keeps its footer clear of its content, and Home's last row scrolls clear of the dock."""

import pytest
from _web_dash_helpers import E, U, run, url  # noqa: F401  (fixtures)
from _web_dash_home_tiles_helpers import HOME, NEEDS, VIEW, student
from _web_needs_helpers import (
    QUIET,
    READY_CARDS,
    N,
    clean,
    pending,
    play,
    stub,
    today,
    tonight,
    view,
)
from _web_setup_helpers import base, wg_page, wg_variant  # noqa: F401  (fixtures)
from _web_shell_helpers import ev, live, until, wait  # noqa: F401  (fixtures)
from test_app import fakes  # noqa: F401  (a fixture)
from test_web_dash_home import app
from test_web_wrapup_card import seeded_grid

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

# the gap above each tile of a column, by the tile's left edge (the tiles are the wrap-up's direct children)
GAPS = """(() => {
  const cols = {};
  for (const e of document.querySelectorAll('#s-tonight .wu > *')) { const b = e.getBoundingClientRect(); (cols[Math.round(b.left)] ||= []).push(b); }
  return Object.values(cols).map((c) => c.sort((a, b) => a.top - b.top).slice(1).map((b, i) => Math.round(b.top - c[i].bottom)));
})()"""


def test_wrap_up_flows_down_two_columns_with_no_hole_beside_a_short_tile(tmp_path, url):
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight()),
            stub("/api/activity", seeded_grid()),
            *QUIET,
            {"op": "reload"},
            until(
                "!!document.querySelector('#activity .wa-c[role=gridcell]') && !!document.querySelector('#tomorrow')",
                8000,
            ),
            N("gaps", GAPS),
        ],
        width=1440,
        height=900,
    )
    clean(out)
    gaps = out["n"]["gaps"]
    assert len(gaps) == 2, gaps  # two columns, side by side
    assert all(g <= 48 for col in gaps for g in col), gaps


# ---- the Needs card counts what its headline counts ----


def _two_wait_one_can_wait():
    """Three open cards, two of them in Today's 5: the lead says "2 need you. 1 can wait.", so the counter reads "of 2"."""
    return view(pending=[pending(1), pending(2), pending(3)], today=today("p1", "p2"), count=2)


def test_the_needs_page_counter_counts_the_cards_its_lead_counts(tmp_path, url):
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", _two_wait_one_can_wait()),
            {"op": "reload"},
            READY_CARDS,
            N("lead", "document.querySelector('.rq-lead').textContent"),
            N("pos", "document.querySelector('.rq-pos .t-data').textContent"),
        ],
    )
    clean(out)
    assert out["n"]["lead"].startswith("2 need you") and out["n"]["pos"] == "1 of 2"


def test_the_home_card_counter_counts_the_waiting_set_too(tmp_path, url):
    v = {
        **VIEW,
        "count": 2,
        "today": VIEW["today"][:3],
    }  # three answerable cards, two of them waiting
    out = run(
        tmp_path,
        url,
        [U("ready", HOME), E("h", "document.querySelector('#needs-h').textContent")],
        init=app(
            student(),
            NEEDS.replace(
                "window.__view = " + __import__("json").dumps(VIEW),
                "window.__view = " + __import__("json").dumps(v),
            ),
        ),
    )
    assert out["by"]["h"] == "Needs you · 1 of 2"


# ---- the welcome guide: the body scrolls above a fixed footer ----

GUIDE = """(() => { const b = document.querySelector('#welcome .dsheet-body'), f = document.querySelector('#welcome .dsheet-foot'), m = document.querySelector('#welcome .wg-more-t');
  b.scrollTop = b.scrollHeight; const fb = b.getBoundingClientRect(), ff = f.getBoundingClientRect(), mb = m.getBoundingClientRect();
  return { gap: Math.round(ff.top - fb.bottom), more: Math.round(ff.top - mb.bottom), over: b.scrollHeight - b.clientHeight }; })()"""


@pytest.mark.parametrize("height", [900, 768])
def test_the_welcome_footer_never_covers_more_choices(tmp_path, url, base, height):
    p = wg_variant(base, vault=1)
    out = wg_page(tmp_path, url, p, [wait(800), ev(GUIDE)], cfg={"width": 1440, "height": height})
    clean(out)
    g = out["v"][0]  # the sheet has finished unfolding
    assert g["gap"] >= 0 and g["more"] >= 0, (
        g
    )  # scrolled to the end, the last control sits above the footer
    if height == 900:
        assert g["over"] <= 1, g  # step 1 fits a 900 px window without scrolling


# ---- Home's last row scrolls clear of the dock (desktop) and the tab bar (phone) ----

CLEAR = """(() => { scrollTo(0, document.documentElement.scrollHeight);
  const bar = [...document.querySelectorAll('.ks-dock, .ks-tabs')].find((e) => getComputedStyle(e).display !== 'none').getBoundingClientRect();
  const last = [...document.querySelectorAll('#home > *')].filter((e) => e.getBoundingClientRect().height > 0).pop().getBoundingClientRect();
  return Math.round(bar.top - last.bottom); })()"""


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (1280, 700), (390, 844)])
def test_the_last_home_row_scrolls_clear_of_the_dock(tmp_path, url, width, height):
    out = run(
        tmp_path,
        url,
        [U("ready", HOME), {"op": "wait", "ms": 600}, E("room", CLEAR)],
        init=app(student(), NEEDS),
        width=width,
        height=height,
    )
    assert out["by"]["room"] >= 16, out["by"]["room"]
