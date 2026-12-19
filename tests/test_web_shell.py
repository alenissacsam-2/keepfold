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

# the twelve sections, in the rail's and the boot's order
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
RAIL_GROUPS = """[...document.querySelectorAll('.rail [role=group]')].map((g) => [g.getAttribute('aria-labelledby') && document.getElementById(g.getAttribute('aria-labelledby')).textContent,
  [...g.querySelectorAll('a')].map((a) => a.textContent.trim())])"""
MORE = ".tabbar button[aria-haspopup='dialog']"
SELECT_GROUPS = """[...document.querySelectorAll('#more-sheet [role=group]')].map((g) => [document.getElementById(g.getAttribute('aria-labelledby')).textContent,
  [...g.querySelectorAll('a')].map((a) => a.textContent.trim())])"""
H1 = "document.querySelector('main h1').textContent"
CUR = "(document.querySelector('.rail [aria-current=page]') || {}).textContent"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_rail_and_the_more_sheet_hold_the_same_sections_in_the_same_groups(tmp_path, url):
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            ev(RAIL_GROUPS),
            ev("document.querySelectorAll('.rail a').length"),
            {"op": "viewport", "w": 600, "h": 800},
            until("!!document.querySelector('.tabbar')"),
            click(MORE),
            until("!!document.querySelector('#more-sheet')"),
            wait(300),
            ev(SELECT_GROUPS),
            ev("document.querySelectorAll('nav[aria-label=Sections]').length"),
        ],
        init=[STUB],
    )
    _, rail, n_items, _, _, _, _, _, select, navs = out["results"]
    assert n_items == 12  # Home and the sections, Business hidden unless business
    assert [g[0] for g in rail] == ["Every day", "Your setup", "Check"]
    assert (
        rail == select
    )  # the same sections, words and order, in the same three groups (More sheet)
    assert rail[0][1][0] == "Home" and navs == 1  # one Sections landmark at a time
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_business_shows_only_for_business_and_needs_you_counts_with_a_dot_and_a_name(tmp_path, url):
    plain = run_page(tmp_path, url + "#status", [READY, wait(500), ev(NAV)], init=[STUB])
    assert "Business" not in plain["results"][-1]
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            until(
                "[...document.querySelectorAll('.rail a')].some((a) => a.textContent.includes('Business'))"
            ),
            ev(NAV),
            until("!!document.querySelector('.rail .holder-n')"),
            ev(
                "(() => { const a = [...document.querySelectorAll('.rail a')].find((a) => a.getAttribute('href') === '#review'); "
                "return [a.querySelector('.rail-dot'), a.textContent.trim(), a.querySelector('.holder-n').textContent]; })()"
            ),
            click(".rail-btn[aria-label^='Fold']"),
            wait(100),
            ev(
                "(() => { const a = [...document.querySelectorAll('.rail a')].find((a) => a.getAttribute('href') === '#review'); "
                "return [!!a.querySelector('.rail-dot-corner'), a.textContent.trim(), a.getBoundingClientRect().width, a.hasAttribute('aria-label'), getComputedStyle(a.querySelector('.rail-dot')).width, getComputedStyle(a.querySelector('.rail-dot')).backgroundColor]; })()"
            ),
            ev("[...document.querySelectorAll('.rail [role=group] > p')].map((p) => p.className)"),
            ev(SELECT_GROUPS),
        ],
        init=[STUB, BUSINESS + NEEDS],
    )
    r = out["results"]
    assert "Business" in r[2] and r[2][:2] == ["Home", "Today’s wrap-up"]
    # the number in the drawer's label holder, no dot; the name is "Needs you, 3 waiting" from the content
    assert r[4] == [None, "Needs you, 3 waiting3", "3"]
    # folded: icon only, a plain 7 px dot on the icon's corner (the frame's text colour, never vermilion), the same name
    assert (
        r[7][:5] == [True, "Needs you, 3 waiting", 40, False, "7px"]
        and r[7][5] == "rgb(246, 242, 234)"
    )
    assert r[8] == ["visually-hidden"] * 3  # the group headings still label their groups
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
            click(".rail a[href='#xray']"),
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
            # the same tab, a reload with no hash: the last section it used
            {"op": "goto", "url": url.split("?")[0] + "?t=" + url.split("t=")[1]},
            until("!!document.querySelector('main h1')"),
            ev(H1),
            # an unknown name falls back to Status, a replace (no new step)
            {
                "op": "eval",
                "js": "location.hash = '#nowhere'; new Promise((r) => setTimeout(() => r([location.hash, document.querySelector('main h1').textContent]), 200))",
            },
            # the h1 is the focus target the click used; a programmatic show leaves focus alone
            ev("document.querySelector('main h1').tabIndex"),
        ],
        init=[STUB],
    )
    r = out["results"]
    assert r[1] == "Chat" and r[2] == "#chat" and r[3] == "chat"
    assert r[6] == "What AI apps were told" and r[7] == "#xray"
    assert r[8] == "H1 What AI apps were told"  # a click moves focus to the section's h1
    assert r[9] == "What AI apps were told"  # aria-current marks the rail item
    assert r[11] == ["#chat", "Chat"]  # Back returns
    assert r[14] == "Chat"  # no hash: the tab's last section (Back showed Chat last)
    assert r[15] == ["#status", "Status"] and r[16] == -1
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_rail_width_is_remembered_across_reloads_and_defaults_by_width(tmp_path, url):
    width = "document.querySelector('.rail').getBoundingClientRect().width"
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            ev(width),
            ev("localStorage.getItem('keepfold-rail')"),
            click(".rail-btn[aria-label='Fold the rail']"),
            wait(100),
            ev(width),
            ev("localStorage.getItem('keepfold-rail')"),
            ev("document.querySelector('.rail-btn[aria-label=\"Unfold the rail\"]') !== null"),
            {"op": "reload"},
            READY,
            ev(width),
            click(".rail-btn[aria-label='Unfold the rail']"),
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
    assert v[1] == 232 and v[2] is None  # open by default on a wide screen
    assert v[3] == 64 and v[4] == "folded" and v[5] is True
    assert v[7] == 64  # a reload keeps the choice
    assert v[8] == 232 and v[9] == "open"
    assert v[12] == 64 and v[13] == 232  # nothing chosen: the width decides, live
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
            ev("['nav', 'header', 'main'].map((t) => document.querySelectorAll(t).length)"),
            ev("document.querySelector('main').id"),
        ],
        init=[STUB],
        focus=True,
    )
    v = out["vals"]
    assert v[1] is True
    assert v[2] == ["skip", "Skip to the section"] and v[3] == [True, True]
    assert v[4] == ["H1", True, "#chat"]  # the h1 in main; the route is untouched
    assert v[5] == "skip" and v[6] == [1, 1, 1] and v[7] == "main"
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_narrow_top_bar_appears_at_320_with_no_sideways_scroll(tmp_path, url):
    wide = "document.scrollingElement.scrollWidth <= document.scrollingElement.clientWidth"
    out = run_page(
        tmp_path,
        url + "#xray",
        [
            READY,
            {"op": "viewport", "w": 900, "h": 700},
            wait(400),
            ev("[!!document.querySelector('.rail'), !!document.querySelector('.topbar')]"),
            {"op": "viewport", "w": 899, "h": 700},
            {"op": "until", "js": "!!document.querySelector('.topbar')", "ms": 5000, "skip": True},
            wait(100),
            ev("[!!document.querySelector('.rail'), !!document.querySelector('.topbar')]"),
            {"op": "viewport", "w": 320, "h": 700},
            wait(400),
            ev(
                "[!!document.querySelector('.rail'), !!document.querySelector('.topbar'), "
                + wide
                + "]"
            ),
            ev(
                "[document.querySelector('.topbar-title').textContent, document.querySelector('.tab[aria-current=page]'), document.querySelector('.rail-btn[aria-label^=\"Fold\"]'), document.querySelector('.rail-btn[aria-label^=\"Unfold\"]')]"
            ),
            ev("[...document.querySelectorAll('.topbar button')].length"),
            ev(
                "[...document.querySelectorAll('.topbar [data-eyes] svg')].map((s) => s.getAttribute('aria-hidden') + ' ' + s.getAttribute('width'))"
            ),
            ev("[...document.querySelectorAll('.tabbar > *')].map((t) => t.textContent.trim())"),
            # the tab bar changes the section like the rail
            click(".tab[href='#chat']"),
            wait(200),
            ev(
                "[location.hash, document.querySelector('main h1').textContent, document.querySelector('.tab[aria-current=page]').textContent, "
                + wide
                + "]"
            ),
            # the capture slot asks the app window for Quick capture; the page has no window, so it says so
            click(".tab-capture"),
            until(
                "[...document.querySelectorAll('.toast-msg')].some((m) => m.textContent.startsWith('Quick capture'))"
            ),
        ],
        init=[STUB],
    )
    v = out["vals"]
    assert v[1] == [True, False]  # 900: the rail
    assert v[2] == [False, True]  # 899: the top bar
    assert v[3] == [False, True, True]  # 320: top bar, no sideways scroll
    assert v[4] == [
        "What AI apps were told",
        None,
        None,
        None,
    ]  # the bar names the screen; no tab is current for it; fold is gone
    assert v[5] == 1  # theme and Quit live in the More sheet; the bar holds only the palette button
    assert v[6] == ["true 34"]
    assert v[7] == ["Today", "Chat", "Capture", "Review", "More"]
    assert v[8] == ["#chat", "Chat", "Chat", True]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


def _settle(dark: bool) -> dict:
    js = (
        "matchMedia('(prefers-color-scheme: dark)').matches === "
        + ("true" if dark else "false")
        + " && document.querySelector('.rail-btn[aria-label*=theme]') !== null"
    )
    return {"op": "until", "js": js, "ms": 5000, "skip": True}


SETTLE_DARK, SETTLE_LIGHT = _settle(True), _settle(False)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_theme_uses_one_key_reads_the_legacy_key_and_follows_the_system_until_chosen(tmp_path, url):
    # (a media change reaches the page a moment later on a loaded machine: each wait is an until)
    bg = "getComputedStyle(document.body).backgroundColor"
    scheme = lambda v: {"op": "media", "features": [{"name": "prefers-color-scheme", "value": v}]}  # noqa: E731
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            ev("[document.documentElement.dataset.theme || null, " + bg + "]"),
            scheme("dark"),
            SETTLE_DARK,
            {
                "op": "until",
                "js": "document.querySelector('.rail-btn[aria-label*=theme]').getAttribute('aria-label') === 'Switch to the day theme'",
                "ms": 8000,
                "skip": True,
            },
            ev(
                "[document.documentElement.dataset.theme || null, "
                + bg
                + ", document.querySelector('.rail-btn[aria-label*=theme]').getAttribute('aria-label')]"
            ),
            scheme("light"),
            SETTLE_LIGHT,
            wait(300),
            ev(bg),
            click(".rail-btn[aria-label*=theme]"),
            wait(400),
            ev(
                "[document.documentElement.dataset.theme, localStorage.getItem('keepfold-theme'), localStorage.getItem('keepfold-app-theme'), "
                + bg
                + "]"
            ),
            scheme("dark"),
            SETTLE_DARK,
            wait(300),
            ev(bg),  # chosen: the system no longer decides
            # the legacy key is read, never written
            {
                "op": "eval",
                "js": "localStorage.removeItem('keepfold-theme'); localStorage.setItem('keepfold-app-theme', 'night')",
            },
            {"op": "reload"},
            READY,
            scheme("light"),
            SETTLE_LIGHT,
            ev(
                "[document.documentElement.dataset.theme, localStorage.getItem('keepfold-theme'), localStorage.getItem('keepfold-app-theme'), "
                + bg
                + "]"
            ),
            click(".rail-btn[aria-label*=theme]"),
            wait(400),
            ev("[document.documentElement.dataset.theme, localStorage.getItem('keepfold-theme')]"),
        ],
        init=[STUB],
    )
    v = out["vals"]
    assert v[1] == [None, "rgb(221, 214, 201)"]
    assert (
        v[2][0] is None and v[2][1] == "rgb(27, 25, 23)" and v[2][2] == "Switch to the day theme"
    )  # the system, live
    assert v[3] == "rgb(221, 214, 201)"
    assert v[4] == [
        "dark",
        "night",
        None,
        "rgb(27, 25, 23)",
    ]  # one key; data-theme only once chosen
    assert v[5] == "rgb(27, 25, 23)"
    assert v[8] == ["dark", None, "night", "rgb(27, 25, 23)"]  # the legacy key is read, not written
    assert v[9] == ["light", "day"]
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
            ev("document.querySelector('.toast .btn').textContent"),
            click(".toast .btn"),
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
            {"op": "keydown", "key": "Enter", "code": "Enter", "vk": 13},
            wait(100),
            {"op": "keyup", "key": "Enter", "code": "Enter", "vk": 13},
            wait(200),
            ev("[!!document.querySelector('.dialog'), " + GOT + "]"),
            {"op": "keydown", "key": "Enter", "code": "Enter", "vk": 13},
            wait(900),
            {"op": "keyup", "key": "Enter", "code": "Enter", "vk": 13},
            until_skip("document.querySelector('.dialog') === null && " + GOT),
            ev("[document.querySelector('.dialog') === null, " + GOT + "]"),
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
    assert v[14] == ["Press and hold", True]
    assert v[15] == [True, False]  # a click is not a hold
    assert 0 < float(v[16]) < 1, v[16]  # the fill sweeps while held
    assert v[17] == [
        True,
        False,
        "0",
    ]  # released early: nothing ran, the dialog stays, the fill resets
    assert v[18] == [True, True]  # held past 600 ms: the dialog closed, the action ran
    assert v[20] == "confirm-ok"  # the keyboard reaches the action
    assert v[21] == [True, False]  # Enter released early
    assert v[22] == [True, True]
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
    f: l.style.getPropertyValue('--f'), bar: !!l.querySelector('.job-bar'), w: b.width, torn: !!l.querySelector('.torn'),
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
            click("#job-cancel"),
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
    assert v[15].startswith("rgb(20, 20, 20)")  # ink, never red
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
INERT = "['.rail-slot', 'header', '#jobline', '.page'].map((s) => document.querySelector(s).inert)"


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
                "[document.querySelector('#gone').getAttribute('role'), document.querySelector('#gone').textContent, document.querySelector('main').firstElementChild.id]"
            ),
            ev(INERT),
            until(f"{EYES} === 'sleep'", 3000),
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
        True,
    ]  # rail, header, job line and the page are inert; the banner stays live
    assert v[5] is False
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
        f"{base}?t={live.token}#status",
        [
            READY,
            ev("window.__stub['/api/quit'] = {ok: true}; 0"),
            click(".rail-btn[aria-label='Quit']"),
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
    assert v[8] == v[6] and v[9] == [True, True, True, True]  # polling stopped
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
      eyes: [...eyes.querySelectorAll('*')].map((e) => getComputedStyle(e).stroke).filter((v) => v !== 'none') }; };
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


def test_route_ids_are_the_twelve_section_ids_in_the_same_order():
    assert _web_sections() == SECTION_IDS
    # every id has a title and a lede in sections.ts
    src = (SRC / "sections.ts").read_text(encoding="utf-8")
    for s in _web_sections():
        assert re.search(rf"\b{s}: \{{ title: (?:t\()?'", src), s
    assert len(re.findall(r"\n\s+\w+: \{ title: (?:t\()?'([^']+)'", src)) == 12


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
    css = (SRC / "shell.css").read_text(encoding="utf-8")
    assert (
        "text-transform" not in css and "letter-spacing" not in css
    )  # sentence case, no tracked eyebrows
    # the frame (rail) tokens: light in @theme, a deeper frame in the two identical dark blocks, a system colour when forced
    theme = (SRC / "theme.css").read_text(encoding="utf-8")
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
        r"([^{}]*)\{stroke:#b9b1a1;stroke-width:1\.5px;vector-effect:non-scaling-stroke\}", css
    )
    assert (
        len(outline) == 2
        and "[data-theme=dark] .mascot[data-crop=full]" in outline[0]
        and ".stage .mascot" in outline[0]
    )
    assert (
        "prefers-color-scheme:dark" in css[: css.index(outline[1])][-80:]
        and ":root:not([data-theme=light])" in outline[1]
    )
    assert (
        "--color-rail:#141414" in css
        and "--color-rail-text:#f6f2ea" in css
        and "--color-rail:#0c0c0b" in css
    )
    # no outline anywhere else: light and the eyes-only crop carry none
    assert css.count("vector-effect:non-scaling-stroke") == 2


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
            ev("document.querySelector('.toast .btn').textContent"),
            {
                "op": "eval",
                "js": "window.__stub['/api/receipts/undo'] = {kept: 2}; 0",
                "skip": True,
            },
            click(".toast .btn"),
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
            click(".toast:not([data-ending-style]) .btn"),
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
def test_axe_finds_nothing_serious_in_the_folded_rail_the_job_line_a_toast_and_an_open_dialog(
    tmp_path, url, scheme
):
    state = lambda js: {"op": "eval", "js": js + "; 0", "skip": True}  # noqa: E731
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-toast')"),
            state(_axe_script()),
            # Business fades in over 160 ms at boot: a mid-fade read blends its label with the ink and fails contrast on a slow runner
            until_skip(
                "[...document.querySelectorAll('.rail-biz')].every((e) => e.getAnimations().length === 0)"
            ),
            ev(AXE_RUN),  # the rail open, Needs you counted, Business shown
            click(".rail-btn[aria-label='Fold the rail']"),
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
            ev(AXE_RUN),  # the top bar
        ],
        init=[STUB, BUSINESS + NEEDS],
        scheme=scheme,
        limit=150,
    )
    assert [v for v in out["vals"] if isinstance(v, list)] == [[]] * 6, out["vals"]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- the paper primitives, the drawer fronts and the glass on floating layers ----

PAPER = """(() => {
  const q = (s) => document.querySelector(s), cs = (e, p) => getComputedStyle(e, p);
  const card = q('#st-icard'), date = q('#st-slip .date-label'), dot = q('.nt-dot'), row = q('#st-slip .slip-rows li');
  const notch = cs(card, '::after');
  return { head: card.querySelector('.icard-head .callno').textContent, rule: cs(card.querySelector('.icard-head')).borderBottomWidth, radius: cs(card).borderTopLeftRadius,
    notch: [notch.width, notch.height, notch.borderRadius],
    date: [date.textContent, cs(date).fontSize, cs(date).fontWeight, cs(date).fontVariantNumeric, cs(date).color === cs(card.querySelector('.callno')).color, date.getAttribute('title') !== null],
    row: [...row.children[0].children].map((c) => c.className).concat(row.children[1].className),
    dot: [dot.getAttribute('aria-hidden'), cs(dot).width, cs(dot).height, cs(dot).backgroundColor], dotText: dot.nextElementSibling.textContent,
    drawer: [q('#paper .drawer .holder-label').textContent, q('#paper .drawer .holder-n').textContent, !!q('#paper .drawer .pull'), q('#paper .drawer').getAttribute('data-size')] };
})()"""
# no finite animation or transition is running on the page (a read taken sooner saw a mid-transition value on a slow runner)
IDLE = "document.getAnimations().filter((a) => a.playState === 'running' && isFinite(a.effect.getComputedTiming().endTime)).length === 0"
GLASS = """(() => {
  const s = (sel) => { const e = document.querySelector(sel); if (!e) return null; const c = getComputedStyle(e); return [c.backdropFilter, c.backgroundColor, c.transitionProperty]; };
  return { sheet: s('#st-popup'), scrim: s('.sheet-scrim'), toast: s('.toast'), rail: s('.rail'), card: s('#st-icard') };
})()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_paper_primitives_have_their_anatomy_and_the_glass_stays_on_floating_layers_and_goes_solid_under_a_scrim(
    tmp_path, url
):
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-icard')"),
            ev(PAPER),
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
    p, page_toast, over = out["vals"][1], out["vals"][2], out["vals"][4]
    assert (
        p["head"] == "QA76.9 .G7"
        and p["rule"] == "1px"
        and p["radius"] == "5px"
        and p["notch"] == ["12px", "12px", "50%"]
    )
    assert p["date"][:4] == ["12 Dec", "14px", "560", "tabular-nums"] and p["date"][4:] == [
        True,
        True,
    ]  # the call number's colour, the exact time as title
    assert p["row"] == [
        "slip-ti",
        "callno",
        "slip-d",
    ]  # the title, then the call number, then the date at the right
    assert (
        p["dot"] == ["true", "7px", "7px", "rgb(180, 50, 26)"]
        and p["dotText"] == "4 cards from Claude arrived today"
    )  # vermilion-ink on greige
    assert p["drawer"] == ["Needs you", "2", True, "cabinet"]
    blur = "blur(24px) saturate(1.2)"
    assert page_toast["toast"][0] == blur and page_toast["toast"][1] == "rgba(243, 239, 230, 0.84)"
    assert (
        page_toast["rail"][0] == "none" and page_toast["card"][0] == "none"
    )  # no glass on the frame or on a card
    # the layer budget (fix a): under a scrim the toast stops blurring and its tint goes solid; fix b: only opacity and transform move
    assert (
        over["sheet"][0] == blur
        and over["sheet"][1] == "rgba(243, 239, 230, 0.84)"
        and over["scrim"][0] == "blur(3px)"
    )
    assert over["toast"][0] == "none" and over["toast"][1] == "rgb(246, 242, 234)"
    assert "filter" not in over["sheet"][2] and "filter" not in over["toast"][2]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


def test_the_glass_falls_back_to_the_solid_sheet_for_reduced_transparency_more_contrast_and_forced_colours():
    css = (SRC / "glass.css").read_text(encoding="utf-8")
    assert re.search(
        r"@media \(prefers-reduced-transparency: reduce\), \(prefers-contrast: more\) \{\s*:root:root:root \{ --glass-bg: var\(--color-sheet\); --glass-blur: none;",
        css,
    )
    assert re.search(
        r"@media \(forced-colors: active\) \{\s*:root:root:root \{ --glass-bg: Canvas; --glass-blur: none;",
        css,
    )
    assert not re.search(
        r"(?<!backdrop-)\bfilter\s*:", css
    )  # nothing applies or animates a plain filter on a glass layer
    # glass is only on the floating layers: the CSS names them, never the frame, the bars, the cards or the drawers
    assert not re.search(r"\.(rail|topbar|tabbar|icard|rcard|slip-paper|drawer)\b", css)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_axe_finds_nothing_serious_in_the_tab_bar_and_the_open_more_sheet(tmp_path, url, scheme):
    state = lambda js: {"op": "eval", "js": js + "; 0", "skip": True}  # noqa: E731
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-toast')"),
            state(_axe_script()),
            {"op": "viewport", "w": 390, "h": 844},
            until("!!document.querySelector('.tabbar')"),
            wait(300),
            ev(AXE_RUN),
            click(MORE),
            until("!!document.querySelector('#more-sheet')"),
            wait(700),
            ev(AXE_RUN),
            ev(
                "[document.activeElement.closest('#more-sheet') !== null, document.querySelectorAll('#more-sheet a').length]"
            ),
            key("Escape", "Escape", 27),
            until("!document.querySelector('#more-sheet')", 4000),
        ],
        init=[STUB, BUSINESS + NEEDS],
        scheme=scheme,
        limit=150,
    )
    v = [x for x in out["vals"] if isinstance(x, list)]
    assert (
        v[0] == [] and v[1] == [] and v[2][0] is True and v[2][1] == 13
    )  # 12 sections and Home; Business shows for the business edition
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
    theme = (SRC / "theme.css").read_text(encoding="utf-8")
    assert (
        "--duration-drawer: 240ms" in theme
        and "--duration-sheet: 280ms" in theme
        and "--duration-sheet-out: 200ms" in theme
    )
    assert "h1, h2, h3 { text-wrap: balance; }" in theme and "p { text-wrap: pretty; }" in theme
    assert (
        theme.count("--glass-bg: rgb(59 55 50 / 0.86)") == 2
        and theme.count("--color-ink-soft: #c8c1b4") == 2
    )
    assert not re.search(
        r"--ease-spring",
        "".join(p.read_text(encoding="utf-8") for p in SRC.glob("*.css") if p.name != "theme.css"),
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
            until("!!document.querySelector('.rail-btn[aria-label*=theme]')"),
            ev(look),
            click(".rail-btn[aria-label^='Switch to the night']"),
            ev(
                "new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r("
                + look
                + "))))"
            ),
            click(".rail-btn[aria-label='Follow the system theme']"),
            looks([None, None, False]),
            ev(look),
            ev("!!document.querySelector('.rail-btn[aria-label=\"Follow the system theme\"]')"),
            {"op": "viewport", "w": 390, "h": 844},
            until("!!document.querySelector('.tabbar')"),
            click(MORE),
            until("!!document.querySelector('#more-sheet')"),
            wait(400),
            click(".theme-opt:nth-child(3)"),
            looks(["dark", "night", False]),
            ev(look),
            ev(
                "[...document.querySelectorAll('.theme-opt')].map((b) => b.textContent + ':' + b.getAttribute('aria-checked'))"
            ),
            click(".theme-opt:nth-child(1)"),
            looks([None, None, False]),
            ev(look),
        ],
        init=[STUB],
        scheme="light",
    )
    v = out["vals"]
    assert v[2] == [None, None, False]  # following the system
    assert v[3] == ["dark", "night", False]  # chosen; the flip class is gone a frame later
    assert v[4] == [None, None, False] and v[5] is False  # System removes the key and the button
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
    assert groups == ["Capture", "Review", "Test", "Open", "Export", "Go to", "Chat"], (
        groups
    )  # grouped by verb, no Recent yet, no Switch space
    assert ["Add a note"] in [g[1] for g in v[2]] and [
        "Start review",
        "Open today\u2019s wrap-up",
    ] in [g[1] for g in v[2]]
    assert [g[0] for g in v[4]] == ["Review", "Go to", "Ask"] and v[4][-1][1] == [
        "Ask Chat: review"
    ]  # filtered; the Ask row on any text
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
def test_the_rail_indicator_follows_the_current_section_and_the_bar_wording_is_the_leads(
    tmp_path, url
):
    where = "(() => { const i = document.querySelector('.rail-ind').getBoundingClientRect(), c = document.querySelector('.rail [aria-current=page]').getBoundingClientRect(); return [Math.round(i.top - c.top), Math.round(i.height - c.height), getComputedStyle(document.querySelector('.rail-ind')).opacity]; })()"
    # the plate slides to the current drawer: read it once it sits there
    settled = until_skip(f"({where}).slice(0, 2).join() === '0,0'")
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            settled,
            ev(where),
            click(".rail a[href='#chat']"),
            settled,
            ev(where),
            {"op": "viewport", "w": 390, "h": 844},
            until("!!document.querySelector('.tabbar')"),
            click(".tab[href='#chat']"),
            wait(400),
            ev(
                "[document.querySelector('.tabbar').dataset.i, document.querySelector('.tabbar').style.getPropertyValue('--i')]"
            ),
            click(".tab[href='#review']"),
            wait(400),
            ev("document.querySelector('.tabbar').dataset.i"),
            click(".tab-capture"),
            until(
                "[...document.querySelectorAll('.toast-msg')].some((m) => m.textContent === 'Quick capture opens in the Keepfold window.')"
            ),
        ],
        init=[STUB, NEEDS],
    )
    v = out["vals"]
    assert v[1] == [0, 0, "1"] and v[2] == [
        0,
        0,
        "1",
    ]  # the plate sits on the current drawer, and moves with it
    assert v[4] == ["1", "1"] and v[5] == "3"
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


def test_the_top_bar_condenses_by_scroll_only_where_supported_and_motion_is_allowed():
    css = (SRC / "tabbar.css").read_text(encoding="utf-8")
    assert re.search(
        r"@supports \(animation-timeline: scroll\(\)\) \{\s*@media \(prefers-reduced-motion: no-preference\) \{\s*\.topbar \{ animation: topbar-condense linear both; animation-timeline: scroll\(root\); animation-range: 0 80px;",
        css,
    )
    assert (
        "min-height: 64px" in css
        and "min-height: 48px" in css
        and 'id="logo-slot"' in (SRC / "TopBar.tsx").read_text(encoding="utf-8")
    )
    top = (SRC / "TopBar.tsx").read_text(encoding="utf-8")
    assert (
        "Web access on" in top
        and "Working on 1 task" in top
        and "A task failed. Open it" in top
        and "Network on" not in top
    )
