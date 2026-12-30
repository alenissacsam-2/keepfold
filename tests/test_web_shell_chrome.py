# ruff: noqa: E501, F811
"""The app shell in the real browser: routes, sidebar, tab bar, theme, toasts and confirms.
Part 1 of 3; the shared setup is in _web_shell_helpers.py."""

import json
import os
from pathlib import Path

import pytest
from _web_shell_helpers import (  # noqa: F401  (fixtures)
    ANIMS_DONE,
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
            ev(
                "[...document.querySelectorAll('.ks-tabs > :not(.ks-tabs-lens)')].map((t) => t.textContent.trim())"
            ),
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
    # one document holds both groups, so every row is a plain hash link (no page crossing)
    assert hrefs == ["#home", "#brain", "#chat", "#study", "#review", "#tonight", "#settings"]
    assert navs == 1 and navs_phone == 1  # one Sections landmark at a time
    assert tabs == [
        "Home",
        "Brain",
        "",
        "Chat",
        "More",
    ]  # the + has a name, not a word; Study is the sheet's first row
    assert sheet == ["Study", "Needs you", "Wrap-up", "Vault & Settings", "Search or do"]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_business_shows_only_for_business_and_needs_you_counts_with_a_badge_and_a_name(
    tmp_path, url
):
    rows = "[...document.querySelectorAll('a.sh-link .sh-title')].map((e) => e.textContent)"
    review = "[...document.querySelectorAll('.ks-side a.ks-item')].find((a) => a.getAttribute('href') === '#review')"
    plain = run_page(tmp_path, url + "#settings", [READY, wait(500), ev(rows)], init=[STUB])
    assert "Keepfold Teams" not in plain["results"][-1]
    out = run_page(
        tmp_path,
        url + "#settings",
        [
            READY,
            until(f"({rows}).includes('Keepfold Teams')"),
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
        "Keepfold Teams" in r[2] and r[2][0] == "Dashboard and notes folder"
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
            until_skip(ANIMS_DONE),
            ev(width),
            ev("localStorage.getItem('keepfold-rail')"),
            ev("document.querySelector('.ks-fold[aria-label=\"Unfold the sidebar\"]') !== null"),
            {"op": "reload"},
            READY,
            ev(width),
            click(".ks-fold[aria-label='Unfold the sidebar']"),
            wait(100),
            until_skip(ANIMS_DONE),
            ev(width),
            ev("localStorage.getItem('keepfold-rail')"),
            {"op": "eval", "js": "localStorage.removeItem('keepfold-rail')"},
            {"op": "viewport", "w": 900, "h": 800},
            {"op": "reload"},
            READY,
            ev(width),  # nothing chosen: the width decides
            {"op": "viewport", "w": 1200, "h": 800},
            wait(400),
            until_skip(ANIMS_DONE),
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
                "[...document.querySelectorAll('.ks-tabs > :not(.ks-tabs-lens)')].map((t) => t.getAttribute('aria-label') || t.textContent.trim())"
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
            until_skip(
                "document.querySelector('.ks-sheet') === null"
            ),  # the sheet leaves after the ember fill and its exit transition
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
    checked = '.ks-theme [aria-checked="true"]'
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
    assert v[15] == [
        "dialog",
        False,
        "error",
    ]  # an error is told by its icon and ink: the torn strip is gone
    assert v[16] == err  # an error stays 6 s
    assert v[17] == "Undo" and v[18][0] == "Undone." and set(v[18]) <= {"Undone.", err[0]}
    # the error's slot is kept while its 6 s run, so the new message joins it (never covers it)
    assert v[20] is True
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# the page keeps the toasts' room at all times, so a toast coming or going never moves the content
READ_BOT = "(() => { const b = document.querySelector('#bot').getBoundingClientRect(); const t = document.querySelector('.toast'); return [Math.round(document.documentElement.scrollTop * 10) / 10, b.top, b.bottom, t ? t.getBoundingClientRect().top : null]; })()"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_toast_coming_and_going_never_moves_a_long_page_scrolled_to_its_end(tmp_path, url):
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-toast')"),
            ev(
                "(() => { const m = document.querySelector('.ks-main'); const s = document.createElement('div'); s.style.height = '2500px'; const b = document.createElement('button'); b.id = 'bot'; b.textContent = 'Last'; m.append(s, b); document.documentElement.scrollTo({top: 1e6, behavior: 'instant'}); return 1; })()"
            ),
            wait(200),
            ev(READ_BOT),  # 2: at the end, no toast
            ev("document.querySelector('#st-toast').click(); 1"),
            until("!!document.querySelector('.toast')", 2000),
            wait(400),
            ev(READ_BOT),  # 5: toast showing (the room is added below the content, nothing moves)
            ev(
                "document.documentElement.scrollTo({top: 1e6, behavior: 'instant'}); 1"
            ),  # 6: on to the new end
            wait(100),
            ev(READ_BOT),  # 7: the last control clears the toast
            until("!document.querySelector('.toast')", 6000),
            wait(300),
            ev(READ_BOT),  # 9: toast gone
            ev("document.querySelector('#st-toast').click(); 1"),
            until("!!document.querySelector('.toast')", 2000),
            wait(400),
            click(".toast-x"),
            until("!document.querySelector('.toast')", 3000),
            wait(300),
            ev(READ_BOT),  # 13: closed by hand
        ],
        init=[STUB],
        limit=150,
    )
    v = out["vals"]
    before, shown, end, gone, closed = v[2], v[5], v[7], v[9], v[13]
    for ref, after in ((before, shown), (end, gone), (end, closed)):
        assert abs(after[0] - ref[0]) <= 1 and abs(after[1] - ref[1]) <= 1, (ref, after)
    assert end[3] is not None and end[2] <= end[3], end  # the last control clears the toast
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


DIALOG = "(() => { const d = document.querySelector('[role=alertdialog].dialog'); return d ? [d.querySelector('.dialog-title').textContent, document.activeElement.id] : null; })()"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_confirm_esc_cancels_ok_closes_then_runs_and_a_hold_button_needs_1200_ms_with_cancel_focused_first_on_its_dialog(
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
            # a bare activation (a screen reader's click, no press) opens the dialog path of a HoldBtn: Cancel takes focus first, OK is a plain button
            {**ev("document.getElementById('st-hold').click(); 0"), "skip": True},
            until("!!document.querySelector('.dialog')"),
            FOCUSED,
            ev(DIALOG),
            ev("!!document.querySelector('#hold-hint')"),
            click("#confirm-ok"),
            until_skip("document.querySelector('.dialog') === null && " + GOT),
            ev("[document.querySelector('.dialog') === null, " + GOT + "]"),
            click(".toast-x"),
            until_skip("!document.querySelector('.toast')"),
            # a pointer press fills the button; let go early and nothing runs
            {"op": "down", "sel": "#st-hold"},
            wait(300),
            ev(
                "[document.getElementById('st-hold').dataset.phase, !!document.querySelector('.dialog')]"
            ),
            {"op": "up"},
            wait(400),
            ev("[document.getElementById('st-hold').dataset.phase, " + GOT + "]"),
            # held for the full 1.2 s it fires, with no dialog
            {"op": "down", "sel": "#st-hold"},
            wait(1500),
            {"op": "up"},
            until_skip(GOT),
            ev("[" + GOT + ", !!document.querySelector('.dialog')]"),
            click(".toast-x"),
            until_skip("!document.querySelector('.toast')"),
            # held with the keyboard: Enter down starts the fill, up early cancels, a full hold fires
            {**ev("document.getElementById('st-hold').focus(); 0"), "skip": True},
            {"op": "keydown", "key": "Enter", "code": "Enter", "vk": 13},
            wait(300),
            {"op": "keyup", "key": "Enter", "code": "Enter", "vk": 13},
            wait(300),
            ev(GOT),
            {"op": "keydown", "key": "Enter", "code": "Enter", "vk": 13},
            wait(1500),
            {"op": "keyup", "key": "Enter", "code": "Enter", "vk": 13},
            until_skip(GOT),
            ev(GOT),
            # Esc cancels the dialog path too
            click(".toast-x"),
            until_skip("!document.querySelector('.toast')"),
            {**ev("document.getElementById('st-hold').click(); 0"), "skip": True},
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
    assert v[13] == [
        "Forget this chat?",
        "confirm-no",
    ]  # on the dialog path Cancel takes focus first
    assert v[14] is False  # the hold hint went with the hold dialog: OK is a plain button now
    assert v[15] == [True, True]  # OK closed the dialog, then the action ran
    assert v[16] == ["holding", False]  # a press fills the button, no dialog
    assert v[17] == ["idle", False]  # let go early: the fill ran back, nothing ran
    assert v[18] == [True, False]  # held 1.2 s: the action ran, no dialog
    assert v[19] is False  # a key held 300 ms and let go does nothing
    assert v[20] is True  # a key held the full 1.2 s fires
    assert v[22] is True  # Esc cancels the dialog path
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# PH2 + K4/N7: the phone's + is the ember fill (white on it passes AA), and the capture field takes the dock's focus ring, in light and dark
LUM = "(c) => { const l = c.map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * l[0] + 0.7152 * l[1] + 0.0722 * l[2]; }"
PLUS = f"""(() => {{
  const lum = {LUM}, rgb = (s) => s.match(/[\\d.]+/g).slice(0, 3).map(Number), b = document.querySelector('.ks-keep'), cs = getComputedStyle(b);
  const [a, z] = [lum(rgb(cs.backgroundColor)), lum(rgb(cs.color))];
  return [cs.backgroundColor, (Math.max(a, z) + 0.05) / (Math.min(a, z) + 0.05)];
}})()"""
FIELD = "(() => { const f = document.querySelector('.ks-sheet .ks-capture-box'); f.focus(); const cs = getComputedStyle(f); return [cs.outlineStyle, cs.boxShadow]; })()"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_phone_plus_is_the_ember_fill_and_the_capture_field_takes_the_dock_focus_ring(
    tmp_path, url, theme
):
    out = run_page(
        tmp_path,
        url + "#xray",
        [
            READY,
            {"op": "viewport", "w": 375, "h": 812},
            wait(400),
            ev(f"document.documentElement.dataset.theme = '{theme}'; 0"),
            wait(200),
            ev(PLUS),
            click(".ks-keep"),
            until("!!document.querySelector('.ks-sheet .ks-capture-box')"),
            wait(400),
            ev(FIELD),
        ],
        init=[STUB, BUSINESS],
        focus=True,
    )
    fill, ratio = out["vals"][-3]
    outline, shadow = out["vals"][-1]
    assert fill == "rgb(186, 78, 54)" and ratio >= 4.5, (
        fill,
        ratio,
    )  # --primary under --on-primary
    assert outline == "none" and "inset" in shadow and "0px 0px 0px 4px" in shadow, (
        shadow
    )  # the dock's rim, 1.5 px ring and 4 px halo, no bright 2 px outline
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# T4: the cross-document view transition skips on a key press and swallows an aborted one (firstpaint.ts handles pageswap and pagereveal)
VT = """(() => {
  const fake = (rejects) => { const c = {skips: 0}; c.vt = {skipTransition() { c.skips++; }, ready: rejects ? Promise.reject(new Error('aborted')) : Promise.resolve(), finished: rejects ? Promise.reject(new Error('aborted')) : Promise.resolve()}; return c; };
  const fire = (name, c) => { const e = new Event(name); e.viewTransition = c.vt; dispatchEvent(e); };
  const out = [];
  document.documentElement.dataset.input = 'pointer';
  const a = fake(false); fire('pageswap', a); fire('pagereveal', a); out.push(a.skips);
  document.documentElement.dataset.input = 'key';
  const b = fake(false); fire('pageswap', b); fire('pagereveal', b); out.push(b.skips);
  fire('pagereveal', fake(true));
  window.__unhandled = 0; addEventListener('unhandledrejection', () => window.__unhandled++);
  return out;
})()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_pageswap_and_pagereveal_skip_the_fade_on_a_key_and_swallow_an_aborted_transition(
    tmp_path, url
):
    out = run_page(
        tmp_path,
        url + "#status",
        [READY, ev(VT), wait(300), ev("window.__unhandled")],
        init=[STUB, BUSINESS],
    )
    assert out["vals"][-2] == [0, 2]  # a pointer keeps the fade; a key skips it on both events
    assert out["vals"][-1] == 0  # the rejected `ready` and `finished` were caught
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0
