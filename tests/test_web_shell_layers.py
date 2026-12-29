# ruff: noqa: E501, F811
"""The app shell in the real browser: receipts, busy buttons, glass, axe, palette and the space slot.
Part 3 of 3; the shared setup is in _web_shell_helpers.py."""

import json
import re

import pytest
from _web_shell_helpers import (  # noqa: F401  (fixtures)
    BUSINESS,
    CTRL_K,
    IDLE,
    LAB,
    NEEDS,
    READY,
    ROOT,
    SRC,
    STUB,
    TOASTS,
    YOU,
    _job,
    click,
    ev,
    key,
    run_page,
    until,
    until_skip,
    url,
    wait,
)
from test_app import (  # noqa: F401  (a fixture)
    call,
    fakes,
)
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


# ---- receipts (X3), the busy button, and axe over the states the harness does not reach ----

RECEIPT = {
    "id": "r2",
    "text": "Claude saved “Exam plan”.",
    "toast": True,
    "undone": False,
    "events": ["e2"],
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_new_receipt_toasts_with_undo_the_first_answer_only_remembers_and_too_late_says_so(
    tmp_path, url
):
    look = "document.dispatchEvent(new Event('visibilitychange')); 0"

    def receipts(*items, undo_for=3600):
        body = json.dumps({"receipts": list(items), "undo_for": undo_for})
        return {"op": "eval", "js": f"window.__stub['/api/receipts'] = {body}; 0", "skip": True}

    old = {**RECEIPT, "id": "r1", "text": "Old save."}
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            wait(800),
            ev(TOASTS),  # the page just opened: the first answer is only remembered
            receipts(old, RECEIPT),
            {"op": "eval", "js": look, "skip": True},
            until("document.querySelectorAll('.toast').length === 1", 4000),
            ev(TOASTS),
            ev("document.querySelector('.toast .k-btn').textContent"),
            {
                "op": "eval",
                "js": "window.__stub['/api/receipts/undo'] = {kept: 2}; 0",
                "skip": True,
            },
            click(".toast .k-btn"),
            until(
                "document.querySelector('.toast-msg') && document.querySelector('.toast-msg').textContent.startsWith('Undone')",
                4000,
            ),
            ev(TOASTS),
            ev("window.__calls.filter((c) => c === 'POST /api/receipts/undo').length"),
            # an undo that comes too late
            receipts(
                old, RECEIPT, {**RECEIPT, "id": "r3", "text": "Another save."}, undo_for=0.001
            ),
            {"op": "eval", "js": look, "skip": True},
            until(
                "[...document.querySelectorAll('.toast-msg')].some((m) => m.textContent === 'Another save.')",
                4000,
            ),
            wait(500),
            click(".toast:not([data-ending-style]) .k-btn"),
            until(
                "[...document.querySelectorAll('.toast-msg')].some((m) => m.textContent.startsWith('Too late'))",
                4000,
            ),
            ev("[...document.querySelectorAll('.toast-msg')].map((m) => m.textContent)"),
        ],
        init=[
            STUB,
            "window.__stub['/api/receipts'] = {receipts: ["
            + json.dumps(old)
            + "], undo_for: 3600};",
        ],
        limit=120,
    )
    v = out["vals"]
    assert v[1] == []
    assert v[3] == ["Claude saved “Exam plan”."] and v[4] == "Undo"
    assert v[6] == ["Undone. 2 changes made since were kept."] and v[7] == 1
    assert (
        v[9] is True
        and "Too late to undo here; the Saves list in Today’s wrap-up still can." in v[10]
    )
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_busy_button_marks_itself_ignores_a_second_click_and_is_never_disabled(tmp_path, url):
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-busy')"),
            ev(
                "(() => { const b = document.querySelector('#st-busy'); b.click(); b.click(); return [b.getAttribute('aria-busy'), b.disabled, document.body.dataset.busy, b.textContent]; })()"
            ),  # both clicks and the read in one task: two pointer clicks apart can outlast the 700 ms on a slow runner
            until("!document.querySelector('#st-busy').hasAttribute('aria-busy')", 4000),
            click("#st-busy"),
            wait(100),
            ev("document.body.dataset.busy"),
        ],
        init=[STUB],
    )
    v = out["vals"]
    assert v[1] == [
        "true",
        False,
        "1",
        "Do something slow",
    ]  # the label stays; one call, never disabled
    assert v[3] == "2"  # once it settled, a click works again
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


def _axe_script() -> str:
    from a11y_harness import AXE

    return AXE.read_text(encoding="utf-8")


# axe audits the settled page: an entrance fade still running under load reads every text as low contrast
AXE_RUN = """(document.getAnimations().forEach((a) => { const t = a.effect && a.effect.getComputedTiming(); if (t && t.endTime !== Infinity) a.finish(); }), axe.run(document, { resultTypes: ['violations'] }).then((r) => r.violations.filter((v) => ['serious', 'critical'].includes(v.impact))
  .map((v) => v.id + ' (' + v.impact + '): ' + v.nodes.map((n) => n.target.join(' ')).join(' | '))))"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_axe_finds_nothing_serious_in_the_folded_sidebar_the_job_line_a_toast_and_an_open_dialog(
    tmp_path, url, scheme
):
    state = lambda js: {"op": "eval", "js": js + "; 0", "skip": True}  # noqa: E731
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-toast')"),
            state(_axe_script()),
            until_skip("!!document.querySelector('.ks-side a[href=\"#review\"] .k-badge')"),
            wait(300),
            ev(AXE_RUN),  # the sidebar open, Needs you counted
            click(".ks-fold[aria-label='Fold the sidebar']"),
            wait(200),
            ev(AXE_RUN),  # folded: icon only, dot on the icon
            state(
                "window.__stub['/api/job'] = "
                + _job(
                    progress={
                        "step": 3,
                        "steps": 5,
                        "label": "checking titles",
                        "done": 42,
                        "total": 100,
                        "pct": 42,
                        "overall": 48,
                        "eta_s": 130,
                    }
                )
                + "; document.dispatchEvent(new Event('visibilitychange'))"
            ),
            until("document.querySelector('#jobline').hasAttribute('data-determinate')", 3000),
            # one toast and nothing left of the one it replaced (limit 1: the old one leaves aria-hidden with its close button still in the tree until its 160 ms out is done)
            click("#st-toast"),
            until_skip(
                "document.querySelectorAll('.toast').length === 1 && document.getAnimations().every((a) => !(a.effect.target && a.effect.target.closest && a.effect.target.closest('.toast')))"
            ),
            ev(AXE_RUN),  # a stepped job line and a toast
            click("#st-error"),
            until_skip(
                "document.querySelectorAll('.toast').length === 1 && !document.querySelector('.toast[data-ending-style]') && document.getAnimations().every((a) => !(a.effect.target && a.effect.target.closest && a.effect.target.closest('.toast')))"
            ),
            ev(AXE_RUN),  # an error toast: every axe rule is on
            {
                "op": "eval",
                "js": "document.querySelector('#st-hold').click(); 1",
                "skip": True,
            },  # a bare click opens the confirm dialog
            until("!!document.querySelector('.dialog')"),
            wait(600),
            ev(AXE_RUN),  # an open hold dialog
            key("Escape", "Escape", 27),
            wait(400),
            click(".toast-x"),
            wait(600),
            {"op": "viewport", "w": 320, "h": 700},
            wait(400),
            ev(AXE_RUN),  # the tab bar
        ],
        init=[STUB, BUSINESS + NEEDS],
        scheme=scheme,
        limit=150,
    )
    assert [v for v in out["vals"] if isinstance(v, list)] == [[]] * 6, out["vals"]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


GLASS = """(() => {
  const s = (sel) => { const e = document.querySelector(sel); if (!e) return null; const c = getComputedStyle(e); return [c.backdropFilter, c.backgroundColor, c.transitionProperty]; };
  return { sheet: s('#st-popup'), scrim: s('.sheet-scrim'), toast: s('.toast'), side: s('.ks-side'), card: s('#st-card') };
})()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_glass_stays_on_floating_layers_in_two_tiers_and_a_card_is_matte_and_the_scrim_is_a_solid_tint(
    tmp_path, url
):
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-card')"),
            click("#st-toast"),
            until_skip("!!document.querySelector('.toast')"),
            until_skip(IDLE, 10000),
            ev(GLASS),  # a toast on the page: nothing covers it, so it is glass
            click("#st-sheet"),
            until("!!document.querySelector('#st-popup')"),
            until_skip(IDLE, 10000),
            click("#st-sheet-toast"),
            until_skip("document.querySelectorAll('.toast').length > 0"),
            until_skip(IDLE, 10000),
            ev(GLASS),  # a toast over an open sheet
        ],
        init=[STUB],
    )
    page_toast, over = out["vals"][1], out["vals"][3]
    # Tier 2 (small floating chrome, Chromium): the SVG refraction, then a 10 px blur at saturate(150%) under an 80 % card tint
    tier2 = 'url("#kf-glass") blur(10px) saturate(1.5)'
    # the toast's tint is the 80 % glass mixed 40:60 into the card: 92 % (an 80 % toast ghosted the tile under its words)
    toast_tint = "color(srgb 1 0.992157 0.984314 / 0.92)"
    # Tier 1 (a panel that holds text: the sidebar, the menus, the sheets): an 18 px frost at saturate(140%), never refraction
    tier1 = "blur(18px) saturate(1.4)"
    assert page_toast["toast"][0] == tier2 and page_toast["toast"][1] == toast_tint
    assert (
        page_toast["side"][0] == tier1 and page_toast["side"][1] == "rgba(255, 255, 255, 0.8)"
    )  # the sidebar floats: frosted glass
    assert page_toast["card"][0] == "none"  # no glass on a card
    # a sheet holds reading content, so it is matte (the card, no blur) under a solid-tint scrim (28 % ink, no blur); a toast over it keeps its glass
    assert (
        over["sheet"][0] == "none"
        and over["sheet"][1] == "rgb(255, 253, 251)"
        and over["scrim"][0] == "none"
        and over["scrim"][1] == "rgba(23, 21, 28, 0.28)"
    )
    assert over["toast"][0] == tier2 and over["toast"][1] == toast_tint
    assert "filter" not in over["sheet"][2] and "filter" not in over["toast"][2]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


def test_the_glass_falls_back_to_the_solid_sheet_for_reduced_transparency_more_contrast_and_forced_colours():
    css = (SRC / "shell" / "tokens.css").read_text(encoding="utf-8")
    assert re.search(
        r"@media \(prefers-reduced-transparency: reduce\), \(prefers-contrast: more\) \{\s*:root:root:root \{ --glass-bg: var\(--cardbg\); --glass-blur: none;",
        css,
    )
    assert re.search(
        r"@media \(forced-colors: active\) \{\s*:root:root:root:root \{ --glass-bg: Canvas; --glass-blur: none;",
        css,
    )
    # Tier 0 also solidifies the shell's own glass chrome
    assert re.search(
        r"\.k-glass \{ background: var\(--cardbg\); box-shadow: 0 0 0 1px var\(--edge\); \}",
        css,
    )
    assert not re.search(
        r"(?<!backdrop-)\bfilter\s*:", css
    )  # nothing applies or animates a plain filter on a glass layer
    # glass is only on the floating layers: the CSS names them, never the frame, the bars, the cards or the drawers
    assert not re.search(r"\.(rail|topbar|tabbar|icard|rcard|slip-paper|drawer)\b", css)
    # the shell's floating chrome takes the one .k-glass class; the matte kit (tile, chip, button) never does
    kit = (SRC / "kit" / "kit.css").read_text(encoding="utf-8")
    assert "backdrop-filter" not in kit and "k-glass" not in kit


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_axe_finds_nothing_serious_in_the_tab_bar_and_the_open_you_sheet(tmp_path, url, scheme):
    state = lambda js: {"op": "eval", "js": js + "; 0", "skip": True}  # noqa: E731
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-toast')"),
            state(_axe_script()),
            {"op": "viewport", "w": 390, "h": 844},
            until("getComputedStyle(document.querySelector('.ks-tabs')).display === 'grid'"),
            wait(300),
            ev(AXE_RUN),
            click(YOU),
            until("!!document.querySelector('.ks-sheet')"),
            wait(700),
            ev(AXE_RUN),
            ev(
                "[document.activeElement.closest('.ks-sheet') !== null, document.querySelectorAll('.ks-sheet a').length]"
            ),
            key("Escape", "Escape", 27),
            until("!document.querySelector('.ks-sheet')", 4000),
        ],
        init=[STUB, BUSINESS + NEEDS],
        scheme=scheme,
        limit=150,
    )
    v = [x for x in out["vals"] if isinstance(x, list)]
    assert (
        v[0] == [] and v[1] == [] and v[2][0] is True and v[2][1] == 3
    )  # Needs you, Wrap-up and Settings (Home, Brain and Chat are in the bar)
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- addendum: the owner's UI rules (13 Dec) ----


def test_the_theme_color_metas_the_motion_durations_and_the_text_wrap_are_in_the_sources():
    web = ROOT / "web"
    for f in ("index.html", "capture.html", "dash.html"):  # Gave the dashboard the same ink bar
        t = (web / f).read_text(encoding="utf-8")
        assert (
            '<meta name="theme-color" media="(prefers-color-scheme: light)" content="#141414">' in t
            and '<meta name="theme-color" media="(prefers-color-scheme: dark)" content="#0C0C0B">'
            in t
        )
    theme = (SRC / "shell" / "tokens.css").read_text(encoding="utf-8")
    assert (
        "--duration-drawer: 240ms" in theme
        and "--duration-sheet: 280ms" in theme
        and "--duration-sheet-out: 200ms" in theme
    )
    assert "h1, h2, h3 { text-wrap: balance; }" in theme and "p { text-wrap: pretty; }" in theme
    assert (
        theme.count("--glass-bg: rgb(30 28 35 / 0.8)") == 1
        and theme.count("--tx-soft: #a9a5b6") == 1
        and theme.count("@apply kf-night;") == 2
    )  # said once, applied by the class rule and the system rule
    assert not re.search(
        r"--ease-spring",
        "".join(p.read_text(encoding="utf-8") for p in SRC.glob("*.css")),
    )  # never on a button, press, sheet or tab


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_theme_is_three_way_and_a_flip_turns_transitions_off_while_the_window_cross_fades(
    tmp_path, url
):
    key = "localStorage.getItem('keepfold-theme')"
    look = (
        "[document.documentElement.dataset.theme || null, "
        + key
        + ", document.documentElement.classList.contains('theme-flip')]"
    )

    def looks(want):  # the flip class goes in a frame (a throttled one on a loaded runner is slow)
        return until_skip(
            f"JSON.stringify({look}) === {json.dumps(json.dumps(want, separators=',:'))}"
        )

    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            until("!!document.querySelector('.ks-theme')"),
            ev(look),
            click(".ks-theme [aria-label='Dark']"),
            # the change runs inside a root view transition (a 300 ms cross-fade, theme.ts): wait for the flip class to go
            ev(
                "new Promise((r) => { const t0 = performance.now(); const f = () => { const v = "
                + look
                + "; if (!v[2] || performance.now() - t0 > 4000) r(v); else setTimeout(f, 50); }; f(); })"
            ),
            click(".ks-theme [aria-label='System']"),
            looks([None, None, False]),
            ev(look),
            ev(
                "document.querySelector('.ks-theme [aria-checked=\"true\"]').getAttribute('aria-label')"
            ),
            {"op": "viewport", "w": 390, "h": 844},
            until("getComputedStyle(document.querySelector('.ks-tabs')).display === 'grid'"),
            {"op": "eval", "js": "location.hash = '#settings/appearance'; 0", "skip": True},
            until("!!document.querySelector('#row-theme .k-seg button')"),
            wait(400),
            click("#row-theme .k-seg button:nth-child(3)"),
            looks(["dark", "night", False]),
            ev(look),
            ev(
                "[...document.querySelectorAll('#row-theme .k-seg button')].map((b) => b.textContent + ':' + b.getAttribute('aria-checked'))"
            ),
            click("#row-theme .k-seg button:nth-child(1)"),
            looks([None, None, False]),
            ev(look),
        ],
        init=[STUB],
        scheme="light",
    )
    v = out["vals"]
    assert v[2] == [None, None, False]  # following the system
    assert v[3] == [
        "dark",
        "night",
        False,
    ]  # chosen; the flip class is gone when the cross-fade ends
    assert (
        v[4] == [None, None, False] and v[5] == "System"
    )  # System removes the key; the control shows System checked
    assert v[8] == ["dark", "night", False] and v[9] == ["System:false", "Light:false", "Dark:true"]
    assert v[10] == [None, None, False]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


TYPE = "(() => { const i = document.querySelector('.apal-input'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, %s); i.dispatchEvent(new Event('input', {bubbles: true})); return i.value; })()"


ROWS_P = "[...document.querySelectorAll('.apal [role=group]')].map((g) => [g.getAttribute('aria-label'), [...g.querySelectorAll('[role=option]')].map((r) => r.textContent)])"


SPACES = "window.__stub['/api/business'] = {edition: 'business', spaces: [{id: 'a', name: 'Team notes', access: 'Everyone', count: 120}, {id: 'b', name: 'Legal', access: 'Admins', count: 8}]};"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_palette_runs_actions_grouped_by_verb_filters_asks_and_remembers_recents(tmp_path, url):
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            CTRL_K,
            until("!!document.querySelector('.apal')"),
            ev(ROWS_P),
            ev(TYPE % json.dumps("review")),
            # Enter before the list is filtered runs the first row of the whole list; before the input has focus it runs nothing
            until_skip(
                "[...document.querySelectorAll('.apal [role=option]')].some((r) => r.textContent === 'Ask Chat: review') && document.activeElement === document.querySelector('.apal-input')"
            ),
            ev(ROWS_P),
            key("Enter", "Enter", 13),
            until("document.querySelector('main h1').textContent === 'Needs you'"),
            until("!document.querySelector('.apal')", 4000),
            CTRL_K,
            until("!!document.querySelector('.apal')"),
            ev(ROWS_P),
            ev(
                "[document.documentElement.dataset.input, getComputedStyle(document.querySelector('.apal')).transitionProperty.split(', ')]"
            ),
            key("Escape", "Escape", 27),
            until("!document.querySelector('.apal')", 4000),
            ev("document.querySelector('.apal-scrim')"),
        ],
        init=[STUB, NEEDS],
    )
    v = out["vals"]
    groups = [g[0] for g in v[2]]
    assert groups == ["Capture", "Go to", "Chat", "Open"], (
        groups
    )  # grouped by verb, no Recent yet, no Switch space
    rows = [r for g in v[2] for r in g[1]]
    assert len(rows) == len(set(rows)), rows  # no destination twice
    assert ["Add a note"] in [g[1] for g in v[2]]
    goto = dict(v[2])["Go to"]
    assert "Connect AI apps" in goto and "Needs you" in goto and "Today\u2019s wrap-up" in goto
    assert not any(
        r.startswith("Open Settings") or r == "Start review" for r in rows
    )  # one verb, one row
    assert (
        [g[0] for g in v[4]] == ["Go to", "Ask"]
        and v[4][-1][1] == ["Ask Chat: review"]
        and "Needs you" in v[4][0][1]
    )  # filtered (the old words stay keywords); the Ask row on any text
    assert [g[0] for g in v[8]][0] == "Recent" and v[8][0][1][0] in (
        "Start review",
        "Go to Needs you",
        "Needs you",
    )  # what ran is first next time
    assert (
        v[9][0] == "key" and "opacity" in v[9][1] and "transform" not in v[9][1]
    )  # opened by a key: a fade and no movement
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_space_slot_shows_only_for_a_business_with_more_than_one_space_and_the_palette_switches(
    tmp_path, url
):
    one = run_page(
        tmp_path,
        url + "#status",
        [READY, wait(400), ev("!!document.querySelector('.space-slot')")],
        init=[STUB, BUSINESS],
    )
    assert one["vals"][1] is False  # a business with no spaces list: hidden
    plain = run_page(
        tmp_path,
        url + "#status",
        [READY, wait(400), ev("!!document.querySelector('.space-slot')")],
        init=[STUB, SPACES.replace("business", "student")],
    )
    assert plain["vals"][1] is False  # not a business: hidden
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            until("!!document.querySelector('.space-slot')"),
            ev("document.querySelector('.space-trigger').textContent"),
            CTRL_K,
            until("!!document.querySelector('.apal')"),
            ev(TYPE % json.dumps("legal")),
            until_skip(
                "document.activeElement.classList.contains('apal-input') && (document.querySelector('.apal [role=option][aria-selected=true]') || {}).textContent?.includes('Legal')"
            ),  # Enter runs the selected row from the input: wait until the dialog has focused it (a slow runner focuses it late) and the filter has put Legal on the row
            key("Enter", "Enter", 13),
            until("!document.querySelector('.apal')", 4000),
            wait(200),
            ev(
                "[document.querySelector('.space-trigger').textContent, localStorage.getItem('keepfold-space')]"
            ),
        ],
        init=[STUB, SPACES],
    )
    v = out["vals"]
    assert v[2] == "Team notes" and v[6] == ["Legal", "b"]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_sidebar_and_the_tab_bar_mark_the_current_place_and_follow_a_click(tmp_path, url):
    current = "[...document.querySelectorAll('.ks-side [aria-current=page]')].map((a) => a.textContent.trim())"
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            ev(current),
            click(".ks-side a[href='#chat']"),
            wait(200),
            ev(current),
            click(".ks-side a[href='#review']"),
            wait(200),
            ev(current),
            {"op": "viewport", "w": 390, "h": 844},
            until("getComputedStyle(document.querySelector('.ks-tabs')).display === 'grid'"),
            click(".ks-tab[href='#chat']"),
            wait(400),
            ev(
                "[...document.querySelectorAll('.ks-tabs [aria-current]')].map((a) => a.textContent.trim())"
            ),
            click(YOU),
            until("!!document.querySelector('.ks-sheet')"),
            wait(300),
            click(".ks-sheet a[href='#review']"),
            until("document.querySelector('main h1').textContent === 'Needs you'"),
            wait(300),
            ev(
                "[...document.querySelectorAll('.ks-tabs [aria-current]')].map((a) => a.textContent.trim())"
            ),
        ],
        init=[STUB, BUSINESS + NEEDS],
    )
    v = out["vals"]
    assert v[1] == ["Vault & Settings"]  # a sub-page lights its place, not the sub-page
    assert v[2] == ["Chat"] and v[3] == ["Needs you, 3 waiting"]  # one pill, never two
    assert v[5] == ["Chat"]  # the bar follows a click
    assert v[8] == [
        "More3, 3 waiting"
    ]  # a place only the More sheet holds marks More (with the count it carries)
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


def test_the_shell_chrome_is_fixed_glass_that_stays_still_while_pages_cross_fade_unless_motion_is_reduced():
    css = (SRC / "shell" / "shell.css").read_text(encoding="utf-8")
    tok = (SRC / "shell" / "tokens.css").read_text(encoding="utf-8")
    # the sidebar, the dock and the tab bar keep their place across `/` and `/manage`; only the page cross-fades
    for name in ("ks-side", "ks-dock", "ks-tabs"):
        assert f"view-transition-name: {name}" in css
    assert re.search(
        r"@media \(prefers-reduced-motion: no-preference\) \{ @view-transition \{ navigation: auto; \} \}",
        tok,
    )
    assert "animation-timeline" not in css  # no scroll-driven rule on the chrome
    # what the old phone top bar said stays reachable: the one privacy pill names every automatic call that is on (its tooltip and
    # a screen reader; the visible words are the shared "Kept on this computer", "Local" on a phone)
    badge = (SRC / "LocalBadge.tsx").read_text(encoding="utf-8")
    pill = (SRC / "shell" / "Privacy.tsx").read_text(encoding="utf-8")
    assert "Local, plus {apps}" in badge and "Connected AI apps: {n}" in badge
    assert "Kept on this computer" in pill and "t('Local')" in pill and "<PrivacyPill" in badge


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_manage_page_wears_the_same_privacy_pill_and_private_lock_as_home_and_the_phone_says_more_and_has_search(
    tmp_path, url
):
    pills = "[...document.querySelectorAll('.ks-pills > *')].filter((e) => e.offsetParent !== null).map((e) => [e.tagName, e.getAttribute('aria-label') || (e.querySelector('#lb-net') || e).textContent.trim(), !!e.querySelector('svg')])"
    look = "(() => { const p = document.querySelector('#local-badge'); const s = getComputedStyle(p); return [s.boxShadow, p.className]; })()"
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            until("!!document.querySelector('#local-badge')"),
            ev(pills),
            ev(look),
            {"op": "viewport", "w": 390, "h": 800},
            until("getComputedStyle(document.querySelector('.ks-tabs')).display === 'grid'"),
            wait(200),
            ev(pills),
            ev(
                "[...document.querySelectorAll('.ks-tabs .ks-tab')].map((t) => t.textContent.trim())"
            ),
            ev(
                "(() => { const b = document.querySelector('.ks-pills button[aria-label=\"Search or do\"]'); return !!b && b.offsetWidth >= 40; })()"
            ),
        ],
        init=[STUB],
    )
    v = out["vals"]
    # desktop: the Private lock, then the pill with its lock glyph and the same words Home says; neutral, no ember ring
    assert v[2] == [
        ["BUTTON", "Show private items", True],
        ["BUTTON", "Kept on this computer", True],
    ]
    assert "255, 91, 54" not in v[3][0] and "k-pill" in v[3][1]
    # phone: a search button, the compact pill (lock and "Local"), the lock moves into the More sheet; the fourth tab is More
    assert [x[1] for x in v[5]] == ["Search or do", "Local"]
    assert v[6][-1] == "More" and "You" not in v[6]
    assert v[7] is True
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# 4.3-4: the palette's selection pill glides between rows for a pointer (a layoutId pill, spring `lens`) and jumps under reduced motion or a key
PILL = "(() => { const p = document.querySelector('.apal-pill'), r = document.querySelector('.apal [aria-selected=true]'); return [!!p, document.querySelectorAll('.apal-pill').length, Math.round(p.getBoundingClientRect().top - r.getBoundingClientRect().top)]; })()"

AFTER_FRAMES = (
    "new Promise((ok) => { let n = 3; const f = () => (--n ? requestAnimationFrame(f) : ok("
    + PILL
    + ")); requestAnimationFrame(f); })"
)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("reduced", [False, True])
def test_the_palette_selection_pill_glides_for_a_pointer_and_jumps_when_reduced(
    tmp_path, url, reduced
):
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            CTRL_K,
            until("!!document.querySelector('.apal-row')"),
            {
                "op": "eval",
                "js": "window.dispatchEvent(new Event('pointerdown')); 0",
                "skip": True,
            },  # Ctrl+K left the input mode on key: a pointer takes it back
            {"op": "move", "sel": ".apal-row:nth-of-type(2)"},
            wait(600),
            {"op": "move", "sel": ".apal-group:nth-of-type(2) .apal-row:nth-of-type(3)"},
            wait(40),
            # mid-flight: the pill has not reached the row yet (unless reduced: it jumps on the next frames; a Mac runner with no GPU paints the glass
            # palette slowly, so wait for three frames instead of a clock time, a glide still shows after them)
            ev(PILL if not reduced else AFTER_FRAMES),
            wait(900),
            ev(PILL),  # settled: one pill, on the selected row
            ev("document.querySelector('.apal-row[aria-selected=true]').textContent"),
        ],
        init=[STUB, NEEDS],
        reduced=reduced,
    )
    mid, done = out["vals"][-3], out["vals"][-2]
    assert done[:2] == [True, 1] and abs(done[2]) <= 1
    assert (abs(mid[2]) <= 1) if reduced else (abs(mid[2]) > 3), mid
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0
