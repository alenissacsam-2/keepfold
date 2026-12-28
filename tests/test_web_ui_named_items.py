# ruff: noqa: E501, F811
"""Five UI items from the 28 Dec review, each pinned by name in the real browser: a studying line closes the bracket it never
closed, the page keeps the dock's clearance, opaque fields and the busy cue, the palette footer divider is the crease token,
and a missed item's Retry is a bordered button. Each reads the element the item defines (class, role, label, computed style),
not a screenshot. The other items of that list are pinned by name already, in test_web_dash_brain.py
(the private lock and the due chip) and test_web_shell_layers.py (one verb, one row)."""

import pytest
from _web_dash_helpers import (  # noqa: F401  (fixtures)
    OPEN_PAL,
    READY,
    E,
    U,
    clean,
    page,
    run,
    url,
)
from _web_dash_home_tiles_helpers import NEEDS, student
from _web_dash_study_helpers import SKY, STUDY
from _web_dash_study_helpers import app as study_app
from _web_shell_helpers import wait
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_dash_home import app
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")

# the colour the browser resolves a probe to: a token read through var(), so a test compares the rendered value, not the token's name
PROBE = "(t) => { const i = document.createElement('i'); i.style.setProperty('background-color', `var(${t})`); document.body.append(i); const c = getComputedStyle(i).backgroundColor; i.remove(); return c; }"


# ---- W1.7: a studying line that is cut short never leaves a "(" open ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_studying_line_closes_a_bracket_it_never_closed(tmp_path, url):
    d = student()
    d["paths"][0]["current"]["step"] = (
        "Maths (Unit 1, with a very long aside that never closes the bracket at all"
    )
    out = run(
        tmp_path,
        url,
        [
            U("home", "!!document.querySelector('#view-home h1')"),
            wait(400),
            E(
                "whens",
                "[...document.querySelectorAll('.hm-studying .hm-when')].map((e) => e.textContent)",
            ),
        ],
        init=app(d, NEEDS),
    )
    whens = out["by"]["whens"]
    assert any(w.endswith("Maths…") for w in whens), whens  # the cut line ends before the bracket
    assert all(w.count("(") == w.count(")") for w in whens), whens
    clean(out)


# ---- W2.1: a docked page keeps its last line clear of the dock (the skirt and --ks-clear) ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_docked_page_keeps_its_last_line_clear_of_the_dock(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            READY,
            E("docked", "document.documentElement.hasAttribute('data-docked')"),
            E(
                "clear",
                "getComputedStyle(document.documentElement).getPropertyValue('--ks-clear').trim()",
            ),
            E("pad", "getComputedStyle(document.documentElement).scrollPaddingBottom"),
        ],
        init=page(),
        width=1280,
        height=800,
    )
    v = out["by"]
    assert v["docked"] is True and v["clear"] == "136px" and v["pad"] == "136px", v
    clean(out)


# ---- W2.7: fields have one opaque background; a busy button shows the busy cue ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_fields_take_the_opaque_field_background_and_a_busy_button_shows_a_cue(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            READY,
            E(
                "field",
                "(() => { const t = document.createElement('textarea'); const s = document.createElement('select'); document.querySelector('main').append(t, s); return [getComputedStyle(t).backgroundColor, getComputedStyle(s).backgroundColor]; })()",
            ),
            E("token", f"({PROBE})('--field-bg')"),
            E(
                "busy_btn",
                "(() => { const w = document.createElement('div'); w.className = 'rc-acts'; w.innerHTML = '<button class=\"k-btn\" aria-busy=\"true\">Yes</button>'; document.querySelector('main').append(w); return 1; })()",
            ),
            wait(400),
            E(
                "busy",
                "(() => { const b = document.querySelector('.rc-acts .k-btn[aria-busy=\"true\"]'); const s = getComputedStyle(b); return [s.opacity, s.cursor]; })()",
            ),
        ],
        init=page(),
    )
    v = out["by"]
    assert v["field"] == [v["token"], v["token"]], (
        v
    )  # textarea and select: the one field background
    assert v["busy"] == ["0.6", "progress"], (
        v
    )  # the busy button is dimmed and shows the progress cursor
    clean(out)


# ---- W2.9: the palette footer's divider is the crease token, not black ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_palette_footer_divider_is_the_crease_token_not_black(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            READY,
            *OPEN_PAL,
            E("divider", "getComputedStyle(document.querySelector('.pal-foot')).borderTopColor"),
            E("crease", f"({PROBE})('--hair-solid')"),
        ],
        init=page(),
    )
    v = out["by"]
    assert v["divider"] == v["crease"] and v["divider"] != "rgb(0, 0, 0)", v
    clean(out)


# ---- W6.5: a missed item's Retry is a small bordered secondary button ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_missed_item_has_a_bordered_secondary_retry_button(tmp_path, url):
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            E(
                "retry",
                "(() => { const b = document.querySelector('#view-study .st4-miss li button.k-btn'); if (!b) return null; const s = getComputedStyle(b); return [b.textContent.trim(), (b.getAttribute('aria-label') || '').startsWith('Retry: '), b.dataset.variant, s.boxShadow]; })()",
            ),
        ],
        init=study_app(),
    )
    v = out["by"]["retry"]
    assert v is not None and v[0] == "Retry" and v[1] is True, v
    # the secondary Btn draws its edge as a 1 px ring (kit.css: box-shadow 0 0 0 1px --hair2), not a text link
    assert v[2] == "secondary" and v[3] not in ("none", ""), v
    clean(out)
