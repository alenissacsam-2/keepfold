# ruff: noqa: E501, F811
"""The dashboard shell in the real browser: root page, places, keys and the palette.
Part 1 of 3; the shared setup is in _web_dash_helpers.py."""

import re
from pathlib import Path

import pytest
from _web_dash_helpers import (  # noqa: F401  (fixtures)
    EYES,
    OPEN,
    OPEN_PAL,
    PAGES,
    PLACES,
    READY,
    SEL,
    STUB,
    TABS,
    E,
    U,
    clean,
    focus_new,
    home_data,
    page,
    run,
    serve,
    type_text,
    url,
)
from _web_shell_helpers import click, ev, key, run_page, until, wait
from test_app import (  # noqa: F401  (a fixture)
    call,
    fakes,
)
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

from keepfold import dashboard
from keepfold.app import server

pytestmark = pytest.mark.usefixtures("home", "fakes")


ROOT = Path(__file__).resolve().parents[1]


DASH_SRC = ROOT / "web" / "src" / "dash"


# A headless page draws a frame only when something asks for one, and an animation or a starting style moves on only at a frame:
# read after these, not after a fixed wait, or a fade that has not been drawn yet looks still running (or a palette still at scale .98).
FRAMES = "new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(1))))"
SETTLED = (
    "new Promise((r) => { const t0 = performance.now(); const f = () => (!document.getAnimations().some((a) => !a.effect.target.closest('.ks-side, .ks-mascot')"
    " && (!a.timeline || a.timeline.constructor === DocumentTimeline)) || performance.now() - t0 > 3000 ? r(1) : requestAnimationFrame(f)); requestAnimationFrame(f); })"
)


WEB = server.WEB


CTRL, MOD_K = 2, {"op": "key", "key": "k", "code": "KeyK", "vk": 75, "mod": 2}


FOCUS = "document.activeElement.id || document.activeElement.tagName"


SHOWN = "[...document.querySelectorAll('section.dpanel')].filter((p) => !p.hidden).map((p) => p.id)"


# ---- the files and the route (no browser) ----


def test_the_root_serves_the_dashboard_under_the_app_csp_with_the_templating_filled(live):
    st, _, raw, r = call(live, "GET", f"/?t={live.token}", token=False)
    assert st == 200 and r.getheader("Content-Security-Policy") == server.CSP
    assert (
        r.getheader("Content-Type") == "text/html; charset=utf-8"
        and r.getheader("Cache-Control") == "no-store"
    )
    assert (
        b"{{" not in raw
        and f'src="./next.js?v={server.build_id()}"'.encode() in raw
        and f'href="./next.css?v={server.build_id()}"'.encode() in raw
    )
    assert server.reopen().encode() in raw
    for name, ctype in (("dash.js", server._JS), ("dash.css", server._CSS)):
        st, _, body, r = call(live, "GET", f"/{name}?t={live.token}", token=False)
        assert (
            st == 200 and body == (WEB / name).read_bytes() and r.getheader("Content-Type") == ctype
        )
    # without the key in the link, none goes into the page
    raw = call(live, "GET", "/", token=False)[2]
    assert (
        live.token.encode() not in raw
        and f"next.js?v={server.build_id()}".encode() in raw
        and b"{{" not in raw
    )
    assert call(live, "GET", "/api/home", token=False)[0] == 401  # the API still needs the key


def test_the_root_shows_the_read_only_banner_once_like_manage(live, monkeypatch):
    monkeypatch.setattr(type(live), "banner", lambda self: b'<p class="readonly">R</p>')
    raw = call(live, "GET", f"/?t={live.token}", token=False)[2]
    assert (
        raw.count(b'<p class="readonly">R</p>') == 1 and b"{{READONLY}}" not in raw
    )  # the template's slot only: no second banner


def test_the_dash_build_is_one_self_contained_script_with_no_inline_code_and_no_fetched_url():
    html = (WEB / "dash.html").read_text(encoding="utf-8")
    assert re.findall(r"<script\b[^>]*>", html) == [
        '<script type="application/json" id="strings">',
        '<script type="module" blocking="render" crossorigin src="./dash.js?v={{V}}">',
    ]
    assert (
        "<style" not in html
        and 'style="' not in html
        and "{{READONLY}}" in html
        and 'data-reopen="{{REOPEN}}"' in html
    )
    js = (WEB / "dash.js").read_text(encoding="utf-8")
    assert (
        not re.search(r"^\s*import[\s{*]", js, re.MULTILINE) and "import(" not in js
    )  # one file: the snapshot inlines it in one <script>
    assert not re.search(r"\beval\s*\(|new\s+Function\b|\bFunction\s*\(", js)
    assert not re.search(r"\b(XMLHttpRequest|WebSocket|sendBeacon|importScripts|EventSource)\b", js)
    assert not re.search(r"setAttribute\(\s*[`'\"]style", js)
    # cmdk brings Radix Dialog, and with it RemoveScroll's <style> injector as dead code: Command.Dialog
    # is never rendered (the page tests count zero style elements at run time)
    assert "<Command.Dialog" not in "".join(
        p.read_text(encoding="utf-8") for p in DASH_SRC.glob("*.ts*")
    )
    assert len(re.findall(r"\bfetch\(", js)) == 1
    assert [
        p.name
        for p in sorted(DASH_SRC.glob("*.ts*"))
        if re.search(r"\bfetch\(", p.read_text(encoding="utf-8"))
    ] == ["api.ts"]
    css = (WEB / "dash.css").read_text(encoding="utf-8")
    # four fonts (Mona Sans latin and latin-ext, Anek Devanagari and Malayalam; the Brain title face is gone), then the sky's inline noise tile (a data: URI: the dashboard CSP has no 'self'); nothing fetched
    assert (
        re.findall(r"url\(\./fonts/[^)]+\)", css) and len(re.findall(r"url\((?!data:)", css)) == 4
    )
    assert len(re.findall(r"url\(data:", css)) == 1 and "url(#" not in css


def test_both_pages_paint_a_static_shell_that_a_snapshot_drops():
    """The rail's outline sits in #root before the script runs, so a page change never shows a bare
    sky, and the entry script blocks the first paint (a page change keeps the old page until the new
    one is drawn; without it Chrome drops the cross-page view transition and logs an error). A
    snapshot has its data inline and draws at once: no shell, no render block."""
    for name in ("dash.html", "index.html"):
        html = (WEB / name).read_text(encoding="utf-8")
        assert html.count("data-static-shell") == 1 and 'aria-hidden="true"' in html, name
        assert 'blocking="render" crossorigin src=' in html, name
        assert html.index("data-static-shell") > html.index('id="root"'), name
    snap = dashboard.render_dash_snapshot({"pages": []})
    assert "<!--static-shell" not in snap and '<div class="ks" data-static-shell' not in snap
    assert 'class="ks-ghost' not in snap and "ks-ghost ks-ghost" not in snap
    assert 'blocking="render"' not in snap


def test_no_html_sink_anywhere_in_the_dashboard_source():
    sinks = re.compile(
        r"dangerouslySetInnerHTML|innerHTML|outerHTML|insertAdjacentHTML|document\.write|createContextualFragment|eval\s*\(|new Function"
    )
    files = sorted(DASH_SRC.glob("*.ts*")) + [ROOT / "web" / "src" / "dash.tsx"]
    assert len(files) >= 10
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert not sinks.search(text), p.name
        assert "<style" not in text and 'style="' not in text, p.name
    for html in (ROOT / "web" / "dash.html", WEB / "dash.html"):
        assert "<style" not in html.read_text(encoding="utf-8")


# ---- 1. tabs ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_places_click_and_the_hash_is_a_replace_state_and_old_addresses_land_somewhere_real(
    tmp_path, url
):
    out = run_page(
        tmp_path,
        url,
        [
            READY,
            ev(TABS),
            ev(SEL),
            ev("location.hash"),
            ev("history.length"),
            click(".ks-side a[href='#brain']"),
            ev(SEL),
            ev("location.hash"),
            ev(SHOWN),
            ev("history.length"),
            ev("document.querySelector('#view-brain').getAttribute('aria-labelledby')"),
            ev(PLACES + ".map((a) => a.getAttribute('aria-current'))"),
            # hashchange shows the place; an unknown name falls back to Home; Library is the Brain, Ideas a Home card
            {
                "op": "eval",
                "js": "location.hash = '#library'; new Promise((r) => setTimeout(() => r([location.hash, "
                + SEL
                + "]), 150))",
            },
            {
                "op": "eval",
                "js": "location.hash = '#ideas'; new Promise((r) => setTimeout(() => r([location.hash, "
                + SEL
                + "]), 150))",
            },
            {
                "op": "eval",
                "js": "location.hash = '#nowhere'; new Promise((r) => setTimeout(() => r([location.hash, "
                + SEL
                + "]), 150))",
            },
            ev(
                "[...document.querySelectorAll('h1')].filter((h) => h.offsetParent).map((h) => h.textContent)"
            ),
            ev("history.length"),
        ],
        init=page(),
    )
    v = out["vals"]
    assert v[1] == ["Home", "Brain", "Study"]
    assert v[2] == "Home" and v[3] == ""  # boot: no hash, so Home, and the address stays clean
    assert (
        v[5] == "Brain" and v[6] == "#brain" and v[7] == ["view-brain"] and v[8] == v[4]
    )  # replaceState: no new step
    assert v[9] == "h-brain" and v[10] == [None, "page", None]
    assert (
        v[11] == ["#brain", "Brain"] and v[12] == ["#home", "Home"] and v[13] == ["#home", "Home"]
    )
    assert re.fullmatch(
        r"Good (morning|afternoon|evening), Asha", v[14][0]
    )  # Home's h1 is the greeting (by the clock)
    clean(out)
    # You, Timeline and Help are pages of the app group: the live page follows them in place (the sections.ts aliases), with no document load
    route = (DASH_SRC / "route.ts").read_text(encoding="utf-8")
    assert "location.replace" not in route and "OTHER" not in route
    aliases = (DASH_SRC.parent / "sections.ts").read_text(encoding="utf-8")
    assert (
        "you: 'about'" in aliases
        and "timeline: 'tonight'" in aliases
        and "help: 'settings'" in aliases
    )
    out = run_page(
        tmp_path,
        url,
        [
            READY,
            {"op": "eval", "js": "window.__same = 1; location.hash = '#timeline'; 0", "skip": True},
            until(
                "location.hash === '#tonight' && !!document.querySelector('main h1:not([hidden] *)')",
                15000,
            ),
            ev(
                "[window.__same, location.hash, document.querySelector('main h1:not([hidden] *)').textContent]"
            ),
        ],
        init=[STUB],
    )
    assert out["vals"][-1] == [
        1,
        "#tonight",
        "Today\u2019s wrap-up",
    ]  # the same document: the sentinel survived


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_sidebar_is_the_apps_too_every_row_is_a_hash_link_and_the_active_row_is_neutral(
    tmp_path, url
):
    out = run_page(
        tmp_path,
        url,
        [
            READY,
            ev(
                "[...document.querySelectorAll('.ks-side a.ks-item')].map((a) => [a.textContent.trim(), a.getAttribute('href')])"
            ),
            ev(
                "[...document.querySelectorAll('.ks-side .ks-item[aria-current=page]')].map((a) => [getComputedStyle(a).backgroundColor, getComputedStyle(a, '::after').content])"
            ),
            ev("document.querySelector('.ks-side').getBoundingClientRect().width"),
            ev("document.querySelector('.ks-side').getAttribute('class')"),
            ev(
                "[document.querySelector('.ks-side .ks-search').textContent, document.querySelector('.ks-side kbd').textContent]"
            ),
        ],
        init=page(),
    )
    v = out["vals"]
    assert v[1] == [
        ["Home", "#home"],
        ["Brain", "#brain"],
        ["Chat", "#chat"],
        ["Study", "#study"],
        ["Needs you", "#review"],
        ["Wrap-up", "#tonight"],
        ["Vault & Settings", "#settings"],
    ]
    assert len(v[2]) == 1 and v[2][0][1] in (
        "none",
        "normal",
    )  # one lit pill, and no ember dot on it
    assert v[3] == 246 and "k-glass" in v[4] and v[5] == ["Search or doCtrl K", "Ctrl K"]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_boot_reads_the_hash_and_a_section_change_scrolls_to_the_top(tmp_path, url):
    out = run_page(
        tmp_path,
        url + "#brain",
        [
            READY,
            until("!!document.querySelector('#view-brain')"),
            ev(SEL),
            ev("location.hash"),
            {
                "op": "eval",
                "js": "document.querySelector('#view-brain').style.setProperty('height', '3000px'); window.scrollTo(0, 500); window.scrollY",
            },
            click(".ks-side a[href='#home']"),
            wait(100),
            ev("window.scrollY"),
        ],
        init=page(),
    )
    v = out["vals"]
    assert v[2:4] == ["Brain", "#brain"] and v[4] == 500 and v[5] == 0
    clean(out)


# L44: Back across the two groups (the dashboard's Brain -> the app's Settings -> Back) is meant to land where the Brain was scrolled (shell/scroll.ts).
# Reading found that neither router calls leave() on a crossing (dash/route.ts and route.ts skip it, each saying the other saved it), so the
# position is never saved and Back lands at the top. Non-strict: it passes the day a crossing saves its scroll.
@pytest.mark.xfail(reason="L44: no router saves the scroll when the group is left", strict=False)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_back_across_groups_restores_the_scroll_position(tmp_path, url):
    out = run_page(
        tmp_path,
        url + "#brain",
        [
            READY,
            until("!!document.querySelector('#view-brain')"),
            {
                "op": "eval",
                "js": "document.querySelector('#view-brain').style.setProperty('height', '3000px'); window.scrollTo(0, 500); window.scrollY",
            },
            click(".ks-side a[href='#settings']"),
            wait(300),
            ev("location.hash"),
            {
                "op": "eval",
                "js": "history.back(); new Promise((r) => setTimeout(() => r([location.hash, window.scrollY]), 400))",
            },
        ],
        init=page(),
    )
    v = out["vals"]
    assert v[2] == 500 and v[3] == "#settings" and v[4] == ["#brain", 500]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_study_is_absent_for_a_personal_edition_and_its_hash_falls_back_to_home(tmp_path, url):
    out = run_page(
        tmp_path,
        url + "#study",
        [
            until("!!document.querySelector('#view-home')"),
            ev(TABS),
            ev("!!document.querySelector('#view-study')"),
            ev("[location.hash, " + SEL + "]"),
            key("2", "Digit2", 50),
            ev(SEL),  # 1 and 2 without Study: 2 is Brain
            key("3", "Digit3", 51),
            ev(SEL),  # no 3rd place
            ev("document.querySelectorAll('.ks-tabs a, .ks-tabs button').length"),
            ev(
                "[...document.querySelectorAll('.ks-side a.ks-item')].map((a) => a.textContent.trim())"
            ),
        ],
        init=[STUB, serve(home_data(edition="personal"))],
    )
    v = out["vals"]
    assert v[1] == ["Home", "Brain"] and v[2] is False
    assert v[3] == ["#home", "Home"] and v[4] == "Brain" and v[5] == "Brain"
    assert v[7] == [
        "Home",
        "Brain",
        "Chat",
        "Needs you",
        "Wrap-up",
        "Vault & Settings",
    ]  # the memory edition: no Study
    clean(out)
    out = run_page(
        tmp_path,
        url,
        [until("!!document.querySelector('#view-home')"), ev(TABS)],
        init=[STUB, serve(home_data(edition="business"))],
    )
    assert "Study" not in out["vals"][1]
    out = run_page(
        tmp_path,
        url,
        [until("!!document.querySelector('#view-home')"), ev(TABS)],
        init=[STUB, serve(home_data(studies=False))],
    )
    assert "Study" not in out["vals"][1]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_digits_switch_sections_except_with_a_modifier_while_typing_with_the_palette_open_or_in_the_brain(
    tmp_path, url
):
    plain = key("3", "Digit3", 51)
    out = run_page(
        tmp_path,
        url,
        [
            READY,
            plain,
            ev(SEL),
            key("8", "Digit8", 56),
            ev(SEL),
            {"op": "key", "key": "2", "code": "Digit2", "vk": 50, "mod": 2},
            ev(SEL),  # Ctrl+2 is the browser's
            {"op": "key", "key": "2", "code": "Digit2", "vk": 50, "mod": 1},
            ev(SEL),  # Alt+2
            # typing in an input, a textarea, a select and a contentEditable: no switch
            focus_new("input", id="x-in"),
            key("2", "Digit2", 50),
            ev(SEL),
            focus_new("textarea", id="x-ta"),
            key("2", "Digit2", 50),
            ev(SEL),
            focus_new("div", id="x-ce", contentEditable="true"),
            key("2", "Digit2", 50),
            ev(SEL),
            # inside the brain map: its own keys (+ - 0 and the arrows)
            focus_new("div", id="x-bh", className="bk-view", tabIndex=0),
            key("2", "Digit2", 50),
            ev(SEL),
            focus_new("div", id="x-bv", className="bk-view", tabIndex=0),
            key("2", "Digit2", 50),
            ev(SEL),
            # outside all of those, the digit works again; with the palette open it does not
            {"op": "eval", "js": "document.activeElement.blur(); document.body.focus(); 1"},
            key("2", "Digit2", 50),
            ev(SEL),
            {
                "op": "eval",
                "js": "document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true })); 1",
            },
            until(OPEN),
            {
                "op": "eval",
                "js": "document.querySelector('.pal-input').blur(); document.body.dispatchEvent(new KeyboardEvent('keydown', { key: '3', bubbles: true })); new Promise((r) => setTimeout(() => r("
                + SEL
                + "), 100))",
            },
        ],
        init=page(),
    )
    v = out["vals"]
    assert v[1] == "Study" and v[2] == "Study"  # 3 is Study; there is no 8th place
    assert v[3] == "Study" and v[4] == "Study"  # Ctrl and Alt: nothing
    assert (
        v[6] == v[8] == v[10] == v[12] == v[14] == "Study"
    )  # input, textarea, contentEditable, the brain map (twice)
    assert v[16] == "Brain"  # a plain 2 works again
    assert v[19] == "Brain"  # the palette is open: 4 does not switch
    clean(out)


ITEMS = "[...document.querySelectorAll('[cmdk-item]')].map((o) => o.textContent)"


PICKED = "[...document.querySelectorAll('[cmdk-item]')].findIndex((o) => o.getAttribute('aria-selected') === 'true')"


HEADINGS = "[...document.querySelectorAll('[cmdk-group-heading]')].map((h) => h.textContent)"


# ---- 2. the palette ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_ctrl_k_and_the_button_open_the_palette_tab_stays_arrows_clamp_and_esc_returns_focus(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            READY,
            click(".ks-side a[href='#brain']"),
            wait(400),  # the Brain's stage dims in over 200 ms: the palette opens after it
            E(
                "settled", SETTLED
            ),  # (drawn frames finish it: the page's own fades are over before the palette opens)
            E("opener", "document.activeElement.getAttribute('href')"),
            {**MOD_K},
            U("open", OPEN),
            E("focus", "document.activeElement.classList.contains('pal-input')"),
            E(
                "role",
                "[document.querySelector('.palette').getAttribute('role'), document.querySelector('.palette').getAttribute('aria-modal')]",
            ),
            E(
                "input",
                "(() => { const i = document.querySelector('.pal-input'); return [i.getAttribute('role'), !!i.getAttribute('aria-controls'), i.getAttribute('aria-label')]; })()",
            ),
            # an empty query shows the sections only, each with its digit key as text
            E("empty_heads", HEADINGS),
            E("empty_items", ITEMS),
            E(
                "no_anim",
                "document.getAnimations().filter((a) => !a.effect.target.closest('.ks-side, .ks-mascot') && (!a.timeline || a.timeline.constructor === DocumentTimeline) && a.effect.getKeyframes().some((k) => Object.keys(k).some((p) => /transform|translate|scale|clipPath/.test(p)))).length",
            ),
            key("Tab", "Tab", 9),
            E("tab1", "document.activeElement.classList.contains('pal-input')"),
            {"op": "key", "key": "Tab", "code": "Tab", "vk": 9, "mod": 8},
            E("tab2", "document.activeElement.classList.contains('pal-input')"),  # Shift+Tab
            # arrows clamp: no wrap at either end
            E("sel0", PICKED),
            key("ArrowUp", "ArrowUp", 38),
            E("up_at_top", PICKED),
            *[key("ArrowDown", "ArrowDown", 40) for _ in range(12)],
            E("down_at_end", PICKED),
            E("n_items", "document.querySelectorAll('[cmdk-item]').length"),
            key("Escape", "Escape", 27),
            U("closed", "!document.querySelector('.palette')"),
            U("eyes_idle", "document.querySelector('.ks-mascot .mascot').dataset.state === 'idle'"),
            E("back", "document.activeElement.getAttribute('href')"),
            # the search button opens it too, and Esc returns focus to the button
            click(".ks-search"),
            U("open2", OPEN),
            E(
                "btn_attrs",
                "(() => { const b = document.querySelector('.ks-search'); return [b.getAttribute('aria-keyshortcuts'), b.getAttribute('aria-haspopup')]; })()",
            ),
            key("Escape", "Escape", 27),
            U("closed2", "!document.querySelector('.palette')"),
            E("back2", "document.activeElement.className.split(' ').includes('ks-search')"),
            # Cmd+K and Ctrl+K work inside a text field too
            focus_new("input", id="x-in"),
            {"op": "key", "key": "k", "code": "KeyK", "vk": 75, "mod": 4},
            U("open3", OPEN),
            E("focus3", "document.activeElement.classList.contains('pal-input')"),
            key("Escape", "Escape", 27),
            U("closed3", "!document.querySelector('.palette')"),
            E("back3", FOCUS),
            {**MOD_K},
            U("open4", OPEN),
        ],
        init=page(),
    )
    v = out["by"]
    assert v["opener"] == "#brain" and v["focus"] is True and v["role"] == ["dialog", "true"]
    assert v["input"] == ["combobox", True, "Search pages, sections and commands"]
    # an empty query: the newest notes (when there are any), two actions, then the three places the
    # dashboard owns, each with its digit as a keycap, then the app's four (plain links)
    assert v["empty_heads"][-2:] == ["Actions", "Sections"]
    assert set(v["empty_heads"]) <= {"Recent", "Actions", "Sections"}
    assert (
        v["empty_items"][-9:]
        == [
            "Start review",
            "Switch to the night theme",
            *(f"{t}{i}" for i, t in enumerate(["Home", "Brain", "Study"], 1)),
            "Chat",
            "Needs you",
            "Wrap-up",
            "Vault & Settings",
        ][-9:]
    )
    assert v["no_anim"] == 0  # opened by a key: a fade only, nothing moves
    assert v["tab1"] is True and v["tab2"] is True  # Tab stays on the search box
    assert (
        v["sel0"] == 0 and v["up_at_top"] == 0 and v["down_at_end"] == v["n_items"] - 1
    )  # clamped, no wrap
    assert v["back"] == "#brain"  # focus returns to the opener
    assert v["btn_attrs"] == ["Control+K", "dialog"] and v["back2"] is True
    assert v["focus3"] is True and v["back3"] == "x-in"
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_enter_opens_a_section_copies_a_command_and_opens_a_page(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            READY,
            # a section: the first row for "study" is Study; Enter goes there and the palette closes
            *OPEN_PAL,
            *type_text("study", settle=False),
            key("Enter", "Enter", 13),
            U("closed1", "!document.querySelector('.palette')"),
            E("sec", SEL),
            # a command: the Commands group, Enter copies it and a toast says Copied.
            *OPEN_PAL,
            *type_text("doctor"),
            U("cmds", "document.querySelectorAll('[cmdk-item]').length === 1"),
            E("heads", HEADINGS),
            E("cmd_rows", ITEMS),
            key("Enter", "Enter", 13),
            U("closed2", "!document.querySelector('.palette')"),
            U(
                "toast",
                "document.querySelector('.toast') && document.querySelector('.toast').textContent.includes('Copied.')",
            ),
            E("copied", "window.__copied"),
            # a page: Enter at once after typing (the debounce is flushed) opens the page's reader
            *OPEN_PAL,
            *type_text("series", settle=False),
            key("Enter", "Enter", 13),
            U("closed3", "!document.querySelector('.palette')"),
            E("reader", "document.body.dataset.reader"),
            E("sec_after", SEL),
            # a mouse click on a row runs it too
            *OPEN_PAL,
            *type_text("rust"),
            U("rust", "document.querySelectorAll('[cmdk-item]').length === 1"),
            click("[cmdk-item]"),
            U("closed4", "!document.querySelector('.palette')"),
            E("reader2", "document.body.dataset.reader"),
        ],
        init=page(),
    )
    v = out["by"]
    assert v["sec"] == "Study" and v["heads"] == ["Commands"]
    assert v["cmd_rows"] == ["keepfold doctorCopyCheck the setup"] and v["copied"] == [
        "keepfold doctor"
    ]
    assert (
        v["reader"] == "notes/series" and v["sec_after"] == "Study" and v["reader2"] == "notes/rust"
    )
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_palette_groups_pages_with_kind_region_and_snippet_and_says_when_nothing_matches(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            READY,
            *OPEN_PAL,
            *type_text("limit"),
            U(
                "pages",
                "document.querySelectorAll('[cmdk-group-heading]').length > 0 && document.querySelector('[cmdk-group-heading]').textContent === 'Pages'",
            ),
            E("heads", HEADINGS),
            E("rows", ITEMS),
            E("eyes", EYES),
            E("foot", "document.querySelector('.pal-foot').textContent"),
            # the first page for "limit" matches by title; Series only by its body, so it shows a snippet without [[ ]] or markup
            E("n", "document.querySelectorAll('[cmdk-item]').length"),
            {"op": "eval", "js": "document.querySelector('.pal-input').select(); 1"},
            *type_text("converges", settle=False),
            U("snip_ready", f"({ITEMS}).length === 1 && ({ITEMS})[0].includes('converges')"),
            E("snip_row", ITEMS),
            {"op": "eval", "js": "document.querySelector('.pal-input').select(); 1"},
            *type_text("zzzz"),
            U("none", "!!document.querySelector('.pal-empty')"),
            E("empty", "document.querySelector('.pal-empty').textContent"),
            E("empty_items", "document.querySelectorAll('[cmdk-item]').length"),
            key("Escape", "Escape", 27),
            U("closed", "!document.querySelector('.palette')"),
            # reopened, the last query is still there, selected
            *OPEN_PAL,
            E(
                "again",
                "[document.querySelector('.pal-input').value, document.querySelector('.pal-input').selectionStart, document.querySelector('.pal-input').selectionEnd]",
            ),
        ],
        init=page(),
    )
    v = out["by"]
    assert (
        v["heads"] == ["Pages"]
        and v["rows"][0] == "Limits and continuityConceptMathsHow a function behaves near a point."
    )
    assert v["eyes"] == "recall" and v["foot"] == "Enter opens, arrows move, Esc closes."
    # Series has no summary: the line is the body around the match, with no [[ ]], link target or Markdown mark
    assert (
        len(v["snip_row"]) == 1
        and v["snip_row"][0].startswith("SeriesNoteMaths")
        and "converges" in v["snip_row"][0]
    )
    assert (
        not re.search(r"\[\[|notes/limits|#", v["snip_row"][0])
        and "Limits decide" in v["snip_row"][0]
    )
    assert v["empty"] == "Nothing matches. Try fewer words." and v["empty_items"] == 0
    assert v["again"] == ["zzzz", 0, 4]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_palette_under_reduced_motion_only_fades_and_the_scrim_and_popup_hold_no_movement(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            READY,
            *OPEN_PAL,
            E("frames", FRAMES),
            E(
                "anims",
                "document.getAnimations().filter((a) => !a.effect.target.closest('.ks-side, .ks-mascot') && a.effect.getKeyframes().some((k) => Object.keys(k).some((p) => /transform|translate|scale|clipPath/.test(p)))).length",
            ),
            E(
                "css",
                "[getComputedStyle(document.querySelector('.palette')).transitionProperty, getComputedStyle(document.querySelector('.pal-scrim')).transitionProperty, getComputedStyle(document.querySelector('.palette')).animationName]",
            ),
            E(
                "shadow",
                "getComputedStyle(document.querySelector('.palette')).boxShadow !== 'none'",
            ),
            E("w", "Math.round(document.querySelector('.palette').getBoundingClientRect().width)"),
            key("Escape", "Escape", 27),
            U("gone", "!document.querySelector('.palette')"),
            # nothing loops once it is closed: a finished fade (the home tile arriving late on a slow runner) stays listed, so only an endless one counts
            E(
                "after_close",
                "document.getAnimations().filter((a) => a.effect.getComputedTiming().iterations === Infinity).length",
            ),
            {"op": "viewport", "w": 500, "h": 700},
            *OPEN_PAL[:1],
            U("again", OPEN),
            wait(200),
            E("frames2", FRAMES),
            E(
                "w500",
                "[Math.round(document.querySelector('.palette').getBoundingClientRect().width), document.documentElement.offsetWidth]",
            ),
        ],
        init=page(),
        reduced=True,
    )
    v = out["by"]
    # reduced motion: no animation, no keyframes, and nothing that moves in the transitions (the fade stays, tokens.css)
    assert (
        v["anims"] == 0 and v["css"][2] == "none"
    )  # nothing moves (the 120 ms fades of the box and its scrim stay)
    # opened by a key it has no transition at all; opened by a pointer it would fade (never move)
    assert "transform" not in v["css"][0] and "transform" not in v["css"][1]
    assert (
        v["shadow"] is True and v["w"] == 560 and v["w500"][0] == v["w500"][1]
    )  # 560 px wide, full width under 600
    assert v["after_close"] == 0
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_palette_finds_a_place_or_an_action_by_another_word_and_in_hindi_or_malayalam(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            READY,
            *OPEN_PAL,
            *type_text("revise"),
            U("revise", f"({ITEMS}).some((r) => r.startsWith('Study'))"),
            E("revise_rows", ITEMS),
            {"op": "eval", "js": "document.querySelector('.pal-input').select(); 1"},
            *type_text("settings"),
            U("settings", f"({ITEMS}).some((r) => r.startsWith('Vault & Settings'))"),
            E("settings_rows", ITEMS),
            {"op": "eval", "js": "document.querySelector('.pal-input').select(); 1"},
            *type_text("दोहराना"),  # Hindi: to revise
            U("hindi", f"({ITEMS}).some((r) => r.startsWith('Start review'))"),
            E("hindi_rows", ITEMS),
            {"op": "eval", "js": "document.querySelector('.pal-input').select(); 1"},
            *type_text("പഠനം"),  # Malayalam: study
            U("malayalam", f"({ITEMS}).some((r) => r.startsWith('Study'))"),
        ],
        init=page(),
    )
    v = out["by"]
    assert any(
        r.startswith("Start review") for r in v["revise_rows"]
    )  # an action, found by an alias
    assert any(r.startswith("Study") for r in v["revise_rows"])
    assert any(r.startswith("Vault & Settings") for r in v["settings_rows"])
    assert any(r.startswith("Start review") for r in v["hindi_rows"])
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_untrusted_page_text_is_text_in_the_palette(tmp_path, url):
    evil = {
        "id": "x/evil",
        "title": "<img src=x onerror=window.__pwned=1> [[x]]",
        "kind": "note",
        "cluster": None,
        "summary": "<script>window.__pwned=2</script> [[y|z]] **b**",
        "body": "![i](http://evil/a.png) [link](http://evil) <b>bold</b>",
        "tags": [],
        "props": {},
        "links": [],
    }
    home = home_data(
        pages=[evil, *PAGES],
        owner={"name": "<b>Asha</b>"},
        clusters=[{"id": "c1", "title": "<i>Maths</i>"}],
    )
    out = run(
        tmp_path,
        url,
        [
            until("!!document.querySelector('#h-home')"),
            E("greet", "document.querySelector('#h-home').textContent"),
            E("greet_kids", "document.querySelector('#h-home').children.length"),
            *OPEN_PAL,
            *type_text("evil"),
            U("p", "document.querySelectorAll('[cmdk-item]').length >= 1"),
            E("row", "document.querySelector('[cmdk-item]').textContent"),
            E(
                "kids",
                "document.querySelector('[cmdk-item]').querySelectorAll('img, script, b, i, a').length",
            ),
            {"op": "eval", "js": "document.querySelector('.pal-input').select(); 1"},
            *type_text("bold"),
            U("p2", "document.querySelectorAll('[cmdk-item]').length >= 1"),
            E("row2", "document.querySelector('[cmdk-item]').textContent"),
            E("pwned", "window.__pwned === undefined"),
            E("imgs", "document.querySelectorAll('img').length"),
            E(
                "chip",
                "(() => { const c = document.querySelector('.pal-chip'); return c ? c.textContent : null; })()",
            ),
        ],
        init=[STUB, serve(home)],
    )
    v = out["by"]
    assert v["greet"] == "Good morning, <b>Asha</b>" or v["greet"].endswith(", <b>Asha</b>")
    assert v["greet_kids"] == 0 and v["kids"] == 0 and v["pwned"] is True and v["imgs"] == 0
    assert (
        "<img src=x onerror=window.__pwned=1> [[x]]" in v["row"]
    )  # the title is text, [[x]] and all
    assert (
        "<script>window.__pwned=2</script>" in v["row"] and "[[y|z]]" in v["row"]
    )  # a summary is shown as it is
    assert "Maths" in (v["chip"] or "Maths")
    clean(out)


# ---- 3. Esc order ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_esc_closes_the_palette_first_then_the_newest_layer_and_a_third_is_left_alone(
    tmp_path, url
):
    watch = "window.__esc = []; document.addEventListener('keydown', (e) => { if (e.key === 'Escape') window.__esc.push([e.defaultPrevented, !!document.querySelector('.palette'), document.body.dataset.reader || null]); });"
    out = run(
        tmp_path,
        url,
        [
            READY,
            # a page opened from the palette is the layer under test ('s reader takes its place later)
            *OPEN_PAL,
            *type_text("series", settle=False),
            key("Enter", "Enter", 13),
            U("reader", "document.body.dataset.reader === 'notes/series'"),
            *OPEN_PAL,
            key("Escape", "Escape", 27),
            U("pal_closed", "!document.querySelector('.palette')"),
            E("after1", "document.body.dataset.reader || null"),
            key("Escape", "Escape", 27),
            U("layer_closed", "!document.body.dataset.reader"),
            key("Escape", "Escape", 27),
            wait(100),
            E("log", "window.__esc"),
        ],
        init=[STUB, serve() + watch],
    )
    v = out["by"]
    assert v["after1"] == "notes/series"  # the palette closed alone: the layer under it stays
    log = v["log"]
    # the palette's Esc never reaches a bubbling listener (Base UI's dialog takes it); a closed layer prevents the default,
    # and an Esc with nothing open is left alone, for the Focus Lens
    assert [e[0] for e in log] == [True, False]
    clean(out)


# 4.3-4: the dashboard palette's selected row is a layoutId pill too: it glides for a pointer, jumps when reduced
DPILL = "(() => { const p = document.querySelector('.pal-pill'), r = document.querySelector('.pal-row[data-selected=true]'); return [!!p, document.querySelectorAll('.pal-pill').length, Math.round(p.getBoundingClientRect().top - r.getBoundingClientRect().top)]; })()"


# three frames on: a jump needs the frames to run, and a slow machine's come late
FRAMES_LATER = f"new Promise((d) => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(() => d({DPILL})))))"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("reduced", [False, True])
def test_the_dashboard_palette_pill_glides_for_a_pointer_and_jumps_when_reduced(
    tmp_path, url, reduced
):
    out = run(
        tmp_path,
        url,
        [
            READY,
            {**MOD_K},
            U("open", OPEN),
            wait(300),
            E("pointer", "window.dispatchEvent(new Event('pointerdown')); 0"),
            {"op": "move", "sel": ".pal-row:nth-of-type(1)"},
            wait(600),
            {"op": "move", "sel": ".pal-group:last-of-type .pal-row:last-of-type"},
            wait(40),
            E("mid", FRAMES_LATER if reduced else DPILL),
            wait(900),
            E("done", DPILL),
        ],
        reduced=reduced,
    )
    mid, done = out["by"]["mid"], out["by"]["done"]
    assert done[:2] == [True, 1] and abs(done[2]) <= 1
    assert (abs(mid[2]) <= 1) if reduced else (abs(mid[2]) > 3), mid
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0
