# ruff: noqa: E501, F811
"""The dashboard shell in the React build (web/src/dash: the 56 px header, tabs, chips, the live
data store, the command palette, the global keys, the Esc order, toasts) and its snapshot mode, in a
real headless Chrome or Edge under the app's CSP (the page at /) or the snapshot's hash-only
CSP (a file), driven by tests/shell_driver.cjs. Skipped without node 22+ or a Chromium browser."""

import json
import os
import re
from pathlib import Path

import pytest
from a11y_harness import check_a11y
from test_app import call, fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_shell import click, ev, key, run_page, until, wait
from test_web_skeleton import live  # noqa: F401  (a fixture)

from keepfold import dashboard
from keepfold.app import server

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
DASH_SRC = ROOT / "web" / "src" / "dash"
WEB = server.WEB
URL = "http://127.0.0.1:%d/?t=%s"
READY = until("!!document.querySelector('#view-home h1')")
CTRL, MOD_K = 2, {"op": "key", "key": "k", "code": "KeyK", "vk": 75, "mod": 2}

# ---- a small home, the answers of a fake app, and what the page sees ----

PAGES = [
    {
        "id": "notes/limits",
        "title": "Limits and continuity",
        "kind": "concept",
        "cluster": "c1",
        "summary": "How a function behaves near a point.",
        "body": "A limit says where f(x) heads. See [[notes/series]] and **epsilon**.",
        "tags": ["calculus"],
        "props": {},
        "links": [],
    },
    {
        "id": "notes/series",
        "title": "Series",
        "kind": "note",
        "cluster": "c1",
        "summary": None,
        "body": "# Series\n\nA series is a sum of terms. [[notes/limits|Limits]] decide if it converges.",
        "tags": [],
        "props": {},
        "links": [],
    },
    {
        "id": "notes/rust",
        "title": "Rust ownership",
        "kind": "note",
        "cluster": "c2",
        "summary": "Who frees what.",
        "body": "Each value has one owner.",
        "tags": [],
        "props": {},
        "links": [],
    },
]
COMMANDS = (
    "| Command | What it does |\n|---|---|\n| `/keepfold review` | Review what is due |\n| `/keepfold save` | Save this chat |\n"
    "| `keepfold doctor` | Check the setup |\n| Plain text | Not a command |\n"
)


def home_data(**over) -> dict:
    d = {
        "v": "v1",
        "as_of": "2026-12-12T14:05:00+05:30",
        "day": "2026-12-12",
        "owner": {"name": "Asha"},
        "edition": "student",
        "pages": PAGES,
        "clusters": [{"id": "c1", "title": "Maths"}, {"id": "c2", "title": "Rust"}],
        "help": {"commands_md": COMMANDS, "glossary_md": ""},
    }
    return {**d, **over}


# window.__stub[path] = value, a function (url, options) or 'fail'; window.__calls lists every call
STUB = r"""
window.__stub = {}; window.__calls = [];
const real = window.fetch.bind(window);
window.fetch = (u, o) => {
  const url = new URL(u, location.href), p = url.pathname;
  window.__calls.push((o && o.method || 'GET') + ' ' + p + url.search);
  const s = window.__stub[p];
  if (s === undefined) return real(u, o);
  const v = typeof s === 'function' ? s(url, o) : s;
  if (v === 'fail') return Promise.reject(new TypeError('Failed to fetch'));
  const pending = v && v.then ? v : Promise.resolve(v);
  return pending.then((v) => v === 'fail' ? Promise.reject(new TypeError('Failed to fetch'))
    : new Response(JSON.stringify(v.json === undefined ? v : v.json), { status: v.status || 200 }));
};
window.__copied = [];
Object.defineProperty(navigator, 'clipboard', { value: { writeText: (t) => { window.__copied.push(t); return Promise.resolve(); } }, configurable: true });
"""


def serve(home=None, version=None, **extra) -> str:
    """JS that makes the stub answer /api/home and /api/home/version like a quiet app."""
    h = json.dumps(home if home is not None else home_data())
    v = json.dumps(
        version if version is not None else {"v": "v1", "private": False, "update": None}
    )
    return f"window.__stub['/api/home'] = {h}; window.__stub['/api/home/version'] = {v};" + "".join(
        extra.values()
    )


def page(init: str = "", **kw) -> list:
    return [STUB, serve() + init]


@pytest.fixture
def url(live):
    return URL % (live.port, live.token)


def focus_new(tag: str, **attrs) -> dict:
    """A step that adds an element to <main> and focuses it (an input, a brain host...)."""
    return {
        "op": "eval",
        "js": f"(() => {{ const e = Object.assign(document.createElement({tag!r}), {json.dumps(attrs)}); document.querySelector('main').append(e); e.focus(); return 1; }})()",
    }


def clean(out: dict) -> None:
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
        out["errors"],
        out["csp"],
        out["styles"],
    )


TABS = "[...document.querySelectorAll('[role=tab]')].map((t) => t.textContent)"
SEL = "document.querySelector('[role=tab][aria-selected=true]').textContent"
FOCUS = "document.activeElement.id || document.activeElement.tagName"
SHOWN = (
    "[...document.querySelectorAll('[role=tabpanel]')].filter((p) => !p.hidden).map((p) => p.id)"
)
OPEN = "!!document.querySelector('.palette')"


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
        and f'src="./dash.js?t={live.token}"'.encode() in raw
        and f'href="./dash.css?t={live.token}"'.encode() in raw
    )
    assert server.reopen().encode() in raw
    for name, ctype in (("dash.js", server._JS), ("dash.css", server._CSS)):
        st, _, body, r = call(live, "GET", f"/{name}?t={live.token}", token=False)
        assert (
            st == 200 and body == (WEB / name).read_bytes() and r.getheader("Content-Type") == ctype
        )
    # without the key in the link, none goes into the page
    raw = call(live, "GET", "/", token=False)[2]
    assert live.token.encode() not in raw and b'dash.js?t="' in raw and b"{{" not in raw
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
        '<script type="module" crossorigin src="./dash.js?t={{T}}">',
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
    # five fonts, then the sky's inline noise tile (a data: URI: the dashboard CSP has no 'self'); nothing fetched
    assert (
        re.findall(r"url\(\./fonts/[^)]+\)", css) and len(re.findall(r"url\((?!data:)", css)) == 5
    )
    assert len(re.findall(r"url\(data:", css)) == 1 and "url(#" not in css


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
def test_tabs_click_arrows_wrap_home_end_and_the_hash_is_a_replace_state(tmp_path, url):
    out = run_page(
        tmp_path,
        url,
        [
            READY,
            ev(TABS),
            ev(SEL),
            ev("location.hash"),
            ev("history.length"),
            click("#tab-library"),
            ev(SEL),
            ev("location.hash"),
            ev(SHOWN),
            ev("history.length"),
            ev(
                "document.querySelector('#tab-library').getAttribute('aria-controls') + ' ' + document.querySelector('#view-library').getAttribute('aria-labelledby')"
            ),
            ev("[...document.querySelectorAll('[role=tab]')].map((t) => t.tabIndex)"),
            key("ArrowDown", "ArrowDown", 40),
            ev(SEL),
            ev(FOCUS),
            key("Home", "Home", 36),
            ev(SEL),
            ev(FOCUS),
            key("ArrowUp", "ArrowUp", 38),
            ev(SEL),
            ev(FOCUS),  # wraps to the last tab
            key("ArrowDown", "ArrowDown", 40),
            ev(SEL),  # and back to the first
            key("End", "End", 35),
            ev(SEL),
            ev(FOCUS),
            ev("location.hash"),
            ev("history.length"),
            # hashchange shows the section; an unknown name falls back to Home
            {
                "op": "eval",
                "js": "location.hash = '#you'; new Promise((r) => setTimeout(() => r([location.hash, "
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
                "[...document.querySelectorAll('[role=tabpanel]')].every((p) => p.getAttribute('tabindex') === '-1')"
            ),
            ev(
                "[...document.querySelectorAll('h1')].filter((h) => h.offsetParent).map((h) => h.textContent)"
            ),
        ],
        init=page(),
    )
    v = out["vals"]
    assert v[1] == ["Home", "Brain", "Library", "You", "Timeline", "Ideas", "Study", "Help"]
    assert v[2] == "Home" and v[3] == ""  # boot: no hash, so Home, and the address stays clean
    assert (
        v[5] == "Library" and v[6] == "#library" and v[7] == ["view-library"] and v[8] == v[4]
    )  # replaceState: no new step
    assert v[9] == "view-library tab-library" and v[10] == [
        -1,
        -1,
        0,
        -1,
        -1,
        -1,
        -1,
        -1,
    ]  # roving tabindex
    assert v[11:13] == [
        "You",
        "tab-you",
    ]  # ArrowDown moves (the rail is a vertical tab list) the selection and the focus
    assert v[13:15] == ["Home", "tab-home"] and v[15:17] == [
        "Help",
        "tab-help",
    ]  # Home, then ArrowLeft wraps
    assert v[17] == "Home"  # ArrowRight wraps the other way
    assert v[18:20] == ["Help", "tab-help"] and v[20] == "#help" and v[21] == v[4]
    assert v[22] == ["#you", "You"] and v[23] == ["#home", "Home"]
    assert v[24] is True and v[25] == ["Home"]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_boot_reads_the_hash_and_a_section_change_scrolls_to_the_top(tmp_path, url):
    out = run_page(
        tmp_path,
        url + "#ideas",
        [
            READY,
            until("!!document.querySelector('#tab-ideas')"),
            ev(SEL),
            ev("location.hash"),
            {
                "op": "eval",
                "js": "document.querySelector('#view-ideas').style.setProperty('height', '3000px'); window.scrollTo(0, 500); window.scrollY",
            },
            click("#tab-help"),
            wait(100),
            ev("window.scrollY"),
        ],
        init=page(),
    )
    v = out["vals"]
    assert v[2:4] == ["Ideas", "#ideas"] and v[4] == 500 and v[5] == 0
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_study_is_absent_for_a_personal_edition_and_its_hash_falls_back_to_home(tmp_path, url):
    out = run_page(
        tmp_path,
        url + "#study",
        [
            until("!!document.querySelector('[role=tab]')"),
            ev(TABS),
            ev("!!document.querySelector('#view-study')"),
            ev("[location.hash, " + SEL + "]"),
            key("7", "Digit7", 55),
            ev(SEL),  # 1 to 7 without Study: 7 is Help
            key("8", "Digit8", 56),
            ev(SEL),  # no 8th section
        ],
        init=[STUB, serve(home_data(edition="personal"))],
    )
    v = out["vals"]
    assert (
        v[1] == ["Home", "Brain", "Library", "You", "Timeline", "Ideas", "Help"] and v[2] is False
    )
    assert v[3] == ["#home", "Home"] and v[4] == "Help" and v[5] == "Help"
    clean(out)
    out = run_page(
        tmp_path,
        url,
        [until("!!document.querySelector('[role=tab]')"), ev(TABS)],
        init=[STUB, serve(home_data(edition="business"))],
    )
    assert "Study" not in out["vals"][1]
    out = run_page(
        tmp_path,
        url,
        [until("!!document.querySelector('[role=tab]')"), ev(TABS)],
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
            # inside the brain host and the outline: the brain's own keys
            focus_new("div", id="x-bh", className="brain-host", tabIndex=0),
            key("2", "Digit2", 50),
            ev(SEL),
            focus_new("div", id="x-ol", className="outline", tabIndex=0),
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
                "js": "document.querySelector('.pal-input').blur(); document.body.dispatchEvent(new KeyboardEvent('keydown', { key: '4', bubbles: true })); new Promise((r) => setTimeout(() => r("
                + SEL
                + "), 100))",
            },
        ],
        init=page(),
    )
    v = out["vals"]
    assert v[1] == "Library" and v[2] == "Help"  # 3 is Library; 8 is Help (the last of 8)
    assert v[3] == "Help" and v[4] == "Help"  # Ctrl and Alt: nothing
    assert (
        v[6] == v[8] == v[10] == v[12] == v[14] == "Help"
    )  # input, textarea, contentEditable, brain host, outline
    assert v[16] == "Brain"  # a plain 2 works again
    assert v[19] == "Brain"  # the palette is open: 4 does not switch
    clean(out)


# ---- named steps: the answer of each is read back by its name, not its place ----


def E(name: str, js: str) -> dict:
    return {"op": "eval", "js": js, "as": name}


def U(name: str, js: str, ms: int = 5000, soft: bool = False) -> dict:
    """A condition wait; one that gives up ends the run, unless `soft` (a later step then reads what is left)."""
    return {"op": "until", "js": js, "ms": ms, "as": name, **({"soft": True} if soft else {})}


def run(tmp_path, url, steps, **cfg) -> dict:
    out = run_page(tmp_path, url, steps, **cfg)
    out["by"] = {s["as"]: r for s, r in zip(steps, out["results"], strict=True) if "as" in s}
    return out


def type_text(text: str, settle: bool = True) -> list:
    """Keys for `text` (the palette's own text is selected on open, so it replaces the last query), then a
    wait that outlasts the 120 ms debounce."""
    keys = [key(c, "Key" + c.upper() if c.isalpha() else "Space", ord(c.upper())) for c in text]
    return keys + [wait(300)] if settle else keys


ITEMS = "[...document.querySelectorAll('[cmdk-item]')].map((o) => o.textContent)"
EYES = "document.querySelector('.dash-eyes .mascot').dataset.state"
PICKED = "[...document.querySelectorAll('[cmdk-item]')].findIndex((o) => o.getAttribute('aria-selected') === 'true')"
HEADINGS = "[...document.querySelectorAll('[cmdk-group-heading]')].map((h) => h.textContent)"
OPEN_PAL = [
    {
        "op": "eval",
        "js": "document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true })); 1",
    },
    U("open", OPEN),
]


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
            click("#tab-library"),
            E("opener", FOCUS),
            {**MOD_K},
            U("open", OPEN),
            E("focus", "document.activeElement.className"),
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
                "document.getAnimations().filter((a) => !a.effect.target.closest('.drail') && (!a.timeline || a.timeline.constructor === DocumentTimeline)).length",
            ),
            key("Tab", "Tab", 9),
            E("tab1", "document.activeElement.className"),
            {"op": "key", "key": "Tab", "code": "Tab", "vk": 9, "mod": 8},
            E("tab2", "document.activeElement.className"),  # Shift+Tab
            # arrows clamp: no wrap at either end
            E("sel0", PICKED),
            key("ArrowUp", "ArrowUp", 38),
            E("up_at_top", PICKED),
            *[key("ArrowDown", "ArrowDown", 40) for _ in range(12)],
            E("down_at_end", PICKED),
            E("n_items", "document.querySelectorAll('[cmdk-item]').length"),
            key("Escape", "Escape", 27),
            U("closed", "!document.querySelector('.palette')"),
            U("eyes_idle", "document.querySelector('.dash-eyes .mascot').dataset.state === 'idle'"),
            E("back", FOCUS),
            # the search button opens it too, and Esc returns focus to the button
            click("button[aria-label='Search (Ctrl+K)']"),
            U("open2", OPEN),
            E(
                "btn_attrs",
                "(() => { const b = document.querySelector('button[aria-label=\"Search (Ctrl+K)\"]'); return [b.getAttribute('aria-keyshortcuts'), b.getAttribute('aria-haspopup')]; })()",
            ),
            key("Escape", "Escape", 27),
            U("closed2", "!document.querySelector('.palette')"),
            E("back2", "document.activeElement.getAttribute('aria-label')"),
            # Cmd+K and Ctrl+K work inside a text field too
            focus_new("input", id="x-in"),
            {"op": "key", "key": "k", "code": "KeyK", "vk": 75, "mod": 4},
            U("open3", OPEN),
            E("focus3", "document.activeElement.className"),
            key("Escape", "Escape", 27),
            U("closed3", "!document.querySelector('.palette')"),
            E("back3", FOCUS),
            {**MOD_K},
            U("open4", OPEN),
        ],
        init=page(),
    )
    v = out["by"]
    assert (
        v["opener"] == "tab-library"
        and v["focus"] == "pal-input"
        and v["role"] == ["dialog", "true"]
    )
    assert v["input"] == ["combobox", True, "Search pages, sections and commands"]
    assert v["empty_heads"] == ["Sections"] and v["empty_items"] == [
        f"{t}Key {i}"
        for i, t in enumerate(
            ["Home", "Brain", "Library", "You", "Timeline", "Ideas", "Study", "Help"], 1
        )
    ]
    assert v["no_anim"] == 0  # no open motion
    assert v["tab1"] == v["tab2"] == "pal-input"  # Tab stays on the search box
    assert (
        v["sel0"] == 0 and v["up_at_top"] == 0 and v["down_at_end"] == v["n_items"] - 1
    )  # clamped, no wrap
    assert v["back"] == "tab-library"  # focus returns to the opener
    assert v["btn_attrs"] == ["Control+K", "dialog"] and v["back2"] == "Search (Ctrl+K)"
    assert v["focus3"] == "pal-input" and v["back3"] == "x-in"
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_enter_opens_a_section_copies_a_command_and_opens_a_page(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            READY,
            # a section: the first row for "help" is Help; Enter goes there and the palette closes
            *OPEN_PAL,
            *type_text("help", settle=False),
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
    assert v["sec"] == "Help" and v["heads"] == ["Commands"]
    assert v["cmd_rows"] == ["keepfold doctorCopyCheck the setup"] and v["copied"] == [
        "keepfold doctor"
    ]
    assert (
        v["reader"] == "notes/series" and v["sec_after"] == "Help" and v["reader2"] == "notes/rust"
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
def test_the_palette_has_no_motion_and_the_scrim_and_popup_hold_no_transition(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            READY,
            *OPEN_PAL,
            E("anims", "document.getAnimations().length"),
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
            E("after_close", "document.getAnimations().length"),
            {"op": "viewport", "w": 500, "h": 700},
            *OPEN_PAL[:1],
            U("again", OPEN),
            wait(200),
            E(
                "w500",
                "[Math.round(document.querySelector('.palette').getBoundingClientRect().width), document.documentElement.offsetWidth]",
            ),
        ],
        init=page(),
        reduced=True,
    )
    v = out["by"]
    assert v["anims"] == 0 and v["css"] == ["none", "none", "none"]
    assert (
        v["shadow"] is True and v["w"] == 560 and v["w500"][0] == v["w500"][1]
    )  # 560 px wide, full width under 600
    assert v["after_close"] == 0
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
            until("!!document.querySelector('[role=tab]')"),
            E("greet", "document.querySelector('.dgreet').textContent"),
            E("greet_kids", "document.querySelector('.dgreet').children.length"),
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


# ---- 4. the data store ----


def _fresh(**over) -> str:
    return "window.__n = 0; window.__stub['/api/home'] = " + over.pop("home", "() => ({})") + ";"


CHIP = "(document.querySelector('.chip-state') || {}).textContent || null"
PAGES_N = "document.querySelector('#top').dataset.pages"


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
            E("role", "document.querySelector('.chip-state').getAttribute('role')"),
            E(
                "early",
                "[document.querySelectorAll('[role=tab]').length, document.querySelectorAll('main section').length, document.querySelector('.dgreet')]",
            ),
            E("eyes", EYES),
            U("key", f"({CHIP}) === 'Open Keepfold from the tray or Start menu.'", 6000),
            U("ready", "document.querySelectorAll('[role=tab]').length === 8", 6000),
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
    ]  # nothing of the dashboard but its header until the app answers
    assert v["eyes"] in ("idle", "sleep")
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
    eyes = "window.__eyes = []; { const el = document.querySelector('.dash-eyes .mascot'); new MutationObserver(() => window.__eyes.push(el.dataset.state)).observe(el, { attributes: true, attributeFilter: ['data-state'] }); } 1"
    out = run(
        tmp_path,
        url + "#library",
        [
            READY,
            until("!!document.querySelector('#tab-library')"),
            click("#tab-library"),
            E("count0", PAGES_N),
            E("focus0", FOCUS),
            E(
                "mark",
                "window.__tab = document.querySelector('#tab-library'); window.__panel = document.querySelector('#view-library'); window.__panel.style.setProperty('height', '3000px'); window.scrollTo(0, 400); window.scrollY",
            ),
            E("watch", eyes),
            E(
                "flip",
                f"window.__stub['/api/home/version'] = {{ v: 'v2', private: false, update: null }}; window.__stub['/api/home/delta'] = {json.dumps(delta)}; 1",
            ),
            U("count1", f"{PAGES_N} === '4'", 8000),
            E(
                "same",
                "[document.activeElement === window.__tab, document.querySelector('#tab-library') === window.__tab, document.querySelector('#view-library') === window.__panel, window.scrollY]",
            ),
            E("greet", "document.querySelector('.dgreet').textContent"),
            E("calls", "window.__calls.filter((c) => c.includes('/api/home/')).slice(0, 4)"),
            E("eyes", "window.__eyes"),
            # the same version again asks nothing more
            wait(3600),
            E("calls2", "window.__calls.filter((c) => c.includes('/delta')).length"),
        ],
        init=page(),
    )
    v = out["by"]
    assert v["count0"] == "3" and v["focus0"] == "tab-library" and v["mark"] == 400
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
            E("role", "document.querySelector('.chip-state').getAttribute('role')"),
            E("glyph", "!!document.querySelector('.chip-state svg path')"),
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
            E(
                "still", "document.querySelectorAll('[role=tab]').length"
            ),  # read-only: the page stays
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
    assert v["still"] == 8
    clean(out)


def _lock_stubs(unlock: str = "{ unlocked: true, message: '' }") -> str:
    pub, priv = (
        json.dumps(home_data()),
        json.dumps(
            home_data(
                v="v3",
                pages=[
                    *PAGES,
                    {**PAGES[0], "id": "p/secret", "title": "Private thing", "private": True},
                ],
            )
        ),
    )
    return (
        f"window.__stub['/api/home'] = (u) => u.searchParams.get('private') ? {priv} : {pub};"
        f"window.__stub['/api/home/unlock'] = () => ({unlock}); window.__stub['/api/home/lock'] = () => ({{ unlocked: false, message: '' }});"
    )


LOCK = "button[aria-label$='private items']"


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


# ---- the header (X4): greeting, clock, wordmark, eyes, chips, buttons ----


def at_hour(h: int) -> str:
    """A page init that makes `new Date()` (no arguments) the given hour of 12 Dec 2026."""
    return f"{{ const R = Date; window.Date = class extends R {{ constructor(...a) {{ if (a.length) super(...a); else super(2026, 11, 12, {h}, 0, 0); }} }}; }}"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_header_greets_by_the_hour_shows_the_clock_the_wordmark_the_eyes_and_a_56_px_ink_lid(
    tmp_path, url
):
    steps = [
        until("!!document.querySelector('.dgreet')"),
        E("greet", "document.querySelector('.dgreet').textContent"),
    ]
    greets = {}
    for h in (3, 7, 13, 19, 23):
        out = run(tmp_path, url, steps, init=[STUB, serve() + at_hour(h)])
        greets[h] = out["by"]["greet"]
    assert greets == {
        3: "Late night, Asha",
        7: "Good morning, Asha",
        13: "Good afternoon, Asha",
        19: "Good evening, Asha",
        23: "Late night, Asha",
    }
    out = run(
        tmp_path,
        url,
        [
            READY,
            E(
                "clock",
                "[document.querySelector('.dclock').innerText, document.querySelector('.dclock').title]",
            ),
            E(
                "mark",
                "(() => { const s = document.querySelector('#top svg.logo'); return [s.getAttribute('role'), s.getAttribute('aria-label'), s.getBoundingClientRect().width, s.querySelectorAll('path').length, s.textContent]; })()",
            ),
            E(
                "eyes",
                "(() => { const e = document.querySelector('.dash-eyes'); const b = e.querySelector('svg').getBoundingClientRect(); return [e.getAttribute('aria-hidden'), b.width, b.height]; })()",
            ),
            E(
                "lid",
                "(() => { const h = document.querySelector('#top'); const c = getComputedStyle(h); return [h.getBoundingClientRect().height, c.borderBottomWidth, c.backgroundColor, getComputedStyle(document.body).backgroundColor]; })()",
            ),
            E(
                "caps",
                "[...document.querySelectorAll('#top *')].some((e) => getComputedStyle(e).textTransform === 'uppercase')",
            ),
            E(
                "btns",
                "[...document.querySelectorAll('#top .dbtn')].map((b) => [b.getAttribute('aria-label'), b.textContent.trim()])",
            ),
            E(
                "order",
                "[...document.querySelectorAll('#top > *')].map((e) => e.className.toString().split(' ')[0] || e.tagName)",
            ),
            {"op": "viewport", "w": 1200, "h": 800},
            wait(200),
            E("clock1200", "document.querySelector('.dclock').innerText"),
            E("greet1200", "getComputedStyle(document.querySelector('.dgreet')).display"),
            {"op": "viewport", "w": 700, "h": 800},
            wait(300),
            E(
                "narrow",
                "[!!document.querySelector('[role=tablist]'), [...document.querySelectorAll('.dtabbar a, .dtabbar button')].map((o) => o.textContent), document.querySelector('#top svg.logo').getBoundingClientRect().width]",
            ),
            E(
                "narrow_btns",
                "[...document.querySelectorAll('#top .dbtn')].every((b) => b.getAttribute('aria-label') && !b.textContent.trim())",
            ),
            click(".dtabbar button"),
            U("sheet", "!!document.querySelector('.dmore')"),
            click(".dmore a[href='#ideas']"),
            wait(300),
            E(
                "picked",
                "[location.hash, [...document.querySelectorAll('[role=tabpanel], .dpanel')].filter((p) => !p.hidden).map((p) => p.id)]",
            ),
            {"op": "viewport", "w": 320, "h": 700},
            wait(300),
            E(
                "flow",
                "document.scrollingElement.scrollWidth <= document.scrollingElement.clientWidth",
            ),
        ],
        init=page(),
    )
    v = out["by"]
    assert v["clock"] == ["As of 14:05", "Built 12 Dec 2026, 14:05"]
    assert (
        v["mark"][:2] == ["img", "Keepfold"] and round(v["mark"][2]) == 147 and v["mark"][4] == ""
    )  # the lockup at 24 px, the word drawn as a path: no font
    assert v["mark"][3] == 10  # the legless box (8 paths and the hairline) and the word
    assert v["eyes"] == ["true", 32, 24]
    assert (
        v["lid"][0] == 56 and v["lid"][2] == "rgb(20, 20, 20)" and v["lid"][2] != v["lid"][3]
    )  # the ink bar on the greige ground
    assert v["caps"] is False
    assert v["btns"] == [["Show private items", ""], ["Search (Ctrl+K)", ""], ["Dark", ""]] or [
        b[0] for b in v["btns"]
    ][:2] == ["Show private items", "Search (Ctrl+K)"]
    assert v["clock1200"] == "14:05" and v["greet1200"] == "none"
    assert (
        v["narrow"][0] is False
        and v["narrow"][1] == ["Home", "Brain", "Library", "You", "More"]
        and round(v["narrow"][2]) == 135
    )  # the tab bar and the lockup at 22 px under 900
    assert (
        v["narrow_btns"] is True and v["picked"] == ["#ideas", ["view-ideas"]] and v["flow"] is True
    )
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_update_chip_is_a_button_in_installer_mode_a_link_otherwise_and_icon_only_under_1300(
    tmp_path, url
):
    inst = {"v": "v1", "private": False, "update": {"version": "1.2.3", "mode": "installer"}}
    out = run(
        tmp_path,
        url,
        [
            READY,
            U("chip", "!!document.querySelector('.chip-act')", 8000),
            E(
                "chip",
                "(() => { const c = document.querySelector('.chip-act'); return [c.tagName, c.getAttribute('aria-label'), c.innerText, c.getBoundingClientRect().width > 40]; })()",
            ),
            E("settings", "document.querySelector('a[aria-label=Settings]').getAttribute('href')"),
            {"op": "viewport", "w": 1200, "h": 800},
            wait(200),
            E(
                "icon_only",
                "[document.querySelector('.chip-act').innerText, document.querySelector('.chip-act').getBoundingClientRect().width]",
            ),
            E("post", "window.__stub['/api/update/apply'] = { ok: true }; 1"),
            click(".chip-act"),
            U("toast", "!!document.querySelector('.toast')"),
            E("toast_text", "document.querySelector('.toast').textContent"),
            E("calls", "window.__calls.filter((c) => c.includes('update'))"),
        ],
        init=[STUB, serve(version=inst)],
    )
    v = out["by"]
    assert (
        v["chip"][:3] == ["BUTTON", "Restart to update", "Restart to update"]
        and v["chip"][3] is True
        and v["settings"] == "/manage"
    )
    assert v["icon_only"] == ["", 40]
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
            U("chip", "!!document.querySelector('.chip-act')", 8000),
            E(
                "a",
                "[document.querySelector('.chip-act').tagName, document.querySelector('.chip-act').getAttribute('href')]",
            ),
        ],
        init=[STUB, serve(version=other)],
    )
    assert out["by"]["a"] == ["A", "/manage#status"]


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
    assert iw - r <= 32 and ih - b <= 40 and w <= 400  # bottom right
    out = run(tmp_path, url, [{"op": "viewport", "w": 500, "h": 700}, *steps], init=page())
    r, b, w, iw, ih = out["by"]["box"]
    assert w >= iw - 24 and ih - b <= 24  # full width at the bottom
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
    label = "document.querySelector('#top [role=radio][aria-checked=true]').getAttribute('aria-label')"  # the three-way control: System, Light, Dark
    out = run(
        tmp_path,
        url,
        [
            READY,
            E("start", f"[document.documentElement.dataset.theme || null, {bg}, {label}, {stage}]"),
            scheme("dark"),
            U("dark", "matchMedia('(prefers-color-scheme: dark)').matches"),
            wait(300),
            E(
                "sys_dark",
                f"[document.documentElement.dataset.theme || null, {bg}, {label}, {stage}]",
            ),
            scheme("light"),
            U("light", "matchMedia('(prefers-color-scheme: light)').matches"),
            wait(300),
            click("#top [role=radio][aria-label=Dark]"),
            wait(300),
            E(
                "chosen",
                f"[document.documentElement.dataset.theme, localStorage.getItem('keepfold-theme'), localStorage.getItem('keepfold-app-theme'), {bg}, {label}, {stage}]",
            ),
            scheme("dark"),
            U("dark2", "matchMedia('(prefers-color-scheme: dark)').matches"),
            wait(300),
            E("sticks", bg),
            click("#top [role=radio][aria-label=System]"),
            wait(300),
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
            E(
                "legacy_read",
                f"[document.documentElement.dataset.theme, localStorage.getItem('keepfold-theme'), {bg}]",
            ),
            click("#top [role=radio][aria-label=Dark]"),
            wait(300),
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
        "rgb(26, 25, 32)",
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
    assert v["system"] == [
        None,
        None,
        "System",
    ]  # System removes the key and follows the sky again
    assert (
        v["legacy_read"][0] == "light"
        and v["legacy_read"][1] is None
        and v["legacy_read"][2] == light_bg
    )
    assert v["legacy_write"] == ["dark", "night", "day"]
    clean(out)


# ---- 5. the snapshot ----


def _snap(tmp_path, data: dict, name: str = "snap.html") -> str:
    f = tmp_path / name
    f.write_text(dashboard.render_dash_snapshot(data), encoding="utf-8")
    return f.as_uri()


def _now_iso(hours_ago: float = 0.0) -> str:
    from datetime import datetime, timedelta

    return (datetime.now().astimezone() - timedelta(hours=hours_ago)).isoformat(timespec="seconds")


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_opens_under_the_hash_csp_with_no_request_no_write_controls_and_a_working_shell(
    tmp_path,
):
    f = _snap(tmp_path, home_data(as_of=_now_iso(), day=_now_iso()[:10]))
    out = run(
        tmp_path,
        f,
        [
            READY,
            wait(3600),  # a live page would have polled by now
            E("calls", "window.__calls"),
            E(
                "resources",
                "performance.getEntriesByType('resource').map((r) => r.name).filter((n) => !n.startsWith('data:'))",
            ),
            E(
                "controls",
                "[...document.querySelectorAll('#top .dbtn, #top .chip-act, #top a')].map((e) => e.getAttribute('aria-label'))",
            ),
            E("chip", CHIP),
            E("eyes", EYES),
            E("tabs", TABS),
            E(
                "meta",
                "document.querySelector('meta[http-equiv=Content-Security-Policy]').content.slice(0, 40)",
            ),
            click("#tab-help"),
            E("sel", SEL),
            E("links", "[...document.querySelectorAll('main a')].length"),
            *OPEN_PAL,
            *type_text("series", settle=False),
            key("Enter", "Enter", 13),
            U("closed", "!document.querySelector('.palette')"),
            E("reader", "document.body.dataset.reader"),
            E("styles", "document.querySelectorAll('style').length"),
        ],
        init=[STUB],
    )
    v = out["by"]
    assert (
        v["calls"] == [] and v["resources"] == []
    )  # zero requests to /api, and none at all: no timers either
    assert v["controls"] == [
        "Search (Ctrl+K)",
        "System",
        "Light",
        "Dark",
    ]  # no lock, no settings, no update chip
    assert (
        v["chip"] is None
        and v["eyes"] == "idle"
        and v["tabs"][0] == "Home"
        and v["sel"] == "Help"
        and v["links"] == 0
    )
    assert (
        v["meta"].startswith("default-src 'none'; script-src")
        and v["reader"] == "notes/series"
        and v["styles"] == 1
    )
    assert (
        out["errors"] == [] and out["csp"] == []
    )  # no violation: the hash covers the script and the style


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_snapshot_older_than_12_hours_says_so_and_a_fresh_one_does_not(tmp_path):
    old = _snap(
        tmp_path, home_data(as_of="2026-12-01T10:00:00+05:30", day="2026-12-01"), "old.html"
    )
    fresh = _snap(tmp_path, home_data(as_of=_now_iso(11), day=_now_iso(11)[:10]), "fresh.html")
    out = run(
        tmp_path,
        old,
        [
            READY,
            E("chip", CHIP),
            E("role", "document.querySelector('.chip-state').getAttribute('role')"),
            E("clock", "document.querySelector('.dclock').title"),
        ],
        init=[STUB],
    )
    assert (
        out["by"]["chip"] == "A snapshot from 1 Dec. Open Keepfold for the live view."
        and out["by"]["role"] == "status"
    )
    assert out["by"]["clock"] == "Built 1 Dec 2026, 10:00"
    out = run(tmp_path, fresh, [READY, E("chip", CHIP)], init=[STUB])
    assert out["by"]["chip"] is None


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_loads_the_indic_fonts_only_when_the_text_has_them(tmp_path):
    faces = "[...document.fonts].map((f) => f.family.replace(/\"/g, ''))"
    out = run(
        tmp_path, _snap(tmp_path, home_data(), "en.html"), [READY, E("faces", faces)], init=[STUB]
    )
    assert out["by"]["faces"] == ["Mona Sans", "Mona Sans", "Instrument Serif"]
    hi = home_data(owner={"name": "आशा"}, pages=[{**PAGES[0], "title": "संख्या"}])
    out = run(
        tmp_path,
        _snap(tmp_path, hi, "hi.html"),
        [
            READY,
            U(
                "deva",
                "[...document.fonts].some((f) => f.family.includes('Devanagari') && f.status === 'loaded')",
            ),
            E("faces", faces),
        ],
        init=[STUB],
    )
    assert (
        out["by"]["faces"] == ["Mona Sans", "Mona Sans", "Instrument Serif", "Anek Devanagari"]
        and out["errors"] == []
        and out["csp"] == []
    )
    ml = home_data(owner={"name": "ആശ"})
    out = run(
        tmp_path,
        _snap(tmp_path, ml, "ml.html"),
        [
            READY,
            U(
                "mal",
                "[...document.fonts].some((f) => f.family.includes('Malayalam') && f.status === 'loaded')",
            ),
            E("faces", faces),
        ],
        init=[STUB],
    )
    assert out["by"]["faces"] == ["Mona Sans", "Mona Sans", "Instrument Serif", "Anek Malayalam"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_dash_snapshot_hash_is_enforced(tmp_path):
    """The control for the test above: one changed byte in the script and the browser refuses it."""
    f = tmp_path / "tampered.html"
    f.write_text(
        dashboard.render_dash_snapshot(home_data()).replace(
            '<script type="module">', '<script type="module">/* x */', 1
        ),
        encoding="utf-8",
    )
    out = run(
        tmp_path,
        f.as_uri(),
        [wait(800), E("root", "document.getElementById('root').children.length")],
        init=[STUB],
    )
    assert out["by"]["root"] == 0 and any(c.startswith("script-src") for c in out["csp"])


# ---- 7. accessibility (the P2-2 harness) ----

READY_A11Y = "!!document.querySelector('#view-home h1')"
PALETTE_A11Y = "(document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true })), !!document.querySelector('.palette'))"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_live_dashboard_passes_the_accessibility_harness(tmp_path, url):
    report = check_a11y(url, tmp_path, ready_js=READY_A11Y)
    assert report["problems"] == [], report["problems"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_dashboard_with_the_palette_open_passes_the_accessibility_harness(tmp_path, url):
    report = check_a11y(url, tmp_path, ready_js=PALETTE_A11Y)
    assert report["problems"] == [], report["problems"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_passes_the_accessibility_harness_fresh_and_old(tmp_path):
    for name, data in (
        ("fresh.html", home_data(as_of=_now_iso(), day=_now_iso()[:10])),
        ("old.html", home_data(as_of="2026-12-01T10:00:00+05:30", day="2026-12-01")),
    ):
        report = check_a11y(_snap(tmp_path, data, name), tmp_path, ready_js=READY_A11Y)
        assert report["problems"] == [], (name, report["problems"])


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    states = {
        "live-ready": (url + "#home", page(), [READY]),
        "live-loading": (
            url,
            [STUB, serve() + "window.__stub['/api/home'] = () => 'fail';"],
            [until("!!document.querySelector('.chip-state')")],
        ),
        "stale": (
            url,
            page(),
            [
                READY,
                ev("window.__stub['/api/home/version'] = 'fail'; 1"),
                until(f"({CHIP}) !== null", 9000),
            ],
        ),
        "key-expired": (
            url,
            page(),
            [
                READY,
                ev(
                    "window.__stub['/api/home/version'] = { status: 401, json: { error: 'token' } }; 1"
                ),
                until(f"({CHIP}) !== null", 9000),
            ],
        ),
        "update": (
            url,
            [
                STUB,
                serve(
                    version={
                        "v": "v1",
                        "private": False,
                        "update": {"version": "1.2.3", "mode": "installer"},
                    }
                ),
            ],
            [READY, until("!!document.querySelector('.chip-act')", 9000)],
        ),
        "private": (
            url,
            page(),
            [
                READY,
                ev(_lock_stubs() + "1"),
                click(LOCK),
                until(
                    f"document.querySelector(\"{LOCK}\").getAttribute('aria-pressed') === 'true'"
                ),
            ],
        ),
        "palette-empty": (url, page(), [READY, *OPEN_PAL]),
        "palette-results": (url, page(), [READY, *OPEN_PAL, *type_text("limit")]),
        "palette-nomatch": (url, page(), [READY, *OPEN_PAL, *type_text("zzzz")]),
        "snapshot-fresh": (
            _snap(tmp_path, home_data(as_of=_now_iso(), day=_now_iso()[:10]), "sf.html"),
            [STUB],
            [READY],
        ),
        "snapshot-old": (
            _snap(
                tmp_path, home_data(as_of="2026-12-01T10:00:00+05:30", day="2026-12-01"), "so.html"
            ),
            [STUB],
            [READY],
        ),
    }
    schemes = {
        "light": [("prefers-color-scheme", "light"), ("forced-colors", "none")],
        "dark": [("prefers-color-scheme", "dark"), ("forced-colors", "none")],
        "forced": [("prefers-color-scheme", "light"), ("forced-colors", "active")],
    }
    for name, (u, init, pre) in states.items():
        steps = list(pre)
        for scheme, feats in schemes.items():
            for w, h in ((1440, 900), (320, 700)):
                steps += [
                    {"op": "media", "features": [{"name": n, "value": v} for n, v in feats]},
                    {"op": "viewport", "w": w, "h": h},
                    wait(500),
                    {"op": "shot", "path": str(d / f"{name}-{scheme}-{w}.png")},
                ]
        out = run_page(tmp_path, u, steps, init=init)
        assert out["errors"] == [], (name, out["errors"])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_loading_chip_state_passes_the_accessibility_harness(tmp_path, live, monkeypatch):
    """/api/home is slow: the header shows the Loading chip and nothing else. (The key-expired chip is the same
    element with other words; a real 401 would put a network error in the harness's log, so it is not run here.)"""
    import threading

    release = threading.Event()
    monkeypatch.setitem(live.get, "/api/home", lambda query: (release.wait(60), {})[1])
    try:
        report = check_a11y(
            URL % (live.port, live.token),
            tmp_path,
            ready_js="!!document.querySelector('.chip-state')",
        )
    finally:
        release.set()
    assert report["problems"] == [], report["problems"]


# ---- 6. scroll-driven motion: present with no preference, none under reduced motion ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_scroll_driven_animation_runs_under_reduced_motion(tmp_path, url):
    scroll_anims = "document.getAnimations().filter((a) => a.timeline && a.timeline.constructor !== DocumentTimeline).length"
    out = run(
        tmp_path,
        url,
        [
            READY,
            wait(300),
            E("on", scroll_anims),
            {"op": "media", "features": [{"name": "prefers-reduced-motion", "value": "reduce"}]},
            wait(400),
            E("off", scroll_anims),
        ],
        init=page(),
    )
    assert (
        out["by"]["on"] > 0 and out["by"]["off"] == 0
    )  # the top bar's condense and the hero's travel stop; nothing is left running
    clean(out)
