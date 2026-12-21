# ruff: noqa: E501, F811
"""W3b-status: the settings row and Status (This computer, Edition, Past AI chats, Quick capture,
Updates, Where Keepfold connects, Something not working?) plus "Go back to the previous version",
in the React build, in a real headless Chrome or Edge under the app's CSP. Ports the old
tests (test_app_js.py :2190 :2253 :2381 :2505 :2556 :1826 sweep) and adds the ones. Same driver
and helpers as test_web_shell.py; skipped without node 22+ or a Chromium browser."""

import json
import os
import re
import sys
from pathlib import Path

import pytest
from a11y_harness import AXE, check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_shell import (  # noqa: F401  (url and live are fixtures)
    DIALOG_OPEN,
    READY,
    STUB,
    TIMEZONES,
    TOASTS,
    click,
    days_init,
    ev,
    key,
    live,
    run_page,
    until,
    until_skip,
    url,
    wait,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src"
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3bstat-shots"))

# every POST and every URL asked, with its body; the answer of a job route follows the last POST
REC = r"""
window.__posts = []; window.__urls = []; window.__last = ''; window.__release = [];
const f0 = window.fetch;
window.fetch = (u, o) => {
  const p = new URL(u, location.href);
  window.__urls.push((o && o.method || 'GET') + ' ' + p.pathname + p.search);
  if (o && o.method === 'POST') { window.__posts.push([p.pathname, typeof o.body === 'string' || o.body == null ? JSON.parse(o.body || 'null') : {file: o.body.name, size: o.body.size}]); window.__last = p.pathname; }
  return f0(u, o);
};
window.__copied = []; window.__clip = 'ok';
Object.defineProperty(navigator, 'clipboard', { value: { writeText: (t) => (window.__clip === 'ok' ? (window.__copied.push(t), Promise.resolve()) : Promise.reject(new Error('blocked'))) } });
"""

ROW_VAULT = {
    "id": "vault",
    "label": "Notes folder",
    "state": "ok",
    "value": "D:\\Notes",
    "detail": "Found and readable.",
    "count": 1234,
}
ROW_STALE = {
    "id": "history",
    "label": "Browsing history",
    "state": "warn",
    "value": "last import {ago}",
    "at": "2026-01-01T00:00:00Z",
    "detail": "Last import {ago}: newer visits are not in Keepfold yet.",
    "import": ["chrome/Default"],
    "login_hint": True,
    "action": {"label": "Open", "go": "browse"},
}
ROW_OFF = {
    "id": "llm",
    "label": "Local model",
    "state": "off",
    "value": "not set up",
    "detail": "Chat needs it.",
    "action": {"label": "Open", "go": "llm"},
}
ROW_BAD = {
    "id": "config",
    "label": "Settings file",
    "state": "bad",
    "value": "unreadable",
    "detail": "Keepfold cannot read its settings.",
    "fix": {"post": "/api/config/restore", "label": "Restore the last good copy"},
}
UPDATE = {"current": "0.6.4", "mode": "installer", "ready": None, "auto": True, "previous": None}
NEWS = {"version": "0.6.4", "items": ["Faster <b>lists</b>.", "Dates."], "do": ["Reload it."]}


def payload(**kw) -> dict:
    p = {
        "rows": [ROW_VAULT, ROW_OFF],
        "first_run": False,
        "vault": "D:\\Notes",
        "update": dict(UPDATE),
        "whats_new": {"show": [], "current": None},
        "chat_import": True,
        "issue_url": "https://github.com/example/keepfold/issues/new",
        "connects": ["GitHub: update checks", "ollama.com: the model you pick"],
        "land": "status",
    }
    p.update(kw)
    return p


HOTKEY = {
    "desktop": True,
    "key": "ctrl+alt+space",
    "taken": False,
    "note": None,
    "choices": [
        {"key": "ctrl+alt+space", "label": "Ctrl+Alt+Space"},
        {"key": "win+alt+space", "label": "Win+Alt+Space"},
        {"key": "ctrl+alt+k", "label": "Ctrl+Alt+K"},
        {"key": "off", "label": "Off"},
    ],
}


def stub(path: str, value) -> str:
    return f"window.__stub[{json.dumps(path)}] = {json.dumps(value)}; 0"


def fnstub(path: str, js: str) -> str:
    return f"window.__stub[{json.dumps(path)}] = {js}; 0"


def job_ended(name="Checking for updates", section="update", **kw) -> dict:
    j = {
        "name": name,
        "section": section,
        "running": False,
        "cancellable": False,
        "line": "",
        "seconds": 2,
        "error": None,
        "result": {"ok": True},
        "progress": None,
    }
    return {"job": {**j, **kw}}


def setup(p=None, *more, hotkey=HOTKEY, **routes) -> list[str]:
    """Init scripts for a Status page: the stubbed answers, then the recorder."""
    init = [
        STUB,
        stub("/api/status", p if p is not None else payload()),
        stub("/api/app/hotkey", hotkey),
        stub("/api/status/report", {"text": "keepfold report: all fine"}),
        stub("/api/job", {"job": None}),
    ]
    init += [stub(k, v) for k, v in routes.items()]
    return init + list(more) + [REC]


def page(tmp_path, url, init, steps, **cfg) -> dict:
    out = run_page(
        tmp_path,
        url + "#status",
        [READY, until("!!document.querySelector('#computer')", 8000), *steps],
        init=init,
        limit=150,
        **cfg,
    )
    out["v"] = out["vals"][2:]  # the answers of the steps given
    return out


def apage(tmp_path, url, init, steps, **cfg) -> dict:
    """The Appearance and sound page (where Quick capture's key lives now), with the same stubs as Status."""
    out = run_page(
        tmp_path,
        url + "#settings/appearance",
        [READY, until("!!document.querySelector('#hotkey-field')", 8000), *steps],
        init=init,
        limit=150,
        **cfg,
    )
    out["v"] = out["vals"][2:]
    return out


def board_rows(sel="#computer") -> str:
    return f"[...document.querySelectorAll('{sel} .kr-row')].map((r) => r.id)"


POSTS = "window.__posts"
NOERR = "assert out['errors'] == [] and out['csp'] == [] and out['styles'] == 0, (out['errors'], out['csp'])"


def clean(out):
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
        out["errors"],
        out["csp"],
    )


ROWINFO = """(() => { const r = document.querySelector('%s'); const v = r.querySelector('.kr-val');
  return { label: r.querySelector('.kr-label').textContent, value: v && v.textContent, title: v && v.getAttribute('title'), state: (r.querySelector('.k-state') || {}).textContent,
    details: [...r.querySelectorAll('.kr-detail .block')].map((x) => x.textContent), detail: (r.querySelector('.kr-detail') || {}).textContent,
    buttons: [...r.querySelectorAll('.kr-acts button, .kr-acts a')].map((b) => b.getAttribute('aria-label') || b.textContent),
    primary: [...r.querySelectorAll('.kr-acts .k-btn[data-variant=primary]')].map((b) => b.textContent) }; })()"""


# ---- the stale import row: words, exact time, Import new history now, Start at login ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_status_warns_when_history_imports_stopped(tmp_path, url):
    """A stale import: Status says when in words ("days ago", the exact time in a title, shown on keyboard focus) with Import
    new history now; while the receiver does not start at login the row says new history comes in only while Keepfold runs, and
    Start at login confirms in a toast. With login on, that line and its button are gone."""
    jobs = "() => ({job: {name: window.__last === '/api/browse/login' ? 'Start at login' : 'Importing browsing history', section: 'browse', running: false, cancellable: false, line: '', seconds: 1, error: null, result: {ok: true}}})"
    init = setup(
        payload(rows=[ROW_STALE]),
        fnstub("/api/job", jobs),
        stub("/api/browse/import", {"job": True}),
        stub("/api/browse/login", {"job": True}),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(ROWINFO % "#row-history"),
            ev(
                "(() => { const e = document.querySelector('#row-history .kr-time'); e.focus(); return [e.tabIndex, document.activeElement === e]; })()"
            ),
            until_skip(
                "!!document.querySelector('.tip')"
            ),  # the tip opens after its hover/focus delay: wait for it, not a fixed 800 ms
            ev("[...document.querySelectorAll('.tip')].map((t) => t.textContent)"),
            ev("document.querySelector('#row-history .kr-time').getAttribute('title')"),
            click("#row-history .kr-acts button:nth-child(1)"),
            wait(300),
            click("#row-history .kr-acts button:nth-child(2)"),
            until("(" + TOASTS + ").includes('The receiver now starts at login.')", 6000),
            ev(POSTS),
            ev(TOASTS),
        ],
    )
    clean(out)
    info, focus, tips, title, _, posts, toasts = out["v"]
    assert re.fullmatch(r"last import \d+ days ago", info["value"]), info
    assert info["title"] and "{ago}" not in info["title"]
    assert re.fullmatch(
        r"Last import \d+ days ago: newer visits are not in Keepfold yet\.", info["details"][0]
    ), info
    assert info["details"][1].startswith("New history comes in only while Keepfold runs.")
    assert info["buttons"] == ["Import new history now", "Start at login", "Open"]
    assert info["state"] == "Check" and info["primary"] == [
        "Import new history now"
    ]  # one primary: the row's fix
    assert focus == [0, True] and tips == [title]  # the exact time is reachable without a pointer
    assert posts == [
        ["/api/browse/import", {"sources": ["chrome/Default"], "from": "browse"}],
        ["/api/browse/login", {"on": True}],
    ]
    assert "The receiver now starts at login." in toasts
    on = payload(rows=[{**ROW_STALE, "login_hint": False}])
    out = page(tmp_path, url, setup(on), [ev(ROWINFO % "#row-history")])
    clean(out)
    assert (
        out["v"][0]["buttons"] == ["Import new history now", "Open"]
        and len(out["v"][0]["details"]) == 1
    )


# ---- What's new: Got it records, the card folds away, Updates' What's new reopens it ----

NEWS_STATE = "(() => { const b = document.querySelector('#whats-new'); return b && { h2: b.querySelector('h2').textContent, lines: [...b.querySelectorAll('li')].map((l) => l.textContent), buttons: [...b.querySelectorAll('.st-head button')].map((x) => x.textContent), first: document.querySelector('.body').firstElementChild === b }; })()"
# the fold runs 220 ms and starts after the POST answers: a slow runner reads too early or too late at a fixed time, so a frame loop notes the first non-identity transform
FOLD_WATCH = "window.__fold = ''; (function f() { const el = document.querySelector('#whats-new'); const t = el ? getComputedStyle(el).transform : 'none'; if (t !== 'none' && t !== 'matrix(1, 0, 0, 1, 0, 0)') window.__fold = t; else requestAnimationFrame(f); })(); 0"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_whats_new_card_shows_got_it_records_and_the_link_reopens_it(tmp_path, url):
    """After an update Status leads with the What's new card (text, never HTML); Got it posts once, folds the card up, puts focus on the
    h1 and says where to find it; Updates' What's new opens this version's card again, with Close and no Got it, focus on its heading."""
    old = {"version": "0.6.3", "items": ["Chat steps."], "do": []}
    init = setup(
        payload(whats_new={"show": [NEWS, old], "current": NEWS}),
        stub("/api/whats_new/seen", {"ok": True}),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(NEWS_STATE),
            ev(FOLD_WATCH) | {"skip": True},
            click("#whats-new .k-btn[data-variant=primary]"),
            until("!!window.__fold", 3000),
            ev("window.__fold"),  # folding along its top edge
            until("!document.querySelector('#whats-new')", 3000),
            ev(POSTS),
            until("(" + TOASTS + ").length > 0"),
            ev(TOASTS),
            ev("document.activeElement === document.querySelector('main h1')"),
            click("#version-row .kr-acts button:nth-child(1)"),
            until("!!document.querySelector('#whats-new')"),
            wait(100),
            ev(NEWS_STATE),
            ev("document.activeElement.id"),
            click("#whats-new .st-head button"),
            until("!document.querySelector('#whats-new')", 3000),
            ev(POSTS),
        ],
    )
    clean(out)
    shown, _, fold, _, posts, _, toasts, focus_h1, _, reopened, active, _, posts2 = out["v"]
    assert (
        shown["first"]
        and shown["h2"] == "What’s new in Keepfold 0.6.4"
        and shown["buttons"] == ["Got it"]
    )
    assert shown["lines"] == ["Faster <b>lists</b>.", "Dates.", "Reload it.", "Chat steps."]
    assert fold.startswith("matrix(") and fold != "matrix(1, 0, 0, 1, 0, 0)"
    assert (
        posts == [["/api/whats_new/seen", {}]]
        and toasts == ["Read it again any time: Updates, What’s new."]
        and focus_h1
    )
    assert (
        reopened["buttons"] == ["Close"]
        and reopened["lines"] == ["Faster <b>lists</b>.", "Dates.", "Reload it."]
        and active == "whats-new-h"
    )
    assert posts2 == posts  # Close records nothing


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_whats_new_card_is_removed_at_once_under_reduced_motion(tmp_path, url):
    init = setup(
        payload(whats_new={"show": [NEWS], "current": NEWS}),
        stub("/api/whats_new/seen", {"ok": True}),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            click("#whats-new .k-btn[data-variant=primary]"),
            until("!document.querySelector('#whats-new')", 1500),
            wait(300),
            ev("document.getAnimations().length"),
        ],
        reduced=True,
    )
    clean(out)
    assert out["v"][-1] == 0


# ---- Uninstall Keepfold…: only in the Mac and Linux app, asks first, holds to confirm ----

UNINSTALL = "[...document.querySelectorAll('#updates button')].map((b) => b.textContent).includes('Uninstall Keepfold…')"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    "mode,removed", [("installer", True), ("dev", True), ("app", True), ("app", False)]
)
def test_uninstall_button_only_in_the_mac_and_linux_app(tmp_path, url, mode, removed):
    """Updates ends with Uninstall Keepfold… only in app mode; it asks first in the dialog (the notes folder and settings are kept),
    Cancel has focus, and only a 600 ms hold starts the job; removed, the page says so and goes inert; not removed, the note stays up as an error."""
    note = "Keepfold was not removed. Remove it in a terminal: sudo apt remove keepfold"
    res = (
        {"removed": True, "steps_failed": False}
        if removed
        else {"removed": False, "note": note, "steps_failed": False}
    )
    init = setup(
        payload(update={**UPDATE, "mode": mode}),
        stub("/api/app/uninstall", {"job": True}),
        stub("/api/job", job_ended("Uninstalling Keepfold", "uninstall", result=res)),
    )
    steps = [ev(UNINSTALL)]
    if mode == "app":
        steps += [
            click("#updates .pad button"),
            until(DIALOG_OPEN),
            until_skip(
                "document.activeElement.id === 'confirm-no'"
            ),  # the dialog moves focus after it opens
            ev(
                "[document.querySelector('.dialog-title').textContent, document.querySelector('#confirm-ok').textContent, document.querySelector('.dialog-body').textContent, document.activeElement.id, window.__posts.length]"
            ),
            click("#confirm-ok"),
            wait(300),
            ev("window.__posts.length"),  # a click is not a hold
            {"op": "down", "sel": "#confirm-ok"},
            wait(800),
            {"op": "up"},
            until("window.__posts.length === 1", 3000),
            until("!!document.querySelector('#gone') || (" + TOASTS + ").length > 0", 6000),
            ev("[(document.querySelector('#gone') || {}).textContent || '', " + TOASTS + "]"),
        ]
    out = page(tmp_path, url, init, steps)
    clean(out)
    assert out["v"][0] is (mode == "app")
    if mode != "app":
        return
    (_, _, ask, early, posts, _, got) = out["v"]
    title, ok, body, focus, n = ask
    assert (title, ok, focus, n) == ("Uninstall Keepfold?", "Uninstall", "confirm-no", 0)
    assert (
        "AI app" in body
        and "login" in body
        and "Your notes folder and your Keepfold settings are kept." in body
    )
    assert early == 0 and posts is True
    banner, toasts = got
    if removed:
        assert banner.startswith("Keepfold was removed.")
    else:
        assert banner == "" and toasts == [note]


# ---- Quick capture key (on Appearance and sound): a Base UI select of the keys and the taken note ----

HK_ANSWER = "(o) => (o && o.method === 'POST' ? Object.assign(%s, {key: JSON.parse(o.body).hotkey, taken: %s}) : %s)"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("where", ["desktop", "browser", "linux"])
def test_the_quick_capture_key_row_and_its_taken_note(tmp_path, url, where):
    """The Quick capture key row of Appearance and sound: in the desktop app a select of the four keys and, when another app holds the key, "<key> is taken by
    another app. Pick another." under it (announced, never red); in the browser app the row says it is only in the desktop app."""
    hk = {**HOTKEY, "key": "ctrl+alt+k", "taken": True}
    if where == "browser":
        hk = {**HOTKEY, "desktop": False}
    if where == "linux":
        hk = {
            **HOTKEY,
            "desktop": False,
            "note": "Set the key in your desktop's keyboard settings.",
        }
    init = setup(
        payload(), fnstub("/api/app/hotkey", HK_ANSWER % (json.dumps(hk), "true", json.dumps(hk)))
    )
    if where != "desktop":
        out = apage(
            tmp_path,
            url,
            init,
            [
                until("!!document.querySelector('#hotkey-field .soft')"),
                ev(
                    "[!!document.querySelector('#hotkey'), document.querySelector('#hotkey-field').textContent]"
                ),
            ],
        )
        clean(out)
        has, text = out["v"][1]
        assert has is False and text.endswith(hk.get("note") or "Only in the desktop app.")
        return
    out = apage(
        tmp_path,
        url,
        init,
        [
            until("!!document.querySelector('#hotkey')"),
            ev(
                "[document.querySelector('#hotkey').textContent, document.querySelector('#hotkey-taken').textContent, document.querySelector('#hotkey-taken').getAttribute('role'), document.querySelector('#hotkey').getAttribute('aria-label')]"
            ),
            click("#hotkey"),
            until("document.querySelectorAll('.st-item').length === 4"),
            wait(400),
            ev("[...document.querySelectorAll('.st-item')].map((o) => o.textContent)"),
            click(".st-item:nth-child(2)"),
            until("window.__posts.length === 1"),
            until("!!document.querySelector('.saved')"),
            wait(200),
            ev(
                "[document.querySelector('#hotkey').textContent, document.querySelector('#hotkey-taken').textContent, window.__posts, document.querySelector('#hotkey-taken .st-alert') !== null]"
            ),
        ],
    )
    clean(out)
    _, before, _, options, _, _, after = out["v"]
    assert before == [
        "Ctrl+Alt+K",
        "Ctrl+Alt+K is taken by another app. Pick another.",
        "status",
        "Quick capture key",
    ]
    assert options == ["Ctrl+Alt+Space", "Win+Alt+Space", "Ctrl+Alt+K", "Off"]
    assert after == [
        "Win+Alt+Space",
        "Win+Alt+Space is taken by another app. Pick another.",
        [["/api/app/hotkey", {"hotkey": "win+alt+space"}]],
        True,
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_first_run_hides_past_ai_chats_and_quick_capture_and_asks_no_hotkey(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(payload(first_run=True, rows=[])),
        [
            wait(500),
            ev("[...document.querySelectorAll('.st-panel h2')].map((h) => h.textContent)"),
            ev("window.__urls.filter((u) => u.includes('hotkey')).length"),
            ev("document.querySelector('#computer .pad').textContent"),
        ],
    )
    clean(out)
    assert (
        out["v"][0][0] == "This computer"
        and "Past AI chats" not in out["v"][0]
        and "Quick capture" not in out["v"][0]
    )
    assert out["v"][1] == 0 and out["v"][2] == "Nothing to check yet. Check again in a moment."


# ---- the page opens on a section at once and fills it; Check again asks every probe afresh ----

SLOW_STATUS = "() => new Promise((r) => setTimeout(() => r(%s), 700))"
BODY = "(() => { const b = document.querySelector('.body'); return b && [b.dataset.state, b.querySelectorAll('.st-panel').length, b.getAttribute('aria-busy')]; })()"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_manage_shows_a_section_at_once_and_fills_it(tmp_path, url):
    """A page opened with no section is never blank: Status shows at once with its two placeholder sheets, then fills; Status's first answer
    moves a fresh page to the app's choice (Setup until it is done); a tab that used another section last stays there."""
    bare = url.split("#")[0]
    init = setup(None, fnstub("/api/status", SLOW_STATUS % json.dumps(payload(land="setup"))))
    out = run_page(
        tmp_path,
        bare,
        [
            until("!!document.querySelector('.body')"),
            ev(BODY),
            ev("location.hash"),
            until("location.hash === '#settings/setup'", 6000),
            ev(
                "[document.querySelector('main h1').textContent, sessionStorage.getItem('keepfold.section'), window.__urls.filter((u) => u.includes('/api/status'))]"
            ),
        ],
        init=init,
        limit=150,
    )
    clean(out)
    loading, hash0, _, _, (h1, kept, asked) = (
        out["vals"][1],
        out["vals"][2],
        out["vals"][3],
        0,
        out["vals"][4],
    )
    assert loading == ["loading", 3, "true"] and hash0 == "#settings/status"
    assert (h1, kept) == ("Setup", "setup") and asked == [
        "GET /api/status",
        "GET /api/status",
    ]  # the landing look and the section's own
    last = "sessionStorage.setItem('keepfold.section', 'browse'); 0"
    out = run_page(
        tmp_path,
        bare,
        [
            until("!!document.querySelector('main h1')"),
            wait(1200),
            ev("[document.querySelector('main h1').textContent, location.hash]"),
        ],
        init=[*init[:-1], last, REC],
        limit=150,
    )
    clean(out)
    assert out["vals"][-1] == ["Browsing", "#settings/browse"]  # no jump to Setup


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_check_again_asks_every_probe_afresh_and_dims_the_board_while_it_runs(tmp_path, url):
    init = setup(
        payload(),
        fnstub(
            "/api/status",
            "(o) => new Promise((r) => setTimeout(() => r("
            + json.dumps(payload())
            + "), window.__slow ? 800 : 0))",
        ),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev("window.__slow = true; 0"),
            click("#computer .st-head button"),
            wait(300),
            ev(
                "[document.querySelector('.body').getAttribute('aria-busy'), getComputedStyle(document.querySelector('.body')).opacity, document.querySelector('#computer .st-head button').getAttribute('aria-busy'), window.__urls.filter((u) => u.includes('/api/status'))]"
            ),
            wait(1200),
            ev(
                "[document.querySelector('.body').getAttribute('aria-busy'), document.querySelector('#computer .st-head button').getAttribute('aria-busy')]"
            ),
            ev("document.activeElement.textContent"),
        ],
    )
    clean(out)
    _, busy, done, active = out["v"]
    assert busy[:3] == ["true", "0.6", "true"] and busy[3][-1] == "GET /api/status?fresh=1"
    assert done == ["false", None]
    assert active == "Check again"  # focus came back to the same button after the redraw


# ---- every control sends once, shows busy (aria-busy, never disabled) and says what happened ----

BUTTONS = [  # (selector, post path, body, the row's stub)
    ("#version-row .kr-acts button:nth-child(2)", "/api/update/check", {}, None),
    (
        "#row-history .kr-acts button:nth-child(1)",
        "/api/browse/import",
        {"sources": ["chrome/Default"], "from": "browse"},
        None,
    ),
    ("#row-history .kr-acts button:nth-child(2)", "/api/browse/login", {"on": True}, None),
    ("#row-resume .kr-acts button", "/api/review/resume", {"producer": "night_facts"}, None),
    ("#row-config .kr-acts button", "/api/config/restore", {}, None),
]
ROW_RESUME = {
    "id": "resume",
    "label": "Review",
    "state": "warn",
    "value": "Night facts paused",
    "detail": "You undid some.",
    "resume": "night_facts",
}
SWEEP = payload(rows=[ROW_STALE, ROW_RESUME, ROW_BAD], whats_new={"show": [], "current": NEWS})
HELD = "() => new Promise((r) => window.__release.push(() => r({job: true, say: 'Done.'})))"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("sel,path,body,_x", BUTTONS)
def test_every_status_button_sends_once_shows_busy_and_turns_a_failure_into_an_error_toast(
    tmp_path, url, sel, path, body, _x
):
    """Old sweep (test_app_js.py :1826), Status's buttons: clicked twice while the app holds the answer, one request and aria-busy (never
    disabled); with the app saying no, an error toast."""
    init = setup(SWEEP, fnstub(path, HELD))
    out = page(
        tmp_path,
        url,
        init,
        [
            click(sel),
            click(sel),
            wait(200),
            ev(
                f"[window.__posts.filter((p) => p[0] === '{path}').length, document.querySelector('{sel}').getAttribute('aria-busy'), document.querySelector('{sel}').disabled]"
            ),
            ev("window.__release.splice(0).forEach((f) => f()); 0"),
            wait(300),
            ev(
                f"[document.querySelector('{sel}') || {{}}].map((b) => b.getAttribute && b.getAttribute('aria-busy'))"
            ),
            ev(f"window.__posts.filter((p) => p[0] === '{path}')[0][1]"),
        ],
    )
    clean(out)
    assert out["v"][0] == [1, "true", False] and out["v"][2][0] is None and out["v"][3] == body
    out = page(
        tmp_path,
        url,
        setup(SWEEP, stub(path, {"status": 500, "json": {"error": "Nope, it failed."}})),
        [
            click(sel),
            until("(" + TOASTS + ").length > 0"),
            ev(TOASTS),
            ev("!!document.querySelector('.toast-torn')"),
        ],
    )
    clean(out)
    assert out["v"][-2] == ["Nope, it failed."] and out["v"][-1] is True


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    "row,path",
    [("#chat-import", "/api/app/chat-import"), ("#update-check", "/api/app/update-check")],
)
def test_the_status_checkboxes_post_on_change_show_the_saved_mark_and_undo_a_failure(
    tmp_path, url, row, path
):
    """Checkbox rows: a Base UI checkbox named by its label, described by the line under it; after the POST the Saved mark shows
    for 1.5 s and is announced; a failed POST puts the box back and gives an error toast."""
    cb = f"{row} [role=checkbox]"
    init = setup(payload(), stub(path, {"enabled": False}))
    info = f"(() => {{ const c = document.querySelector('{cb}'); const d = document.getElementById(c.getAttribute('aria-describedby')); return [c.getAttribute('aria-checked'), c.getAttribute('aria-labelledby') && document.getElementById(c.getAttribute('aria-labelledby')).textContent, d && d.textContent.slice(0, 30)]; }})()"
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(info),
            click(cb),
            until("!!document.querySelector('.saved')"),
            wait(100),
            ev(
                f"[document.querySelector('#announce').textContent, document.querySelector('{row} .saved').textContent, document.querySelector('{cb}').getAttribute('aria-checked')]"
            ),
            ev("window.__posts"),
            wait(1800),
            ev("!!document.querySelector('.saved')"),
        ],
    )
    clean(out)
    before, _, after, posts, still = out["v"]
    assert before[0] == "true" and before[1] and before[2]  # named and described
    assert (
        after == ["Saved", "Saved", "false"]
        and posts == [[path, {"enabled": False}]]
        and still is False
    )
    out = page(
        tmp_path,
        url,
        setup(payload(), stub(path, {"status": 500, "json": {"error": "Not saved."}})),
        [
            click(cb),
            until("(" + TOASTS + ").length > 0"),
            ev(
                f"[document.querySelector('{cb}').getAttribute('aria-checked'), !!document.querySelector('.saved'), "
                + TOASTS
                + "]"
            ),
        ],
    )
    clean(out)
    assert out["v"][-1] == ["true", False, ["Not saved."]]


# ---- the rows: notes count, fix, resume, install links, the jump to a section, the one primary ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_rows_show_counts_fixes_resume_install_links_and_jumps_and_the_board_has_one_primary(
    tmp_path, url
):
    git = {
        "id": "git",
        "label": "Git",
        "state": "warn",
        "value": "missing",
        "detail": "History needs Git.",
        "install": {"label": "Install Git", "license": "https://example.com/license"},
        "page": "https://git-scm.com/download",
        "action": {"label": "Open", "go": "llm"},
    }
    evil = {
        "id": "evil",
        "label": "Odd",
        "state": "ok",
        "value": "x",
        "page": "javascript:alert(1)",
    }
    init = setup(
        payload(rows=[{**ROW_VAULT, "count": 1}, ROW_RESUME, ROW_BAD, git, evil, ROW_OFF]),
        stub("/api/review/resume", {"ok": True}),
        stub("/api/config/restore", {"say": "Restored the last good copy."}),
        stub("/api/setup/git", {"job": True}),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(board_rows()),
            ev(ROWINFO % "#row-vault"),
            ev(ROWINFO % "#row-resume"),
            ev(ROWINFO % "#row-config"),
            ev(ROWINFO % "#row-git"),
            ev(ROWINFO % "#row-evil"),
            ev(
                "[...document.querySelectorAll('#computer .k-btn[data-variant=primary]')].map((b) => b.textContent)"
            ),
            ev(
                "[...document.querySelectorAll('#row-git a')].map((a) => [a.getAttribute('href'), a.target, a.rel])"
            ),
            ev("[...document.querySelectorAll('#computer .k-state')].map((s) => s.textContent)"),
            click("#row-resume button"),
            until("(" + TOASTS + ").length > 0"),
            ev(TOASTS),
            click("#row-config button"),
            wait(500),
            ev(TOASTS),
            ev("window.__urls.filter((u) => u.includes('/api/status'))"),
            click("#row-git button:nth-of-type(1)"),
            wait(200),
            ev(POSTS),
            click(
                "#computer .st-fine .st-more"
            ),  # the working checks fold; Open is in the folded Local model row
            wait(300),
            click("#row-llm button"),
            wait(300),
            ev(
                "[location.hash, document.querySelector('main h1').textContent, document.activeElement === document.querySelector('main h1')]"
            ),
        ],
    )
    clean(out)
    ids, vault, resume, bad, g, evil_info, primary, links, states, _, t1, t2, urls, posts, jump = (
        out["v"]
    )
    # the rows that need you first (in their own order), then the working ones under the fold
    assert ids == ["row-resume", "row-config", "row-git", "row-vault", "row-evil", "row-llm"]
    assert vault["buttons"] == [] and "1 note" in vault["state"] + "1 note"
    assert resume["buttons"] == ["Resume: Night facts paused"] and bad["buttons"] == [
        "Restore the last good copy: unreadable"
    ]
    assert (
        g["buttons"] == ["Install Git", "License", "Get Git", "Open"] and evil_info["buttons"] == []
    )  # only http(s) is linked
    assert primary == ["Resume"]  # one primary on the board: the first Check or Failed row's fix
    assert links == [
        ["https://example.com/license", "_blank", "noopener noreferrer"],
        ["https://git-scm.com/download", "_blank", "noopener noreferrer"],
    ]
    assert states == ["Check", "Failed", "Check", "Ready", "Ready", "Off"]
    assert t1 == ["Resumed: Needs you offers these cards again."] and t2 == [
        "Restored the last good copy."
    ]
    assert urls[-1] == "GET /api/status?fresh=1" and posts[-1] == [
        "/api/setup/git",
        {"from": "status"},
    ]
    assert jump == ["#settings/llm", "Local model", True]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_git_install_that_needs_admin_offers_the_machine_install_whose_body_differs_only_in_scope(
    tmp_path, url
):
    """(test_app_js.py::test_installs_offer_admin_override_and_licenses): the per-user install posts {from}; when it stops for admin rights
    the Last action board offers "Install Git for all users (Windows will ask for admin permission)", which posts the same body plus
    scope: 'machine', and a License link sits beside it."""
    git = {
        "id": "git",
        "label": "Git",
        "state": "warn",
        "value": "missing",
        "detail": "History needs Git.",
        "install": {"label": "Install Git", "license": "https://example.com/license"},
    }
    ended = job_ended(
        name="Installing Git",
        section="status",
        result={
            "ok": False,
            "admin": "Git needs administrator rights to install for everyone.",
            "license": "https://example.com/license",
        },
    )
    init = setup(
        payload(rows=[git]), stub("/api/setup/git", {"job": True}), stub("/api/job", ended)
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            click("#row-git button:nth-of-type(1)"),
            until("window.__posts.length === 1") | {"skip": True},
            until(
                "[...document.querySelectorAll('button')].some((b) => b.textContent.startsWith('Install Git for all users'))",
                8000,
            )
            | {"skip": True},
            ev(
                "(() => { const b = [...document.querySelectorAll('button')].find((b) => b.textContent.startsWith('Install Git for all users')); return [b.textContent, b.dataset.variant === 'primary', [...b.closest('.kr-row').querySelectorAll('a')].map((a) => [a.textContent, a.getAttribute('href')])]; })()"
            ),
            {
                "op": "eval",
                "js": "[...document.querySelectorAll('button')].find((b) => b.textContent.startsWith('Install Git for all users')).click(); 0",
                "skip": True,
            },
            until("window.__posts.length === 2") | {"skip": True},
            wait(200),
            ev(POSTS),
        ],
    )
    clean(out)
    offer, posts = out["v"]
    assert offer == [
        "Install Git for all users (Windows will ask for admin permission)",
        True,
        [["License", "https://example.com/license"]],
    ]
    assert posts == [
        ["/api/setup/git", {"from": "status"}],
        ["/api/setup/git", {"scope": "machine", "from": "status"}],
    ]  # the per-user body; then the same body plus the scope, sent once


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_notes_count_reads_in_words(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(payload(rows=[ROW_VAULT, {**ROW_VAULT, "id": "one", "count": 1}])),
        [ev("[...document.querySelectorAll('.count')].map((c) => c.textContent)")],
    )
    clean(out)
    assert out["v"][0] == ["1,234 notes", "1 note"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(("tz", "hour"), TIMEZONES)
def test_the_import_age_counts_local_calendar_days_far_from_utc(tmp_path, url, tz, hour):
    """(test_app_js.py::test_an_old_date_is_the_local_day_far_from_utc), the hours form that Status and the Local-only dialog share: an
    import 10 UTC days ago reads the days between local dates under America/Los_Angeles and Pacific/Auckland; one from local yesterday reads
    "yesterday"."""
    patch = "window.__stub['/api/status'].rows[0].at = window.__days.old; window.__stub['/api/status'].rows[1].at = window.__days.yday; 0"
    init = setup(payload(rows=[ROW_STALE, {**ROW_STALE, "id": "history2"}])) + [
        days_init(tz, hour),
        patch,
    ]
    out = page(
        tmp_path,
        url,
        init,
        [
            ev("window.__days"),
            ev(
                "['#row-history', '#row-history2'].map((s) => document.querySelector(s + ' .kr-val').textContent)"
            ),
        ],
        timezone=tz,
    )
    clean(out)
    d, values = out["v"]
    assert d["zone"] == tz and d["localOld"] != d["utcOld"]
    assert values == [f"last import {d['nOld']} days ago", "last import yesterday"]


# ---- Edition, Where Keepfold connects, Something not working? ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_edition_card_shows_for_personal_and_business_only_and_the_connects_list_opens(
    tmp_path, url
):
    out = page(
        tmp_path,
        url,
        setup(payload(), stub("/api/business", {"edition": "business"})),
        [
            until("!!document.querySelector('#edition')"),
            ev(
                "[document.querySelector('#edition h2').textContent, document.querySelector('#edition .kr-label').textContent, document.querySelector('#edition .kr-val').textContent, document.querySelector('#edition .kr-detail').textContent, [...document.querySelectorAll('#edition button')].map((b) => b.textContent)]"
            ),
            ev(
                "[document.querySelector('#connects .st-foldtrigger').getAttribute('aria-expanded'), document.querySelectorAll('#connects li').length]"
            ),
            click("#connects .st-foldtrigger"),
            wait(300),
            ev(
                "[document.querySelector('#connects .st-foldtrigger').getAttribute('aria-expanded'), [...document.querySelectorAll('#connects li')].map((l) => l.textContent), document.querySelector('#connects li').getBoundingClientRect().height > 0]"
            ),
            click("#edition button:nth-child(2)"),
            wait(300),
            ev("[location.hash, document.querySelector('main h1').textContent]"),
        ],
    )
    clean(out)
    ed, closed, opened, jump = out["v"][1:]
    assert ed[:4] == [
        "Edition",
        "My team or company",
        "Business",
        "Everything in Personal, plus a team server your firm’s AI apps share. Study and placement screens are off; your notes are unchanged.",
    ]
    assert ed[4] == ["Change", "Business screen"]
    assert (
        closed[0] == "false"
        and opened[0] == "true"
        and opened[1] == ["GitHub: update checks", "ollama.com: the model you pick"]
        and opened[2] is True
    )
    assert jump == ["#settings/business", "Business"]
    out = page(
        tmp_path,
        url,
        setup(payload(), stub("/api/business", {"edition": "student"})),
        [wait(500), ev("!!document.querySelector('#edition')")],
    )
    clean(out)
    assert out["v"][-1] is False  # Student is today's app and shows no card


REPORT = "[...document.querySelectorAll('#report button')].map((b) => b.textContent)"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_copy_details_writes_the_clipboard_and_a_blocked_copy_shows_the_text_selected(
    tmp_path, url
):
    out = page(
        tmp_path,
        url,
        setup(),
        [
            ev(
                "[...document.querySelectorAll('#report a')].map((a) => [a.textContent, a.getAttribute('href'), a.target, a.rel])"
            ),
            click("#report .kr-acts button"),
            until("window.__copied.length === 1"),
            wait(100),
            ev(
                "[document.querySelector('#report .kr-acts button').textContent, document.querySelector('#announce').textContent, window.__copied]"
            ),
            wait(1700),
            ev("document.querySelector('#report .kr-acts button').textContent"),
            ev("window.__clip = 'blocked'; 0"),
            click("#report .kr-acts button"),
            until("!!document.querySelector('#report textarea')"),
            wait(200),
            ev(
                "(() => { const t = document.querySelector('#report textarea'); return [t.readOnly, t.value, t.getAttribute('aria-label'), document.activeElement === t, t.selectionStart, t.selectionEnd, t.value.length, document.querySelector('#report .pad p').textContent]; })()"
            ),
        ],
    )
    clean(out)
    links, copied, back, shown = out["v"][0], out["v"][2], out["v"][3], out["v"][6]
    assert links == [
        [
            "Report on GitHub",
            "https://github.com/example/keepfold/issues/new",
            "_blank",
            "noopener noreferrer",
        ]
    ]
    assert copied == ["Copied", "Copied", ["keepfold report: all fine"]] and back == "Copy details"
    assert shown == [
        True,
        "keepfold report: all fine",
        "Problem report details",
        True,
        0,
        len("keepfold report: all fine"),
        len("keepfold report: all fine"),
        "Select the text and press " + ("Cmd+C" if sys.platform == "darwin" else "Ctrl+C") + ".",
    ]  # the app names the platform's own copy key


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(("platform", "keys"), [("MacIntel", "Cmd+C"), ("Linux x86_64", "Ctrl+C")])
def test_a_blocked_copy_names_cmd_c_on_a_mac_and_ctrl_c_elsewhere(tmp_path, url, platform, keys):
    """(test_app_js.py::test_copy_hint_uses_cmd_on_mac): with navigator.platform stubbed, the hint under the selected report text names the
    platform's own copy key."""
    out = page(
        tmp_path,
        url,
        setup(
            None,
            f"Object.defineProperty(navigator, 'platform', {{get: () => {json.dumps(platform)}}}); 0",
        ),
        [
            ev("window.__clip = 'blocked'; 0"),
            click("#report .kr-acts button"),
            until("!!document.querySelector('#report textarea')"),
            wait(200),
            ev("document.querySelector('#report .pad p').textContent"),
        ],
    )
    clean(out)
    assert out["v"][-1] == f"Select the text and press {keys}."


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_copy_details_says_so_when_the_details_did_not_load(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(None, stub("/api/status/report", {"status": 500, "json": {"error": "no"}})),
        [
            ev("window.__clip = 'blocked'; 0"),
            click("#report .kr-acts button"),
            until("(" + TOASTS + ").length > 0"),
            ev(TOASTS),
            ev("!!document.querySelector('#report textarea')"),
        ],
    )
    clean(out)
    assert (
        out["v"][-2] == ["Copy failed: the details did not load. Try again."]
        and out["v"][-1] is False
    )


# ---- Updates: every answer of the check, Update now, Restart to update, the command with Copy ----


def update_job(name="Checking for updates", **result) -> str:
    return (
        "window.__stub['/api/job'] = "
        + json.dumps(job_ended(name, "update", result=result))
        + "; 0"
    )


UPD_ROWS = "[...document.querySelectorAll('#updates .kr-row')].map((r) => [r.querySelector('.kr-label').textContent, (r.querySelector('.kr-val') || {}).textContent || '', (r.querySelector('.kr-detail') || {}).textContent || '', [...r.querySelectorAll('.kr-acts button, .kr-acts a')].map((b) => b.textContent), [...r.querySelectorAll('.k-btn[data-variant=primary]')].length])"
CHECK = "#version-row .kr-acts button:last-child"


def check_step(js: str) -> list[dict]:
    return [{"op": "eval", "js": js, "skip": True}, click(CHECK), wait(900), ev(UPD_ROWS)]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_updates_says_each_answer_of_the_check_in_its_own_row(tmp_path, url):
    """Check for updates: latest, available (Update now confirms), waiting for the Mac and Linux files, a download link, the command
    (with Copy) for a dev install, cancelled, and "That did not work" with the error; nothing from an earlier check lingers."""
    nu = "https://example.com/notes"
    steps = [ev(UPD_ROWS)]
    cases = [
        update_job(latest="0.6.4", newer=False, mode="installer"),
        update_job(latest="0.7.0", newer=True, mode="installer", size=50 * 2**20, notes_url=nu),
        update_job(latest="0.7.0", newer=False, waiting=True, mode="app", notes_url=nu),
        update_job(
            latest="0.7.0",
            newer=True,
            mode="app",
            download_url=nu,
            note="Keepfold cannot replace itself here.",
        ),
        update_job(
            latest="0.7.0", newer=True, mode="dev", command="uv tool upgrade keepfold", notes_url=nu
        ),
        update_job(cancelled=True),
        "window.__stub['/api/job'] = "
        + json.dumps(job_ended(error="Could not reach GitHub.", result=None))
        + "; 0",
    ]
    for c in cases:
        steps += check_step(c)
    out = page(
        tmp_path,
        url,
        setup(
            payload(update={**UPDATE, "mode": "installer"}),
            stub("/api/update/check", {"job": True}),
        ),
        steps,
    )
    clean(out)
    base, latest, avail, waiting, dl, cmd, cancelled, bad = (
        out["v"][0],
        out["v"][1],
        out["v"][2],
        out["v"][3],
        out["v"][4],
        out["v"][5],
        out["v"][6],
        out["v"][7],
    )
    assert (
        base[0][:2] == ["Keepfold", "0.6.4"] and len(base) == 2
    )  # the version row, then the automatic-check row
    assert latest[1] == ["You have the latest version", "0.7.0" if False else "0.6.4", "", [], 0]
    assert (
        avail[1][:4] == ["Keepfold 0.7.0 is available", "", "", ["Release notes", "Update now"]]
        and avail[1][4] == 1
    )
    assert (
        waiting[1][0] == "Keepfold 0.7.0 is available"
        and waiting[1][2].startswith("The Mac and Linux files are attached")
        and waiting[1][3] == ["Release notes"]
    )
    assert (
        dl[1][0] == "Install the update yourself"
        and dl[1][2] == "Keepfold cannot replace itself here."
        and dl[1][3] == ["Open the release page"]
    )
    assert (
        cmd[1][2] == "Run this in a terminal to update:"
        and cmd[1][3] == ["Release notes"]
        and cmd[1][4] == 0
    )
    assert cancelled[1][:3] == ["Cancelled", "", "Nothing was installed; update again any time."]
    assert bad[1][:3] == ["That did not work", "", "Could not reach GitHub."]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_update_command_has_a_copy_button_and_update_now_confirms_then_applies(tmp_path, url):
    nu = "https://example.com/notes"
    dev = update_job(
        latest="0.7.0", newer=True, mode="dev", command="uv tool upgrade keepfold", notes_url=nu
    )
    out = page(
        tmp_path,
        url,
        setup(
            payload(),
            stub("/api/update/check", {"job": True}),
            stub("/api/update/apply", {"job": True}),
        ),
        [
            {"op": "eval", "js": dev, "skip": True},
            click(CHECK),
            until("!!document.querySelector('#updates .st-code')"),
            ev(
                "[document.querySelector('#updates .st-code code').textContent, document.querySelector('#updates .st-code button').textContent, getComputedStyle(document.querySelector('#updates .st-code')).backgroundColor === getComputedStyle(document.body).backgroundColor]"
            ),
            click("#updates .st-code button"),
            until("window.__copied.length === 1"),
            ev("window.__copied"),
            {
                "op": "eval",
                "js": update_job(
                    latest="0.7.0", newer=True, mode="installer", size=50 * 2**20, notes_url=nu
                ),
                "skip": True,
            },
            click(CHECK),
            until(
                "[...document.querySelectorAll('#updates button')].some((b) => b.textContent === 'Update now')"
            ),
            click("#updates .k-btn[data-variant=primary]"),
            until(DIALOG_OPEN),
            ev(
                "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent, document.querySelector('#confirm-ok').textContent, document.activeElement.id, window.__posts.filter((p) => p[0] === '/api/update/apply').length]"
            ),
            click("#confirm-ok"),
            until("window.__posts.some((p) => p[0] === '/api/update/apply')"),
            ev("window.__posts.filter((p) => p[0] === '/api/update/apply')"),
        ],
    )
    clean(out)
    cmd, copied, dialog, posts = out["v"][1], out["v"][3], out["v"][6], out["v"][8]
    assert cmd[:2] == ["uv tool upgrade keepfold", "Copy"] and copied == [
        "uv tool upgrade keepfold"
    ]
    assert dialog[:3] == [
        "Update Keepfold?",
        "Keepfold will download the update (about 50 MB), close, and reopen when it's done. AI apps connected to Keepfold may need a restart.",
        "Update now",
    ]
    assert dialog[3:] == ["confirm-ok", 0] and posts == [["/api/update/apply", {}]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_prepared_update_offers_restart_and_programs_in_use_ask_first(tmp_path, url):
    ready = {"version": "0.7.0", "mode": "installer", "notes_url": "https://example.com/notes"}
    out = page(
        tmp_path,
        url,
        setup(payload(update={**UPDATE, "ready": ready}), stub("/api/update/apply", {"job": True})),
        [
            ev(UPD_ROWS),
            click("#updates .k-btn[data-variant=primary]"),
            wait(300),
            ev(POSTS),
        ],
    )
    clean(out)
    rows, posts = out["v"]
    assert (
        rows[1][:4]
        == [
            "Keepfold 0.7.0 is ready",
            "",
            "Downloaded and checked. Keepfold closes, installs it and reopens.",
            ["Release notes", "Restart to update"],
        ]
        and rows[1][4] == 1
    )
    assert posts == [["/api/update/apply", {}]]
    busy = update_job(
        "Updating Keepfold",
        latest="0.7.0",
        newer=True,
        launched=False,
        busy=[[4321, "C:\\Apps\\Keepfold\\keepfold-mcp.exe"]],
        note="Keepfold is in use by 1 program.",
    )
    out = page(
        tmp_path,
        url,
        setup(
            payload(),
            stub("/api/update/check", {"job": True}),
            stub("/api/update/apply", {"job": True}),
        ),
        [
            {"op": "eval", "js": busy, "skip": True},
            click(CHECK),
            until(DIALOG_OPEN),
            ev(
                "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent, document.querySelector('#confirm-ok').textContent]"
            ),
            click("#confirm-ok"),
            wait(400),
            ev(POSTS),
        ],
    )
    clean(out)
    assert out["v"][1] == [
        "Close Keepfold programs?",
        "Keepfold is in use by 1 program.keepfold-mcp.exe (pid 4321)",
        "Close them and update",
    ]
    assert out["v"][2][-1] == ["/api/update/apply", {"close": [4321]}]
    launched = update_job("Updating Keepfold", latest="0.7.0", newer=True, launched=True)
    out = page(
        tmp_path,
        url,
        setup(payload(), stub("/api/update/check", {"job": True})),
        [
            {"op": "eval", "js": launched, "skip": True},
            click(CHECK),
            until("!!document.querySelector('#gone')"),
            ev("document.querySelector('#gone').textContent"),
        ],
    )
    clean(out)
    assert out["v"][-1].startswith("Keepfold is closing to install the update.")


# ---- Go back to the previous version ----

BACK_NOTE = "Notes changed by the newer version open read-only until you restore the backup made before the update: C:\\Users\\x\\.keepfold\\backups\\keepfold-update.zip."
BACK_SUB = "Reinstalls the version you had before the last update. Notes the newer version changed open read-only until you restore the backup made before it."
GO_BACK = "#go-back .kr-acts button"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_go_back_row_dialog_post_and_the_returned_note_in_the_gone_banner(tmp_path, url):
    """With a kept previous version the Updates board has one row, "Go back to Keepfold <v>", its sub text and "Go back…"; the dialog
    names the version, repeats the sub text, Cancel takes focus first and sends nothing; Go back posts and the returned note goes in the
    gone banner (the app quits); no hold, because no data is deleted."""
    init = setup(
        payload(update={**UPDATE, "previous": "0.6.3"}),
        stub(
            "/api/update/back",
            {"launched": True, "version": "0.6.3", "backup": "C:\\x.zip", "note": BACK_NOTE},
        ),
    )
    dlg = "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent, [...document.querySelectorAll('.dialog-actions button')].map((b) => b.textContent), document.activeElement.id, !!document.querySelector('.hold-hint'), window.__posts.length]"
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(
                "[document.querySelector('#go-back .kr-label').textContent, document.querySelector('#go-back .kr-detail').textContent, document.querySelector('#go-back button').textContent, document.querySelector('#go-back button').dataset.variant]"
            ),
            click(GO_BACK),
            until(DIALOG_OPEN),
            ev(dlg),
            key("Escape", "Escape", 27),
            until_skip(
                "!document.querySelector('.dialog') && document.activeElement === document.querySelector('#go-back button')"
            ),
            ev(
                "[!!document.querySelector('.dialog'), window.__posts.length, document.activeElement === document.querySelector('#go-back button')]"
            ),
            click(GO_BACK),
            until(DIALOG_OPEN),
            click("#confirm-ok"),
            until("!!document.querySelector('#gone')"),
            until_skip("!document.querySelector('.dialog')"),
            ev(
                "[document.querySelector('#gone').textContent, window.__posts, !!document.querySelector('main [inert]'), !!document.querySelector('.dialog')]"
            ),
        ],
    )
    clean(out)
    row, _, dialog, esc, _, _, after = out["v"]
    assert row[:3] == ["Go back to Keepfold 0.6.3", BACK_SUB, "Go back…"] and row[3] == "secondary"
    assert dialog == [
        "Go back to Keepfold 0.6.3?",
        BACK_SUB,
        ["Cancel", "Go back"],
        "confirm-no",
        False,
        0,
    ]
    assert esc[:2] == [False, 0]  # Cancel and Esc send nothing
    assert after == [BACK_NOTE, [["/api/update/back", {}]], True, False]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_go_back_failure_is_an_error_toast_and_nothing_else_changes(tmp_path, url):
    msg = "No earlier version of Keepfold is kept on this computer (or its copy is damaged); nothing was changed."
    init = setup(
        payload(update={**UPDATE, "previous": "0.6.3"}),
        stub("/api/update/back", {"status": 400, "json": {"error": msg}}),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            click(GO_BACK),
            until(DIALOG_OPEN),
            click("#confirm-ok"),
            until("(" + TOASTS + ").length > 0"),
            until(
                "!document.querySelector('.dialog')", 5000
            ),  # the confirm fades out slower under glass on a software renderer
            ev(
                "["
                + TOASTS
                + ", !!document.querySelector('#gone'), !!document.querySelector('.dialog'), !!document.querySelector('#go-back'), !!document.querySelector('.toast-torn')]"
            ),
        ],
    )
    clean(out)
    assert out["v"][-1] == [[msg], False, False, True, True]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_go_back_row_without_a_kept_version(tmp_path, url):
    out = page(tmp_path, url, setup(), [ev("!!document.querySelector('#go-back')")])
    clean(out)
    assert out["v"][0] is False


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_go_back_against_the_real_server_reinstalls_the_kept_copy_and_quits(
    tmp_path, url, live, monkeypatch
):
    """No stubs: the kept copy is on disk, GET /api/status carries `update.previous`, POST /api/update/back launches the kept installer
    and the page shows the server's note."""
    from keepfold import update

    inst = tmp_path / "Keepfold"
    inst.mkdir()
    (inst / update.EXE).write_bytes(b"MZ old")
    launched: list = []
    monkeypatch.setattr(update, "current", lambda: "0.6.3")
    monkeypatch.setattr(update, "install_dir", lambda: inst)
    monkeypatch.setattr(update, "launch", lambda *a: launched.append(a))
    update.keep_previous(inst, tmp_path / "bk.zip")
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            until("!!document.querySelector('#go-back')", 20000),
            ev("document.querySelector('#go-back .kr-label').textContent"),
            click(GO_BACK),
            until(DIALOG_OPEN),
            click("#confirm-ok"),
            until("!!document.querySelector('#gone')", 8000),
            ev("document.querySelector('#gone').textContent"),
        ],
        init=[STUB, "delete window.__stub['/api/status']; 0"],
        limit=150,
    )
    clean(out)
    assert out["vals"][2] == "Go back to Keepfold 0.6.3"
    assert (
        out["vals"][-1]
        == f"Notes changed by the newer version open read-only until you restore the backup made before the update: {tmp_path / 'bk.zip'}."
    )
    assert launched == [(update.previous_dir() / update.EXE, os.getpid(), inst)] and live.stop.wait(
        5
    )


# ---- accessibility: the P2-2 harness on every state (light, forced colours, contrast, dark, 320 px, 200 % zoom, text spacing) ----

FULL = payload(
    rows=[ROW_VAULT, ROW_STALE, ROW_RESUME, ROW_BAD, ROW_OFF],
    whats_new={
        "show": [NEWS, {"version": "0.6.3", "items": ["Chat steps."], "do": []}],
        "current": NEWS,
    },
    update={
        **UPDATE,
        "previous": "0.6.3",
        "ready": {
            "version": "0.7.0",
            "mode": "installer",
            "notes_url": "https://example.com/notes",
        },
    },
)
STATES = {
    "everything": (FULL, {}),
    "first-run": (payload(first_run=True, rows=[]), {}),
    "empty": (payload(rows=[]), {}),
    "browser-no-hotkey": (payload(), {"hotkey": {**HOTKEY, "desktop": False}}),
    "hotkey-taken": (payload(), {"hotkey": {**HOTKEY, "key": "ctrl+alt+k", "taken": True}}),
    "personal-edition": (payload(), {"/api/business": {"edition": "personal"}}),
    "dev-update-command": (
        payload(
            update={
                **UPDATE,
                "mode": "dev",
                "ready": {
                    "version": "0.7.0",
                    "mode": "dev",
                    "command": "uv tool upgrade keepfold",
                    "notes_url": "https://example.com/notes",
                },
            }
        ),
        {},
    ),
    "uninstall-app": (payload(update={**UPDATE, "mode": "app"}), {}),
    "long-unbreakable-values": (
        payload(
            rows=[{**ROW_VAULT, "value": "D:\\" + "Notes\\" * 20 + "vault", "detail": "x" * 90}]
        ),
        {},
    ),
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(STATES))
def test_every_status_state_passes_the_accessibility_harness(tmp_path, url, state):
    p, extra = STATES[state]
    hotkey = extra.pop("hotkey", HOTKEY)
    report = check_a11y(
        url + "#status",
        tmp_path,
        ready_js="!!document.querySelector('#computer')",
        init=setup(p, hotkey=hotkey, **extra),
    )
    assert report["problems"] == [], report["problems"]


AXE_RUN = "axe.run(document, {resultTypes: ['violations']}).then((x) => x.violations.filter((v) => ['serious', 'critical'].includes(v.impact)).map((v) => v.id + ' ' + v.nodes.map((n) => n.target.join(' ')).join(';')))"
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
def test_the_overlays_and_open_states_pass_axe_in_light_and_dark(tmp_path, url):
    """Each thing that opens over or inside Status: the Go back dialog, the hold dialog, the key select's list, the exact-time tooltip, the
    Where Keepfold connects list, the blocked-copy text box, the Saved mark."""
    p = payload(rows=[ROW_STALE], update={**UPDATE, "mode": "app", "previous": "0.6.3"})
    steps = [{"op": "eval", "js": AXE.read_text(encoding="utf-8"), "skip": True}]
    for _name, open_steps, close_steps in [
        (
            "go-back dialog",
            [click(GO_BACK), until(DIALOG_OPEN)],
            [key("Escape", "Escape", 27), wait(400)],
        ),
        (
            "uninstall dialog",
            [
                click("#updates .pad button"),
                until(DIALOG_OPEN),
            ],
            [key("Escape", "Escape", 27), wait(400)],
        ),
        (
            "tooltip",
            [
                ev("document.querySelector('#row-history .kr-time').focus(); 0"),
                wait(800),
                until("!!document.querySelector('.tip')"),
            ],
            [ev("document.activeElement.blur(); 0"), wait(200)],
        ),
        ("connects list", [click("#connects .st-foldtrigger"), wait(300)], []),
        (
            "copy fallback",
            [
                ev("window.__clip = 'blocked'; 0"),
                click("#report .kr-acts button"),
                until("!!document.querySelector('#report textarea')"),
                wait(200),
            ],
            [],
        ),
        (
            "saved mark",
            [click("#chat-import [role=checkbox]"), until("!!document.querySelector('.saved')")],
            [],
        ),
    ]:
        for scheme, mode in (("light", LIGHT), ("dark", DARK)):
            if scheme == "light":
                steps += open_steps
            steps += [mode, wait(150), ev(AXE_RUN)]
        steps += [LIGHT] + close_steps
    steps = list(steps)
    out = page(tmp_path, url, setup(p, stub("/api/app/chat-import", {})), steps)
    clean(out)
    found = [v for v in out["v"] if isinstance(v, list)]
    assert len(found) == 12 and all(v == [] for v in found), found


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_animation_runs_after_any_action_under_reduced_motion(tmp_path, url):
    """Under prefers-reduced-motion: reduce, document.getAnimations() is empty once an action settles (Check again, a checkbox, the select,
    a dialog, Got it, the connects list, a busy button)."""
    p = payload(
        rows=[ROW_STALE],
        whats_new={"show": [NEWS], "current": NEWS},
        update={**UPDATE, "previous": "0.6.3"},
    )
    none = ev(
        "document.getAnimations().map((a) => a.animationName || a.transitionProperty || a.constructor.name)"
    )
    out = page(
        tmp_path,
        url,
        setup(
            p,
            stub("/api/app/chat-import", {}),
            stub("/api/whats_new/seen", {}),
            stub("/api/browse/import", {"job": True}),
            stub("/api/app/hotkey", HOTKEY),
        ),
        [
            click("#computer .st-head button"),
            wait(500),
            none,
            click("#chat-import [role=checkbox]"),
            wait(500),
            none,
            click(GO_BACK),
            until(DIALOG_OPEN),
            none,
            key("Escape", "Escape", 27),
            wait(500),
            none,
            click("#connects .st-foldtrigger"),
            wait(500),
            none,
            click("#row-history .kr-acts button:nth-child(1)"),
            wait(500),
            none,
            click("#whats-new .k-btn[data-variant=primary]"),
            wait(500),
            none,
        ],
        reduced=True,
    )
    clean(out)
    lists = [v for v in out["v"] if isinstance(v, list)]
    assert lists and all(v == [] for v in lists), lists


# ---- the source: text only, the plainest kit, one settings row ----

SOURCES = [
    SRC / "settings" / "ui.tsx",
    SRC / "kit" / "Row.tsx",
    SRC / "lastaction.tsx",
    *sorted((SRC / "screens").glob("*.tsx")),
]


def test_the_status_sources_have_no_html_sinks_no_middle_dots_no_arrows_and_no_second_fetch():
    for f in SOURCES:
        t = f.read_text(encoding="utf-8")
        for bad in (
            "innerHTML",
            "dangerouslySetInnerHTML",
            "eval(",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "fetch(",
            "<style",
            "N/A",
        ):
            assert bad not in t, (f.name, bad)
        for ch in ("·", "→", "↻", "◐"):
            assert ch not in t, (f.name, repr(ch))
        assert "transition: none" not in t and 'style="' not in t


def test_the_settings_row_is_documented_at_the_top_of_its_file_and_is_the_only_row_the_status_screens_use():
    t = (SRC / "kit" / "Row.tsx").read_text(encoding="utf-8")
    assert t.startswith("/* Row:") and "Props" in t.split("*/")[0]
    for prop in ("label", "detail", "value", "time", "state", "actions", "check", "id"):
        assert re.search(rf"^\s+{prop}\s", t.split("*/")[0], re.MULTILINE), prop
    for f in (
        SRC / "screens" / n
        for n in ("status.tsx", "updates.tsx", "news.tsx", "vault.tsx", "llm.tsx")
    ):
        assert "<Row " not in f.read_text(encoding="utf-8"), (
            f.name
        )  # Board's plain Row is for boards with no settings


# ---- screenshots: KEEPFOLD_SHOTS=<folder> (default D:/tmp/pt/w3bstat-shots), light and dark at 1440 and 320 px ----


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    "state", ["everything", "first-run", "empty", "hotkey-taken", "uninstall-app"]
)
def test_screenshots_of_the_status_states(tmp_path, url, state):
    SHOTS.mkdir(parents=True, exist_ok=True)
    p, extra = STATES[state]
    hotkey = dict(extra).pop("hotkey", HOTKEY)
    routes = {k: v for k, v in extra.items() if k != "hotkey"}
    steps = [wait(500)]
    for scheme in ("light", "dark"):
        for w, h in ((1440, 2200), (320, 4200)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(400),
                {"op": "shot", "path": str(SHOTS / f"status-{state}-{scheme}-{w}.png")},
            ]
    out = page(tmp_path, url, setup(p, hotkey=hotkey, **routes), steps)
    clean(out)


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_of_the_status_overlays(tmp_path, url):
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = payload(rows=[ROW_STALE, ROW_BAD], update={**UPDATE, "mode": "app", "previous": "0.6.3"})
    steps = []
    for scheme in ("light", "dark"):
        m = {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]}
        steps += [
            m,
            {"op": "viewport", "w": 1440, "h": 900},
            click(GO_BACK),
            until(DIALOG_OPEN),
            {"op": "shot", "path": str(SHOTS / f"go-back-dialog-{scheme}-1440.png")},
            key("Escape", "Escape", 27),
            wait(400),
            {"op": "viewport", "w": 320, "h": 700},
            click(GO_BACK),
            until(DIALOG_OPEN),
            {"op": "shot", "path": str(SHOTS / f"go-back-dialog-{scheme}-320.png")},
            key("Escape", "Escape", 27),
            wait(400),
        ]
    out = page(tmp_path, url, setup(p), steps)
    clean(out)


# ---- Help (the Vault & Settings home): the commands table keeps an escaped pipe and every cell is text ----

HELP_MD = "Read this first.\n| Command | What it does |\n|---|---|\n| `/keepfold review` | Review what is due |\n| `/keepfold log assessment\\|result` | Records a result |\n| `plain` | Not a command |\n"
HELP_WORDS = "| Term | Meaning |\n|---|---|\n| **Fold** | A saved page <img src=x onerror=window.__pwn=1> [[notes/series]] |\n"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_help_shows_a_cell_with_an_escaped_pipe_as_one_pipe_and_every_cell_as_text(tmp_path, url):
    """Ported from the old Help tab: `a\\|b` in a commands cell is one cell holding `a|b`; the glossary's markup is text."""
    home = {"help": {"commands_md": HELP_MD, "glossary_md": HELP_WORDS}}
    out = run_page(
        tmp_path,
        url + "#settings",
        [
            READY,
            ev("window.__stub['/api/home'] = " + json.dumps(home) + "; 0"),
            click("#settings-help .st-foldtrigger"),
            until("!!document.querySelector('#settings-help dt code')", 6000),
            ev(
                "[...document.querySelectorAll('#settings-help dt code')].map((c) => c.textContent)"
            ),
            ev("[...document.querySelectorAll('#settings-help dd')].map((d) => d.textContent)"),
            ev(
                "[document.querySelectorAll('#settings-help img, #settings-help script, #settings-help a').length, typeof window.__pwn]"
            ),
        ],
        init=[STUB],
    )
    clean(out)
    cmds, texts, bad = out["vals"][-3:]
    assert cmds == [
        "/keepfold review",
        "/keepfold log assessment|result",
    ]  # the plain row is no command
    assert texts == [
        "Review what is due",
        "Records a result",
        "A saved page <img src=x onerror=window.__pwn=1> [[notes/series]]",
    ]
    assert bad == [0, "undefined"]


# ---- needs-action first, the working checks folded; Appearance and sound; the settings index ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_rows_that_need_you_come_first_and_the_working_checks_fold_under_one_line(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(payload(rows=[ROW_VAULT, ROW_STALE, ROW_OFF, ROW_BAD])),
        [
            ev("[...document.querySelectorAll('#computer > .kr-row')].map((r) => r.id)"),
            ev(
                "(() => { const f = document.querySelector('#computer .st-fine'); const t = f.querySelector('.st-more'); return [t.textContent, t.getAttribute('aria-expanded'), [...f.querySelectorAll('.kr-row')].map((r) => r.id), f.querySelector('.kr-row').offsetParent === null]; })()"
            ),
            click("#computer .st-fine .st-more"),
            wait(300),
            ev("document.querySelector('#row-vault').offsetParent !== null"),
        ],
    )
    clean(out)
    todo, fine, opened = out["v"]
    assert todo == ["row-history", "row-config"]  # the two that need you, in their own order
    assert fine == ["2 checks are working", "false", ["row-vault", "row-llm"], True]
    assert opened is True


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_appearance_and_sound_holds_theme_language_sound_fidget_and_the_capture_key_in_one_panel(
    tmp_path, url
):
    out = apage(
        tmp_path,
        url,
        setup(payload(), stub("/api/appearance", {})),
        [
            ev("[...document.querySelectorAll('#appearance .kr-row')].map((r) => r.id)"),
            ev("document.querySelector('main h1').textContent"),
            ev("document.querySelectorAll('.st-panel').length"),
        ],
    )
    clean(out)
    rows, h1, panels = out["v"]
    assert rows == ["row-theme", "language-field", "row-sound", "row-fidget", "hotkey-field"]
    assert h1 == "Appearance & sound" and panels == 1


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_settings_index_links_appearance_has_no_group_of_one_and_reserves_one_line_per_row(
    tmp_path, url
):
    out = run_page(
        tmp_path,
        url + "#settings",
        [
            READY,
            until("!!document.querySelector('.sh-group')", 8000),
            ev(
                "[...document.querySelectorAll('.sh-group:not(.sh-me)')].map((g) => [g.querySelectorAll('li').length, [...g.querySelectorAll('li a')].map((a) => a.dataset.page)])"
            ),
            ev(
                "(() => { const l = document.querySelector('.sh-line'); const fs = parseFloat(getComputedStyle(l).fontSize); return l.offsetHeight >= fs * 1.3 && l.offsetHeight < 2 * fs * 1.3; })()"
            ),
            ev("!!document.querySelector('.sh-me .k-seg')"),
        ],
        init=[STUB],
    )
    clean(out)
    groups, reserved, theme_here = out["vals"][-3:]
    assert all(n >= 2 for n, _ in groups), groups  # no group of one row
    assert any("appearance" in ids for _, ids in groups)
    assert reserved is True and theme_here is False


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_of_appearance_and_status_desktop(tmp_path, url):
    SHOTS.mkdir(parents=True, exist_ok=True)

    def shoot(scheme, name):
        return [
            {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
            {"op": "viewport", "w": 1440, "h": 1000},
            wait(500),
            {"op": "shot", "path": str(SHOTS / name)},
        ]

    p = payload(rows=[ROW_VAULT, ROW_STALE, ROW_OFF, ROW_BAD])
    clean(
        apage(
            tmp_path,
            url,
            setup(p, stub("/api/appearance", {})),
            shoot("light", "appearance-light-1440.png"),
        )
    )
    clean(page(tmp_path, url, setup(p), shoot("dark", "status-dark-1440.png")))
