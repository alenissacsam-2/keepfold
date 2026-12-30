# ruff: noqa: E501, F811
"""The dashboard shell in the real browser: boot, polls, unlock, the page head, toast and theme.
Part 2 of 3; the shared setup is in _web_dash_helpers.py."""

import json
import re

import pytest
from _web_dash_helpers import (  # noqa: F401  (fixtures)
    CHIP,
    LOCK,
    OPEN_PAL,
    PAGES,
    READY,
    STUB,
    E,
    U,
    _lock_stubs,
    clean,
    clock_at,
    home_data,
    page,
    run,
    serve,
    type_text,
    url,
)
from _web_shell_helpers import ANIMS_DONE, click, key, until, until_skip, wait
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


PANELS = "document.querySelectorAll('section.dpanel').length"


PAGES_N = "document.querySelector('#dash').dataset.pages"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_boot_retries_every_3_s_with_the_loading_chip_and_a_key_chip_until_the_app_answers(
    tmp_path, url
):
    h = json.dumps(home_data())
    boot = f"window.__n = 0; window.__stub['/api/home'] = () => {{ window.__n++; return window.__n === 1 ? 'fail' : window.__n === 2 ? {{ status: 401, json: {{ error: 'token' }} }} : {h}; }};"
    out = run(
        tmp_path,
        url,
        [
            U("loading", f"({CHIP}) !== null"),
            E("chip1", CHIP),
            E("role", "document.querySelector('.ks-state').getAttribute('role')"),
            E(
                "early",
                "[document.querySelectorAll('section.dpanel').length, document.querySelectorAll('main section').length, document.querySelector('#h-home')]",
            ),
            U("key", f"({CHIP}) === 'Open Keepfold from the tray or Start menu.'", 6000),
            U("ready", f"({PANELS}) === 3", 6000),
            E("chip3", CHIP),
            E("n", "window.__n"),
        ],
        init=[STUB, serve() + boot],
    )
    v = out["by"]
    assert (
        v["chip1"] == "Loading your notes (up to a minute after Keepfold starts)"
        and v["role"] == "status"
    )
    assert v["early"] == [
        0,
        0,
        None,
    ]  # no page of the dashboard until the app answers (the frame and a notice stand in)
    assert v["chip3"] is None and v["n"] == 3
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_poll_delta_updates_the_header_in_place_with_no_remount_focus_scroll_and_the_eyes_wake(
    tmp_path, url
):
    new = [
        {
            "id": f"x/n{i}",
            "title": f"New {i}",
            "kind": "note",
            "cluster": None,
            "summary": None,
            "body": "",
            "tags": [],
            "props": {},
            "links": [],
        }
        for i in (1, 2)
    ]
    delta = {
        "v": "v2",
        "full": False,
        "sections": {"owner": {"name": "Asha R"}},
        "pages": {
            "upsert": new,
            "removed": ["notes/rust"],
            "order": ["notes/limits", "notes/series", "x/n1", "x/n2"],
        },
    }
    eyes = "window.__eyes = []; { const el = document.querySelector('.ks-mascot .mascot'); new MutationObserver(() => window.__eyes.push(el.dataset.state)).observe(el, { attributes: true, attributeFilter: ['data-state'] }); } 1"
    out = run(
        tmp_path,
        url + "#brain",
        [
            READY,
            until("!!document.querySelector('.ks-side a[href=\\'#brain\\']')"),
            click(".ks-side a[href='#brain']"),
            E("count0", PAGES_N),
            E("focus0", "document.activeElement.getAttribute('href')"),
            E(
                "mark",
                "window.__tab = document.querySelector('.ks-side a[href=\"#brain\"]'); window.__panel = document.querySelector('#view-brain'); window.__panel.style.setProperty('height', '3000px'); window.scrollTo(0, 400); window.scrollY",
            ),
            E("watch", eyes),
            E(
                "flip",
                f"window.__stub['/api/home/version'] = {{ v: 'v2', private: false, update: null }}; window.__stub['/api/home/delta'] = {json.dumps(delta)}; 1",
            ),
            U("count1", f"{PAGES_N} === '4'", 8000),
            E(
                "same",
                "[document.activeElement === window.__tab, document.querySelector('.ks-side a[href=\"#brain\"]') === window.__tab, document.querySelector('#view-brain') === window.__panel, window.scrollY]",
            ),
            E("greet", "document.querySelector('#h-home').textContent"),
            E("calls", "window.__calls.filter((c) => c.includes('/api/home/')).slice(0, 4)"),
            E("eyes", "window.__eyes"),
            # the same version again asks nothing more
            wait(3600),
            E("calls2", "window.__calls.filter((c) => c.includes('/delta')).length"),
        ],
        init=page(),
    )
    v = out["by"]
    assert v["count0"] == "3" and v["focus0"] == "#brain" and v["mark"] == 400
    assert v["same"] == [True, True, True, 400]  # focus, scroll and the panel node survive
    assert v["greet"].endswith(", Asha R")
    assert v["calls"][0] == "GET /api/home/version" and "GET /api/home/delta?since=v1" in v["calls"]
    assert "wake" in v["eyes"] and v["calls2"] == 1
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_failed_poll_shows_the_stale_chip_and_the_next_answer_clears_it(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            READY,
            E("none", CHIP),
            E("down", "window.__stub['/api/home/version'] = 'fail'; 1"),
            U("stale", f"({CHIP}) !== null", 8000),
            E("chip", CHIP),
            E("role", "document.querySelector('.ks-state').getAttribute('role')"),
            E("glyph", "!!document.querySelector('.ks-state svg')"),
            E(
                "up",
                "window.__stub['/api/home/version'] = { v: 'v1', private: false, update: null }; 1",
            ),
            U("cleared", f"({CHIP}) === null", 8000),
            E(
                "key",
                "window.__stub['/api/home/version'] = { status: 401, json: { error: 'token' } }; 1",
            ),
            U("keychip", f"({CHIP}) === 'Open Keepfold from the tray or Start menu.'", 8000),
            E("still", PANELS),  # read-only: the page stays
        ],
        init=page(),
    )
    v = out["by"]
    assert (
        v["none"] is None
        and v["chip"] == "Keepfold is not answering. Your view is from 14:05."
        and v["role"] == "status"
        and v["glyph"] is True
    )
    assert v["still"] == 3
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_unlock_fetches_the_whole_private_home_and_a_refusal_is_a_toast_that_leaves_it_locked(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            READY,
            E(
                "label0",
                f"[document.querySelector(\"{LOCK}\").getAttribute('aria-label'), document.querySelector(\"{LOCK}\").getAttribute('aria-pressed'), {PAGES_N}]",
            ),
            E(
                "refuse",
                _lock_stubs("{ unlocked: false, message: 'Windows Hello was cancelled.' }") + "1",
            ),
            click(LOCK),
            U("toast", "!!document.querySelector('.toast')"),
            E("toast_text", "document.querySelector('.toast').textContent"),
            E(
                "locked",
                f"[document.querySelector(\"{LOCK}\").getAttribute('aria-pressed'), window.__calls.some((c) => c.includes('private=1'))]",
            ),
            E("allow", _lock_stubs() + "1"),
            click(LOCK),
            U(
                "pressed",
                f"document.querySelector(\"{LOCK}\").getAttribute('aria-pressed') === 'true'",
            ),
            E("label1", f"document.querySelector(\"{LOCK}\").getAttribute('aria-label')"),
            E("count", PAGES_N),
            E(
                "calls",
                "window.__calls.filter((c) => c.includes('unlock') || c.includes('private')) ",
            ),
        ],
        init=page(),
    )
    v = out["by"]
    assert v["label0"] == ["Show private items", "false", "3"]
    assert "Windows Hello was cancelled." in v["toast_text"] and v["locked"] == ["false", False]
    assert v["label1"] == "Hide private items" and v["count"] == "4"
    assert v["calls"][-2:] == [
        "POST /api/home/unlock",
        "GET /api/home?private=1",
    ]  # unlocked at once, the home whole, not a delta
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_poll_answer_that_raced_a_lock_switch_is_dropped(tmp_path, url):
    raced = json.dumps(
        {
            "v": "v2",
            "full": False,
            "sections": {},
            "pages": {"upsert": [], "removed": [], "order": [p["id"] for p in PAGES] + ["a", "b"]},
        }
    )
    hold = (
        f"window.__held = new Promise((r) => (window.__release = r)); window.__stub['/api/home/version'] = {{ v: 'v2', private: false, update: null }};"
        f"window.__stub['/api/home/delta'] = () => window.__held.then(() => ({raced}));"
    )
    out = run(
        tmp_path,
        url,
        [
            READY,
            E("lock", _lock_stubs() + "1"),
            E("hold", hold + "1"),
            U(
                "in_flight", "window.__calls.some((c) => c.includes('/api/home/delta'))", 8000
            ),  # the poll waits for its delta
            E(
                "private_now",
                "window.__stub['/api/home/version'] = { v: 'v3', private: true, update: null }; 1",
            ),
            click(LOCK),
            U(
                "pressed",
                f"document.querySelector(\"{LOCK}\").getAttribute('aria-pressed') === 'true'",
            ),
            E("count1", PAGES_N),
            E("release", "window.__release(); 1"),
            wait(500),
            E("count2", PAGES_N),
            E("pressed2", f"document.querySelector(\"{LOCK}\").getAttribute('aria-pressed')"),
        ],
        init=page(),
    )
    v = out["by"]
    assert (
        v["count1"] == "4" and v["count2"] == "4" and v["pressed2"] == "true"
    )  # the raced delta (6 pages) never lands
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_relock_on_the_server_refetches_the_public_home_whole(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            READY,
            E(
                "lock",
                _lock_stubs()
                + "window.__stub['/api/home/version'] = { v: 'v3', private: true, update: null }; 1",
            ),
            click(LOCK),
            U(
                "pressed",
                f"document.querySelector(\"{LOCK}\").getAttribute('aria-pressed') === 'true'",
            ),
            E("count1", PAGES_N),
            E(
                "relock",
                "window.__calls.length = 0; window.__stub['/api/home/version'] = { v: 'v4', private: false, update: null }; 1",
            ),
            U(
                "unpressed",
                f"document.querySelector(\"{LOCK}\").getAttribute('aria-pressed') === 'false'",
                8000,
            ),
            E("count2", PAGES_N),
            E(
                "calls",
                "window.__calls.filter((c) => c.includes('/api/home') && !c.includes('version'))",
            ),
        ],
        init=page(),
    )
    v = out["by"]
    assert v["count1"] == "4" and v["count2"] == "3"
    assert v["calls"][0] == "GET /api/home" and not any(
        "private" in c or "delta" in c for c in v["calls"]
    )  # the public home, whole
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_page_head_greets_by_the_sky_dates_the_day_keeps_the_privacy_pill_and_stands_the_mascot(
    tmp_path, url
):
    steps = [
        until("!!document.querySelector('#h-home')"),
        E("greet", "document.querySelector('#h-home').textContent"),
    ]
    # the greeting follows the local clock (05-11:59 morning, 12-16:59 afternoon, 17 on evening, a late night too), never the sky
    greets = {}
    for hour, minute, sky in (
        (4, 59, "day"),
        (5, 0, "night"),
        (11, 21, "night"),
        (11, 59, "dusk"),
        (12, 0, "dawn"),
        (11, 26, "dusk"),
        (16, 59, "night"),
        (17, 0, "dawn"),
        (21, 59, "day"),
        (22, 0, "day"),
    ):
        out = run(tmp_path, url + "&sky=" + sky, steps, init=page(clock_at(hour, minute)))
        greets[(hour, minute, sky)] = out["by"]["greet"]
    assert greets == {
        (4, 59, "day"): "Good evening, Asha",
        (5, 0, "night"): "Good morning, Asha",
        (11, 21, "night"): "Good morning, Asha",
        (11, 59, "dusk"): "Good morning, Asha",
        (12, 0, "dawn"): "Good afternoon, Asha",
        (11, 26, "dusk"): "Good morning, Asha",
        (16, 59, "night"): "Good afternoon, Asha",
        (17, 0, "dawn"): "Good evening, Asha",
        (21, 59, "day"): "Good evening, Asha",
        (22, 0, "day"): "Good evening, Asha",
    }
    out = run(
        tmp_path,
        url + "&sky=night",
        [
            READY,
            E("date", "document.querySelector('#view-home .ks-date').textContent"),
            E("pill", "document.querySelector('#view-home .ks-pills').textContent"),
            E(
                "brand",
                "(() => { const b = document.querySelector('.ks-brand'); return [b.textContent.trim(), b.getBoundingClientRect().height > 0]; })()",
            ),
            E(
                "eyes",
                "(() => { const e = document.querySelector('.ks-mascot'); const b = e.querySelector('svg').getBoundingClientRect(); return [e.getAttribute('aria-hidden'), Math.round(b.width), e.closest('#view-home') !== null]; })()",
            ),
            E("others", "document.querySelectorAll('.ks-mascot').length"),
            E(
                "caps",
                "[...document.querySelectorAll('#view-home .ks-head *')].some((e) => getComputedStyle(e).textTransform === 'uppercase')",
            ),
            E(
                "side",
                "(() => { const s = document.querySelector('.ks-side'); const c = getComputedStyle(s); return [c.display, c.position]; })()",
            ),
            {"op": "viewport", "w": 700, "h": 800},
            wait(300),
            E(
                "narrow",
                "(() => { const t = document.querySelector('.ks-tabs'); return [getComputedStyle(document.querySelector('.ks-side')).display, !!t && getComputedStyle(t).display !== 'none', document.querySelector('#view-home .ks-date').textContent]; })()",
            ),
            {"op": "viewport", "w": 320, "h": 700},
            wait(300),
            E(
                "flow",
                "document.scrollingElement.scrollWidth <= document.scrollingElement.clientWidth",
            ),
        ],
        init=page(clock_at(11, 21)),
    )
    v = out["by"]
    assert re.fullmatch(r"\w+, 11:21 AM", v["date"]), v[
        "date"
    ]  # the weekday and the clock, AM/PM, whatever the sky
    assert v[
        "pill"
    ].startswith(
        "Kept on this computer"
    )  # the privacy pill sits beside the date (the app's button: it adds what is on, to a screen reader)
    assert v["brand"] == ["Keepfold", True]
    assert v["eyes"][0] == "true" and 80 <= v["eyes"][1] <= 140 and v["eyes"][2] is True
    assert v["others"] == 1  # the mascot is Home's alone
    assert v["caps"] is False
    assert v["side"][0] != "none"
    # under 768 px the sidebar gives way to the tab bar, and the date line drops its clock
    assert v["narrow"][0] == "none" and v["narrow"][1] is True
    assert re.fullmatch(r"\w+", v["narrow"][2]), v["narrow"][2]
    assert v["flow"] is True
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_update_chip_is_a_button_in_installer_mode_a_link_otherwise_and_sits_in_the_page_head(
    tmp_path, url
):
    inst = {"v": "v1", "private": False, "update": {"version": "1.2.3", "mode": "installer"}}
    out = run(
        tmp_path,
        url,
        [
            READY,
            U("chip", "!!document.querySelector('#view-home .ks-update')", 8000),
            E(
                "chip",
                "(() => { const c = document.querySelector('#view-home .ks-update'); return [c.tagName, c.title, c.innerText, c.getBoundingClientRect().width > 40]; })()",
            ),
            E("focus", "document.querySelector('#view-home .ks-update').focus(); 0"),
            U("tip", "!!document.querySelector('.tip')"),
            E("tip_text", "document.querySelector('.tip').textContent"),
            E(
                "settings",
                "document.querySelector('.ks-side a[href$=\"#settings\"]').getAttribute('href')",
            ),
            E("post", "window.__stub['/api/update/apply'] = { ok: true }; 1"),
            click("#view-home .ks-update", "!!document.querySelector('.dialog-title')"),
            U("ask", "!!document.querySelector('.dialog-title')"),
            E("ask_text", "document.querySelector('.dialog-title').textContent"),
            E("before", "window.__calls.filter((c) => c.includes('update')).length"),
            click("#confirm-no"),
            E("after_cancel", "window.__calls.filter((c) => c.includes('update')).length"),
            click("#view-home .ks-update", "!!document.querySelector('.dialog-title')"),
            U("ask2", "!!document.querySelector('#confirm-ok')"),
            click("#confirm-ok", "!document.querySelector('#confirm-ok')"),
            U("toast", "!!document.querySelector('.toast')"),
            E("toast_text", "document.querySelector('.toast').textContent"),
            E("calls", "window.__calls.filter((c) => c.includes('update'))"),
        ],
        init=[STUB, serve(version=inst)],
    )
    v = out["by"]
    assert (
        v["chip"][0] == "BUTTON"
        and v["chip"][1] == ""  # the words are a Tip, not a native title
        and v["tip_text"].startswith("Restart to update")
        and v["chip"][2] == "Restart to update"
        and v["chip"][3] is True
        and v["settings"] == "#settings"
    )
    assert v["ask_text"] == "Restart Keepfold to update?" and v["before"] == v["after_cancel"] == 0
    assert "Keepfold is closing to install the update" in v["toast_text"] and v["calls"] == [
        "POST /api/update/apply"
    ]
    clean(out)
    other = {"v": "v1", "private": False, "update": {"version": "1.2.3", "mode": "pip"}}
    out = run(
        tmp_path,
        url,
        [
            READY,
            U("chip", "!!document.querySelector('#view-home .ks-update')", 8000),
            E(
                "a",
                "[document.querySelector('#view-home .ks-update').tagName, document.querySelector('#view-home .ks-update').getAttribute('href')]",
            ),
        ],
        init=[STUB, serve(version=other)],
    )
    assert out["by"]["a"] == ["A", "#settings/status"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_toast_sits_bottom_right_and_full_width_at_the_bottom_under_600(tmp_path, url):
    steps = [
        READY,
        *OPEN_PAL,
        *type_text("doctor"),
        key("Enter", "Enter", 13),
        U("toast", "!!document.querySelector('.toast')"),
        wait(300),
        E(
            "box",
            "(() => { const b = document.querySelector('.toast').getBoundingClientRect(); return [b.right, b.bottom, b.width, document.documentElement.clientWidth, innerHeight]; })()",
        ),
    ]
    out = run(tmp_path, url, steps, init=page())
    r, b, w, iw, ih = out["by"]["box"]
    # bottom right, above the dock; the stable scrollbar gutter (15 px) sits to its right when the page has no scrollbar
    assert iw - r <= 32 + 15 and ih - b <= 140 and w <= 400
    out = run(tmp_path, url, [{"op": "viewport", "w": 500, "h": 700}, *steps], init=page())
    r, b, w, iw, ih = out["by"]["box"]
    assert (
        w >= iw - 24 - 15 and ih - b <= 140
    )  # full width but for a 12 px margin each side (and the stable scrollbar gutter), above the tab bar
    clean(out)


# ---- 6. theme ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_theme_persists_one_key_reads_the_legacy_key_follows_the_sky_until_chosen_and_the_stage_stays_dark(
    tmp_path, url
):
    bg = "getComputedStyle(document.body).backgroundColor"
    scheme = lambda v: {"op": "media", "features": [{"name": "prefers-color-scheme", "value": v}]}  # noqa: E731
    stage = "(() => { const d = document.createElement('div'); d.className = 'stage'; document.body.append(d); const c = getComputedStyle(d).getPropertyValue('--color-data-1').trim(); d.remove(); return c; })()"
    # the sidebar's one theme control: System, Light, Dark; the checked one is the mode in force (System follows the sky)
    label = "document.querySelector('.ks-theme [aria-checked=\"true\"]').getAttribute('aria-label')"
    pick = lambda name: click(f".ks-theme [aria-label='{name}']")  # noqa: E731
    out = run(
        tmp_path,
        url,
        [
            READY,
            E("start", f"[document.documentElement.dataset.theme || null, {bg}, {label}, {stage}]"),
            scheme("dark"),
            U("dark", "matchMedia('(prefers-color-scheme: dark)').matches"),
            wait(300),
            until_skip(ANIMS_DONE),
            E(
                "sys_dark",
                f"[document.documentElement.dataset.theme || null, {bg}, {label}, {stage}]",
            ),
            scheme("light"),
            U("light", "matchMedia('(prefers-color-scheme: light)').matches"),
            wait(300),
            until_skip(ANIMS_DONE),
            pick("Dark"),
            wait(300),
            until_skip(ANIMS_DONE),
            E(
                "chosen",
                f"[document.documentElement.dataset.theme, localStorage.getItem('keepfold-theme'), localStorage.getItem('keepfold-app-theme'), {bg}, {label}, {stage}]",
            ),
            scheme("dark"),
            U("dark2", "matchMedia('(prefers-color-scheme: dark)').matches"),
            wait(300),
            until_skip(ANIMS_DONE),
            E("sticks", bg),
            pick("System"),
            wait(300),
            until_skip(ANIMS_DONE),
            E(
                "system",
                f"[document.documentElement.dataset.theme || null, localStorage.getItem('keepfold-theme'), {label}]",
            ),
            # the legacy key is read, never written
            E(
                "legacy",
                "localStorage.removeItem('keepfold-theme'); localStorage.setItem('keepfold-app-theme', 'day'); 1",
            ),
            {"op": "reload"},
            READY,
            wait(200),
            until_skip(ANIMS_DONE),
            E(
                "legacy_read",
                f"[document.documentElement.dataset.theme, localStorage.getItem('keepfold-theme'), {bg}]",
            ),
            pick("Dark"),
            wait(300),
            until_skip(ANIMS_DONE),
            E(
                "legacy_write",
                "[document.documentElement.dataset.theme, localStorage.getItem('keepfold-theme'), localStorage.getItem('keepfold-app-theme')]",
            ),
        ],
        init=page(),
    )
    v = out["by"]
    light_bg, dark_bg = (
        "rgb(214, 230, 255)",
        "rgb(9, 8, 12)",
    )  # the day sky's and the night sky's ground (the run loads at ?sky=day)
    assert v["start"] == [
        None,
        light_bg,
        "System",
        "#6295d4",
    ]  # follows the sky (day); the stage takes the dark data set
    assert v["sys_dark"] == [
        None,
        dark_bg,
        "System",
        "#6295d4",
    ]  # a dark device stands for a night sky here: the sky decides, live
    assert (
        v["chosen"] == ["dark", "night", None, dark_bg, "Dark", "#6295d4"]
        and v["sticks"] == dark_bg
    )
    assert v["system"] == [None, None, "System"]  # System removes the key and follows the sky again
    assert (
        v["legacy_read"][0] == "light"
        and v["legacy_read"][1] is None
        # the reload drops ?sky=day (the app cleans its address bar), so the sun picks the light ground: dawn, day or dusk
        and v["legacy_read"][2] in ("rgb(250, 229, 217)", light_bg, "rgb(207, 198, 218)")
    )
    assert v["legacy_write"] == ["dark", "night", "day"]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_big_first_embedding_shows_a_small_progress_line_that_counts_up_and_goes_when_done(
    tmp_path, url
):
    def ver(done: int | None) -> str:
        ind = {"done": done, "total": 6049} if done else None
        return f"window.__stub['/api/home/version'] = {{ v: 'v1', private: false, update: null, indexing: {json.dumps(ind)} }}; 1"

    out = run(
        tmp_path,
        url,
        [
            READY,
            E("none", CHIP),
            E("a", ver(3000)),
            U("first", f"{CHIP} === 'Indexing 3,000 of 6,049 notes'", 8000),
            E("b", ver(4000)),
            U("second", f"{CHIP} === 'Indexing 4,000 of 6,049 notes'", 8000),
            E("usable", "!!document.querySelector('#dash')"),  # the page is not blocked
            E("c", ver(None)),
            U("gone", f"{CHIP} === null", 8000),
        ],
        init=page(),
    )
    assert out["by"]["none"] is None and out["by"]["usable"] is True
    clean(out)
