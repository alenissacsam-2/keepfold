# ruff: noqa: E501, F811
"""The shared shell in the browser: axe over both entries, and the glass tiers (the sidebar, dock and tab bar are the only glass)."""

import pytest
from _web_dash_helpers import READY, STUB, URL, home_data, serve
from _web_shell_helpers import click, ev, run_page, until, wait
from a11y_harness import check_a11y
from test_app import call, fakes  # noqa: F401
from test_web_skeleton import live  # noqa: F401

pytestmark = pytest.mark.usefixtures("home", "fakes")

BLUR = "getComputedStyle(document.querySelector('.ks-side')).backdropFilter"
SOLID = "getComputedStyle(document.querySelector('.ks-side')).backgroundColor"


@pytest.mark.parametrize("hash_", ["#home", "#brain", "#study"])
@pytest.mark.parametrize("sky", ["day", "night"])
def test_the_dashboard_shell_has_no_axe_problem(live, tmp_path, hash_, sky):
    url = (URL % (live.port, live.token)) + f"&sky={sky}" + hash_
    r = check_a11y(
        url,
        tmp_path,
        ready_js="!!document.querySelector('#view-home h1')",
        init=[STUB, serve(home_data())],
    )
    assert r["problems"] == [], r["problems"]


@pytest.mark.parametrize("hash_", ["#chat", "#review", "#tonight", "#settings", "#settings/status"])
@pytest.mark.parametrize("sky", ["day", "night"])
def test_the_app_shell_has_no_axe_problem(live, tmp_path, hash_, sky):
    url = f"http://127.0.0.1:{live.port}/manage?t={live.token}&sky={sky}" + hash_
    r = check_a11y(url, tmp_path, ready_js="!!document.querySelector('main h1')")
    assert r["problems"] == [], r["problems"]


@pytest.mark.parametrize(
    "feature",
    [
        {"name": "prefers-reduced-transparency", "value": "reduce"},
        {"name": "forced-colors", "value": "active"},
    ],
)
def test_reduced_transparency_and_forced_colors_get_the_solid_tier(live, tmp_path, feature):
    url = (URL % (live.port, live.token)) + "&sky=day#home"
    steps = [{"op": "media", "features": [feature]}, READY, wait(300), ev(BLUR), ev(SOLID)]
    out = run_page(tmp_path, url, steps, init=[STUB, serve(home_data())], width=1440, height=900)
    blur, solid = out["vals"][-2:]
    assert blur == "none", blur
    assert solid not in ("rgba(0, 0, 0, 0)", "transparent"), solid


def test_the_default_sidebar_is_glass(live, tmp_path):
    url = (URL % (live.port, live.token)) + "&sky=day#home"
    out = run_page(
        tmp_path,
        url,
        [READY, wait(300), ev(BLUR)],
        init=[STUB, serve(home_data())],
        width=1440,
        height=900,
    )
    assert out["vals"][-1] != "none"


# The Brain key chip's forced-colours rule must win the cascade over the kit's later `.k-chip` colour. When it lost, CI's Chrome
# reported the night ink through -webkit-text-fill-color (axe reads that first): #f4f2f7 on white. With forced-color-adjust off, the
# chip's own colour shows the rule that won; it must be the system ButtonText, as a probe beside it.
KEY_INK = (
    "(() => { const s = new CSSStyleSheet(); s.replaceSync('.bk .bk-key-toggle, .kf-probe { forced-color-adjust: none !important; transition: none !important; }"
    " .kf-probe { color: ButtonText; }'); document.adoptedStyleSheets = [...document.adoptedStyleSheets, s];"
    " const t = document.querySelector('.bk-key-toggle'), p = document.createElement('span'); p.className = 'kf-probe'; t.parentElement.appendChild(p);"
    " return [getComputedStyle(t).color, getComputedStyle(p).color]; })()"
)


@pytest.mark.parametrize("sky", ["day", "night"])
def test_the_brain_key_chip_names_button_text_under_forced_colours(live, tmp_path, sky):
    url = (URL % (live.port, live.token)) + f"&sky={sky}#brain"
    steps = [
        READY,
        until("!!document.querySelector('.bk-key-toggle')", 8000),
        {"op": "media", "features": [{"name": "forced-colors", "value": "active"}]},
        wait(300),
        ev(KEY_INK),
    ]
    out = run_page(tmp_path, url, steps, init=[STUB, serve(home_data())], width=1440, height=900)
    chip, probe = out["vals"][-1]
    assert chip == probe, (chip, probe)


# Forced-colours fixes (the pfc audit, F1 to F7). Each rule is read back as a computed value beside a probe that names the system colour.
FORCED = {"op": "media", "features": [{"name": "forced-colors", "value": "active"}]}


def sys_color(name: str, prop: str = "color") -> str:
    """The computed colour of the system colour `name`, read from an unforced probe element."""
    return (
        f"(() => {{ const p = document.createElement('i'); p.style.cssText = 'forced-color-adjust: none; ' + {prop!r}.replace(/[A-Z]/g, (m) => '-' + m.toLowerCase()) + ': {name}';"
        f" document.body.appendChild(p); const v = getComputedStyle(p)['{prop}']; p.remove(); return v; }})()"
    )


def forced_page(tmp_path, live, hash_, ready, probe, *, dash=True, steps=()):
    base = (
        (URL % (live.port, live.token))
        if dash
        else f"http://127.0.0.1:{live.port}/manage?t={live.token}"
    )
    init = [STUB, serve(home_data())] if dash else []
    steps = [
        READY if dash else until("!!document.querySelector('main h1')"),
        until(ready, 8000),
        FORCED,
        wait(300),
        *steps,
        ev(probe),
    ]
    return run_page(
        tmp_path,
        base + "&sky=day" + hash_ if dash else base + hash_,
        steps,
        init=init,
        width=1440,
        height=900,
    )["vals"][-1]


def test_the_chosen_segment_keeps_its_label_under_forced_colours(live, tmp_path):
    # F1: with the pill's adjust off, a label left forced got a Canvas plate behind it, and HighlightText on Canvas vanished
    # the forced switch starts the label's 120 ms colour transition; a page that is ready early can still hold it at frame 0, so settle it first
    probe = "(() => { const b = document.querySelector('.k-seg > button[aria-checked=\"true\"]'); b.getAnimations().forEach((a) => a.finish()); const s = getComputedStyle(b); return [s.forcedColorAdjust, s.color]; })()"
    v = forced_page(
        tmp_path,
        live,
        "#brain",
        "!!document.querySelector('.k-seg > button[aria-checked=\"true\"]')",
        probe,
    )
    hl = forced_page(
        tmp_path, live, "#brain", "!!document.querySelector('.k-seg')", sys_color("HighlightText")
    )
    assert v == ["none", hl], (v, hl)


def add(html: str) -> str:
    """JS that puts `html` in the page (a state the demo data seldom reaches); the rule under test is pure cascade."""
    return f"(() => {{ const d = document.createElement('div'); d.innerHTML = {html!r}; document.body.appendChild(d); }})(), "


def test_the_brain_key_site_dot_is_canvas_text_under_forced_colours(live, tmp_path):
    # F3: a white square turned ButtonFace, the chip's own colour
    probe = (
        add('<span class="bk-key-site"></span>')
        + f"[getComputedStyle(document.querySelector('.bk-key-site')).backgroundColor, {sys_color('CanvasText', 'backgroundColor')}]"
    )
    bg, want = forced_page(tmp_path, live, "#brain", "!!document.querySelector('.bk-key')", probe)
    assert bg == want, (bg, want)


def test_the_vellum_pressed_chip_takes_system_colours_under_forced_colours(live, tmp_path):
    # U112: the vellum's own ink left the pressed chip light on the light plate under forced colours
    chip = "document.getElementById('vellum-chip')"
    probe = (
        add(
            '<div class="bk" data-vellum><span class="k-chip" aria-pressed="true" id="vellum-chip">Day</span></div>'
        )
        + f"[getComputedStyle({chip}).color, getComputedStyle({chip}).backgroundColor, {sys_color('Canvas')}, {sys_color('CanvasText', 'backgroundColor')}]"
    )
    fg, bg, want_fg, want_bg = forced_page(
        tmp_path, live, "#brain", "!!document.querySelector('.bk-key')", probe
    )
    assert (fg, bg) == (want_fg, want_bg), (fg, bg, want_fg, want_bg)


def test_the_grew_label_clears_the_counts_backplate_under_forced_colours(live, tmp_path):
    # F2: the forced backplate is as tall as the 84 px count's glyph box, and covered the label above it
    html = '<section class="hm-grew" data-tone="brain" style="width: 260px"><h2 class="t-label hm-grew-l">Your brain grew</h2><div class="hm-grew-row"><p class="t-display hm-grew-n">+11</p></div></section>'
    probe = add(html) + (
        "(() => { const r = document.createRange(); r.selectNodeContents(document.querySelector('.hm-grew-n'));"
        " return r.getBoundingClientRect().top - document.querySelector('.hm-grew-l').getBoundingClientRect().bottom; })()"
    )
    assert forced_page(tmp_path, live, "#home", "!!document.querySelector('.ks')", probe) >= 0


def test_a_ghost_button_is_underlined_under_forced_colours(live, tmp_path):
    # F5: transparent, borderless and plain looked like text (a bare one, so no screen's own underline rule hides the miss)
    probe = (
        add('<button id="kf-ghost" class="k-btn" data-variant="ghost">See all</button>')
        + "getComputedStyle(document.getElementById('kf-ghost')).textDecorationLine"
    )
    assert "underline" in forced_page(
        tmp_path, live, "#home", "!!document.querySelector('.k-btn')", probe, dash=False
    )


def test_the_palette_search_box_draws_a_highlight_ring_under_forced_colours(live, tmp_path):
    # F4: the box-shadow underline is dropped in forced colours, so only the caret showed
    probe = f"(() => {{ const s = getComputedStyle(document.querySelector('.pal-input')); return [s.outlineStyle, s.outlineColor, {sys_color('Highlight', 'outlineColor')}]; }})()"
    style, color, want = forced_page(
        tmp_path,
        live,
        "#home",
        "!!document.querySelector('.ks-search')",
        probe,
        steps=[click(".ks-search"), until("!!document.querySelector('.pal-input')")],
    )
    assert style == "solid" and color == want, (style, color, want)


# F6 and F7 are cascade rules on kit pieces that need a state a demo page seldom has (an app not found, a sheet open), so a throwaway element takes the real classes
def test_a_disabled_checkbox_and_the_scrim_name_system_colours_under_forced_colours(live, tmp_path):
    probe = (
        '(() => { const d = document.createElement(\'div\'); d.innerHTML = \'<label class="kr-label"><button class="k-box" data-disabled></button> x</label><div class="scrim"></div>\'; document.body.appendChild(d);'
        " const c = (e, p) => getComputedStyle(d.querySelector(e))[p], k = (n, p) => { const i = document.createElement('i'); i.style.cssText = 'forced-color-adjust: none; ' + p.replace(/[A-Z]/g, (m) => '-' + m.toLowerCase()) + ': ' + n; document.body.appendChild(i); return getComputedStyle(i)[p]; };"
        " return { box: [c('.k-box', 'borderTopColor'), k('GrayText', 'borderTopColor')], opacity: c('.k-box', 'opacity'), label: [c('.kr-label', 'color'), k('GrayText', 'color')],"
        " scrim: [c('.scrim', 'backgroundColor'), k('Canvas', 'backgroundColor')], scrimOpacity: c('.scrim', 'opacity') }; })()"
    )
    v = forced_page(tmp_path, live, "", "true", probe, dash=False)
    assert v["box"][0] == v["box"][1] and v["opacity"] == "1", v
    assert v["label"][0] == v["label"][1], v
    assert v["scrim"][0] == v["scrim"][1] and v["scrimOpacity"] == "0.6", v
