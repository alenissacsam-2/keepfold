# ruff: noqa: E501, F811
"""P2-3: the app shell in the React build (web/src: rail, top bar, header, section frame, job line,
toast, confirm dialog, gone banner), in a real headless Chrome or Edge under the app's CSP, driven by
tests/shell_driver.cjs. Skipped without node 22+ or a Chromium browser."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from a11y_harness import check_a11y
from browser_harness import BROWSER, BROWSER_ENV
from test_app import call, fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_skeleton import live  # noqa: F401  (a fixture)

from keepfold.app import server

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "src" / "keepfold" / "assets"
DRIVER = Path(__file__).resolve().parent / "shell_driver.cjs"
SRC = ROOT / "web" / "src"


def run_page(tmp_path, url, steps, **cfg) -> dict:
    """One browser session: open `url`, run `steps` (see shell_driver.cjs), return its JSON."""
    node = shutil.which("node")
    if node is None or BROWSER is None:
        pytest.skip("needs node and a Chromium browser (Chrome or Edge)")
    major = subprocess.run([node, "--version"], capture_output=True, text=True).stdout
    if int((major.strip().lstrip("v").split(".") or ["0"])[0] or 0) < 22:
        pytest.skip("needs node 22 or newer (a global WebSocket)")
    run = tmp_path / f"shell-{len(list(tmp_path.glob('shell-*')))}"
    run.mkdir()
    (run / "cfg.json").write_text(
        json.dumps(
            {"browser": BROWSER, "profile": str(run / "profile"), "url": url, "steps": steps, **cfg}
        ),
        encoding="utf-8",
    )
    r = subprocess.run(
        [node, str(DRIVER), str(run / "cfg.json")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=BROWSER_ENV,
        timeout=300,
    )
    crashed_on_exit = sys.platform == "win32" and "UV_HANDLE_CLOSING" in (r.stderr or "")
    assert r.returncode == 0 or crashed_on_exit, r.stderr or r.stdout[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert "fatal" not in out, out["fatal"]
    # the answers of the eval and until steps, in order (the other steps have none)
    out["vals"] = [
        v
        for step, v in zip(steps, out["results"], strict=True)
        if step["op"] in ("eval", "until", "ax") and not step.get("skip")
    ]
    return out


# a dialog that is open and has stopped moving: `.dialog` alone also matches one still closing (it stays in the DOM for its exit)
DIALOG_OPEN = "(() => { const d = document.querySelector('.dialog[data-open]'); return !!d && !d.hasAttribute('data-starting-style') && d.getAnimations().length === 0; })()"


def ev(js: str) -> dict:
    return {"op": "eval", "js": js}


def until(js: str, ms: int = 5000) -> dict:
    return {"op": "until", "js": js, "ms": ms}


def wait(ms: int) -> dict:
    return {"op": "wait", "ms": ms}


def until_skip(js: str, ms: int = 5000) -> dict:
    """A condition wait that adds no answer to out["vals"] (so a test's v[N] indices do not move)."""
    return {"op": "until", "js": js, "ms": ms, "skip": True}


def click(sel: str) -> dict:
    return {"op": "click", "sel": sel}


def key(k: str, code: str | None = None, vk: int = 0) -> dict:
    return {"op": "key", "key": k, "code": code or k, "vk": vk}


# The days a page shows, far from UTC. Run the page with timezone=<zone> (CDP Emulation.setTimezoneOverride); this init script
# then puts window.__days in it: an item 10 UTC days old at hour `h` (its UTC date and its local date differ), one from local yesterday, and
# the local date and the local calendar distance of the old one, read with Intl (independent of the page's own Date arithmetic).
TIMEZONES = [("America/Los_Angeles", 3), ("Pacific/Auckland", 20)]


def days_init(tz: str, h: int) -> str:
    return """(() => {
  const tz = %s, h = %d;
  const old = new Date(); old.setUTCDate(old.getUTCDate() - 10); old.setUTCHours(h, 0, 0, 0);
  const yday = new Date(); yday.setDate(yday.getDate() - 1); yday.setHours(0, 0, 0, 0); // local yesterday at midnight: always 24 h or more ago (a run at 00:04 local saw "23 hours ago" with 00:05), except across a 23-hour DST day
  const day = (d) => new Intl.DateTimeFormat('en-CA', { timeZone: tz }).format(d);
  const n = (a, b) => Math.round((Date.UTC(...day(a).split('-').map((x, i) => x - (i === 1))) - Date.UTC(...day(b).split('-').map((x, i) => x - (i === 1)))) / 864e5);
  window.__days = { old: old.toISOString(), yday: yday.toISOString(), localOld: day(old), utcOld: old.toISOString().slice(0, 10), nOld: n(new Date(), old), zone: Intl.DateTimeFormat().resolvedOptions().timeZone };
})();""" % (json.dumps(tz), h)  # noqa: UP031


UP = "http://127.0.0.1:%d/manage?t=%s"
READY = until("!!document.querySelector('main h1')")


@pytest.fixture
def url(live):
    return UP % (live.port, live.token)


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


# ---- accessibility: the P2-2 harness on every section route and on the snapshot ----

# the thirteen sections, in the rail's and the boot's order
SECTION_IDS = [
    "tonight",
    "setup",
    "chat",
    "status",
    "review",
    "xray",
    "connect",
    "llm",
    "browse",
    "vault",
    "about",
    "business",
    "appearance",
]


def _web_sections() -> list[str]:
    m = re.search(
        r"export const SECTIONS = \[([^\]]*)\]", (SRC / "sections.ts").read_text(encoding="utf-8")
    )
    return re.findall(r"'([a-z]+)'", m[1])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("section", SECTION_IDS)
def test_every_section_route_passes_the_accessibility_harness(tmp_path, url, section):
    report = check_a11y(
        f"{url}#{section}", tmp_path, ready_js="!!document.querySelector('main h1')"
    )
    assert report["problems"] == [], report["problems"]


# ---- the page stub: answers for chosen /api paths (everything else reaches the real app) ----

STUB = r"""
window.__stub = {}; window.__calls = [];
const real = window.fetch.bind(window);
window.fetch = (u, o) => {
  const p = new URL(u, location.href).pathname;
  window.__calls.push((o && o.method || 'GET') + ' ' + p);
  const s = window.__stub[p];
  if (s === undefined) return real(u, o);
  return Promise.resolve(typeof s === 'function' ? s(o) : s).then((v) => {
    if (v === 'fail') throw new TypeError('Failed to fetch');
    return new Response(JSON.stringify(v.json === undefined ? v : v.json), { status: v.status || 200 });
  });
};
// the story page's two screens ask these routes; a test changes them
window.__stub['/api/status'] = {marker: 'one'}; window.__stub['/api/chat'] = {marker: 'chat'};"""
NEEDS = "window.__stub['/api/app/welcome'] = {vault: true, welcome_done: true}; window.__stub['/api/review'] = {count: 3};"
BUSINESS = "window.__stub['/api/business'] = {edition: 'business'};"
NAV = (
    "[...document.querySelectorAll('nav[aria-label=Sections] a')].map((a) => a.textContent.trim())"
)
SIDE_ITEMS = "[...document.querySelectorAll('.ks-side a.ks-item')].map((a) => a.textContent.trim().replace(/\\d+$/, ''))"
SIDE_HREFS = (
    "[...document.querySelectorAll('.ks-side a.ks-item')].map((a) => a.getAttribute('href'))"
)
YOU = ".ks-tabs .ks-tab[aria-haspopup='dialog']"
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
    # folded: icon only, a plain 8 px ember dot on the icon's corner, the same name
    assert r[7] == [
        True,
        "Needs you, 3 waiting",
        40,
        "8px",
        "rgb(186, 78, 54)",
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


def _settle(dark: bool) -> dict:
    js = (
        "matchMedia('(prefers-color-scheme: dark)').matches === "
        + ("true" if dark else "false")
        + " && document.querySelector('.ks-skytog') !== null"
    )
    return {"op": "until", "js": js, "ms": 5000, "skip": True}


SETTLE_DARK, SETTLE_LIGHT = _settle(True), _settle(False)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_theme_uses_one_key_reads_the_legacy_key_and_follows_the_sky_until_chosen(tmp_path, url):
    # the run loads at ?sky=day, so System is the day sky; the device's own dark setting does not decide
    bg = "getComputedStyle(document.body).backgroundColor"
    toggle = ".ks-skytog"
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            ev("[document.documentElement.dataset.theme || null, " + bg + "]"),
            click(toggle),
            wait(400),
            ev(
                "[document.documentElement.dataset.theme, localStorage.getItem('keepfold-theme'), localStorage.getItem('keepfold-app-theme'), "
                + bg
                + ", document.querySelector('"
                + toggle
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
            click(toggle),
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
        "Switch to the day theme",
    ]  # one key; data-theme only once chosen
    assert v[5] == ["dark", None, "night", night_bg]  # the legacy key is read, not written
    assert v[6] == ["light", "day"]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- toast ----

LAB = "#shell-story"
TOASTS = "[...document.querySelectorAll('.toast:not([data-ending-style])')].map((t) => t.querySelector('.toast-msg').textContent)"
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


# ---- confirm ----

GOT = "(" + TOASTS + ").includes('Forgotten.')"
FOCUSED = {
    "op": "until",
    "js": "!!document.activeElement.closest('.dialog')",
    "ms": 5000,
    "skip": True,
}  # Base UI moves focus in a frame after it opens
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


# ---- the job line ----

# the page's own first look at /api/job (on open) is in flight for a moment: a "look now" sent
# meanwhile is dropped by design (initial polls do not queue), so tests let it finish first
FIRST_POLL = {
    "op": "until",
    "js": "window.__calls.includes('GET /api/job')",
    "ms": 8000,
    "skip": True,
}


def _job(**kw):
    j = {
        "name": "Indexing your notes",
        "section": "setup",
        "running": True,
        "cancellable": True,
        "line": "note 3",
        "seconds": 4,
        "error": None,
        "result": None,
        "progress": None,
    }
    return json.dumps({"job": {**j, **kw}})


JOBLINE = """(() => { const l = document.querySelector('#jobline'); const b = l.getBoundingClientRect();
  return { state: l.dataset.state, name: l.querySelector('#job-name').textContent, line: l.querySelector('#job-line').textContent,
    time: l.querySelector('#job-time').textContent, cancel: !l.querySelector('#job-cancel').hidden, det: l.hasAttribute('data-determinate'),
    f: l.style.getPropertyValue('--f'), bar: !!l.querySelector('.job-bar'), w: b.width, torn: !!l.querySelector('.job-fail'),
    role: l.getAttribute('role'), live: l.getAttribute('aria-live') }; })()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_job_line_shows_running_stepped_ended_and_failed_jobs_from_the_job_route(tmp_path, url):
    look = (
        "document.dispatchEvent(new Event('visibilitychange'))"  # the 'look now' a shown page does
    )

    def stub(body, then=""):  # an answer for /api/job (no value of its own)
        return {"op": "eval", "js": f"window.__stub['/api/job'] = {body}; {then}; 0", "skip": True}

    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            FIRST_POLL,
            wait(1000),
            ev(JOBLINE),  # nothing running: a live region that is not visible
            stub(_job(), look),
            until("document.querySelector('#jobline').dataset.state === 'running'"),
            ev(JOBLINE),
            stub(
                _job(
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
            ),
            until("document.querySelector('#jobline').hasAttribute('data-determinate')", 3000),
            ev(JOBLINE),
            stub(_job(running=False, cancellable=False, result={"ok": True}, seconds=9)),
            until("document.querySelector('#jobline').dataset.state === 'ok'", 3000),
            ev(JOBLINE),
            ev(TOASTS),
            until("document.querySelector('#jobline').dataset.state === 'idle'", 11000),
            ev(JOBLINE),
            # a running job fails: the error shows once as a toast, the line says only "failed" with a torn-edge glyph
            stub(_job(), look),
            until("document.querySelector('#jobline').dataset.state === 'running'"),
            stub(_job(running=False, error="No network.", seconds=2)),
            until("document.querySelector('#jobline').dataset.state === 'bad'", 3000),
            ev(JOBLINE),
            wait(300),
            ev("[...document.querySelectorAll('[role=alert]')].map((e) => e.textContent)"),
            ev("getComputedStyle(document.querySelector('#job-name')).color"),
            # a stopped job names what it needs
            stub(_job(), look),
            until("document.querySelector('#jobline').dataset.state === 'running'"),
            stub(_job(running=False, result={"need": "embed"})),
            until("document.querySelector('#jobline').dataset.state === 'ended'", 3000),
            ev("document.querySelector('#job-name').textContent"),
            # Cancel posts to /api/job/cancel; a 409 (busy) shows the job this page did not start
            stub(_job(), look),
            until("document.querySelector('#jobline').dataset.state === 'running'"),
            {
                "op": "eval",
                "js": "window.__stub['/api/job/cancel'] = {status: 409, json: {error: 'Wait: Importing new history is still running.'}}; 0",
                "skip": True,
            },
            {
                "op": "eval",
                "js": "document.querySelector('#job-cancel').click(); 0",
                "skip": True,
            },  # a click by point lands on the error toast when the page is short
            wait(800),
            ev(
                "[window.__calls.filter((c) => c === 'POST /api/job/cancel').length, window.__calls.filter((c) => c === 'GET /api/job').length > 3]"
            ),
            ev(
                TOASTS
                + ".concat([...document.querySelectorAll('[role=alert]')].map((e) => e.textContent))"
            ),
        ],
        init=[STUB],
        limit=150,
    )
    v = out["vals"]
    assert v[1]["state"] == "idle" and v[1]["name"] == "Nothing running." and v[1]["w"] == 1
    assert (v[1]["role"], v[1]["live"]) == ("status", "polite")
    assert (
        v[3]["state"] == "running"
        and v[3]["name"] == "Indexing your notes"
        and v[3]["line"] == "note 3"
    )
    assert (
        v[3]["time"] == "4 s"
        and v[3]["cancel"] is True
        and v[3]["bar"] is True
        and v[3]["det"] is False
        and v[3]["w"] > 300
    )
    assert v[5]["line"] == "Step 3 of 5, checking titles, 42%, about 2 min left"
    assert v[5]["det"] is True and v[5]["f"] == "0.48"
    assert (
        v[7]["state"] == "ok"
        and v[7]["name"] == "Indexing your notes: done"
        and v[7]["time"] == "9 s"
    )
    assert v[7]["cancel"] is False and v[7]["bar"] is False and v[8] == []
    assert v[10]["state"] == "idle" and v[10]["name"] == "Nothing running."  # 8 s after it ended
    assert (
        v[13]["state"] == "bad"
        and v[13]["name"] == "Indexing your notes: failed"
        and v[13]["torn"] is True
    )
    assert v[14] == ["No network."]  # shown once, by the toast
    assert v[15].startswith("rgb(23, 21, 28)")  # ink, never red
    assert v[18] == "Indexing your notes: stopped: needs the search model"
    assert v[20] == [1, True]
    assert v[21][0] == "Wait: Importing new history is still running."  # the refusal, as an alert
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_stepped_job_fill_moves_by_scalex_of_its_fraction(tmp_path, url):
    """(test_motion.py::test_a_progress_fill_moves_with_scalex; the press and toast-slide tests are dropped, the design owns motion now): a
    stepped job's bar is scaleX(--f), read as the computed matrix: the fraction on its x scale, nothing on y, no move."""
    look = "document.dispatchEvent(new Event('visibilitychange'))"
    fill = "(() => { const l = document.querySelector('#jobline'); const m = new DOMMatrix(getComputedStyle(l.querySelector('.job-bar'), '::after').transform); return [getComputedStyle(l.querySelector('.job-bar'), '::after').transform, m.a, m.d, m.e, l.style.getPropertyValue('--f')]; })()"

    def step(overall):
        return {
            "op": "eval",
            "js": "window.__stub['/api/job'] = "
            + _job(
                progress={
                    "step": 1,
                    "steps": 2,
                    "label": "reading",
                    "done": overall,
                    "total": 100,
                    "pct": overall,
                    "overall": overall,
                }
            )
            + "; 0",
            "skip": True,
        }

    out = run_page(
        tmp_path,
        url + "#status",
        [
            # a look that the first poll was still answering is only noted (pollAgain), so ask again until the line has the stepped job; the fill is
            # then read only once its bar exists (a read of a line that is still idle threw on a loaded runner)
            READY,
            FIRST_POLL,
            step(48),
            {"op": "eval", "js": look, "skip": True},
            until(
                "("
                + look
                + ", document.querySelector('#jobline').hasAttribute('data-determinate') && !!document.querySelector('#jobline .job-bar'))",
                10000,
            ),
            ev(fill),
            step(100),
            until(
                "document.querySelector('#jobline').style.getPropertyValue('--f') === '1' && !!document.querySelector('#jobline .job-bar')",
                10000,
            ),
            ev(fill),
        ],
        init=[STUB],
        limit=150,
    )
    v = out["vals"]
    assert v[2] == ["matrix(0.48, 0, 0, 1, 0, 0)", 0.48, 1, 0, "0.48"]
    assert v[4][1:4] == [1, 1, 0] and v[4][4] == "1"
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_job_that_was_cancelled_reads_cancelled_and_is_not_an_error(tmp_path, url):
    """(test_app_js.py::test_a_command_that_failed_shows_as_failed): a result {ok: false, cancelled: true} reads "<job>: cancelled": the
    line is ended, not failed, and no error toast says otherwise."""
    look = "document.dispatchEvent(new Event('visibilitychange'))"

    def stub(body, then=""):
        return {"op": "eval", "js": f"window.__stub['/api/job'] = {body}; {then}; 0", "skip": True}

    out = run_page(
        tmp_path,
        url + "#status",
        [
            # a look sent while the page's first poll is in flight is dropped by design (initial polls do not queue), so each wait asks again
            # until the line has the state (a macOS and a Windows runner lost the one look and sat idle)
            READY,
            FIRST_POLL,
            stub(_job()),
            until(
                "(" + look + ", document.querySelector('#jobline').dataset.state === 'running')",
                10000,
            ),
            stub(_job(running=False, cancellable=False, result={"ok": False, "cancelled": True})),
            until(
                "(" + look + ", document.querySelector('#jobline').dataset.state === 'ended')",
                10000,
            ),
            ev(JOBLINE),
            wait(300),
            ev(
                "[...document.querySelectorAll('[role=alert], .toast[data-type=error]')].map((e) => e.textContent).filter((t) => t)"
            ),
        ],
        init=[STUB],
        limit=150,
    )
    v = out["vals"]
    assert (v[3]["state"], v[3]["name"], v[3]["cancel"], v[3]["torn"]) == (
        "ended",
        "Indexing your notes: cancelled",
        False,
        False,
    )
    assert v[4] == []
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- gone (X1) ----

EYES = "document.querySelector('[data-eyes] svg').dataset.state"
INERT = "['.ks-chrome', '.ks-wrap > div', '#jobline'].map((s) => document.querySelector(s).inert)"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_gone_shows_the_alert_banner_makes_the_shell_inert_closes_dialogs_and_the_eyes_sleep(
    tmp_path, live
):
    base = f"http://127.0.0.1:{live.port}/manage"
    # a wrong key: the banner says so, with how to reopen
    out = run_page(
        tmp_path,
        base + "?t=wrong#status",
        [
            READY,
            until("!!document.querySelector('#gone')"),
            ev(
                "[document.querySelector('#gone').getAttribute('role'), document.querySelector('#gone').textContent, document.querySelector('main .ks-wrap').firstElementChild.id]"
            ),
            ev(INERT),
            wait(300),
            ev("document.querySelector('main').inert"),
        ],
        init=[STUB],
    )
    v = out["vals"]
    assert v[2] == [
        "alert",
        "This page lost its key. " + server.reopen(),
        "gone",
    ]  # at the top of main
    assert v[3] == [
        True,
        True,
        True,
    ]  # sidebar and tab bar, the page and the job line are inert; the banner stays live
    assert v[4] is False
    # (the browser logs the 401 itself as a network error: an answer, not a script error)
    assert (
        [e for e in out["errors"] if not e.startswith("log network")] == []
        and out["csp"] == []
        and out["styles"] == 0
    )
    # the app stops answering while a dialog is open: it closes, the default words show
    out = run_page(
        tmp_path,
        f"{base}?t={live.token}{LAB}",
        [
            until("!!document.querySelector('#st-confirm')"),
            FIRST_POLL,
            wait(1000),
            click("#st-confirm"),
            until("!!document.querySelector('.dialog')"),
            ev(
                "window.__stub['/api/job'] = 'fail'; document.dispatchEvent(new Event('visibilitychange')); 0"
            ),
            until("!!document.querySelector('#gone')", 3000),
            until_skip("document.querySelector('.dialog') === null", 5000),
            ev(
                "[document.querySelector('.dialog') === null, document.querySelector('#gone').textContent, "
                + EYES
                + "]"
            ),
        ],
        init=[STUB],
    )
    assert out["vals"][4] == [True, "The Keepfold app has stopped. " + server.reopen(), "sleep"]
    # Quit: the confirm, then POST /api/quit, then the banner with its own words, and nothing polls again
    out = run_page(
        tmp_path,
        f"{base}?t={live.token}#settings",
        [
            READY,
            ev("window.__stub['/api/quit'] = {ok: true}; 0"),
            click(".sh-me .sh-set:last-child button"),
            until("!!document.querySelector('.dialog')"),
            FOCUSED,
            ev(
                "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent, document.activeElement.id, document.activeElement.textContent]"
            ),
            click("#confirm-ok"),
            until("!!document.querySelector('#gone')", 3000),
            wait(600),
            ev(
                "[document.querySelector('#gone').textContent, document.querySelector('.dialog') === null, window.__calls.includes('POST /api/quit')]"
            ),
            ev("window.__calls.filter((c) => c === 'GET /api/job').length"),
            ev("document.dispatchEvent(new Event('visibilitychange')); 0"),
            wait(1200),
            ev("window.__calls.filter((c) => c === 'GET /api/job').length"),
            ev(INERT),
        ],
        init=[STUB],
    )
    v = out["vals"]
    assert v[3] == [
        "Stop Keepfold?",
        "Running jobs are cancelled; your notes folder is not affected.",
        "confirm-ok",
        "Quit",
    ]
    assert v[5] == ["The Keepfold app has stopped. You can close this tab.", True, True]
    assert v[8] == v[6] and v[9] == [True, True, True]  # polling stopped
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- the eyes, the save pulse and reduced motion ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_eyes_react_to_real_events_and_a_save_flies_a_slip_to_them(tmp_path, url):
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-save')"),
            ev(EYES),
            click("#st-recall"),
            until(f"{EYES} === 'recall'", 2000),
            click("#st-recall-off"),
            until(f"{EYES} === 'idle'", 2000),
            # the page shows again: the eyes wake
            ev("document.dispatchEvent(new Event('visibilitychange')); 0"),
            until(f"{EYES} === 'wake'", 2000),
            until(f"{EYES} === 'idle'", 3000),
            click("#st-save"),
            until("!!document.querySelector('.slip')", 1500),
            until(f"{EYES} === 'saving'", 3000),
            ev(
                "[document.querySelector('#announce').textContent, !!document.querySelector('.slip'), (document.querySelector('.saved') || {}).textContent]"
            ),
            until(f"{EYES} === 'idle'", 4000),
            until("document.querySelector('.saved') === null", 3000),
            ev("document.querySelector('.slip') === null"),
        ],
        init=[STUB],
        limit=150,
    )
    v = out["vals"]
    assert (
        v[1] == "idle" and v[12] is True
    )  # the slip is gone again, and the saved mark after 1.5 s
    assert (
        v[9][0] == "Saved" and v[9][2] == "Saved"
    )  # announced, and a check and the word beside the control
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_under_reduced_motion_a_save_pulses_nothing_flies_nothing_and_no_animation_runs(
    tmp_path, url
):
    job = (
        "window.__stub['/api/job'] = " + _job() + ";"
    )  # the page's first answer: no look can be dropped
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-save')"),
            until("document.querySelector('#jobline').dataset.state === 'running'", 8000),
            wait(900),  # the eyes' wake (the page "showed again" to start the job look) is over
            click("#st-save"),
            wait(250),
            ev(
                "[document.querySelector('.slip'), document.querySelector('#announce').textContent, "
                + EYES
                + ", (document.querySelector('.saved') || {}).textContent]"
            ),
            wait(500),
            ev(
                "document.getAnimations().map((a) => (a.animationName || a.transitionProperty) + ' on ' + (a.effect.target.className.baseVal || a.effect.target.className))"
            ),
            ev(
                "[document.querySelector('#jobline').dataset.state, document.querySelector('#jobline').outerHTML.slice(0, 200)]"
            ),
            ev(
                "(() => { const el = document.querySelector('.job-bar'); if (!el) return ['no bar', document.querySelector('#jobline').outerHTML.slice(0, 300), window.__calls.slice(-8)]; const a = getComputedStyle(el, '::after'); const b = el.getBoundingClientRect(); return [a.animationName, Math.round(parseFloat(a.width) / b.width * 100)]; })()"
            ),
            # the eyes are happy for 1 s, then rest
            until(f"{EYES} === 'idle'", 3000),
            click("#st-confirm"),
            until("!!document.querySelector('#confirm-ok')"),
            wait(800),
            click("#confirm-ok"),
            wait(900),
            ev("document.getAnimations().length"),
            ev("matchMedia('(prefers-reduced-motion: reduce)').matches"),
        ],
        init=[STUB, job],
        reduced=True,
        limit=150,
    )
    v = out["vals"]
    assert v[2][0] is None and v[2][2] == "saving"  # no slip flies; the eyes switch to happy
    assert v[2][1] == "Saved" and v[2][3] == "Saved"
    assert v[3] == [], v[3]  # document.getAnimations() is empty after a save
    assert v[4][0] == "running" and v[5] == ["none", 30]  # the job-line sweep is a static 30 % bar
    assert v[8] == 0 and v[9] is True  # still none after a confirm dialog opened and closed
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- the mascot in the dark ----

OUTLINE = """(() => {
  const w = (host) => { const s = host.querySelector('.mascot[data-crop=full]'); const ink = [...s.querySelectorAll('path')].filter((p) => getComputedStyle(p).fill === 'rgb(20, 20, 20)');
    const c = getComputedStyle(ink[0]); const sh = getComputedStyle(s.querySelector('ellipse'));
    const eyes = host.querySelector('.mascot[data-crop=eyes]');
    return { n: ink.length, stroke: c.stroke, width: c.strokeWidth, ve: c.vectorEffect, shadow: sh.stroke,
      eyes: [...eyes.querySelectorAll('*')].map((e) => getComputedStyle(e).stroke).filter((v) => v === 'rgb(185, 177, 161)') }; };
  const [light, dark] = document.querySelectorAll('.mk-panel');
  return { light: w(light), dark: w(dark) }; })()"""
GRAB = """(() => { const s = document.querySelector('.mk-panel .mascot[data-crop=full]').cloneNode(true); window.__clone = s; return 1; })()"""
CLONE_IN = """(sel) => { const h = document.createElement('div'); if (sel) h.className = sel; h.append(window.__clone.cloneNode(true)); document.querySelector('#root').append(h);
  const p = [...h.querySelectorAll('path')].find((p) => getComputedStyle(p).fill === 'rgb(20, 20, 20)'); return getComputedStyle(p).stroke; }"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_full_body_mascot_gets_a_crease_outline_in_dark_and_on_the_stage_never_in_light(
    tmp_path, url
):
    out = run_page(
        tmp_path,
        url + "#mascot",
        [
            until("!!document.querySelector('.mk-story .mascot')"),
            ev(OUTLINE),
            ev(GRAB),
            ev(f"({CLONE_IN})('')"),  # a theme-less page in the light scheme: none
            ev("document.documentElement.dataset.theme = 'dark'; 0"),
            ev(f"({CLONE_IN})('')"),  # the explicit dark block
            ev("document.documentElement.dataset.theme = 'light'; 0"),
            {"op": "media", "features": [{"name": "prefers-color-scheme", "value": "dark"}]},
            wait(300),
            ev(f"({CLONE_IN})('')"),  # the system says dark but the user chose light: none
            ev("delete document.documentElement.dataset.theme; 0"),
            wait(200),
            ev(f"({CLONE_IN})('')"),  # the system-dark block
            ev("document.documentElement.dataset.theme = 'light'; 0"),
            ev(f"({CLONE_IN})('stage')"),  # the brain stage is dark in either theme
        ],
        init=[STUB],
    )
    v = out["vals"]
    assert v[1]["light"]["stroke"] == "none" and v[1]["light"]["n"] > 2  # the light theme has none
    d = v[1]["dark"]
    assert (
        d["stroke"] == "rgb(185, 177, 161)"
        and d["width"] == "1.5px"
        and d["ve"] == "non-scaling-stroke"
    )  # #b9b1a1
    assert (
        d["n"] > 2 and d["shadow"] == "none" and d["eyes"] == []
    )  # body and legs; not the shadow, not the eyes-only crop
    assert v[3] == "none"  # a theme-less page in the light scheme
    assert v[5] == "rgb(185, 177, 161)"  # the explicit dark block
    assert v[7] == "none"  # the system says dark but the user chose light
    assert v[9] == "rgb(185, 177, 161)"  # the system-dark block
    assert v[11] == "rgb(185, 177, 161)"  # .stage, in any theme
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- the files (no browser) ----


def test_route_ids_are_the_thirteen_section_ids_in_the_same_order():
    assert _web_sections() == SECTION_IDS
    # every id has a title and a lede in sections.ts
    src = (SRC / "sections.ts").read_text(encoding="utf-8")
    for s in _web_sections():
        assert re.search(rf"\b{s}: \{{ title: (?:t\()?'", src), s
    assert len(re.findall(r"\n\s+\w+: \{ title: (?:t\()?'([^']+)'", src)) == 13


def test_the_three_libraries_are_pinned_exactly_and_nothing_else_was_added():
    pkg = json.loads((ROOT / "web" / "package.json").read_text(encoding="utf-8"))
    assert pkg["dependencies"] == {
        "@base-ui/react": "1.9.0",
        "cmdk": "1.1.1",
        "lucide-react": "1.89.0",  # cmdk:'s palette
        "motion": "15.0.2",
        "react": "19.3.1",
        "react-dom": "19.3.1",
    }
    assert sorted(pkg["devDependencies"]) == [
        "@fontsource-variable/anek-devanagari",
        "@fontsource-variable/anek-malayalam",
        "@fontsource-variable/mona-sans",
        "@fontsource/instrument-serif",
        "@tailwindcss/vite",
        "@types/react",
        "@types/react-dom",
        "@vitejs/plugin-react",
        "tailwindcss",
        "typescript",
        "vite",
    ]
    lock = json.loads((ROOT / "web" / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    for name, ver in (
        ("@base-ui/react", "1.9.0"),
        ("cmdk", "1.1.1"),
        ("lucide-react", "1.89.0"),
        ("motion", "15.0.2"),
    ):
        assert lock[f"node_modules/{name}"]["version"] == ver
        assert lock[f"node_modules/{name}"]["integrity"].startswith("sha512-")
    # no new package runs a script when it is installed (npm ci --ignore-scripts stays the rule)
    new = {
        "@base-ui/react",
        "@base-ui/utils",
        "@floating-ui/core",
        "@floating-ui/dom",
        "@floating-ui/react-dom",
        "@floating-ui/utils",
        "framer-motion",
        "lucide-react",
        "motion",
        "motion-dom",
        "motion-utils",
        "reselect",
        "use-sync-external-store",
        "@babel/runtime",
        "cmdk",
        "@radix-ui/react-dialog",
        "react-remove-scroll",
        "react-style-singleton",
        "get-nonce",
        "use-sidecar",
        "use-callback-ref",
        "react-remove-scroll-bar",
    }
    assert not [n for n in new if lock[f"node_modules/{n}"].get("hasInstallScript")]


def test_the_source_keeps_the_csp_and_library_rules_and_the_words_rules():
    files = {p.name: p.read_text(encoding="utf-8") for p in sorted(SRC.glob("*.ts*"))}
    for name, text in files.items():
        assert "dangerouslySetInnerHTML" not in text and "innerHTML" not in text, name
        assert not re.search(r"setAttribute\(\s*['\"`]style|\bstyle=\"|\bstyle='", text), (
            name
        )  # a style prop is CSSOM; a string is not
        assert not re.search(
            r"import \* as \w+ from 'lucide-react'|DynamicIcon|lucide-react/dynamic", text
        ), name  # per-icon named imports
        assert "popLayout" not in text and "AnimateView" not in text, (
            name
        )  # both inject a style element
        assert not re.search(r"\bmotion\.\w+", text), (
            name
        )  # `m` through LazyMotion, never the full `motion.*`
        assert not re.search(r"[→›»]", text), (
            name
        )  # no arrow on a button, no meta string with arrows
    assert "<CSPProvider disableStyleElements>" in files["main.tsx"]
    assert "<LazyMotion features={domMax} strict>" in files["main.tsx"]
    css = (SRC / "base.css").read_text(encoding="utf-8")
    assert (
        "text-transform" not in css and "letter-spacing" not in css
    )  # sentence case, no tracked eyebrows
    assert "text-transform" not in (SRC / "shell" / "shell.css").read_text(encoding="utf-8")
    assert "text-transform" not in (SRC / "kit" / "kit.css").read_text(encoding="utf-8")
    # the frame (rail) tokens: light in @theme, a deeper frame in the two identical dark blocks, a system colour when forced
    theme = (SRC / "shell" / "tokens.css").read_text(encoding="utf-8")
    assert theme.count("--color-rail:") == 4 and theme.count("--color-rail-text:") == 4
    assert "--color-rail: #141414" in theme and "--color-rail-text: #f6f2ea" in theme
    assert (
        theme.count("--color-rail: #0c0c0b") == 2 and theme.count("--color-rail-text: #f1ece2") == 2
    )
    # the one fetch is api.ts's, and the key stays a header (never in an address)
    assert [n for n, t in files.items() if re.search(r"\bfetch\(", t)] == [
        "api.ts",
        "capture.ts",
    ]  # capture.ts: Quick capture's own raw fetch, as capture.js had (no React store)
    assert "X-Keepfold-Token" in files["api.ts"] and not re.search(
        r"\?t=\$\{|\+ ?T\b", files["api.ts"]
    )


def test_the_built_css_has_the_scrollbar_rules_the_dark_outline_and_the_rail_tokens():
    css = (server.WEB / "next.css").read_text(encoding="utf-8")
    assert ".base-ui-disable-scrollbar{scrollbar-width:none}" in css
    assert ".base-ui-disable-scrollbar::-webkit-scrollbar{display:none}" in css
    outline = re.findall(
        r"([^{}]*)\{stroke:(?:#b9b1a1|var\(--mk-crease\));stroke-width:1\.5px;vector-effect:non-scaling-stroke\}",
        css,
    )
    assert (
        len(outline) == 3
        and "[data-theme=dark] .mascot[data-crop=full]" in outline[0]
        and ".stage .mascot" in outline[0]
    )
    assert (
        "prefers-color-scheme:dark" in css[: css.index(outline[1])][-80:]
        and ":root:not([data-theme=light])" in outline[1]
    )
    # the page head's mascot gets the same outline on the night sky, where no theme is chosen
    assert "html[data-sky=night] .ks-mascot .mascot[data-crop=full]" in outline[2]
    assert (
        "--color-rail:#141414" in css
        and "--color-rail-text:#f6f2ea" in css
        and "--color-rail:#0c0c0b" in css
    )
    # no outline anywhere else: light ink and the eyes-only crop carry none; the other rules are the light box's own stone
    # outline (its faces and lid), its flap's, and the night outline on the Home mascot in the page head
    assert css.count("vector-effect:non-scaling-stroke") == 5


@pytest.mark.parametrize("script", ["typecheck"])
def test_npm_typecheck_passes(script):
    npm = shutil.which("npm")
    if npm is None:
        pytest.skip("needs npm")
    if not (ROOT / "web" / "node_modules" / "typescript").is_dir():
        pytest.skip("web/node_modules is absent: run `npm ci --ignore-scripts` in web/ first")
    r = subprocess.run(
        [npm, "run", script],
        cwd=ROOT / "web",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
        env={**BROWSER_ENV, "TMP": os.environ.get("TMP", ""), "TEMP": os.environ.get("TEMP", "")},
    )
    assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]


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


AXE_RUN = """axe.run(document, { resultTypes: ['violations'] }).then((r) => r.violations.filter((v) => ['serious', 'critical'].includes(v.impact))
  .map((v) => v.id + ' (' + v.impact + '): ' + v.nodes.map((n) => n.target.join(' ')).join(' | ')))"""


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
            click("#st-hold"),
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


# ---- the glass on floating layers ----

# no finite animation or transition is running on the page (a read taken sooner saw a mid-transition value on a slow runner)
IDLE = "document.getAnimations().filter((a) => a.playState === 'running' && isFinite(a.effect.getComputedTiming().endTime)).length === 0"
GLASS = """(() => {
  const s = (sel) => { const e = document.querySelector(sel); if (!e) return null; const c = getComputedStyle(e); return [c.backdropFilter, c.backgroundColor, c.transitionProperty]; };
  return { sheet: s('#st-popup'), scrim: s('.sheet-scrim'), toast: s('.toast'), side: s('.ks-side'), card: s('#st-card') };
})()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_glass_stays_on_floating_layers_and_a_card_is_matte_and_it_goes_solid_under_a_scrim(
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
    # Tier 2 in a Chromium: the SVG refraction, then the 12 px blur at saturate(150%) under an 80 % card tint
    blur = 'url("#kf-glass") blur(12px) saturate(1.5)'
    assert page_toast["toast"][0] == blur and page_toast["toast"][1] == "rgba(255, 253, 251, 0.8)"
    assert (
        page_toast["side"][0] == blur and page_toast["side"][1] == "rgba(255, 255, 255, 0.72)"
    )  # the sidebar floats: glass
    assert page_toast["card"][0] == "none"  # no glass on a card
    # the layer budget (fix a): under a scrim the toast stops blurring and its tint goes solid; fix b: only opacity and transform move
    assert (
        over["sheet"][0] == blur
        and over["sheet"][1] == "rgba(255, 253, 251, 0.8)"
        and over["scrim"][0] == "blur(3px)"
    )
    assert over["toast"][0] == "none" and over["toast"][1] == "rgb(255, 253, 251)"
    assert "filter" not in over["sheet"][2] and "filter" not in over["toast"][2]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


def test_the_glass_falls_back_to_the_solid_sheet_for_reduced_transparency_more_contrast_and_forced_colours():
    css = (SRC / "shell" / "tokens.css").read_text(encoding="utf-8")
    assert re.search(
        r"@media \(prefers-reduced-transparency: reduce\), \(prefers-contrast: more\) \{\s*:root:root:root \{ --glass-bg: var\(--color-sheet\); --glass-blur: none;",
        css,
    )
    assert re.search(
        r"@media \(forced-colors: active\) \{\s*:root:root:root:root \{ --glass-bg: Canvas; --glass-blur: none;",
        css,
    )
    # Tier 0 also solidifies the shell's own glass chrome
    assert re.search(
        r"\.k-glass \{ background: var\(--cardbg\); box-shadow: 0 0 0 1px var\(--color-edge\); \}",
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
        theme.count("--glass-bg: rgb(30 28 35 / 0.8)") == 2
        and theme.count("--color-ink-soft: #a9a5b6") == 2
    )
    assert not re.search(
        r"--ease-spring",
        "".join(p.read_text(encoding="utf-8") for p in SRC.glob("*.css")),
    )  # never on a button, press, sheet or tab


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_theme_is_three_way_and_a_flip_turns_transitions_off_for_one_frame(tmp_path, url):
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
            until("!!document.querySelector('.ks-skytog')"),
            ev(look),
            click(".ks-skytog[aria-label^='Switch to the night']"),
            ev(
                "new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r("
                + look
                + "))))"
            ),
            click(".ks-iconbtn[aria-label='Follow the system theme']"),
            looks([None, None, False]),
            ev(look),
            ev(
                "document.querySelector('.ks-iconbtn[aria-label=\"Follow the system theme\"]').getAttribute('aria-pressed')"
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
    assert v[3] == ["dark", "night", False]  # chosen; the flip class is gone a frame later
    assert (
        v[4] == [None, None, False] and v[5] == "true"
    )  # System removes the key; the button stays, pressed
    assert v[8] == ["dark", "night", False] and v[9] == ["System:false", "Light:false", "Dark:true"]
    assert v[10] == [None, None, False]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- round 2: the acting palette, the space slot, the shared indicators, the warm-up tooltip, the condensing bar ----

CTRL_K = {"op": "key", "key": "k", "code": "KeyK", "vk": 75, "mod": 2}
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
                "[document.documentElement.dataset.input, getComputedStyle(document.querySelector('.apal')).transitionDuration]"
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
    assert v[9][0] == "key" and v[9][1] == "0s"  # opened by a key: no motion at all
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
