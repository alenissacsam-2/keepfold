# ruff: noqa: E501, F811
"""W3d-browse: Browsing (web/src/screens/browse.tsx, web/src/HistoryRows.tsx) in the React build, in a real headless Chrome or
Edge under the app's CSP. Ports the old tests (test_app_js.py :1523 the unticked profiles, :3311 no ID switch on
Browsing, :1826 the every-control sweep for the browse section; test_egress_switches.py stays as it is and is run beside this) and
adds the no-titles privacy test, the chats board's locked and unlocked states, the fields' checks and the accessibility
harness over each state. Same driver and helpers as test_web_shell.py; skipped without node 22+ or a Chromium browser."""

import json
import os
import re
from pathlib import Path

import pytest
from a11y_harness import AXE, check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_shell import (  # noqa: F401  (url and live are fixtures)
    READY,
    STUB,
    TOASTS,
    click,
    ev,
    key,
    live,
    run_page,
    until,
    url,
    wait,
)
from test_web_status import REC, fnstub, stub

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src"
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3dbro-shots"))

CATS = ["adult", "health", "money", "betting", "dating", "sexuality", "drugs", "selfharm"]
AUDIENCE = {"adult": "skip", **dict.fromkeys(CATS[1:], "local")}
SETTINGS = {
    "available": True,
    "visible_to_claude": False,
    "private_mcp": False,
    "adult": "skip",
    "sensitive": "private",
    "deny": ["ads.example.net"],
    "allow": [],
    "private": [],
    "categories": CATS,
    "hidden_from_claude": CATS[1:],
    "skip_categories": ["adult"],
    "auto_import_hours": 6,
    "audience": AUDIENCE,
}
CHROME = {"key": "chrome/Default", "browser": "chrome", "profile": "Default", "skip": True}
COMET = {"key": "comet/Default", "browser": "comet", "profile": "Default", "skip": False}
HISTORY = {
    "available": True,
    "imported": "2026-12-10T08:00:00Z",
    "scanned": False,
    "sources": [CHROME, COMET],
}
CLOUD = {
    "cloud_processing": False,
    "provider": None,
    "model": None,
    "base_url": None,
    "api_key_env": None,
    "key_set": False,
    "presets": ["openai", "openrouter", "gemini", "anthropic"],
    "runs": [],
}
RUN = {
    "ts": "2026-12-10T08:00:00Z",
    "provider": "openai",
    "model": "gpt-x",
    "items": 12,
    "chars": 3400,
    "skipped": 1,
}
LOGIN = {"supported": True, "exists": False, "command": "keepfold-receiver --background"}


def view(**kw) -> dict:
    v = {
        "available": True,
        "settings": dict(SETTINGS),
        "last_processed": "2026-12-10T08:00:00Z",
        "login": dict(LOGIN),
        "history": dict(HISTORY),
        "cloud": dict(CLOUD),
    }
    v.update(kw)
    return v


FULL = view(
    cloud={
        **CLOUD,
        "cloud_processing": True,
        "provider": "custom",
        "model": "gpt-x",
        "base_url": "https://example.com/v1",
        "api_key_env": "TEST_KEY",
        "key_set": True,
        "runs": [RUN],
    }
)
NONE_FOUND = view(history={"available": True, "imported": None, "scanned": False, "sources": []})
SCANNED = view(
    history={
        **HISTORY,
        "scanned": True,
        "sources": [
            {
                **CHROME,
                "visits": 1204,
                "first": "2026-09-01",
                "last": "2026-12-09",
                "dropped": 31,
                "private": 12,
            },
            {
                **COMET,
                "visits": 88,
                "first": "2026-11-20",
                "last": "2026-12-09",
                "dropped": 0,
                "private": 0,
            },
            {
                "key": "firefox/x",
                "browser": "firefox",
                "profile": "x",
                "skip": False,
                "error": "locked",
            },
        ],
    }
)
UNAVAILABLE = {
    "available": False,
    "settings": {"available": False},
    "login": {"supported": False},
    "last_processed": None,
}

CHAT = {"title": "Heaps and sorting", "app": "Claude", "date": "2026-11-02", "category": "health"}
CHAT2 = {
    "title": "<img src=x onerror=alert(1)> [[secret-page]] ![x](http://e.x/a.png)",
    "app": "ChatGPT",
    "date": "2026-10-20",
    "category": "money",
}
CHAT3 = {
    "title": "A very long chat title " * 8,
    "app": "Gemini",
    "date": "2026-10-19",
    "category": "dating",
}
LOCKED = {
    "rows": [],
    "total": 3,
    "offset": 0,
    "locked": True,
    "by_category": {"health": 1, "money": 1, "dating": 1},
}
OPEN1 = {
    "rows": [CHAT, CHAT2],
    "total": 3,
    "offset": 0,
    "locked": False,
    "by_category": {"health": 1, "money": 1, "dating": 1},
}
OPEN2 = {
    "rows": [CHAT3],
    "total": 3,
    "offset": 2,
    "locked": False,
    "by_category": {"health": 1, "money": 1, "dating": 1},
}
NO_CHATS = {"rows": [], "total": 0, "offset": 0, "locked": False, "by_category": {}}

# GET /api/browse/private-chats?offset=N: a page by its offset (the stub sees no query), from window.__pages
PAGER = r"""
window.__pages = {}; window.__said = [];
const f1 = window.fetch;
window.fetch = (u, o) => {
  const p = new URL(u, location.href);
  if (p.pathname === '/api/browse/private-chats') {
    const v = window.__pages[p.searchParams.get('offset') || '0'];
    if (v === 'fail') return Promise.resolve(new Response(JSON.stringify({error: 'The chat list could not be read.'}), {status: 500}));
    return Promise.resolve(new Response(JSON.stringify(v), {status: 200}));
  }
  return f1(u, o);
};
new MutationObserver(() => { for (const id of ['announce', 'alert']) { const t = (document.getElementById(id) || {}).textContent; if (t) window.__said.push(t); } })
  .observe(document, {subtree: true, childList: true, characterData: true});
window.__console = [];
for (const k of ['log', 'info', 'warn', 'error', 'debug']) { const o = console[k].bind(console); console[k] = (...a) => { window.__console.push(a.map(String).join(' ')); o(...a); }; }
"""


def pages(**by_offset) -> str:
    return (
        "Object.assign(window.__pages, "
        + json.dumps({k.lstrip("o"): v for k, v in by_offset.items()})
        + "); 0"
    )


def setup(v=None, chats=None, *more, **routes) -> list[str]:
    """Init scripts for the Browsing page: the stubbed answers, the chat pager, then the recorder."""
    init = [
        STUB,
        stub("/api/browse", v if v is not None else view()),
        stub("/api/job", {"job": None}),
        PAGER,
        pages(o0=chats if chats is not None else LOCKED),
    ]
    init += [stub(k, r) for k, r in routes.items()]
    return init + list(more) + [REC]


READY_B = "!!document.querySelector('#s-browse [data-state=ready]') && !(document.querySelector('#b-chats') || {textContent: ''}).textContent.includes('Loading')"


def page(tmp_path, url, init, steps, **cfg) -> dict:
    out = run_page(
        tmp_path,
        url + "#browse",
        [READY, until(READY_B, 8000), *steps],
        init=init,
        limit=150,
        **cfg,
    )
    out["v"] = out["vals"][2:]  # the answers of the steps given
    return out


def clean(out):
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
        out["errors"],
        out["csp"],
    )


def typ(sel: str, text: str) -> dict:
    """Type into a React field: the native setter, then an input event."""
    return ev(
        f"(() => {{ const e = document.querySelector({json.dumps(sel)}); e.focus(); Object.getOwnPropertyDescriptor(Object.getPrototypeOf(e), 'value').set.call(e, {json.dumps(text)}); e.dispatchEvent(new Event('input', {{bubbles: true}})); return true; }})()"
    ) | {"skip": True}


def commit(sel: str, text: str) -> dict:
    """Set an uncontrolled field and fire its native change event (what a blur or Enter does)."""
    return ev(
        f"(() => {{ const e = document.querySelector({json.dumps(sel)}); e.value = {json.dumps(text)}; e.dispatchEvent(new Event('change', {{bubbles: true}})); return true; }})()"
    ) | {"skip": True}


def press(scope: str, text: str) -> dict:
    """Click the button with this exact text inside the scope (by its own click, so the busy mark runs)."""
    return ev(
        f"(() => {{ const b = [...document.querySelector({json.dumps(scope)}).querySelectorAll('button')].find((x) => x.textContent === {json.dumps(text)}); b.click(); return !!b; }})()"
    ) | {"skip": True}


def run(js: str) -> dict:
    """Run a script; its answer is not one of the step answers."""
    return ev(js) | {"skip": True}


def wt(js: str, ms: int = 5000) -> dict:
    """Wait until the script is true; its answer is not one of the step answers."""
    return until(js, ms) | {"skip": True}


POSTS = "window.__posts"
URLS = "window.__urls"
SAID = "window.__said"
BOARDS = "[...document.querySelectorAll('#s-browse h2')].map((h) => h.textContent)"


# ---- the page: boards in order, texts, controls named, nothing but counts ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_page_has_its_boards_in_order_and_every_control_is_named(tmp_path, url):
    """The six boards in today's order; the 8 categories each a Select named by the category with today's three options in today's order;
    the checkboxes are settings rows; the three domain lists are labelled 6-row fields tied to their help by aria-describedby."""
    init = setup(FULL, LOCKED)
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(BOARDS),
            ev(
                "[...document.querySelectorAll('#b-privacy .select')].map((b) => [b.id, b.getAttribute('aria-label'), b.textContent])"
            ),
            ev(
                "[...document.querySelectorAll('#b-privacy [role=checkbox]')].map((c) => [document.getElementById(c.getAttribute('aria-labelledby')).textContent, c.getAttribute('aria-checked')])"
            ),
            ev(
                "[...document.querySelectorAll('#b-privacy textarea')].map((t) => [t.id, t.rows, t.labels[0].textContent, document.getElementById(t.getAttribute('aria-describedby')).textContent, t.value])"
            ),
            click("#b-aud-adult"),
            wt("!!document.querySelector('.select-popup[data-open] .select-item')"),
            ev("[...document.querySelectorAll('.select-item')].map((i) => i.textContent)"),
            key("Escape", "Escape", 27),
            wait(200),
            ev(
                "[...document.querySelectorAll('#s-browse input, #s-browse textarea')].filter((e) => !e.labels || !e.labels.length).filter((e) => !e.getAttribute('aria-label') && e.getAttribute('aria-hidden') !== 'true' && e.type !== 'checkbox').map((e) => e.id)"
            ),
            ev(
                "document.querySelector('#s-browse').textContent.includes('Hide ID numbers')"
            ),  # test_app_js :3311: that switch lives on Connect
        ],
    )
    clean(out)
    boards, selects, boxes, areas, options, unlabelled, hide = out["v"][:7]
    assert boards == [
        "Import status",
        "Privacy",
        "Chats kept private",
        "Cloud model",
        "Recent cloud runs",
        "Past history",
        "Receiver",
        "Actions",
    ]
    assert [s[:2] for s in selects[:8]] == [
        [f"b-aud-{c}", n]
        for c, n in zip(
            CATS,
            [
                "Adult",
                "Health",
                "Money and banking",
                "Betting",
                "Dating",
                "Sexuality",
                "Drugs",
                "Self-harm",
            ],
            strict=True,
        )
    ]
    assert [s[2] for s in selects[:8]] == ["Don't save"] + ["Local AI only"] * 7
    assert boxes == [
        ["Cloud AI apps can read", "false"],
        ["Local AI access (LM Studio only)", "false"],
    ]
    assert (
        areas[0][:3] == ["b-deny", 6, "Never record"]
        and areas[1][:3] == ["b-allow", 6, "Only record"]
        and areas[2][:3] == ["b-private", 6, "Private only"]
    )
    assert (
        areas[0][3] == "These sites are dropped before anything is stored."
        and areas[0][4] == "ads.example.net"
    )
    assert options == ["Don't save", "Local AI only", "Cloud AI apps can read"]
    assert unlabelled == [], unlabelled
    assert hide is False


# ---- Privacy: Save posts as today, then Saved and a reload ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_privacy_save_posts_the_form_says_saved_and_reloads(tmp_path, url):
    """The checkboxes and lists are a form: nothing posts, and no Saved mark shows, until Save. Save posts every category's choice, both
    switches and the three lists as one body, toasts Saved. and asks the section again."""
    init = setup(SCANNED, LOCKED, **{"/api/browse/settings": {"ok": True}})
    out = page(
        tmp_path,
        url,
        init,
        [
            click("#b-vis [role=checkbox]"),
            wait(250),
            ev("[document.querySelector('#b-vis .saved') === null, " + POSTS + ".length]"),
            click("#b-local [role=checkbox]"),
            click("#b-aud-adult"),
            wt("!!document.querySelector('.select-popup[data-open] .select-item')"),
            click(".select-item[data-opt=cloud]"),
            wt("!document.querySelector('.select-popup[data-open]')"),
            click("#b-aud-drugs"),
            wt("!!document.querySelector('.select-popup[data-open] .select-item')"),
            wait(200),
            key("ArrowUp", "ArrowUp", 38),
            key("Enter", "Enter", 13),
            wt("!document.querySelector('.select-popup[data-open]')"),
            typ("#b-deny", "ads.example.net\ntracker.example.org"),
            typ("#b-allow", "only.example.com"),
            typ("#b-private", "diary.example.net"),
            ev(URLS + ".filter((u) => u === 'GET /api/browse').length"),
            click("#b-privacy [aria-label='Save: Privacy']"),
            wt("(" + TOASTS + ").includes('Saved.')"),
            wait(300),
            ev(POSTS),
            ev(URLS + ".filter((u) => u === 'GET /api/browse').length"),
        ],
    )
    clean(out)
    quiet, aud_before, posts, aud_after = out["v"]
    assert quiet == [True, 0]
    assert posts == [
        [
            "/api/browse/settings",
            {
                "visible_to_claude": True,
                "private_mcp": True,
                "audience": {**AUDIENCE, "adult": "cloud", "drugs": "skip"},
                "deny": "ads.example.net\ntracker.example.org",
                "allow": "only.example.com",
                "private": "diary.example.net",
            },
        ]
    ]
    assert aud_after == aud_before + 1


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_failed_save_says_why_and_keeps_the_edits(tmp_path, url):
    init = setup(
        FULL,
        LOCKED,
        fnstub("/api/browse/settings", "{status: 400, json: {error: 'domain list is too long'}}"),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            typ("#b-deny", "edited.example.net"),
            click("#b-privacy [aria-label='Save: Privacy']"),
            wt("(" + TOASTS + ").includes('domain list is too long')"),
            ev("document.querySelector('#b-deny').value"),
            ev("document.querySelector('.toast-torn') !== null"),
        ],
    )
    clean(out)
    assert out["v"][-2] == "edited.example.net" and out["v"][-1] is True


# ---- Cloud model: the switch refreshes the badge; provider and base URL; the key variable; one OS ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_cloud_switch_refreshes_the_header_badge_and_shows_the_base_url_only_for_custom(
    tmp_path, url
):
    """test_egress_switches.py's page half: a post to /api/browse/cloud asks /api/egress again (the Local badge). The Base URL field shows only for
    Custom; the server's https-only message is the toast. The body is today's, blank fields as ''."""
    init = setup(
        view(),
        LOCKED,
        fnstub(
            "/api/browse/cloud",
            "{status: 400, json: {error: 'base_url must be https with a host'}}",
        ),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev("document.querySelector('#c-base') === null"),
            click("#c-provider"),
            wt("!!document.querySelector('.select-popup[data-open] .select-item')"),
            ev("[...document.querySelectorAll('.select-item')].map((i) => i.textContent)"),
            click(".select-item[data-opt=custom]"),
            wt("!!document.querySelector('#c-base')"),
            ev("document.querySelector('label[for=c-base]').textContent"),
            typ("#c-base", "http://example.com"),
            click("#c-on [role=checkbox]"),
            ev(URLS + ".filter((u) => u === 'GET /api/egress').length"),
            press("#b-cloud", "Save"),
            wt("(" + TOASTS + ").includes('base_url must be https with a host')"),
            wait(300),
            ev(URLS + ".filter((u) => u === 'GET /api/egress').length"),
            ev(POSTS),
            run("window.__stub['/api/browse/cloud'] = {ok: true}; 0"),
            typ("#c-base", "https://example.com/v1"),
            press("#b-cloud", "Save"),
            wt("(" + TOASTS + ").includes('Saved.')"),
            wait(300),
            ev(URLS + ".filter((u) => u === 'GET /api/egress').length"),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] is True
    assert v[1] == [
        "Choose a provider",
        "OpenAI",
        "OpenRouter",
        "Google Gemini",
        "Anthropic",
        "Custom (OpenAI-compatible)",
    ]
    assert v[2] == "Base URL (https only)"
    assert v[4] == v[3]  # a refused save changes no switch: the badge is not asked
    assert v[6] == v[3] + 1  # a saved one asks /api/egress again (the Local badge)
    assert v[5] == [
        [
            "/api/browse/cloud",
            {
                "cloud_processing": True,
                "provider": "custom",
                "model": "",
                "base_url": "http://example.com",
                "api_key_env": "",
            },
        ]
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_key_variable_row_and_the_steps_for_this_computer_only(tmp_path, url):
    """'Set' with the filled glyph or 'Not set' with the empty one, plus the sentence; one Pre with Copy for the computer this runs on."""
    out = page(
        tmp_path,
        url,
        setup(FULL, LOCKED),
        [
            ev(
                "(() => { const r = document.querySelector('#c-key'); return [r.querySelector('.state').textContent, r.querySelector('.state svg circle:nth-of-type(2)') !== null, r.textContent]; })()"
            ),
            ev(
                "[...document.querySelectorAll('#b-cloud .bro-step')].map((s) => [s.querySelector('.bro-help').textContent, s.querySelector('pre').textContent, !!s.querySelector('.pre-copy button')])"
            ),
            ev("navigator.userAgent"),
        ],
    )
    clean(out)
    state, steps, ua = out["v"]
    assert state[0] == "Set" and state[1] is True and "TEST_KEY is set for this app." in state[2]
    assert len(steps) == 1
    mine = "Windows" if "Windows" in ua else "macOS" if "Mac" in ua else "Linux"
    assert steps[0][0].startswith(mine + ":") and "your-key" in steps[0][1] and steps[0][2] is True
    if mine == "Windows":
        assert steps[0][1] == 'setx TEST_KEY "your-key"'
    out = page(
        tmp_path,
        url,
        setup(view(), LOCKED),
        [
            ev("document.querySelector('#c-key').textContent"),
            ev("document.querySelector('#c-key .state').textContent"),
            ev("document.querySelector('#b-cloud .bro-step pre').textContent.includes('NAME')"),
        ],
    )
    clean(out)
    assert out["v"] == ["Not setNo variable named yet.", "Not set", True]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_recent_cloud_runs_are_counts_in_a_table_and_empty_says_so(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(FULL, LOCKED),
        [
            ev(
                "[...document.querySelectorAll('#b-runs th')].map((h) => [h.textContent, h.getAttribute('scope')])"
            ),
            ev("[...document.querySelectorAll('#b-runs td')].map((c) => c.textContent)"),
        ],
    )
    clean(out)
    assert out["v"][0] == [
        [t, "col"]
        for t in ["When", "Provider", "Model", "Requests", "Characters", "Skipped for a secret"]
    ]
    assert out["v"][1] == ["2026-12-10 08:00:00 UTC", "openai", "gpt-x", "12", "3400", "1"]
    out = page(
        tmp_path, url, setup(view(), LOCKED), [ev("document.querySelector('#b-runs').textContent")]
    )
    assert "No cloud runs yet." in out["v"][0]


# ---- Past history: the hours field, the profiles, the import ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_saved_unticks_start_unticked_and_the_import_sends_them(tmp_path, url):
    """test_app_js.py :1523: browse.skip_profiles (sent as `skip` per source) starts unticked; Import sends the ticked keys as sources and the
    unticked as skip; ticking again moves it back. 'Tick at least one browser.' when none is ticked."""
    init = setup(view(), LOCKED, **{"/api/browse/import": {"job": True}})
    boxes = "[...document.querySelectorAll('#b-history .hrow-label')].map((l) => [l.id, l.querySelector('[role=checkbox]').getAttribute('aria-checked')])"
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(boxes),
            ev("[...document.querySelectorAll('#b-history .hrow-help')].map((p) => p.textContent)"),
            click("#h-browse-comet_Default [role=checkbox]"),
            wait(150),
            press("#b-history", "Import my past history"),
            wt("(" + TOASTS + ").includes('Tick at least one browser.')"),
            click("#h-browse-chrome_Default [role=checkbox]"),
            wait(150),
            click("#h-browse-comet_Default [role=checkbox]"),
            wait(150),
            press("#b-history", "Import my past history"),
            wait(300),
            ev(POSTS),
        ],
    )
    clean(out)
    assert out["v"][0] == [["h-browse-chrome_Default", "false"], ["h-browse-comet_Default", "true"]]
    assert out["v"][1] == ["Unticked profiles are also left out of the automatic imports."]
    assert out["v"][-1] == [
        [
            "/api/browse/import",
            {"sources": ["chrome/Default", "comet/Default"], "skip": [], "from": "browse"},
        ]
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_import_new_history_now_sends_the_ticked_profiles(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(view(), LOCKED, **{"/api/browse/import": {"job": True}}),
        [press("#b-history", "Import new history now"), wait(300), ev(POSTS)],
    )
    clean(out)
    assert out["v"][-1] == [
        [
            "/api/browse/import",
            {"sources": ["comet/Default"], "skip": ["chrome/Default"], "from": "browse"},
        ]
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_profile_rows_say_counts_an_unread_profile_and_a_profile_not_counted_yet(tmp_path, url):
    """Counts in tabular figures; an unread profile carries the half glyph and today's sentence; not counted yet says so; no browsers is one
    ink-soft row. The rows never carry a page."""
    out = page(
        tmp_path,
        url,
        setup(SCANNED, LOCKED, **{"/api/browse/scan": {"job": True}}),
        [
            ev(
                "[...document.querySelectorAll('#b-history .brow')].map((r) => [r.querySelector('.brow-ttl').textContent, (r.querySelector('.brow-val') || {}).textContent, r.querySelector('.brow-sub').textContent, r.querySelector('.brow-sub svg path') !== null])"
            ),
            ev(
                "getComputedStyle(document.querySelector('#b-history .brow-val')).fontVariantNumeric"
            ),
            press("#b-history", "Scan (counts only)"),
            wait(300),
            ev(POSTS),
        ],
    )
    clean(out)
    rows = out["v"][0]
    assert (
        rows[0][:2] == ["Chrome, Default", "1,204 visits"]
        and rows[0][2]
        == "From 2026-09-01 to 2026-12-09. The privacy filter would leave out 31 and keep 12 private."
    )
    assert rows[1][:2] == ["Comet, Default", "88 visits"]
    assert (
        rows[2][0] == "Firefox, x"
        and rows[2][1] is None
        and rows[2][2] == "Could not be read; close that browser and scan again."
        and rows[2][3] is True
    )
    assert "tabular-nums" in out["v"][1]
    assert out["v"][-1] == [["/api/browse/scan", {"from": "browse"}]]
    out = page(
        tmp_path,
        url,
        setup(view(), LOCKED),
        [ev("document.querySelector('#b-history').textContent")],
    )
    assert "Not counted yet: Scan reads the counts only." in out["v"][0]
    out = page(
        tmp_path,
        url,
        setup(NONE_FOUND, LOCKED),
        [
            ev("document.querySelector('#b-history').textContent"),
            ev("document.querySelector('#b-auto') === null"),
        ],
    )
    assert (
        "No browser history found on this computer (looked for Comet, Chrome, Edge, Brave and Firefox)."
        in out["v"][0]
        and out["v"][1] is True
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_hours_field_validates_and_empty_is_not_zero(tmp_path, url):
    """0 to 168 saves on change; empty and out of range post nothing and say so under the field (torn-edge glyph, aria-invalid,
    aria-describedby) and in a toast; 0 says automatic import is off."""
    init = setup(view(), LOCKED, **{"/api/browse/auto": {"ok": True}})
    err = "(() => { const i = document.querySelector('#b-auto'); const e = document.getElementById(i.getAttribute('aria-describedby') || 'none'); return [i.getAttribute('aria-invalid'), e && e.textContent, e && e.querySelector('svg.torn') !== null]; })()"
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(
                "[document.querySelector('#b-auto').value, document.querySelector('#b-auto').min, document.querySelector('#b-auto').max, document.querySelector('#b-auto').getBoundingClientRect().width < 120]"
            ),
            commit("#b-auto", ""),
            wt("(" + TOASTS + ").includes('Enter hours from 0 to 168; 0 turns it off.')"),
            ev(err),
            ev(POSTS),
            commit("#b-auto", "169"),
            wait(200),
            ev(POSTS + ".length"),
            commit("#b-auto", "12"),
            wait(300),
            ev(POSTS),
            ev(
                "[document.querySelector('#b-auto').getAttribute('aria-invalid'), document.querySelector('#b-auto-err')]"
            ),
            commit("#b-auto", "0"),
            wt("(" + TOASTS + ").includes('Saved: automatic import is off.')"),
            ev(POSTS),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0][:3] == ["6", "0", "168"] and v[0][3] is True
    assert v[1] == ["true", "Enter hours from 0 to 168; 0 turns it off.", True]
    assert v[2] == [] and v[3] == 0
    assert v[4] == [["/api/browse/auto", {"hours": 12}]] and v[5] == [None, None]
    assert v[6] == [["/api/browse/auto", {"hours": 12}], ["/api/browse/auto", {"hours": 0}]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_login_hint_shows_only_while_automatic_import_is_on_and_the_receiver_is_not_at_login(
    tmp_path, url
):
    hint = "New history comes in only while Keepfold runs. Start the receiver at login to keep it going in the background."
    out = page(
        tmp_path,
        url,
        setup(view(), LOCKED, **{"/api/browse/login": {"job": True}}),
        [
            ev(
                "document.querySelector('#b-history').textContent.includes("
                + json.dumps(hint)
                + ")"
            ),
            press("#b-history", "Start at login"),
            wait(300),
            ev(POSTS),
        ],
    )
    clean(out)
    assert out["v"][0] is True and out["v"][-1] == [["/api/browse/login", {"on": True}]]
    for v in (
        view(login={**LOGIN, "exists": True}),
        view(settings={**SETTINGS, "auto_import_hours": 0}),
    ):
        out = page(
            tmp_path,
            url,
            setup(v, LOCKED),
            [
                ev(
                    "document.querySelector('#b-history').textContent.includes('New history comes in only')"
                )
            ],
        )
        assert out["v"][0] is False


# ---- Receiver and Actions ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_receiver_and_actions_post_what_they_did_before(tmp_path, url):
    """Receiver: On/Off with the glyph word, Add or Remove, the command as a Pre. Actions: Process now, Run self-test, Open private folder in
    Obsidian (a toast when it is not installed)."""
    init = setup(
        view(),
        LOCKED,
        **{
            "/api/browse/login": {"job": True},
            "/api/browse/process": {"job": True},
            "/api/browse/selftest": {"job": True},
            "/api/open": {"ok": True, "obsidian": False},
        },
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(
                "[document.querySelector('#b-login .state').textContent, [...document.querySelectorAll('#b-login button')].map((b) => b.textContent), document.querySelector('#b-receiver pre').textContent]"
            ),
            press("#b-receiver", "Add"),
            wait(200),
            press("#b-actions", "Process now"),
            wait(200),
            press("#b-actions", "Run self-test"),
            wait(200),
            press("#b-actions", "Open private folder in Obsidian"),
            wt("(" + TOASTS + ").some((t) => t.startsWith('Obsidian is not installed'))"),
            ev(POSTS),
            ev("document.querySelector('#b-actions .board-note').textContent"),
        ],
    )
    clean(out)
    assert out["v"][0] == ["Off", ["Add"], "keepfold-receiver --background"]
    assert out["v"][-2] == [
        ["/api/browse/login", {"on": True}],
        ["/api/browse/process", {}],
        ["/api/browse/selftest", {}],
        ["/api/open", {"what": "private"}],
    ]
    assert out["v"][-1] == "processed 2026-12-10T08:00:00Z"
    out = page(
        tmp_path,
        url,
        setup(
            view(login={**LOGIN, "exists": True}), LOCKED, **{"/api/browse/login": {"job": True}}
        ),
        [
            ev("document.querySelector('#b-login .state').textContent"),
            press("#b-receiver", "Remove"),
            wait(300),
            ev(POSTS),
        ],
    )
    assert out["v"][0] == "On" and out["v"][-1] == [["/api/browse/login", {"on": False}]]


# ---- the every-control sweep (test_app_js.py :1826, the browse section) ----

SWEEP = {
    "Save: Privacy": (
        "/api/browse/settings",
        {
            "visible_to_claude": False,
            "private_mcp": False,
            "audience": AUDIENCE,
            "deny": "ads.example.net",
            "allow": "",
            "private": "",
        },
    ),
    "Save: Cloud model": (
        "/api/browse/cloud",
        {"cloud_processing": False, "provider": "", "model": "", "base_url": "", "api_key_env": ""},
    ),
    "Add": ("/api/browse/login", {"on": True}),
    "Process now": ("/api/browse/process", {}),
    "Run self-test": ("/api/browse/selftest", {}),
    "Open private folder in Obsidian": ("/api/open", {"what": "private"}),
    "Import new history now": (
        "/api/browse/import",
        {"sources": ["comet/Default"], "skip": ["chrome/Default"], "from": "browse"},
    ),
    "Import my past history": (
        "/api/browse/import",
        {"sources": ["comet/Default"], "skip": ["chrome/Default"], "from": "browse"},
    ),
    "Scan (counts only)": ("/api/browse/scan", {"from": "browse"}),
}
CLICK = "(() => { const b = [...document.querySelectorAll('#s-browse button')].find((x) => (x.getAttribute('aria-label') || x.textContent) === %s); b.click(); b.click(); return b.getAttribute('aria-busy'); })()"
BUSY = "[...document.querySelectorAll('#s-browse button[aria-busy=true]')].length"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_every_button_sends_once_shows_busy_and_a_failure_is_an_error_toast(tmp_path, url):
    """Every button on the page, clicked twice at once while the app holds the answer: it sends the expected request once, is busy
    (aria-busy, never disabled) only while it waits, and with the app refusing, says so in an error toast."""
    slow = (
        "() => new Promise((r) => setTimeout(() => r({job: true, ok: true, obsidian: true}), 250))"
    )
    routes = {p: slow for p, _ in SWEEP.values()}
    init = setup(view(), LOCKED, *[fnstub(p, s) for p, s in routes.items()])
    steps = []
    for label in SWEEP:
        steps += [
            ev(CLICK % json.dumps(label)),
            ev(
                "document.querySelector('#s-browse [aria-busy=true]') !== null && !document.querySelector('#s-browse [aria-busy=true]').disabled"
            ),
            wt(BUSY + " === 0", 4000),
            wait(150),
            ev(POSTS),
            run("window.__posts = []; 0"),
        ]
    out = page(tmp_path, url, init, steps)
    clean(out)
    for i, (label, (path, body)) in enumerate(SWEEP.items()):
        busy, not_disabled, posts = out["v"][i * 3 : i * 3 + 3]
        assert busy == "true" and not_disabled is True, label
        assert posts == [[path, body]], (label, posts)
    refuse = "{status: 400, json: {error: 'The app said no.'}}"
    init = setup(view(), LOCKED, *[fnstub(p, refuse) for p, _ in SWEEP.values()])
    steps = []
    for label in SWEEP:
        steps += [
            ev(CLICK % json.dumps(label)),
            wt("(" + TOASTS + ").includes('The app said no.')"),
            wt(BUSY + " === 0", 4000),
            wait(150),
        ]
    out = page(tmp_path, url, init, steps)
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_cloud_key_help_is_for_this_computers_platform_and_no_text_says_windows_only(
    tmp_path, url
):
    """(test_app_js.py::test_copy_hint_uses_cmd_on_mac): with navigator.userAgent stubbed, the help for setting the key variable names the
    Linux file (~/.profile), the Mac one, or the Windows command, and a computer it cannot name gets all three; with no receiver for this
    computer ({supported: false}) nothing says "Windows only"."""
    helps = "[...document.querySelectorAll('#b-cloud .bro-step')].map((s) => [s.querySelector('.bro-help').textContent, s.querySelector('pre').textContent])"

    def as_(
        agent, platform
    ):  # another computer from here on (CDP), then a redraw of the cloud board (typing in a field)
        return [
            {"op": "useragent", "ua": agent, "platform": platform, "skip": True},
            typ("#c-model", platform[:3]),
            ev(helps),
        ]

    out = page(
        tmp_path,
        url,
        setup(view(login={"supported": False}), LOCKED),
        [
            *as_(
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36",
                "Linux x86_64",
            ),
            *as_(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/130.0 Safari/537.36",
                "MacIntel",
            ),
            *as_(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36",
                "Win32",
            ),
            *as_("SomethingElse/1.0", "Other"),
            ev("document.getElementById('s-browse').innerText"),
        ],
    )
    clean(out)
    linux, mac, win, other, text = out["v"]
    assert linux == [
        ["Linux: add this line to ~/.profile, then log out and in.", 'export NAME="your-key"']
    ]
    assert mac == [
        ["macOS: add this line to ~/.zshrc, then open a new terminal.", 'export NAME="your-key"']
    ]
    assert win == [
        ["Windows: in PowerShell run this, then open a new terminal.", 'setx NAME "your-key"']
    ]
    assert [h[0].split(":")[0] for h in other] == [
        "Windows",
        "macOS",
        "Linux",
    ]  # unknown: all three
    assert "Windows only" not in text and "Windows-only" not in text


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_cloud_model_fields_show_their_example_placeholders(tmp_path, url):
    """(test_app.py::test_cloud_on_needs_provider_model_and_variable): the empty cloud fields hint at a model and a variable name."""
    out = page(
        tmp_path,
        url,
        setup(view(), LOCKED),
        [
            ev(
                "['#c-model', '#c-env'].map((s) => [document.querySelector(s).value, document.querySelector(s).placeholder])"
            )
        ],
    )
    clean(out)
    assert out["v"][0] == [["", "e.g. gpt-4o-mini"], ["", "e.g. OPENAI_API_KEY"]]


# ---- the disk stop, from an action button (test_app_js.py::test_installs_offer_admin_override_and_licenses) ----

DISK = "(o) => JSON.parse(o.body).override ? {job: true} : {disk: 'Only 1.1 GB is free on C:. This needs about 4 GB.'}"
DISK_DIALOG = "(() => { const d = [...document.querySelectorAll('.dialog')]; return [d.length, d.length && d[0].querySelector('.dialog-title').textContent, d.length && d[0].querySelector('.dialog-body').textContent, d.length && [...d[0].querySelectorAll('button')].map((b) => b.textContent)]; })()"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_start_refused_for_disk_space_asks_once_and_continue_anyway_posts_the_same_body_with_override_exactly_once(
    tmp_path, url
):
    """, an action button: the app answers {disk}: one confirm "Not enough free space" with the app's words; Cancel posts nothing more;
    Continue anyway re-posts the same path and body plus override: true, once."""
    init = setup(view(), LOCKED, fnstub("/api/browse/process", DISK))
    out = page(
        tmp_path,
        url,
        init,
        [
            press("#s-browse", "Process now"),
            wt("!!document.querySelector('.dialog')"),
            ev(DISK_DIALOG),
            ev(POSTS),
            click("#confirm-no"),
            wt("!document.querySelector('.dialog')"),
            wait(300),
            ev(POSTS),
            press("#s-browse", "Process now"),
            wt("!!document.querySelector('.dialog')"),
            click("#confirm-ok"),
            wt("window.__posts.length === 3"),
            wt("!document.querySelector('.dialog')"),
            wait(300),
            ev(POSTS),
        ],
    )
    clean(out)
    dialog, first, cancelled, last = out["v"]
    assert dialog == [
        1,
        "Not enough free space",
        "Only 1.1 GB is free on C:. This needs about 4 GB.",
        ["Cancel", "Continue anyway"],
    ]
    assert first == [["/api/browse/process", {}]]
    assert cancelled == first  # Cancel sends nothing
    assert last == [
        ["/api/browse/process", {}],
        ["/api/browse/process", {}],
        ["/api/browse/process", {"override": True}],
    ]  # once, the same path and body plus override


# ---- a start refused as busy shows the other job at once (test_app_js.py::test_a_job_the_page_did_not_start_shows_with_cancel) ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_start_refused_as_busy_shows_the_running_job_with_cancel_at_once(tmp_path, url):
    """The history import holds the one job slot by itself. A start answered 409 names that job in the toast, and the job line shows it
    with Cancel straight away: the page looks at /api/job because of the refusal, not at its next 15 s look."""
    running = {
        "job": {
            "name": "Importing new history",
            "section": "browse",
            "running": True,
            "cancellable": True,
            "line": "chrome/Default: 120 visits read",
            "seconds": 4,
            "error": None,
            "result": None,
            "progress": None,
        }
    }
    refuse = (
        "(o) => { window.__stub['/api/job'] = "
        + json.dumps(running)
        + "; return {status: 409, json: {error: 'Wait: Importing new history is still running.'}}; }"
    )
    line = "(() => { const l = document.querySelector('#jobline'); return [l.dataset.state, l.querySelector('#job-name').textContent, l.querySelector('#job-line').textContent, !l.querySelector('#job-cancel').hidden]; })()"
    init = setup(view(), LOCKED, fnstub("/api/browse/process", refuse))
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(line),
            press("#s-browse", "Process now"),
            wt(
                "document.querySelector('#jobline').dataset.state === 'running'", 3000
            ),  # well under the 15 s look
            ev(line),
            ev(TOASTS),
            ev(POSTS),
        ],
    )
    clean(out)
    before, shown, toasts, posts = out["v"]
    assert before[:2] == ["idle", "Nothing running."]
    assert shown == ["running", "Importing new history", "chrome/Default: 120 visits read", True]
    assert "Wait: Importing new history is still running." in toasts
    assert posts == [["/api/browse/process", {}]]


# ---- Chats kept private: locked, unlocked, paged ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_locked_chats_show_counts_by_category_and_unlock_shows_the_table(tmp_path, url):
    """Locked: one row with the counts and Unlock Private; no title. Unlocked (POST /api/home/unlock): a real table, columns Chat, App, Date, Category
    with th scope=col, titles as text that wraps (never markup, never cut). A refused unlock says so in a toast."""
    init = setup(
        view(),
        LOCKED,
        **{"/api/home/unlock": {"unlocked": False, "message": "Private items stay hidden."}},
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev("document.querySelector('#b-chats .srow').textContent"),
            ev("document.querySelectorAll('#b-chats table').length"),
            press("#b-chats", "Unlock Private"),
            wt("(" + TOASTS + ").includes('Private items stay hidden.')"),
            run(
                "window.__pages['0'] = "
                + json.dumps(OPEN1)
                + "; window.__stub['/api/home/unlock'] = {unlocked: true}; 0"
            ),
            press("#b-chats", "Unlock Private"),
            wt("!!document.querySelector('#b-chats table')"),
            ev(
                "[...document.querySelectorAll('#b-chats th')].map((h) => [h.textContent, h.getAttribute('scope')])"
            ),
            ev(
                "[...document.querySelectorAll('#b-chats tbody tr')].map((r) => [...r.children].map((c) => c.textContent))"
            ),
            ev("document.querySelectorAll('#b-chats img, #b-chats a').length"),
            ev("getComputedStyle(document.querySelector('#b-chats td')).textOverflow"),
            ev("[...document.querySelectorAll('#b-chats button')].map((b) => b.textContent)"),
            ev(POSTS),
        ],
    )
    clean(out)
    v = out["v"]
    assert (
        v[0]
        == "3 chats kept private (Health 1, Money and banking 1, Dating 1).Unlock Private to see their titles.Unlock Private"
        and v[1] == 0
    )
    assert v[2] == [["Chat", "col"], ["App", "col"], ["Date", "col"], ["Category", "col"]]
    assert v[3] == [
        ["Heaps and sorting", "Claude", "2026-11-02", "Health"],
        [CHAT2["title"], "ChatGPT", "2026-10-20", "Money and banking"],
    ]
    assert v[4] == 0 and v[5] != "ellipsis"
    assert v[6] == ["Show more"]
    assert [p[0] for p in v[7]] == ["/api/home/unlock", "/api/home/unlock"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_show_more_adds_the_next_page_moves_focus_to_its_first_title_and_announces_the_count(
    tmp_path, url
):
    """Show more asks GET /api/browse/private-chats?offset=N; after it loads focus is on the first new row's title cell (tabindex -1) and the
    new count is said in the live region; the button goes when everything is shown."""
    init = setup(view(), OPEN1, pages(o0=OPEN1, o2=OPEN2))
    out = page(
        tmp_path,
        url,
        init,
        [
            press("#b-chats", "Show more"),
            wt("document.querySelectorAll('#b-chats tbody tr').length === 3"),
            wait(200),
            ev(
                "(() => { const a = document.activeElement; return [a.tagName, a.getAttribute('tabindex'), a.textContent.slice(0, 18), a === document.querySelectorAll('#b-chats tbody tr')[2].children[0]]; })()"
            ),
            ev(SAID),
            ev("[...document.querySelectorAll('#b-chats button')].map((b) => b.textContent)"),
            ev(URLS + ".filter((u) => u.includes('private-chats'))"),
        ],
    )
    clean(out)
    focus, said, buttons, urls = out["v"][-4:]
    assert focus == ["TD", "-1", "A very long chat t", True]
    assert "3 of 3 chats shown." in said and buttons == []
    assert urls == [
        "GET /api/browse/private-chats?offset=0",
        "GET /api/browse/private-chats?offset=2",
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_private_chats_and_a_failing_list_each_say_so(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(view(), NO_CHATS),
        [ev("document.querySelector('#b-chats').textContent")],
    )
    clean(out)
    assert "No imported chat was made private." in out["v"][0]
    out = page(
        tmp_path, url, setup(view(), "fail"), [ev("document.querySelector('#b-chats').textContent")]
    )
    assert "The chat list could not be read." in out["v"][0]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_chat_table_stacks_under_720_px_and_keeps_its_table_roles(tmp_path, url):
    """Under 720 px each chat is a row: the title as a line, then 'App, Date, Category' as a sub line; the header stays for assistive tech."""
    init = setup(view(), OPEN1)
    geo = "(() => { const r = document.querySelector('#b-chats tbody tr'); const t = document.querySelector('#b-chats table'); const c = [...r.children]; return [getComputedStyle(r).display, c.map((x) => Math.round(x.getBoundingClientRect().top)), t.getAttribute('role'), r.getAttribute('role'), document.querySelector('#b-chats thead').getBoundingClientRect().height, document.documentElement.scrollWidth > document.documentElement.clientWidth, getComputedStyle(c[0]).fontWeight]; })()"
    out = page(
        tmp_path,
        url,
        init,
        [
            {"op": "viewport", "w": 1280, "h": 900},
            wait(300),
            ev(geo),
            {"op": "viewport", "w": 700, "h": 900},
            wait(300),
            ev(geo),
            {"op": "viewport", "w": 320, "h": 900},
            wait(300),
            ev(geo),
        ],
    )
    clean(out)
    wide, mid, narrow = out["v"][-3:]
    assert wide[0] == "table-row" and len(set(wide[1])) == 1
    for g in (mid, narrow):
        assert (
            g[0] == "block" and g[1][1] > g[1][0] and g[1][1] == g[1][2] == g[1][3]
        )  # the title above the one sub line
        assert (
            g[2] == "table" and g[3] == "row" and g[4] <= 1 and g[5] is False and int(g[6]) >= 500
        )


# ---- PRIVACY: the no-titles test ----

TITLES = [
    "ZQX-TITLE secret page title",
    "https://private.example/secret?q=ZQX-SEARCH",
    "ZQX-SEARCH how to hide from my parents",
]
HOT = {
    "title": TITLES[0],
    "titles": TITLES,
    "url": TITLES[1],
    "urls": [TITLES[1]],
    "search": TITLES[2],
    "searches": [TITLES[2]],
    "site": "private.example",
    "top_sites": [{"site": "private.example", "title": TITLES[0]}],
    "pages": [{"title": TITLES[0], "url": TITLES[1]}],
}
PRIVATE_CHAT = {
    "title": "ZQX-TITLE a chat kept private",
    "app": "Claude",
    "date": "2026-11-02",
    "category": "health",
    **{k: v for k, v in HOT.items() if k != "title"},
}
HOT_VIEW = {
    **view(),
    **HOT,
    "settings": {**SETTINGS, **HOT},
    "history": {
        **HISTORY,
        **HOT,
        "sources": [
            {
                **CHROME,
                **HOT,
                "visits": 9,
                "first": "2026-09-01",
                "last": "2026-12-09",
                "dropped": 1,
                "private": 2,
            },
            {**COMET, **HOT},
        ],
    },
    "cloud": {**CLOUD, **HOT, "runs": [{**RUN, **HOT}]},
    "login": {**LOGIN, **HOT},
}
MARKS = ["ZQX", "private.example"]
LEAKS = """((marks) => {
  const bad = (s) => typeof s === 'string' && marks.some((m) => s.includes(m));
  const hits = [];
  for (const e of document.querySelectorAll('*')) {
    for (const a of e.attributes) if (bad(a.value) || bad(a.name)) hits.push(['attribute', e.tagName, a.name]);
    if (typeof e.value === 'string' && bad(e.value)) hits.push(['value', e.tagName, e.id]);
  }
  if (bad(document.title)) hits.push(['document.title']);
  const body = document.body.cloneNode(true);
  for (const c of body.querySelectorAll('#b-chats td[data-label=Chat]')) c.remove();  // the one exception: chat titles, while unlocked
  if (bad(body.textContent)) hits.push(['text']);
  for (const s of window.__said) if (bad(s)) hits.push(['live region']);
  for (const s of window.__console) if (bad(s)) hits.push(['console']);
  for (const t of [...document.querySelectorAll('.toast')]) if (bad(t.textContent)) hits.push(['toast']);
  return hits;
})(__MARKS__)""".replace("__MARKS__", json.dumps(MARKS))


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_title_url_or_search_reaches_the_page_locked_or_unlocked_except_chat_titles_while_unlocked(
    tmp_path, url
):
    """The page is drawn from an answer full of titles, addresses and searches (extra fields on the answer, the settings, the profiles,
    the cloud runs, the login and every chat row). While locked, nothing of them is in the DOM text, any attribute, any field value, a toast, a
    live region, the title or the console, even when the server also sent rows with its locked answer. Unlocked, only the chat title cells show a
    title; everything else stays clean. A job, a save and a refused unlock add none."""
    locked_with_rows = {**LOCKED, "rows": [PRIVATE_CHAT, PRIVATE_CHAT], **HOT}
    unlocked = {
        **NO_CHATS,
        "total": 2,
        "rows": [PRIVATE_CHAT, {**PRIVATE_CHAT, "title": "ZQX-TITLE second chat"}],
        "by_category": {"health": 2},
        **HOT,
    }
    init = setup(
        HOT_VIEW,
        locked_with_rows,
        **{
            "/api/home/unlock": {"unlocked": False, "message": "Private items stay hidden.", **HOT},
            "/api/browse/settings": {"ok": True, **HOT},
            "/api/browse/process": {"job": True, **HOT},
        },
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(LEAKS),
            ev("document.querySelectorAll('#b-chats td').length"),
            press("#b-chats", "Unlock Private"),
            wt("(" + TOASTS + ").includes('Private items stay hidden.')"),
            ev(LEAKS),
            press("#b-privacy", "Save"),
            wt("(" + TOASTS + ").includes('Saved.')"),
            press("#b-actions", "Process now"),
            wait(300),
            ev(LEAKS),
            run(
                "window.__pages['0'] = "
                + json.dumps(unlocked)
                + "; window.__stub['/api/home/unlock'] = {unlocked: true}; 0"
            ),
            press("#b-chats", "Unlock Private"),
            wt("!!document.querySelector('#b-chats table')"),
            wait(200),
            ev(LEAKS),
            ev(
                "[...document.querySelectorAll('#b-chats td[data-label=Chat]')].map((c) => c.textContent)"
            ),
            ev(
                "[...document.querySelectorAll('#b-chats td')].map((c) => c.textContent).filter((t) => t.includes('ZQX')).length"
            ),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] == [] and v[1] == 0, v[0]  # locked, with rows in the answer: none drawn
    assert v[2] == [] and v[3] == [], (v[2], v[3])  # a refused unlock, a save, a job
    assert v[4] == [], v[4]  # unlocked: only the title cells carry a title
    assert v[5] == ["ZQX-TITLE a chat kept private", "ZQX-TITLE second chat"] and v[6] == 2


# ---- states through the accessibility harness (light, dark, forced colours, 320 px, 200 % zoom) ----

STATES = {
    "everything": (FULL, LOCKED),
    "scanned": (SCANNED, OPEN1),
    "no-browsers": (NONE_FOUND, NO_CHATS),
    "unlocked-chats": (view(), OPEN1),
    "empty": (
        view(
            history={"available": True, "imported": None, "scanned": False, "sources": []},
            login={"supported": False},
        ),
        NO_CHATS,
    ),
    "unavailable": (UNAVAILABLE, LOCKED),
    "receiver-on": (view(login={**LOGIN, "exists": True}), LOCKED),
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(STATES))
def test_every_browsing_state_passes_the_accessibility_harness(tmp_path, url, state):
    v, chats = STATES[state]
    report = check_a11y(url + "#browse", tmp_path, ready_js=READY_B, init=setup(v, chats))
    assert report["problems"] == [], report["problems"]


AXE_RUN = "axe.run(document, {resultTypes: ['violations']}).then((x) => x.violations.filter((v) => ['serious', 'critical'].includes(v.impact)).map((v) => v.id + ' ' + v.nodes.map((n) => n.target.join(' ')).join(';')))"
# axe reads the colours on screen: after the scheme flips, the 100 to 160 ms colour transitions of buttons and chips (and an open list's own
# animation) must have ended, or it reads a colour half way between the two schemes. Two frames first, so the flip's transitions have started
SETTLED_FRAMES = ev("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))") | {
    "skip": True
}
SETTLED = wt(
    "document.getAnimations().every((a) => a.playState !== 'running' || !isFinite(a.effect.getComputedTiming().endTime))"
)
DARK = {
    "op": "media",
    "features": [
        {"name": "prefers-color-scheme", "value": "dark"},
        {"name": "prefers-reduced-motion", "value": "no-preference"},
    ],
}
LIGHT = {
    "op": "media",
    "features": [
        {"name": "prefers-color-scheme", "value": "light"},
        {"name": "prefers-reduced-motion", "value": "no-preference"},
    ],
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_open_states_pass_axe_in_light_and_dark(tmp_path, url):
    """A select's list, the hours error, the unlocked table after Show more, a toast."""
    init = setup(FULL, LOCKED, pages(o2=OPEN2), **{"/api/home/unlock": {"unlocked": True}})
    steps = [ev(AXE.read_text(encoding="utf-8")) | {"skip": True}]
    for _name, open_steps, close_steps in [
        (
            "select list",
            [
                click("#b-aud-adult"),
                wt("!!document.querySelector('.select-popup[data-open] .select-item')"),
                wait(300),
            ],
            [key("Escape", "Escape", 27), wait(300)],
        ),
        (
            "hours error",
            [commit("#b-auto", "999"), wt("!!document.querySelector('#b-auto-err')"), wait(200)],
            [],
        ),
        (
            "unlocked table",
            [
                run("window.__pages['0'] = " + json.dumps(OPEN1) + "; 0"),
                press("#b-chats", "Unlock Private"),
                wt("!!document.querySelector('#b-chats table')"),
                wait(300),
            ],
            [],
        ),
        (
            "more rows",
            [
                press("#b-chats", "Show more"),
                wt("document.querySelectorAll('#b-chats tbody tr').length === 3"),
                wait(300),
            ],
            [],
        ),
    ]:
        for scheme, mode in (("light", LIGHT), ("dark", DARK)):
            if scheme == "light":
                steps += open_steps
            steps += [mode, wait(150), SETTLED_FRAMES, SETTLED, ev(AXE_RUN)]
        steps += [LIGHT] + close_steps
    out = page(tmp_path, url, init, steps)
    clean(out)
    found = [v for v in out["v"] if isinstance(v, list)]
    assert len(found) == 8 and not any(found), [v for v in found if v]


# ---- motion: under reduced motion nothing animates after any action ----

ANIMS = "document.getAnimations().map((a) => a.animationName || a.transitionProperty || a.constructor.name)"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_under_reduced_motion_no_animation_runs_after_any_action(tmp_path, url):
    init = setup(
        FULL,
        LOCKED,
        pages(o2=OPEN2),
        **{
            "/api/browse/settings": {"ok": True},
            "/api/home/unlock": {"unlocked": True},
            "/api/browse/process": {"job": True},
            "/api/browse/auto": {"ok": True},
        },
    )
    none = ev(ANIMS)
    out = page(
        tmp_path,
        url,
        init,
        [
            click("#b-vis [role=checkbox]"),
            wait(400),
            none,
            click("#b-aud-health"),
            wt("!!document.querySelector('.select-popup[data-open] .select-item')"),
            wait(300),
            none,
            key("Escape", "Escape", 27),
            wait(300),
            none,
            typ("#b-deny", "x.example.net"),
            click("#b-privacy [aria-label='Save: Privacy']"),
            wt("(" + TOASTS + ").includes('Saved.')"),
            wait(400),
            none,
            run("window.__pages['0'] = " + json.dumps(OPEN1) + "; 0"),
            press("#b-chats", "Unlock Private"),
            wt("document.querySelectorAll('#b-chats tbody tr').length === 2"),
            wait(400),
            none,
            press("#b-chats", "Show more"),
            wt("document.querySelectorAll('#b-chats tbody tr').length === 3"),
            wait(400),
            none,
            commit("#b-auto", "999"),
            wait(400),
            none,
            commit("#b-auto", "5"),
            wait(900),
            none,
            press("#b-actions", "Process now"),
            wait(500),
            none,
        ],
        reduced=True,
    )
    clean(out)
    lists = [x for x in out["v"] if isinstance(x, list)]
    assert lists and all(x == [] for x in lists), lists


# ---- the source: text only, one fetch path, shared kit ----


def test_the_browse_sources_have_no_html_sinks_no_second_fetch_and_no_middle_dots():
    files = (SRC / "screens" / "browse.tsx", SRC / "HistoryRows.tsx", SRC / "browse.css")
    for f in files:
        t = f.read_text(encoding="utf-8")
        for bad in (
            "innerHTML",
            "dangerouslySetInnerHTML",
            "eval(",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "<style",
            'style="',
            "transition: none",
            "console.",
            "localStorage",
            "sessionStorage",
        ):
            assert bad not in t, (f.name, bad)
        for ch in ("·", "→", "↻", "•"):
            assert ch not in t, (f.name, repr(ch))
    t = (SRC / "screens" / "browse.tsx").read_text(encoding="utf-8")
    assert (
        "fetch(" not in t
        and len(re.findall(r"\bapi[<(]", t)) == 1
        and "/api/browse/private-chats?offset=" in t
    )  # the paged chat list is the one read besides the lifecycle
    assert (
        "post(" in t
        and "loadSection('browse')" in t
        and "<SettingsRow" in t
        and "Hide ID numbers" not in t
    )
    assert (
        "toast(" not in t.replace("toast.ok(", "").replace("toast.error(", "") or "toast(m)" in t
    )  # the shell's toast only
    assert re.search(
        r"^import .*Pick.* from './llm';$", t, re.MULTILINE
    )  # the one Select the Local model screen already has, not a second
    css = re.sub(
        r"/\*.*?\*/", "", (SRC / "browse.css").read_text(encoding="utf-8"), flags=re.DOTALL
    )
    assert (
        "#" not in css and "!important" not in css and "ellipsis" not in css
    )  # tokens only; titles wrap
    assert "'/api/browse/private-chats" in t and "browse:" in (SRC / "screens.ts").read_text(
        encoding="utf-8"
    )


# ---- screenshots: KEEPFOLD_SHOTS=<folder> (default D:/tmp/pt/w3dbro-shots), light, dark and forced colours at 1440 and 320 px ----

SHOT_STATES = {
    "everything": (FULL, LOCKED, []),
    "scanned-unlocked": (SCANNED, OPEN1, []),
    "no-browsers": (NONE_FOUND, NO_CHATS, []),
    "unavailable": (UNAVAILABLE, LOCKED, []),
    "hours-error": (
        view(),
        LOCKED,
        [commit("#b-auto", "999"), wt("!!document.querySelector('#b-auto-err')")],
    ),
}


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(SHOT_STATES))
def test_screenshots_of_the_browsing_states(tmp_path, url, state):
    SHOTS.mkdir(parents=True, exist_ok=True)
    v, chats, pre = SHOT_STATES[state]
    steps = list(pre)
    for scheme, features in (
        ("light", [{"name": "prefers-color-scheme", "value": "light"}]),
        ("dark", [{"name": "prefers-color-scheme", "value": "dark"}]),
        (
            "forced",
            [
                {"name": "prefers-color-scheme", "value": "light"},
                {"name": "forced-colors", "value": "active"},
            ],
        ),
    ):
        for w, h in ((1440, 3600), (320, 9000)):
            steps += [
                {"op": "media", "features": features},
                {"op": "viewport", "w": w, "h": h},
                wait(500),
                {"op": "shot", "path": str(SHOTS / f"browse-{state}-{scheme}-{w}.png")},
            ]
    out = page(tmp_path, url, setup(v, chats), steps)
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_toast_close_button_is_never_tabbable_inside_an_aria_hidden_subtree(tmp_path, url):
    """Base UI marks a toast's Close aria-hidden while the stack is not expanded, yet it stays tabbable: axe aria-hidden-focus, and a
    screen reader tabs to a button it cannot hear. One toast at a time, so Close stays exposed, with a modal list open or not."""
    init = setup(
        FULL,
        LOCKED,
        fnstub("/api/browse/settings", "{status: 400, json: {error: 'domain list is too long'}}"),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            typ("#b-deny", "edited.example.net"),
            click("#b-privacy [aria-label='Save: Privacy']"),
            wt("(" + TOASTS + ").includes('domain list is too long')"),
            wait(300),
            ev("document.querySelector('.toast-x').closest('[aria-hidden=true]') === null"),
            click("#b-aud-adult"),
            wt("!!document.querySelector('.select-popup[data-open] .select-item')"),
            wait(300),
            ev("document.querySelector('.toast-x').closest('[aria-hidden=true]') === null"),
        ],
    )
    clean(out)
    assert out["v"][-2:] == [True, True], out["v"]
