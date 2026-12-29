# ruff: noqa: E501, F811
"""Connect AI apps in the real browser: the rows, the plan, apply, undo, the skill and the packs.
Part 1 of 2; the shared setup is in _web_connect_helpers.py."""

import json
import sys

import pytest
from _web_connect_helpers import (
    DONE,
    GEN,
    PASTE,
    SKILL_URL,
    UNDO_BTN,
    cb,
    connect_payload,
    cpage,
)
from _web_egress_helpers import clean
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    DIALOG_OPEN,
    TOASTS,
    click,
    ev,
    key,
    live,
    until,
    until_skip,
    url,
    wait,
)
from _web_status_helpers import fnstub, job_ended
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


POSTS = "window.__posts"


GETS = "window.__urls.filter((u) => u === 'GET /api/connect').length"


APPS = """[...document.querySelectorAll('#connect-apps .cn-t')].map((r) => { const c = r.querySelector('.kr-row [role=checkbox]'), d = document.getElementById(c.getAttribute('aria-describedby')), tag = r.querySelector('.cn-tag'), pv = r.querySelector('.cn-nest [role=checkbox]');
  return { id: r.dataset.id, label: r.querySelector('.kr-head span[id$="-l"]').textContent, input: r.querySelector('.kr-row input[type=checkbox]').id, checked: c.getAttribute('aria-checked'), disabled: c.getAttribute('aria-disabled'), off: r.hasAttribute('data-off'),
    tag: tag && tag.textContent, glyph: tag && [tag.querySelectorAll('circle').length, tag.querySelectorAll('path').length], sub: [...d.querySelectorAll('.block')].map((x) => x.textContent),
    buttons: [...r.querySelectorAll(':scope > .kr-row .kr-acts button')].map((b) => b.getAttribute('aria-label') || b.textContent), pv: pv && [pv.getAttribute('aria-checked'), r.querySelector('.cn-nest .kr-head span[id$="-l"]').textContent, r.querySelector('.cn-nest input').id, getComputedStyle(r.querySelector('.cn-nest')).marginLeft] }; })"""


# ---- AI apps: one settings row per target ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_each_app_is_a_row_with_a_box_tags_a_reason_paste_text_and_a_private_row_and_the_ones_not_found_are_one_folded_group_of_names(
    tmp_path, url
):
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [
            ev(APPS),
            ev("document.querySelector('#connect-apps .st-note').textContent"),
            ev(
                "getComputedStyle(document.querySelector('#connect-apps .st-note .num')).fontVariantNumeric"
            ),
            ev("document.querySelector('#connect-apps .cn-foot').textContent"),
            ev(
                "[...document.querySelectorAll('#connect-apps .st-head .k-btn')].map((b) => [b.textContent, b.dataset.variant === 'primary'])"
            ),
            ev("document.querySelectorAll('#connect-apps .k-btn[data-variant=primary]').length"),
            ev(
                "(() => { const g = document.querySelector('#connect-missing'); return [g.querySelector('.st-more').textContent, g.querySelector('.st-more').getAttribute('aria-expanded'), [...g.querySelectorAll('li')].map((l) => l.textContent), g.querySelectorAll('input, button:not(.st-more)').length]; })()"
            ),
        ],
    )
    clean(out)
    apps, note, tab, foot, band, primaries, missing = out["v"]
    assert [a["id"] for a in apps] == [
        "claude-desktop",
        "claude-code",
        "lmstudio",
        "zed",
    ]  # the apps on this computer are full rows, in their order
    assert missing == ["Not found on this computer (1)", "false", ["Cursor"], 0]  # names only
    by = {a["id"]: a for a in apps}
    assert (
        note == "4 found, 2 connected" and "tabular-nums" in tab
    )  # today's text, in tabular figures
    assert (
        band == [["Apply…", False]] and primaries == 0
    )  # Apply… leads only once a box differs from what is connected
    assert all(a["input"] == f"cb-{a['id']}" for a in apps)
    d = by["claude-desktop"]  # stale: the half glyph and "Out of date", never "Connected" beside it
    assert (d["label"], d["checked"], d["tag"], d["glyph"]) == (
        "Claude Desktop",
        "true",
        "Out of date",
        [1, 1],
    )
    assert d["sub"] == [
        "Its Keepfold entry is out of date (another folder or program). Apply updates it.",
        PASTE,
    ]
    assert d["buttons"] == ["Copy instructions"]
    c = by["claude-code"]  # connected: the filled glyph, and Undo (named for the app)
    assert (c["tag"], c["glyph"], c["sub"], c["buttons"]) == (
        "Connected",
        [2, 0],
        ["Keepfold is connected."],
        ["Undo the last change to Claude Code"],
    )
    lm = by["lmstudio"]  # found, not connected: no tag; the private opt-in is a nested row
    assert (lm["checked"], lm["tag"], lm["sub"]) == (
        "false",
        None,
        ["Found on this computer; not connected."],
    )
    assert lm["pv"] == [
        "false",
        "Include private browsing search (this computer only)",
        "pv-lmstudio",
        "32px",
    ]
    assert (
        foot
        == "Apply shows the exact files first. Backups are named <file>.keepfold-<date>.bak, next to each file."
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_what_this_changes_lists_the_files_and_the_snippet_or_the_commands_and_a_vaultless_page_says_to_set_up_first(
    tmp_path, url
):
    steps = []
    for i in ("claude-desktop", "claude-code", "zed"):
        steps += [click(f"#connect-apps .cn-t[data-id={i}] .st-more"), wait(350)]
    panel = "(i) => { const t = document.querySelector('#connect-apps .cn-t[data-id=' + i + ']'), p = t.querySelector('.cn-panel'); return p && { open: t.querySelector('.st-more').getAttribute('aria-expanded'), ps: [...p.querySelectorAll(':scope > p')].map((x) => x.textContent), files: [...p.querySelectorAll('.cn-files li code')].map((x) => x.textContent), pre: [...p.querySelectorAll('.st-code pre')].map((x) => x.textContent), copy: [...p.querySelectorAll('.st-code button')].map((b) => b.textContent), font: p.querySelector('pre') && getComputedStyle(p.querySelector('pre')).fontFamily }; }"
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        steps
        + [
            ev(f"({panel})('claude-desktop')"),
            ev(f"({panel})('claude-code')"),
            ev(f"({panel})('zed')"),
        ],
    )
    clean(out)
    d, c, z = out["v"]
    assert d["open"] == "true" and d["files"] == ["C:\\Users\\me\\claude-desktop.json"]
    assert (
        d["ps"] == ["Files:", "The entry Keepfold adds:", "Restart it after Apply."]
        and d["pre"] == ['{"mcpServers": {"keepfold": {"command": "keepfold"}}}']
        and d["copy"] == ["Copy"]
    )
    assert "monospace" in d["font"] or "Consolas" in d["font"]
    assert c["ps"][1] == "Commands Keepfold runs:" and c["pre"] == [
        "claude plugin install keepfold"
    ]  # Claude Code's plugin route shows commands
    assert (
        z["files"] == []
        and z["ps"] == ["Set up a notes folder first; the entry points at it."]
        and z["pre"] == []
    )  # no snippet yet
    # no notes folder: the footer says so, and there are no packs or profiles boards
    out = cpage(
        tmp_path,
        url,
        connect_payload(vault=False, packs=None, profiles=None, scopes=None),
        [
            ev("document.querySelector('#connect-apps .cn-foot').textContent"),
            ev("[...document.querySelectorAll('main .st-panel h2')].map((h) => h.textContent)"),
        ],
    )
    clean(out)
    assert out["v"][0] == "Set up a notes folder first (Setup); each entry points at it."
    assert out["v"][1] == [
        "Before you connect an app",
        "AI apps",
        "Paste this into your agent",
        "What cloud AI apps see",
        "Claude Desktop skill",
        "Borrowed this week",
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_on_a_phone_apply_sits_in_a_bar_above_the_tab_bar_while_something_is_ticked(tmp_path, url):
    """U2-16: the primary Apply is never 15 rows away. Under 768 px a ticked box moves it to a sticky bar (with how many changes wait) and
    unticking it puts it back in the heading; on a wide screen there is no bar."""
    probe = "(() => { const b = document.querySelector('#connect-bar'); return [b === null ? null : [b.textContent, getComputedStyle(b).position, b.querySelector('.k-btn').dataset.variant], document.querySelectorAll('#connect-apps .st-head .k-btn').length]; })()"
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [
            {"op": "viewport", "w": 375, "h": 812, "skip": True},
            wait(300),
            ev(probe),
            click(cb("zed")),
            wait(200),
            ev(probe),
            click("#connect-bar .k-btn"),
            until_skip(DIALOG_OPEN),
            ev("document.querySelector('.dialog-title').textContent"),
            click("#confirm-no"),
            wait(300),
            click(cb("zed")),
            wait(200),
            ev(probe),
        ],
    )
    clean(out)
    start, ticked, title, back = out["v"]
    assert start == [None, 1]  # nothing ticked: Apply… in the heading, no bar
    assert ticked == [["1 change readyApply…", "sticky", "primary"], 0]
    assert title == "Apply these changes?"
    assert back == [None, 1]
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [click(cb("zed")), wait(200), ev(probe)],
    )
    clean(out)
    assert out["v"][0] == [None, 1]  # a wide screen keeps Apply in the heading


# ---- Apply: plan, a confirm that lists the exact files, then the job ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_apply_posts_the_plan_with_every_box_confirms_the_exact_files_then_runs_the_job_and_the_page_reads_again(
    tmp_path, url
):
    base = connect_payload()
    done = job_ended("Connecting AI apps", "connect", result=DONE)
    after = {
        **base,
        "targets": [
            base["targets"][0],
            {**base["targets"][1], "stale": False},
            *base["targets"][2:],
        ],
    }
    # the job's answer and the page's next answer (Claude Desktop in date) appear once Apply posted
    more = [
        fnstub(
            "/api/connect/apply",
            "() => { window.__stub['/api/job'] = "
            + json.dumps(done)
            + "; window.__stub['/api/connect'] = "
            + json.dumps(after)
            + "; return {job: true}; }",
        )
    ]
    out = cpage(
        tmp_path,
        url,
        base,
        [
            click(cb("claude-code")),
            click(cb("lmstudio")),
            click("#connect-apps .cn-nest [role=checkbox]"),
            wait(100),
            ev(POSTS),
            click("#connect-apps .st-head .k-btn"),
            until(DIALOG_OPEN),
            ev(
                "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body .soft').textContent, document.querySelector('.dialog-body .cn-chg').tabIndex, document.activeElement.id, [...document.querySelectorAll('.dialog-body .cn-chg li')].map((l) => [...l.children].map((c) => c.textContent)), [...document.querySelectorAll('.dialog-actions .k-btn')].map((b) => b.textContent)]"
            ),
            ev(
                "(() => { const l = document.querySelector('.cn-chg'), s = getComputedStyle(l); return [l.getBoundingClientRect().height <= innerHeight * 0.5 + 1, s.overflowY, s.maxHeight, getComputedStyle(l.querySelector('code')).fontFamily]; })()"
            ),
            click("#confirm-ok"),
            until("!!document.querySelector('#connect-last')", 6000),
            wait(700),
            ev(POSTS),
            ev(GETS),
            ev(TOASTS),
            ev("document.querySelector('#connect-last').textContent"),
            ev("document.querySelector('#connect-last .st-note').textContent"),
            ev(
                "(() => { const t = document.querySelector('#connect-apps .cn-t[data-id=claude-desktop] .cn-tag'); return [t.textContent, document.querySelector('.dialog') === null, document.querySelector('#connect-apps .st-note').textContent]; })()"
            ),
        ],
        *more,
    )
    clean(out)
    v = out["v"]
    want = {
        "claude-desktop": True,
        "claude-code": False,
        "lmstudio": "private",
        "zed": False,
    }  # Cursor is not found: left out; LM Studio's private box makes it private
    assert v[0] == []  # ticking a box sends nothing: Apply is what changes anything
    title, lead, tab, focus, lines, buttons = v[2]
    assert (
        title == "Apply these changes?"
        and lead == "Keepfold will change these files, backing each one up first:"
        and tab == 0
    )
    assert focus == "confirm-ok" and buttons == ["Cancel", "Apply"]
    assert lines == [
        ["Update", "Claude Desktop", "C:\\Users\\me\\claude_desktop_config.json"],
        ["Remove", "Claude Code", "C:\\Users\\me\\.claude.json"],
        ["Add", "LM Studio", "C:\\Users\\me\\.lmstudio\\mcp.json", "with private search"],
    ]
    assert v[3][0] is True and v[3][1] == "auto" and ("mono" in v[3][3] or "Consolas" in v[3][3])
    assert [p for p in v[5] if p[0].startswith("/api/connect/")] == [
        ["/api/connect/plan", {"want": want}],
        ["/api/connect/apply", {"want": want}],
    ]  # one plan, one apply, the same boxes
    assert v[6] == 2  # the page, then again once the job ended
    assert any(
        "Claude Desktop loads Keepfold only when it starts" in t for t in v[7]
    )  # Claude Desktop changed: the restart toast
    assert (
        v[8].startswith("Last action: Connecting AI apps")
        and "Next: restart Claude Desktop" in v[8]
        and "Update" in v[8]
        and "LM Studio" in v[8]
        and v[9] == "finished"
    )
    assert v[10] == ["Connected", True, "4 found, 2 connected"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_apply_with_nothing_to_change_a_failed_plan_cancel_and_the_move_screen_send_nothing_more(
    tmp_path, url
):
    boom = {"status": 400, "json": {"error": "boom /api/connect/plan"}}
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [
            # Cancel and Esc: the plan was asked, nothing applied
            click("#connect-apps .st-head .k-btn"),
            until(DIALOG_OPEN),
            click("#confirm-no"),
            wait(500),
            click("#connect-apps .st-head .k-btn"),
            until(DIALOG_OPEN),
            key("Escape", "Escape", 27),
            wait(500),
            ev(
                "[window.__posts.map((p) => p[0]), !!document.querySelector('.dialog'), document.activeElement.textContent]"
            ),
            # the server says nothing would change
            {
                "op": "eval",
                "js": "window.__stub['/api/connect/plan'] = {rows: []}; 0",
                "skip": True,
            },
            click("#connect-apps .st-head .k-btn"),
            wait(500),
            ev(TOASTS),
            # a failed plan is an error toast
            {
                "op": "eval",
                "js": "window.__stub['/api/connect/plan'] = " + json.dumps(boom) + "; 0",
                "skip": True,
            },
            click("#connect-apps .st-head .k-btn"),
            wait(500),
            ev(TOASTS),
            ev("!!document.querySelector('.toast-ic')"),
            # a Mac app running from a temporary place: the Move screen; Move posts /api/app/move
            {
                "op": "eval",
                "js": "window.__stub['/api/connect/plan'] = {move: true}; window.__stub['/api/app/move'] = {ok: true}; 0",
                "skip": True,
            },
            click("#connect-apps .st-head .k-btn"),
            until(DIALOG_OPEN),
            ev(
                "[document.querySelector('.dialog-title').textContent, [...document.querySelectorAll('.dialog-body p')].map((p) => p.textContent), document.querySelector('#confirm-ok').textContent]"
            ),
            click("#confirm-ok"),
            wait(500),
            ev(TOASTS),
            ev("window.__posts.map((p) => p[0])"),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[2] == [
        ["/api/connect/plan", "/api/connect/plan"],
        False,
        "Apply…",
    ]  # two plans and no apply; Cancel and Esc hand focus back to the button
    assert v[3] == ["Nothing to change."]
    assert v[4] == ["boom /api/connect/plan"] and v[5] is True
    title, body, ok = v[7]
    assert (
        title == "Move Keepfold to Applications"
        and ok == "Move"
        and body[0].startswith("Keepfold is running from a temporary place")
    )
    # the failed-plan error toast keeps its slot (up to 6 s): an info toast joins it, never replaces it
    assert (
        [m for m in v[8] if m != "boom /api/connect/plan"]
        == ["Keepfold is reopening from Applications."]
        and v[9][-1] == "/api/app/move"
        and "/api/connect/apply" not in v[9]
    )


# the last dialog has finished closing: a click on Undo while it closes opens nothing (macOS CI)
GONE = "!document.querySelector('.dialog')"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_undo_opens_on_cancel_lists_the_files_to_restore_sends_only_the_id_and_says_how_many_came_back(
    tmp_path, url
):
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [
            click(UNDO_BTN),
            until(DIALOG_OPEN),
            ev(
                "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body .soft').textContent, document.activeElement.id, [...document.querySelectorAll('.dialog-body .cn-chg li')].map((l) => [...l.children].map((c) => c.textContent)), [...document.querySelectorAll('.dialog-actions .k-btn')].map((b) => [b.textContent, b.className.includes('hold')]), !!document.querySelector('.hold-hint')]"
            ),
            key("Escape", "Escape", 27),
            until_skip(
                "!document.querySelector('.dialog') && document.activeElement.getAttribute('aria-label') === 'Undo the last change to Claude Code'"
            ),
            ev("[window.__posts.length, document.activeElement.getAttribute('aria-label')]"),
            click(UNDO_BTN),
            until(DIALOG_OPEN),
            click("#confirm-no"),
            wait(500),
            ev("window.__posts.length"),
            until_skip(GONE),
            click(UNDO_BTN),
            until(DIALOG_OPEN),
            click("#confirm-ok"),
            until_skip(f"window.__posts.length === 1 && {GETS} === 2 && {TOASTS}.length === 1"),
            ev(POSTS),
            ev(TOASTS),
            ev(GETS),
            {
                "op": "eval",
                "js": "window.__stub['/api/connect/undo'] = {ok: true, rows: [{change: 'update', file: 'x'}]}; 0",
                "skip": True,
            },
            until_skip(GONE),
            click(UNDO_BTN),
            until(DIALOG_OPEN),
            click("#confirm-ok"),
            until_skip(
                "[...document.querySelectorAll('.toast:not([data-ending-style])')].some((t) => t.querySelector('.toast-msg').textContent === 'Restored a file.')"
            ),
            ev(TOASTS),
        ],
    )
    clean(out)
    v = out["v"]
    title, lead, focus, lines, buttons, hold = v[1]
    assert title == "Undo the last change to Claude Code?" and lead.startswith(
        "Keepfold puts these files back as they were before its last change."
    )
    assert (
        focus == "confirm-no"
        and buttons == [["Cancel", False], ["Restore", False]]
        and hold is False
    )  # opens on Cancel; Undo is not on the hold list
    assert lines == [
        ["Restore", "C:\\Users\\me\\.claude.json", "backup from 2026-12-01 10:00:00"],
        ["Restore", "C:\\Users\\me\\.claude\\CLAUDE.md", "backup from 2026-12-01 10:00:01"],
    ]
    assert v[2] == [
        0,
        "Undo the last change to Claude Code",
    ]  # Esc sends nothing and focus goes back to the button
    assert v[4] == 0  # Cancel sends nothing
    assert v[6] == [
        ["/api/connect/undo", {"id": "claude-code"}]
    ]  # the app id only: it never names a file
    assert v[7] == ["Restored 2 files."] and v[8] == 2  # then the page reads again
    assert v[10] == ["Restored a file."]


# ---- What cloud AI apps see, Claude Desktop skill ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_id_switch_asks_before_showing_ids_posts_hide_ids_undoes_and_reads_again(tmp_path, url):
    box = "#connect-see [role=switch]"
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [
            ev(
                f"[document.querySelector('{box}').getAttribute('aria-checked'), document.querySelector('{box}').closest('.kr-row').querySelector('.kr-head').textContent, document.querySelector('#connect-see .kr-detail').textContent, document.querySelector('#connect-see input').id, document.querySelectorAll('#connect-see .k-btn:not(.toast .k-btn)').length]"
            ),
            click(box),  # off shows the numbers to cloud apps: it asks first
            until_skip("!!document.querySelector('#confirm-ok')"),
            ev("[document.querySelector('.dialog-title').textContent, window.__posts.length]"),
            click("#confirm-ok"),
            wait(500),
            ev(
                f"[window.__posts, !!document.querySelector('#connect-see .saved'), document.querySelector('{box}').getAttribute('aria-checked')]"
            ),
            ev(TOASTS),
            ev(GETS),
            click(".toast .k-btn"),  # Undo
            wait(500),
            ev(f"[window.__posts, document.querySelector('{box}').getAttribute('aria-checked')]"),
        ],
    )
    clean(out)
    v = out["v"]
    assert (
        v[0][:2] == ["true", "Hide ID numbers from cloud AI apps"]
        and v[0][2].startswith("On (the default): Aadhaar, PAN, passport and card numbers")
        and v[0][3] == "c-ids"
    )
    assert v[0][4] == 0  # no Save button: the switch applies by itself
    assert v[1] == ["Show ID numbers to cloud AI apps?", 0]  # nothing posted before the yes
    assert v[2] == [[["/api/privacy", {"hide_ids": False}]], False, "false"]  # the toast says Saved
    assert v[3] == ["Saved."] and v[4] == 2
    assert v[5] == [
        [["/api/privacy", {"hide_ids": False}], ["/api/privacy", {"hide_ids": True}]],
        "true",
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_skill_row_opens_and_copies_the_zip_or_links_to_the_download_and_a_stale_copy_carries_the_half_glyph(
    tmp_path, url
):
    out = cpage(
        tmp_path,
        url,
        connect_payload(
            skill_stale=[
                "The copy in C:\\Users\\me\\.claude\\skills is 0.6.1; this Keepfold is 0.7.0."
            ]
        ),
        [
            ev(
                "[...document.querySelectorAll('#connect-skill .kr-row')].map((r) => ({label: r.querySelector('.kr-label').textContent, val: (r.querySelector('.kr-val') || {}).textContent, detail: r.querySelector('.kr-detail').textContent, buttons: [...r.querySelectorAll('.kr-acts button, .kr-acts a')].map((b) => b.getAttribute('aria-label') || b.textContent), half: r.querySelectorAll('.k-state path').length, state: (r.querySelector('.k-state') || {}).textContent}))"
            ),
            click("#connect-skill button[aria-label^='Open folder']"),
            wait(200),
            click("#connect-skill .kr-acts button:nth-of-type(2)"),
            wait(300),
            ev("[window.__posts, window.__copied]"),
        ],
    )
    clean(out)
    row, stale = out["v"][0]
    assert (
        row["label"] == "keepfold-skill.zip"
        and row["val"] == "C:\\Keepfold\\dist\\keepfold-skill.zip"
        and row["buttons"] == ["Open folder: Claude Desktop skill", "Copy"]
    )
    assert (
        row["detail"].startswith(
            "Skills cannot be installed by file. In Claude Desktop, open Settings"
        )
        and "First turn on Code execution and file creation on that page, then upload this zip under Skills"
        in row["detail"]
    )
    assert (
        stale["label"] == "A skill copy is older than this Keepfold"
        and stale["half"] == 1
        and stale["state"] == "Check"
        and stale["detail"].startswith("The copy in")
    )
    assert out["v"][1] == [
        [["/api/open", {"what": "skill_zip"}]],
        ["C:\\Keepfold\\dist\\keepfold-skill.zip"],
    ]
    # not built here: a download link, an ordinary external link, drawn only for an http(s) address
    out = cpage(
        tmp_path,
        url,
        connect_payload(skill_zip_found=False),
        [
            ev(
                "[...document.querySelectorAll('#connect-skill a')].map((a) => [a.textContent, a.getAttribute('href'), a.target, a.rel, a.getAttribute('aria-label'), a.dataset.variant, !!a.querySelector('svg')])"
            ),
            ev("document.querySelectorAll('#connect-skill .kr-val').length"),
        ],
    )
    clean(out)
    assert (
        out["v"][0]
        == [
            [
                "Download keepfold-skill.zip",
                SKILL_URL,
                "_blank",
                "noopener noreferrer",
                "Download keepfold-skill.zip, opens a website",
                "secondary",
                True,
            ]
        ]
        and out["v"][1] == 0
    )
    out = cpage(
        tmp_path,
        url,
        connect_payload(skill_zip_found=False, skill_url="javascript:alert(1)"),
        [ev("document.querySelectorAll('#connect-skill a').length")],
    )
    clean(out)
    assert out["v"][0] == 0


# ---- Context packs ----

PACKS = """[...document.querySelectorAll('#connect-packs .kr-row')].map((r) => ({ label: r.querySelector('.kr-label').textContent, count: (r.querySelector('.kr-val') || {}).textContent || null, countFont: r.querySelector('.kr-val .num') && getComputedStyle(r.querySelector('.kr-val .num')).fontVariantNumeric,
  detail: (r.querySelector('.kr-detail').firstElementChild || r.querySelector('.kr-detail')).textContent, stale: (r.querySelector('.cn-stale') || {}).textContent || null,
  chips: [...r.querySelectorAll('.st-chips button')].map((b) => [b.textContent, b.getAttribute('aria-pressed')]), group: (r.querySelector('.st-chips') || {}).ariaLabel || (r.querySelector('.st-chips') && r.querySelector('.st-chips').getAttribute('aria-label')),
  buttons: [...r.querySelectorAll('.kr-acts button')].map((b) => b.textContent), area: !!r.querySelector('textarea') }))"""


AREA = "(() => { const a = document.querySelector('#pack-general textarea'); return a && [a.readOnly, a.rows, a.value.length, a.selectionStart, a.selectionEnd, a.getAttribute('aria-label'), document.activeElement === a, getComputedStyle(a).fontFamily.includes('mono') || getComputedStyle(a).fontFamily.includes('Consolas')]; })()"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_pack_row_shows_its_size_chips_one_pressed_at_a_time_the_changed_note_and_the_text_in_a_read_only_box(
    tmp_path, url
):
    p = connect_payload()
    n = {s["chars"]: len(s["text"]) for s in p["packs"][0]["sizes"]}
    out = cpage(
        tmp_path,
        url,
        p,
        [
            ev(PACKS),
            ev(AREA),
            click(f"{GEN} .cn-text-trigger"),
            wait(400),
            ev(AREA),
            ev(
                "document.querySelector('#pack-general textarea').blur(); document.querySelector('#pack-general textarea').focus(); [document.querySelector('#pack-general textarea').selectionStart, document.querySelector('#pack-general textarea').selectionEnd]"
            ),
            click(f"{GEN} .st-chips button:nth-of-type(2)"),
            wait(300),
            ev(PACKS),
        ],
    )
    clean(out)
    packs, none, area, focused, after = out["v"]
    g, c, i = packs
    assert (g["label"], g["count"], g["countFont"], g["group"]) == (
        "General",
        f"{n[1500]:,} characters",
        "tabular-nums",
        "General pack size",
    )
    assert (
        g["detail"]
        == "Your pinned core, then your preferences. Paste it at the start of a chat. Private pages are never in it."
    )
    assert g["chips"] == [["1,500 characters", "true"], ["5,000 characters", "false"]] and g[
        "buttons"
    ] == ["Copy"]  # the chip's name carries "characters" for a screen reader
    assert (
        g["stale"] == "Changed since your last copy" and c["stale"] is None
    )  # only a pack whose text changed since it was copied
    assert c["detail"].startswith("Your pinned core, then your coding preferences.")
    assert (i["label"], i["count"], i["chips"], i["buttons"], i["stale"]) == (
        "Interview",
        None,
        [],
        [],
        None,
    )
    assert i["detail"] == "Nothing to pack yet: add lines to your core or preferences page."
    assert none is None  # the text stays folded until asked for
    assert area[:3] == [True, 12, n[1500]] and area[5] == "General pack text" and area[7] is True
    assert focused == [0, n[1500]]  # focusing selects all of it
    assert (
        after[0]["count"] == f"{n[5000]:,} characters"
        and after[0]["chips"] == [["1,500 characters", "false"], ["5,000 characters", "true"]]
        and after[0]["stale"] is None
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_copy_writes_the_text_tells_the_app_which_pack_and_clears_the_changed_note_and_a_blocked_copy_selects_it(
    tmp_path, url
):
    p = connect_payload()
    text = p["packs"][0]["sizes"][0]["text"]
    out = cpage(
        tmp_path,
        url,
        p,
        [
            click(f"{GEN} .kr-acts button"),
            wait(500),
            ev(
                "[window.__copied, window.__posts, !!document.querySelector('#pack-general .cn-stale'), document.querySelector('#pack-general .kr-acts button').textContent]"
            ),
            # blocked: the box opens, the text is selected and focused, and the toast says which key to press
            ev("window.__clip = 'no'; window.__posts.length = 0; 0"),
            click(f"{GEN} .kr-acts button"),
            wait(700),
            ev(AREA),
            ev(TOASTS),
            ev("window.__posts.length"),
        ],
        ready="!!document.querySelector('#pack-general')",
    )
    clean(out)
    v = out["v"]
    assert v[0][0] == [text] and v[0][1] == [
        ["/api/connect/copied", {"pack": "general", "chars": 1500, "hash": "00000000000005dc"}]
    ]
    assert v[0][2] is False and v[0][3].startswith("Copied")
    assert (
        v[2][:5] == [True, 12, len(text), 0, len(text)] and v[2][6] is True
    )  # selected, and focused
    assert (
        v[3]
        == [
            "Copy is blocked here; the text is selected, press "
            + ("Cmd+C" if sys.platform == "darwin" else "Ctrl+C")
            + "."
        ]
        and v[4] == 0
    )  # a blocked copy tells the app nothing
    mac = cpage(
        tmp_path,
        url,
        p,
        [ev("window.__clip = 'no'; 0"), click(f"{GEN} .kr-acts button"), wait(600), ev(TOASTS)],
        "Object.defineProperty(navigator, 'platform', {get: () => 'MacIntel'}); 0",
    )
    clean(mac)
    assert mac["v"][-1] == ["Copy is blocked here; the text is selected, press Cmd+C."]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_copy_button_turns_to_a_check_and_copied_and_returns_after_1500_ms(tmp_path, url):
    """(test_motion.py::test_app_copy_button_draws_a_check_says_copied_and_returns_after_1500_ms): a click writes the text, shows the check and
    the word Copied (announced), and the label comes back when the 1500 ms timer fires. The clock is faked: the page keeps every 1-6 s timer
    and the test fires them in order of their delay until the label returns, and the delay of the one that did must be 1500."""
    clock = "window.__timers = []; const st = window.setTimeout.bind(window); window.setTimeout = (f, ms, ...a) => { if (ms >= 1000 && ms <= 6000) { window.__timers.push([f, ms]); return -1; } return st(f, ms, ...a); }; 0"
    btn = "#connect-apps .cn-t[data-id=claude-desktop] .kr-acts .k-btn"
    face = f"(() => {{ const b = document.querySelector('{btn}'); return [b.textContent, !!b.querySelector('svg:not(.st-busy)'), (document.getElementById('announce') || {{}}).textContent || '']; }})()"
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [
            ev(face),
            click(btn),
            until("document.querySelector('" + btn + "').textContent === 'Copied'", 3000)
            | {"skip": True},
            ev(face),
            ev("window.__copied"),
            ev("window.__timers.map((t) => t[1])"),
            wait(200),
            ev(face),  # still Copied: only the timer returns it
            ev(
                "(async () => { const b = document.querySelector('"
                + btn
                + "'); for (const [f, ms] of window.__timers.slice().sort((x, y) => x[1] - y[1])) { f(); await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))); if (b.textContent === 'Copy instructions') return ms; } return null; })()"
            ),
            ev(face),
        ],
        clock,
    )
    clean(out)
    before, during, copied, timers, still, reverted_by, after = out["v"]
    assert before[:2] == ["Copy instructions", False]
    assert (
        during == ["Copied", True, "Copied"]
        and copied == [connect_payload()["instructions"]]
        and 1500 in timers
    )
    assert (
        still[0] == "Copied" and reverted_by == 1500
    )  # the timer that gave the label back is the 1500 ms one
    assert after[:2] == ["Copy instructions", False]
