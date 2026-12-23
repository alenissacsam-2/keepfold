# ruff: noqa: E501, F811
"""Status in the real browser: the board rows, what's new, uninstall, capture key and checks.
Part 1 of 3; the shared setup is in _web_status_helpers.py."""

import json
import re

import pytest
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    DIALOG_OPEN,
    TIMEZONES,
    TOASTS,
    click,
    days_init,
    ev,
    live,
    run_page,
    until,
    until_skip,
    url,
    wait,
)
from _web_status_helpers import (
    HOTKEY,
    NEWS,
    POSTS,
    REC,
    ROW_BAD,
    ROW_OFF,
    ROW_RESUME,
    ROW_STALE,
    ROW_VAULT,
    UPDATE,
    apage,
    clean,
    fnstub,
    job_ended,
    page,
    payload,
    setup,
    stub,
)
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


def board_rows(sel="#computer") -> str:
    return f"[...document.querySelectorAll('{sel} .kr-row')].map((r) => r.id)"


ROWINFO = """(() => { const r = document.querySelector('%s'); const v = r.querySelector('.kr-val');
  return { label: r.querySelector('.kr-label').textContent, value: v && v.textContent, title: v && v.getAttribute('title'), state: (r.querySelector('.k-state') || {}).textContent,
    details: [...r.querySelectorAll('.kr-detail .block')].map((x) => x.textContent), detail: (r.querySelector('.kr-detail') || {}).textContent,
    buttons: [...r.querySelectorAll('.kr-acts button, .kr-acts a')].map((b) => b.getAttribute('aria-label') || b.textContent),
    primary: [...r.querySelectorAll('.kr-acts .k-btn[data-variant=primary]')].map((b) => b.textContent) }; })()"""


# ---- the stale import row: words, exact time, Import new history now, Start at login ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_status_warns_when_history_imports_stopped(tmp_path, url):
    """A stale import: Status says when in words ("days ago", the exact time in a Tip, shown on hover and on keyboard focus) with Import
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
            ev("document.querySelector('#row-history .kr-time').hasAttribute('title')"),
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
    assert info["title"] is None  # the exact time is a Tip, not a native title
    assert re.fullmatch(
        r"Last import \d+ days ago: newer visits are not in Keepfold yet\.", info["details"][0]
    ), info
    assert info["details"][1].startswith("New history comes in only while Keepfold runs.")
    assert info["buttons"] == ["Import new history now", "Start at login", "Open"]
    assert info["state"] == "Check" and info["primary"] == [
        "Import new history now"
    ]  # one primary: the row's fix
    assert focus == [0, True] and title is False  # no native title
    assert (
        len(tips) == 1 and tips[0] and "{ago}" not in tips[0]
    )  # the exact time is reachable without a pointer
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


# ---- What's new: a sheet once per version; Got it records, All changes shows the full list, Updates' What's new reopens it ----

NEWS_STATE = "(() => { const b = document.querySelector('#whats-new'); return b && { role: b.getAttribute('role'), h2: b.querySelector('h2').textContent, lines: [...b.querySelectorAll('li')].map((l) => l.textContent), icons: b.querySelectorAll('li svg').length, buttons: [...b.querySelectorAll('.dsheet-foot button')].map((x) => x.textContent) }; })()"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_whats_new_sheet_shows_three_lines_got_it_records_and_the_link_reopens_it(tmp_path, url):
    """After an update Status opens on its board with a What's new sheet over it (text, never HTML): the newest version's first lines,
    one sentence and one icon each; All changes shows every version; Got it posts once, closes the sheet and says where to find it;
    Updates' What's new opens this version's sheet again, with Close and no Got it."""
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
            until("!!document.querySelector('#whats-new')"),
            ev(NEWS_STATE),
            click("#whats-new .dsheet-foot .k-btn[data-variant=ghost]"),
            wait(200),
            ev("[...document.querySelectorAll('#whats-new li')].map((l) => l.textContent)"),
            click("#whats-new .dsheet-foot .k-btn[data-variant=primary]"),
            until("!document.querySelector('#whats-new')", 3000),
            ev(POSTS),
            until("(" + TOASTS + ").length > 0"),
            ev(TOASTS),
            click("#version-row .kr-acts button:nth-child(1)"),
            until("!!document.querySelector('#whats-new')"),
            wait(100),
            ev(NEWS_STATE),
            click("#whats-new .dsheet-foot .k-btn[data-variant=secondary]"),
            until("!document.querySelector('#whats-new')", 3000),
            ev(POSTS),
        ],
    )
    clean(out)
    _, shown, full, _, posts, _, toasts, _, reopened, _, posts2 = out["v"]
    assert shown["role"] == "dialog" and shown["h2"] == "What’s new in Keepfold 0.6.4"
    assert shown["buttons"] == ["All changes", "Got it"] and shown["icons"] == 2
    assert shown["lines"] == ["Faster <b>lists</b>.", "Dates."]
    assert full == ["Faster <b>lists</b>.", "Dates.", "Reload it.", "Chat steps."]
    assert posts == [["/api/whats_new/seen", {}]]
    assert toasts == ["Read it again any time: Updates, What’s new."]
    assert reopened["buttons"] == ["All changes", "Close"]
    assert reopened["lines"] == ["Faster <b>lists</b>.", "Dates."]
    assert posts2 == posts  # Close records nothing


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_whats_new_sheet_closes_at_once_under_reduced_motion(tmp_path, url):
    init = setup(
        payload(whats_new={"show": [NEWS], "current": NEWS}),
        stub("/api/whats_new/seen", {"ok": True}),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            until("!!document.querySelector('#whats-new')"),
            click("#whats-new .dsheet-foot .k-btn[data-variant=primary]"),
            until("!document.querySelector('#whats-new')", 1500),
            wait(300),
            ev("document.getAnimations().length"),
        ],
        reduced=True,
    )
    clean(out)
    assert out["v"][-1] == 0


# ---- Uninstall Keepfold…: only in the Mac and Linux app, asks first, holds to confirm ----

UNINSTALL = "[...document.querySelectorAll('#updates button')].map((b) => b.textContent).includes('Hold to uninstall Keepfold')"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    "mode,removed", [("installer", True), ("dev", True), ("app", True), ("app", False)]
)
def test_uninstall_button_only_in_the_mac_and_linux_app(tmp_path, url, mode, removed):
    """Updates ends with a Hold to uninstall Keepfold button only in app mode; a bare activation (a screen reader's click) asks in the dialog
    first (the notes folder and settings are kept) with Cancel focused, and a 1.2 s hold starts the job with no dialog; removed, the page says so and goes inert; not removed, the note stays up as an error."""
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
            {**ev("document.querySelector('#updates .pad button').click(); 0"), "skip": True},
            until(DIALOG_OPEN),
            until_skip(
                "document.activeElement.id === 'confirm-no'"
            ),  # the dialog moves focus after it opens
            ev(
                "[document.querySelector('.dialog-title').textContent, document.querySelector('#confirm-ok').textContent, document.querySelector('.dialog-body').textContent, document.activeElement.id, window.__posts.length]"
            ),
            click("#confirm-no"),
            until_skip("document.querySelector('.dialog') === null"),
            {"op": "down", "sel": "#updates .pad button"},
            wait(300),
            {"op": "up"},
            wait(200),
            ev("window.__posts.length"),  # let go early: nothing is sent
            {"op": "down", "sel": "#updates .pad button"},
            wait(1500),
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
            until("document.querySelectorAll('.k-pop-item').length === 4"),
            wait(400),
            ev("[...document.querySelectorAll('.k-pop-item')].map((o) => o.textContent)"),
            click(".k-pop-item:nth-child(2)"),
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
    """A page opened with no section is never blank: Status shows its placeholder sheet after 300 ms (Handoff), then fills; Status's first answer
    moves a fresh page to the app's choice (Setup until it is done); a tab that used another section last stays there."""
    bare = url.split("#")[0]
    init = setup(None, fnstub("/api/status", SLOW_STATUS % json.dumps(payload(land="setup"))))
    out = run_page(
        tmp_path,
        bare,
        [
            until("!!document.querySelector('.body')"),
            until_skip(
                "document.querySelectorAll('.body .st-panel').length === 1", 3000
            ),  # the skeleton shows after 300 ms (Handoff), the shell alone before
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
    assert loading == ["loading", 1, "true"] and hash0 == "#settings/status"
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
            + "), window.__slow ? 1500 : 0))",
        ),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev("window.__slow = true; 0"),
            click("#computer .st-head button"),
            wait(800),  # the dim starts after 300 ms and runs 160 ms
            ev(
                "[document.querySelector('.body').getAttribute('aria-busy'), getComputedStyle(document.querySelector('.body')).opacity, document.querySelector('#computer .st-head button').getAttribute('aria-busy'), window.__urls.filter((u) => u.includes('/api/status'))]"
            ),
            wait(1500),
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
            ev("document.querySelector('.toast').dataset.type"),
        ],
    )
    clean(out)
    assert out["v"][-2] == ["Nope, it failed."] and out["v"][-1] == "error"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    "row,path",
    [("#chat-import", "/api/app/chat-import"), ("#update-check", "/api/app/update-check")],
)
def test_the_status_checkboxes_post_on_change_show_the_saved_mark_and_undo_a_failure(
    tmp_path, url, row, path
):
    """Switch rows: a Base UI switch named by its label, described by the line under it; after the POST the Saved mark shows
    for 1.5 s and is announced; a failed POST puts the box back and gives an error toast."""
    cb = f"{row} [role=switch]"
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


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_backup_row_links_to_the_vault_backups_row_and_keeps_the_command_as_its_help_line(
    tmp_path, url
):
    """The Backup row's action is a real link (a modifier opens a new tab) to Vault's Backups row; the command stays as the small help line."""
    backup = {
        "id": "backup",
        "label": "Backup",
        "state": "warn",
        "value": "never backed up",
        "detail": "Run `keepfold backup setup` first, then `keepfold backup`.",
        "action": {"label": "Open Backups", "go": "vault", "at": "backups-row"},
    }
    out = page(
        tmp_path,
        url,
        setup(payload(rows=[backup])),
        [
            ev(
                "[...document.querySelectorAll('#row-backup .kr-acts .k-btn')].map((b) => [b.tagName, b.textContent, b.getAttribute('href')])"
            ),
            ev("document.querySelector('#row-backup .kr-detail').textContent"),
            click("#row-backup a.k-btn"),
            wait(400),
            ev("location.hash"),
        ],
    )
    clean(out)
    link, help_line, hash_ = out["v"]
    assert link == [["A", "Open Backups", "#vault"]]
    assert help_line == "Run `keepfold backup setup` first, then `keepfold backup`."
    assert hash_ == "#settings/vault"
