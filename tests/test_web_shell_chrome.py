# ruff: noqa: E501, F811
"""The app shell in the real browser: routes, sidebar, tab bar, theme, toasts and confirms.
Part 1 of 3; the shared setup is in _web_shell_helpers.py."""

import json
import os
from pathlib import Path

import pytest
from _web_shell_helpers import (  # noqa: F401  (fixtures)
    BUSINESS,
    FOCUSED,
    GOT,
    LAB,
    NEEDS,
    READY,
    SECTION_IDS,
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
from a11y_harness import check_a11y
from test_app import (  # noqa: F401  (a fixture)
    call,
    fakes,
)
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    steps = [READY, wait(400)]
    for scheme in ("light", "dark"):
        for w, h in ((1440, 900), (320, 700)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(400),
                {"op": "shot", "path": str(d / f"shell-{scheme}-{w}.png")},
            ]
    out = run_page(tmp_path, url + "#status", steps)
    assert out["errors"] == [] and out["csp"] == []
    # extras: a job running with a toast and a dialog open; the dark mascot with its outline
    job = (
        "window.__stub['/api/job'] = "
        + _job()
        + "; document.dispatchEvent(new Event('visibilitychange')); 0"
    )
    extra = [
        until("!!document.querySelector('#st-toast')"),
        {"op": "eval", "js": job, "skip": True},
        until("document.querySelector('#jobline').dataset.state === 'running'", 8000),
        wait(600),
        click("#st-toast"),
        wait(900),
        {"op": "shot", "path": str(d / "shell-job-toast-light-1440.png")},
        click("#st-confirm"),
        until("!!document.querySelector('.dialog')"),
        wait(900),
        {"op": "shot", "path": str(d / "shell-dialog-light-1440.png")},
    ]
    out = run_page(tmp_path, url + "#shell-story", extra, init=[STUB])
    assert out["errors"] == [] and out["csp"] == []
    out = run_page(
        tmp_path,
        url + "#mascot",
        [
            until("!!document.querySelector('.mk-story .mascot')"),
            wait(300),
            {"op": "shot", "path": str(d / "mascot-dark-outline.png")},
        ],
        init=[STUB],
    )
    assert out["errors"] == []


@pytest.mark.skipif(not os.environ.get("KEEPFOLD_EVAL"), reason="debug only")
def test_debug_eval(tmp_path, url):
    steps = [READY, wait(300)] + [ev(j) for j in os.environ["KEEPFOLD_EVAL"].split("||")]
    out = run_page(tmp_path, url + os.environ.get("KEEPFOLD_HASH", "#status"), steps)
    print("RESULT", json.dumps(out["results"][2:], indent=1), out["errors"], out["csp"])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("section", SECTION_IDS)
def test_every_section_route_passes_the_accessibility_harness(tmp_path, url, section):
    report = check_a11y(
        f"{url}#{section}", tmp_path, ready_js="!!document.querySelector('main h1')"
    )
    assert report["problems"] == [], report["problems"]


SIDE_ITEMS = "[...document.querySelectorAll('.ks-side a.ks-item')].map((a) => a.textContent.trim().replace(/\\d+$/, ''))"


SIDE_HREFS = (
    "[...document.querySelectorAll('.ks-side a.ks-item')].map((a) => a.getAttribute('href'))"
)


SHEET_ITEMS = (
    "[...document.querySelectorAll('.ks-sheet .ks-item')].map((a) => a.textContent.trim())"
)


H1 = "document.querySelector('main h1').textContent"


CUR = "(document.querySelector('.ks-side [aria-current=page]') || {}).textContent"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_sidebar_and_the_phone_tabs_hold_the_same_places_and_one_sections_landmark_shows(
    tmp_path, url
):
    visible_navs = "[...document.querySelectorAll('nav[aria-label=Sections]')].filter((n) => n.offsetParent !== null || getComputedStyle(n).position === 'fixed' && getComputedStyle(n).display !== 'none').length"
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            ev(SIDE_ITEMS),
            ev(SIDE_HREFS),
            ev(visible_navs),
            {"op": "viewport", "w": 600, "h": 800},
            until("getComputedStyle(document.querySelector('.ks-tabs')).display === 'grid'"),
            ev("[...document.querySelectorAll('.ks-tabs > *')].map((t) => t.textContent.trim())"),
            click(YOU),
            until("!!document.querySelector('.ks-sheet')"),
            wait(300),
            ev(SHEET_ITEMS),
            ev(visible_navs),
        ],
        init=[STUB],
    )
    _, items, hrefs, navs, _, _, tabs, _, _, _, sheet, navs_phone = out["results"]
    # the student edition: Study sits between Chat and Needs you; Vault & Settings is the foot's one row
    assert items == ["Home", "Brain", "Chat", "Study", "Needs you", "Wrap-up", "Vault & Settings"]
    # Home, Brain and Study belong to the dashboard's page; Chat, Needs you, Wrap-up and Settings to this one
    assert hrefs == ["/#home", "/#brain", "#chat", "/#study", "#review", "#tonight", "#settings"]
    assert navs == 1 and navs_phone == 1  # one Sections landmark at a time
    assert tabs == ["Home", "Brain", "", "Study", "More"]  # the + has a name, not a word
    assert sheet == ["Chat", "Needs you", "Wrap-up", "Vault & Settings", "Search or do"]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_business_shows_only_for_business_and_needs_you_counts_with_a_badge_and_a_name(
    tmp_path, url
):
    rows = "[...document.querySelectorAll('a.sh-link .sh-title')].map((e) => e.textContent)"
    review = "[...document.querySelectorAll('.ks-side a.ks-item')].find((a) => a.getAttribute('href') === '#review')"
    plain = run_page(tmp_path, url + "#settings", [READY, wait(500), ev(rows)], init=[STUB])
    assert "Business" not in plain["results"][-1]
    out = run_page(
        tmp_path,
        url + "#settings",
        [
            READY,
            until(f"({rows}).includes('Business')"),
            ev(rows),
            until(f"!!({review}).querySelector('.k-badge')"),
            ev(
                f"(() => {{ const a = {review}; return [a.textContent.trim(), a.querySelector('.k-badge').textContent, !!a.querySelector('.ks-dot')]; }})()"
            ),
            click(".ks-fold"),
            wait(100),
            ev(
                f"(() => {{ const a = {review}; const d = a.querySelector('.ks-dot'); return [!!d, a.textContent.trim().replace('Needs you', 'Needs you'), a.getBoundingClientRect().width, getComputedStyle(d).width, getComputedStyle(d).backgroundColor]; }})()"
            ),
        ],
        init=[STUB, BUSINESS + NEEDS],
    )
    r = out["results"]
    assert (
        "Business" in r[2] and r[2][0] == "Dashboard and notes folder"
    )  # the first row of the settings list
    # the count is a badge in the row; the name is "Needs you, 3 waiting" and the row says it once
    assert r[4] == ["Needs you3, 3 waiting", "3", False]
    # folded: icon only, a plain 8 px ink dot on the icon's corner (a count is not memory moving, so it is never ember), the same name
    assert r[7] == [
        True,
        "Needs you, 3 waiting",
        40,
        "8px",
        "rgb(23, 21, 28)",
    ]  # the name is the label and the hidden count
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_click_pushes_back_returns_boot_order_holds_and_an_unknown_name_is_status(tmp_path, url):
    out = run_page(
        tmp_path,
        url + "#chat",
        [
            READY,
            ev(H1),
            ev("location.hash"),
            ev("sessionStorage.getItem('keepfold.section')"),
            click(".ks-side a[href='#settings']"),
            click("a.sh-link[href='#settings/xray']"),
            wait(100),
            ev(H1),
            ev("location.hash"),
            ev("document.activeElement.tagName + ' ' + document.activeElement.textContent"),
            ev(CUR),
            ev("history.length"),
            {
                "op": "eval",
                "js": "history.back(); new Promise((r) => setTimeout(() => r([location.hash, document.querySelector('main h1').textContent]), 200))",
            },
            # the same tab, a reload with no hash: the last page it used
            {"op": "goto", "url": url.split("?")[0] + "?t=" + url.split("t=")[1]},
            until("!!document.querySelector('main h1')"),
            ev(H1),
            # an unknown name falls back to Status
            {
                "op": "eval",
                "js": "location.hash = '#nowhere'; new Promise((r) => setTimeout(() => r([location.hash, document.querySelector('main h1').textContent]), 200))",
            },
            # the old bare address of a sub-page still opens it, under Settings
            {
                "op": "eval",
                "js": "location.hash = '#llm'; new Promise((r) => setTimeout(() => r([location.hash, document.querySelector('main h1').textContent]), 200))",
            },
            # the h1 is the focus target the click used; a programmatic show leaves focus alone
            ev("document.querySelector('main h1').tabIndex"),
        ],
        init=[STUB],
    )
    r = out["results"]
    assert r[1] == "Chat" and r[2] == "#chat" and r[3] == "chat"
    assert r[7] == "What AI apps were told" and r[8] == "#settings/xray"
    assert r[9] == "H1 What AI apps were told"  # a click moves focus to the page's h1
    assert r[10] == "Vault & Settings"  # aria-current marks the sidebar place a sub-page belongs to
    assert r[12] == ["#settings", "Vault & Settings"]  # Back returns
    assert r[15] == "Vault & Settings"  # no hash: the tab's last page (Back showed Settings last)
    assert r[16][1] == "Status"
    assert r[17][1] == "Local model" and r[17][0] == "#settings/llm"
    assert r[18] == -1
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_sidebar_width_is_remembered_across_reloads_and_defaults_by_width(tmp_path, url):
    width = "document.querySelector('.ks-side').getBoundingClientRect().width"
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            ev(width),
            ev("localStorage.getItem('keepfold-rail')"),
            click(".ks-fold[aria-label='Fold the sidebar']"),
            wait(100),
            ev(width),
            ev("localStorage.getItem('keepfold-rail')"),
            ev("document.querySelector('.ks-fold[aria-label=\"Unfold the sidebar\"]') !== null"),
            {"op": "reload"},
            READY,
            ev(width),
            click(".ks-fold[aria-label='Unfold the sidebar']"),
            wait(100),
            ev(width),
            ev("localStorage.getItem('keepfold-rail')"),
            {"op": "eval", "js": "localStorage.removeItem('keepfold-rail')"},
            {"op": "viewport", "w": 900, "h": 800},
            {"op": "reload"},
            READY,
            ev(width),  # nothing chosen: the width decides
            {"op": "viewport", "w": 1200, "h": 800},
            wait(400),
            ev(width),
        ],
        init=[STUB],
    )
    v = out["vals"]
    assert v[1] == 246 and v[2] is None  # open by default on a wide screen
    assert v[3] == 72 and v[4] == "folded" and v[5] is True
    assert v[7] == 72  # a reload keeps the choice
    assert v[8] == 246 and v[9] == "open"
    assert v[12] == 72 and v[13] == 246  # nothing chosen: the width decides, live
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_skip_link_is_first_visible_on_focus_and_lands_on_the_section(tmp_path, url):
    out = run_page(
        tmp_path,
        url + "#chat",
        [
            READY,
            wait(300),
            ev(
                "(() => { const b = document.querySelector('.skip').getBoundingClientRect(); return b.bottom < 0; })()"
            ),  # off screen until focused
            key("Tab", "Tab", 9),
            ev("[document.activeElement.className, document.activeElement.textContent]"),
            ev(
                "(() => { const b = document.activeElement.getBoundingClientRect(); return [b.top >= 0, b.left >= 0]; })()"
            ),
            key("Enter", "Enter", 13),
            wait(100),
            ev(
                "[document.activeElement.tagName, !!document.activeElement.closest('main'), location.hash]"
            ),
            ev(
                "[...document.querySelectorAll('a, button, select, [tabindex=\"0\"]')].find((e) => e.offsetParent !== null || e.className === 'skip').className"
            ),
            ev("['header', 'main'].map((t) => document.querySelectorAll(t).length)"),
            ev("document.querySelector('main').id"),
        ],
        init=[STUB],
        focus=True,
    )
    v = out["vals"]
    assert v[1] is True
    assert v[2] == ["skip", "Skip to the section"] and v[3] == [True, True]
    assert v[4] == ["H1", True, "#chat"]  # the h1 in main; the route is untouched
    assert v[5] == "skip" and v[6] == [1, 1] and v[7] == "main"
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_tab_bar_replaces_the_sidebar_under_768_with_no_sideways_scroll_and_the_plus_keeps_a_thought(
    tmp_path, url
):
    wide = "document.scrollingElement.scrollWidth <= document.scrollingElement.clientWidth"
    shown = "[!!document.querySelector('.ks-side') && getComputedStyle(document.querySelector('.ks-side')).display !== 'none', getComputedStyle(document.querySelector('.ks-tabs')).display !== 'none']"
    out = run_page(
        tmp_path,
        url + "#xray",
        [
            READY,
            {"op": "viewport", "w": 768, "h": 700},
            wait(400),
            ev(shown),
            {"op": "viewport", "w": 767, "h": 700},
            {
                "op": "until",
                "js": "getComputedStyle(document.querySelector('.ks-tabs')).display !== 'none'",
                "ms": 5000,
                "skip": True,
            },
            wait(100),
            ev(shown),
            {"op": "viewport", "w": 320, "h": 700},
            wait(400),
            ev(shown[:-1] + ", " + wide + "]"),
            ev(
                "[document.querySelector('main h1').textContent, document.querySelector('.ks-tab[aria-current]') && document.querySelector('.ks-tab[aria-current]').textContent]"
            ),
            ev(
                "[...document.querySelectorAll('.ks-tabs > *')].map((t) => t.getAttribute('aria-label') || t.textContent.trim())"
            ),
            # the tab bar changes the page like the sidebar (the memory edition has Chat in the bar)
            click(".ks-tab[href='#chat']"),
            wait(200),
            ev(
                "[location.hash, document.querySelector('main h1').textContent, document.querySelector('.ks-tab[aria-current=page]').textContent, "
                + wide
                + "]"
            ),
            # the plus opens a sheet; Keep sends the text through POST /api/capture and says so
            ev("window.__stub['/api/capture'] = {ok: true}; 0"),
            click(".ks-keep"),
            until("!!document.querySelector('.ks-sheet .ks-capture-box')"),
            wait(300),
            ev("document.querySelector('.ks-capture-box').value = 'A thought on the phone'; 0"),
            click(".ks-sheet .k-btn[data-variant=primary]"),
            until(
                "[...document.querySelectorAll('.toast-msg')].some((m) => m.textContent === 'Kept.')"
            ),
            wait(600),  # the sheet leaves with its exit transition
            ev("window.__calls.filter((c) => c === 'POST /api/capture').length"),
            ev("document.querySelector('.ks-sheet') === null"),
        ],
        init=[STUB, BUSINESS],
    )
    v = out["vals"]
    assert v[1] == [True, False]  # 768: the sidebar
    assert v[2] == [False, True]  # 767: the tab bar
    assert v[3] == [False, True, True]  # 320: tab bar, no sideways scroll
    assert v[4] == [
        "What AI apps were told",
        "More",
    ]  # Settings is in the More sheet, so More is the current tab
    assert v[5] == ["Home", "Brain", "Keep a thought", "Chat", "More"]
    assert v[6] == ["#chat", "Chat", "Chat", True]
    assert v[-2] == 1 and v[-1] is True  # one capture, and the sheet closed
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_theme_uses_one_key_reads_the_legacy_key_and_follows_the_sky_until_chosen(tmp_path, url):
    # the run loads at ?sky=day, so System is the day sky; the device's own dark setting does not decide
    bg = "getComputedStyle(document.body).backgroundColor"
    pick = lambda name: ".ks-theme [aria-label='" + name + "']"  # noqa: E731  (the one theme control: System, Light, Dark)
    checked = ".ks-theme [aria-checked=\"true\"]"
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            ev("[document.documentElement.dataset.theme || null, " + bg + "]"),
            click(pick("Dark")),
            wait(400),
            ev(
                "[document.documentElement.dataset.theme, localStorage.getItem('keepfold-theme'), localStorage.getItem('keepfold-app-theme'), "
                + bg
                + ", document.querySelector('"
                + checked
                + "').getAttribute('aria-label')]"
            ),
            # the legacy key is read, never written
            {
                "op": "eval",
                "js": "localStorage.removeItem('keepfold-theme'); localStorage.setItem('keepfold-app-theme', 'night')",
            },
            {"op": "reload"},
            READY,
            ev(
                "[document.documentElement.dataset.theme, localStorage.getItem('keepfold-theme'), localStorage.getItem('keepfold-app-theme'), "
                + bg
                + "]"
            ),
            click(pick("Light")),
            wait(400),
            ev("[document.documentElement.dataset.theme, localStorage.getItem('keepfold-theme')]"),
        ],
        init=[STUB],
    )
    v = out["vals"]
    day_bg, night_bg = (
        "rgb(214, 230, 255)",
        "rgb(9, 8, 12)",
    )  # the sky's ground at day and at night
    assert v[1] == [None, day_bg]  # System: no data-theme, the sky decides
    assert v[2] == [
        "dark",
        "night",
        None,
        night_bg,
        "Dark",
    ]  # one key; data-theme only once chosen
    assert v[5] == ["dark", None, "night", night_bg]  # the legacy key is read, not written
    assert v[6] == ["light", "day"]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


ALL_TOASTS = "document.querySelectorAll('.toast').length"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_toast_shows_one_at_a_time_is_held_on_hover_and_on_focus_and_an_error_is_an_alert(
    tmp_path, url
):
    timed = "window.__t = performance.now()"
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-toast')"),
            # one at a time: the second replaces the first
            click("#st-toast"),
            click("#st-toast2"),
            until_skip(
                "document.querySelectorAll('.toast').length === 1 && ("
                + TOASTS
                + ").includes('Copied to the clipboard.')"
            ),
            ev(TOASTS),
            ev(ALL_TOASTS),  # the first one has finished leaving
            # the duration is as app.js: min(4 s, 2.5 s + 25 ms a character), here "Saved." = 2.65 s
            ev(timed),
            click("#st-toast"),
            until("!!document.querySelector('.toast')", 1000),
            until("!document.querySelector('.toast')", 6000),
            ev("performance.now() - window.__t"),
            # held on hover: the timer stops while the pointer is over it, and resumes when it leaves
            click("#st-toast"),
            wait(200),
            {"op": "move", "sel": ".toast"},
            wait(3600),
            ev(TOASTS),
            {"op": "moveaway"},
            until("!document.querySelector('.toast')", 5000),
            ev("!document.querySelector('.toast')"),
            # held on focus (F6 jumps into the toast region from the keyboard)
            click("#st-toast"),
            wait(200),
            key("F6", "F6", 117),
            ev("document.activeElement.getAttribute('aria-label')"),
            wait(3600),
            ev(TOASTS),
            ev("document.activeElement.blur(); 1"),
            until("!document.querySelector('.toast')", 5000),
            # an error: an alert, a torn strip, the fix in the sentence, 6 s
            click("#st-error"),
            wait(300),
            ev("[...document.querySelectorAll('[role=alert]')].map((e) => e.textContent)"),
            ev(
                "[document.querySelector('.toast').getAttribute('role'), !!document.querySelector('.toast-torn'), document.querySelector('.toast').dataset.type]"
            ),
            wait(4800),
            ev(TOASTS),  # still there after the 2.5 s an ordinary message gets
            # an action button, and the close button
            click("#st-action"),
            wait(300),
            ev("document.querySelector('.toast .k-btn').textContent"),
            click(".toast .k-btn"),
            until_skip("(" + TOASTS + ").includes('Undone.')"),
            ev(TOASTS),
            click(".toast-x"),
            until("!document.querySelector('.toast')", 3000),
            ev("document.querySelector('.toast-x') === null"),
        ],
        init=[STUB],
        limit=150,
    )
    v = out["vals"]
    err = ["The notes folder is not writable. Pick another folder in Setup."]
    assert v[1] == ["Copied to the clipboard."] and v[2] == 1
    assert 2400 <= v[6] <= 3600, v[6]
    assert v[7] == ["Saved."] and v[9] is True  # held on hover for 3.6 s, gone soon after it left
    assert v[10] == "Notifications" and v[11] == ["Saved."]  # and held on focus
    assert v[14] == err  # an alert for a screen reader
    assert v[15] == ["dialog", True, "error"]
    assert v[16] == err  # an error stays 6 s
    assert v[17] == "Undo" and v[18] == ["Undone."]
    assert v[20] is True
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


DIALOG = "(() => { const d = document.querySelector('[role=alertdialog].dialog'); return d ? [d.querySelector('.dialog-title').textContent, document.activeElement.id] : null; })()"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_confirm_esc_cancels_ok_closes_then_runs_and_hold_needs_600_ms_with_cancel_focused_first(
    tmp_path, url
):
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-confirm')"),
            click("#st-confirm"),
            until("!!document.querySelector('.dialog')"),
            FOCUSED,
            ev(DIALOG),
            ev(
                "[...document.querySelectorAll('.dialog-actions button')].map((b) => b.textContent)"
            ),  # Cancel, then the action
            ev("!!document.querySelector('#hold-hint')"),
            # the page behind is out of reach: marked, and Tab stays inside the dialog
            ev(
                "[document.querySelector('.dialog').getAttribute('aria-modal'), document.querySelector('#root').hasAttribute('data-base-ui-inert')]"
            ),
            *[
                s
                for _ in range(5)
                for s in (
                    key("Tab", "Tab", 9),
                    until_skip("!!document.activeElement.closest('.dialog')"),
                )
            ],  # each Tab ends inside the dialog (the focus guards hand it back in a frame)
            ev("!!document.activeElement.closest('.dialog')"),
            key("Escape", "Escape", 27),
            until_skip("document.querySelector('.dialog') === null"),
            ev("document.querySelector('.dialog') === null"),
            ev(TOASTS),
            # OK closes the dialog, then runs the action
            click("#st-confirm"),
            until("!!document.querySelector('#confirm-ok')"),
            click("#confirm-ok"),
            until_skip(
                "document.querySelector('.dialog') === null && ("
                + TOASTS
                + ").includes('Applied.')"
            ),
            ev("document.querySelector('.dialog') === null"),
            ev(TOASTS),
            # hold to confirm: Cancel takes focus first; a quick click does nothing
            click("#st-hold"),
            until("!!document.querySelector('.dialog')"),
            FOCUSED,
            ev(DIALOG),
            ev(
                "[document.querySelector('#hold-hint').textContent, document.querySelector('#confirm-ok').getAttribute('aria-describedby') === 'hold-hint']"
            ),
            click("#confirm-ok"),
            wait(300),
            ev("[!!document.querySelector('.dialog'), " + GOT + "]"),
            # a press released early cancels the hold: no action, the dialog stays, the fill resets
            {"op": "down", "sel": "#confirm-ok"},
            wait(100),
            ev(
                "getComputedStyle(document.querySelector('#confirm-ok')).getPropertyValue('--hold') || document.querySelector('#confirm-ok').style.getPropertyValue('--hold')"
            ),
            {"op": "up", "sel": "#confirm-ok"},
            wait(800),
            ev(
                "[!!document.querySelector('.dialog'), "
                + GOT
                + ", document.querySelector('#confirm-ok').style.getPropertyValue('--hold')]"
            ),
            # held 600 ms: it fires, the dialog closes first
            {"op": "down", "sel": "#confirm-ok"},
            wait(800),
            {"op": "up"},
            until_skip(
                "document.querySelector('.dialog') === null && " + GOT
            ),  # it fired at 600 ms, so the button may be gone
            ev("[document.querySelector('.dialog') === null, " + GOT + "]"),
            # held with the keyboard: Tab to the action, hold Enter (the last message is closed first)
            click(".toast-x"),
            until_skip("!document.querySelector('.toast')"),
            click("#st-hold"),
            until("!!document.querySelector('.dialog')"),
            FOCUSED,
            key("Tab", "Tab", 9),
            ev("document.activeElement.id"),
            # a plain keyboard way: one Enter on the focused button confirms at once, with no hold
            {"op": "keydown", "key": "Enter", "code": "Enter", "vk": 13},
            {"op": "keyup", "key": "Enter", "code": "Enter", "vk": 13},
            until_skip("document.querySelector('.dialog') === null && " + GOT),
            ev("[document.querySelector('.dialog') === null, " + GOT + "]"),
            ev("document.querySelector('.dialog') === null"),
            # Esc cancels a hold dialog too
            click("#st-hold"),
            until("!!document.querySelector('.dialog')"),
            key("Escape", "Escape", 27),
            until_skip("document.querySelector('.dialog') === null"),
            ev("document.querySelector('.dialog') === null"),
        ],
        init=[STUB],
        focus=True,
        limit=150,
    )
    v = out["vals"]
    assert v[2] == [
        "Apply these changes?",
        "confirm-ok",
    ]  # the action has focus on an ordinary confirm
    assert v[3] == ["Cancel", "Apply"]
    assert v[4] is False  # an ordinary confirm has no hold hint
    assert (
        v[5] == ["true", True] and v[6] is True
    )  # the page behind is out of reach while it is open
    assert v[7] is True and v[8] == []  # Esc cancels: closed, nothing ran
    assert v[10] is True and v[11] == ["Applied."]  # OK closes it, then the action runs
    assert v[13] == ["Forget this chat?", "confirm-no"]  # on hold dialogs Cancel takes focus first
    assert v[14] == ["Press and hold, or press Enter", True]
    assert v[15] == [True, False]  # a click is not a hold
    assert 0 < float(v[16]) < 1, v[16]  # the fill sweeps while held
    assert v[17] == [
        True,
        False,
        "0",
    ]  # released early: nothing ran, the dialog stays, the fill resets
    assert v[18] == [True, True]  # held past 600 ms: the dialog closed, the action ran
    assert v[20] == "confirm-ok"  # the keyboard reaches the action
    assert v[21] == [True, True]  # Enter confirms at once: the dialog closed, the action ran
    assert v[22] is True
    assert v[24] is True  # Esc cancels a hold dialog too
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0
