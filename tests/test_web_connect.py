# ruff: noqa: E501, F811
"""W3c-connect: Connect AI apps (AI apps, What cloud AI apps see, Claude Desktop skill, Context packs, Agent profiles)
in the React build, in a real headless Chrome or Edge under the app's CSP. Ports the old tests (test_app_js.py
:2427 texts, :3311 the ID switch lives on Connect, :3179 the stale row and the reconnect, :1826 sweep: one post per profile
box, the Apply dialog, the copy key at :3300; test_targets_connect.py is the server's and unchanged). Same driver and
helpers as test_web_shell.py; skipped without node 22+ or a Chromium browser."""

import json
import os
import sys
from pathlib import Path

import pytest
from a11y_harness import AXE, check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_egress import clean, setup
from test_web_shell import (  # noqa: F401  (url and live are fixtures)
    DIALOG_OPEN,
    READY,
    STUB,
    TOASTS,
    click,
    ev,
    key,
    live,
    run_page,
    until,
    until_skip,
    url,
    wait,
)
from test_web_status import fnstub, job_ended, stub

from keepfold import access

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src"
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3ccon-shots"))

HOSTILE = "<img src=x onerror=alert(1)> [[secret]] ![x](http://e.x/a.png)"
SKILL_URL = "https://github.com/example/keepfold/releases/latest/download/keepfold-skill.zip"
UNDO = [
    {"file": "C:\\Users\\me\\.claude.json", "backup": "x.bak", "when": "2026-12-01 10:00:00"},
    {"file": "C:\\Users\\me\\.claude\\CLAUDE.md", "backup": "y.bak", "when": "2026-12-01 10:00:01"},
]
PASTE = "Paste into Claude: Settings → Your Claude → Instructions, so every chat uses Keepfold."


def tgt(id, label, **kw) -> dict:
    return {
        "id": id,
        "label": label,
        "detected": True,
        "connected": False,
        "files": [f"C:\\Users\\me\\{id}.json"],
        "snippet": '{"mcpServers": {"keepfold": {"command": "keepfold"}}}',
        "commands": False,
        "note": "",
        "private_offer": False,
        "private": False,
        "paste": "",
        "stale": False,
        "undo": [],
        **kw,
    }


def pack(id, changed=False, empty=False) -> dict:
    sizes = []
    for chars in (1500, 5000):
        text = (
            ""
            if empty
            else f"About me: a student. [{id} {chars}]\n" + "line\n" * (3 if chars == 1500 else 8)
        )
        sizes.append(
            {
                "chars": chars,
                "text": text,
                "hash": f"{chars:016x}",
                "changed": changed and chars == 1500,
            }
        )
    return {"id": id, "sizes": sizes}


def connect_payload(**kw) -> dict:
    p = {
        "targets": [
            tgt("cursor", "Cursor", detected=False, files=["C:\\Users\\me\\.cursor\\mcp.json"]),
            tgt(
                "claude-desktop",
                "Claude Desktop",
                connected=True,
                stale=True,
                paste=PASTE,
                note="Restart it after Apply.",
            ),
            tgt(
                "claude-code",
                "Claude Code",
                connected=True,
                commands=True,
                snippet="claude plugin install keepfold",
                undo=UNDO,
            ),
            tgt(
                "lmstudio",
                "LM Studio",
                private_offer=True,
                files=["C:\\Users\\me\\.lmstudio\\mcp.json"],
            ),
            tgt("zed", "Zed", snippet="", files=[]),
        ],
        "vault": True,
        "instructions": "Use Keepfold at the start of every chat.",
        "skill_zip": "C:\\Keepfold\\dist\\keepfold-skill.zip",
        "skill_zip_found": True,
        "skill_url": SKILL_URL,
        "hide_ids": True,
        "skill_stale": [],
        "packs": [pack("general", changed=True), pack("coding"), pack("interview", empty=True)],
        "profiles": {
            "profiles": [
                {"match": "claude", "scopes": ["all"]},
                {"match": "cursor", "scopes": ["coding"]},
                {"match": "lmstudio", "scopes": ["all", "core"]},
            ],
            "unknown": ["core"],
        },
        "scopes": list(access.SCOPES),
    }
    return {**p, **kw}


PLAN = [
    {
        "id": "claude-desktop",
        "label": "Claude Desktop",
        "op": "add",
        "file": "C:\\Users\\me\\claude_desktop_config.json",
        "change": "update",
        "detail": "",
    },
    {
        "id": "claude-code",
        "label": "Claude Code",
        "op": "remove",
        "file": "C:\\Users\\me\\.claude.json",
        "change": "remove",
        "detail": "",
    },
    {
        "id": "lmstudio",
        "label": "LM Studio",
        "op": "add",
        "file": "C:\\Users\\me\\.lmstudio\\mcp.json",
        "change": "add",
        "detail": "with private search",
    },
]
DONE = {"ok": True, "rows": [PLAN[0], PLAN[2]]}
DEFAULTS = [
    stub("/api/connect/plan", {"rows": PLAN}),
    stub("/api/connect/apply", {"job": True}),
    stub(
        "/api/connect/undo",
        {
            "ok": True,
            "rows": [{"change": "update", "file": "x"}, {"change": "update", "file": "y"}],
        },
    ),
    stub("/api/privacy", {"ok": True}),
    stub("/api/profiles", {"profiles": {}}),
    stub("/api/connect/copied", {"ok": True}),
    stub("/api/open", {"ok": True}),
]


def cpage(
    tmp_path,
    url,
    p,
    steps,
    *more,
    ready="!!document.querySelector('#connect-apps')",
    hash_="#connect",
    **cfg,
) -> dict:
    """The Connect page with `p` as GET /api/connect; `more` are extra init scripts (stubs of the POST routes, read-after-write answers)."""
    from test_web_egress import page

    return page(
        tmp_path,
        url,
        setup(None, stub("/api/connect", p), *DEFAULTS, *more),
        [wait(300), *steps],
        hash_=hash_,
        ready=ready,
        **cfg,
    )


ADV = click("#connect-advanced .st-more")  # the agent profiles sit under the folded Advanced line


def cb(id) -> str:
    return f"#connect-apps .cn-t[data-id={id}] > .kr-row [role=checkbox]"


POSTS = "window.__posts"
GETS = "window.__urls.filter((u) => u === 'GET /api/connect').length"
APPS = """[...document.querySelectorAll('#connect-apps .cn-t')].map((r) => { const c = r.querySelector('.kr-row [role=checkbox]'), d = document.getElementById(c.getAttribute('aria-describedby')), tag = r.querySelector('.cn-tag'), pv = r.querySelector('.cn-nest [role=checkbox]');
  return { id: r.dataset.id, label: r.querySelector('.kr-head span[id$="-l"]').textContent, input: r.querySelector('.kr-row input[type=checkbox]').id, checked: c.getAttribute('aria-checked'), disabled: c.getAttribute('aria-disabled'), off: r.hasAttribute('data-off'),
    tag: tag && tag.textContent, glyph: tag && [tag.querySelectorAll('circle').length, tag.querySelectorAll('path').length], sub: [...d.querySelectorAll('.block')].map((x) => x.textContent),
    buttons: [...r.querySelectorAll(':scope > .kr-row .kr-acts button')].map((b) => b.getAttribute('aria-label') || b.textContent), pv: pv && [pv.getAttribute('aria-checked'), r.querySelector('.cn-nest .kr-head span[id$="-l"]').textContent, r.querySelector('.cn-nest input').id, getComputedStyle(r.querySelector('.cn-nest')).marginLeft] }; })"""


# ---- AI apps: one settings row per target ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_each_app_is_a_row_with_a_box_tags_a_reason_paste_text_and_a_private_row_and_the_ones_on_this_computer_come_first(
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
        ],
    )
    clean(out)
    apps, note, tab, foot, band, primaries = out["v"]
    assert [a["id"] for a in apps] == [
        "claude-desktop",
        "claude-code",
        "lmstudio",
        "zed",
        "cursor",
    ]  # found or connected first, the rest in their order
    by = {a["id"]: a for a in apps}
    assert (
        note == "4 found, 2 connected" and "tabular-nums" in tab
    )  # today's text, in tabular figures
    assert band == [["Apply…", True]] and primaries == 1  # Apply… is the board's one primary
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
    x = by[
        "cursor"
    ]  # not found: soft, its box disabled, and the reason is what the box is described by
    assert (x["off"], x["disabled"], x["tag"], x["sub"], x["buttons"]) == (
        True,
        "true",
        None,
        ["Not found on this computer."],
        [],
    )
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
            click("#connect-apps .st-head .k-btn[data-variant=primary]"),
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
            click("#connect-apps .st-head .k-btn[data-variant=primary]"),
            until(DIALOG_OPEN),
            click("#confirm-no"),
            wait(500),
            click("#connect-apps .st-head .k-btn[data-variant=primary]"),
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
            click("#connect-apps .st-head .k-btn[data-variant=primary]"),
            wait(500),
            ev(TOASTS),
            # a failed plan is an error toast
            {
                "op": "eval",
                "js": "window.__stub['/api/connect/plan'] = " + json.dumps(boom) + "; 0",
                "skip": True,
            },
            click("#connect-apps .st-head .k-btn[data-variant=primary]"),
            wait(500),
            ev(TOASTS),
            ev("!!document.querySelector('.toast-torn')"),
            # a Mac app running from a temporary place: the Move screen; Move posts /api/app/move
            {
                "op": "eval",
                "js": "window.__stub['/api/connect/plan'] = {move: true}; window.__stub['/api/app/move'] = {ok: true}; 0",
                "skip": True,
            },
            click("#connect-apps .st-head .k-btn[data-variant=primary]"),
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
    assert (
        v[8] == ["Keepfold is reopening from Applications."]
        and v[9][-1] == "/api/app/move"
        and "/api/connect/apply" not in v[9]
    )


# ---- Undo the last change: a plain confirm that opens on Cancel ----

UNDO_BTN = "#connect-apps .cn-t[data-id=claude-code] > .kr-row .kr-acts button"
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
def test_the_id_switch_is_one_box_with_its_own_save_that_posts_hide_ids_and_reads_again(
    tmp_path, url
):
    box = "#connect-see [role=checkbox]"
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [
            ev(
                f"[document.querySelector('{box}').getAttribute('aria-checked'), document.querySelector('{box}').closest('.kr-row').querySelector('.kr-head').textContent, document.querySelector('#connect-see .kr-detail').textContent, document.querySelector('#connect-see input').id, [...document.querySelectorAll('#connect-see .st-head .k-btn')].map((b) => [b.textContent, b.getAttribute('aria-label'), b.dataset.variant === 'primary'])]"
            ),
            click(box),
            wait(300),
            ev(
                "[window.__posts.length, !!document.querySelector('#connect-see .saved'), document.querySelector('#connect-see [role=checkbox]').getAttribute('aria-checked')]"
            ),
            click("#connect-see .st-head .k-btn[data-variant=primary]"),
            wait(500),
            ev(POSTS),
            ev(TOASTS),
            ev(GETS),
            ev("!!document.querySelector('#connect-see .saved')"),
        ],
    )
    clean(out)
    v = out["v"]
    assert (
        v[0][:2] == ["true", "Hide ID numbers from cloud AI apps"]
        and v[0][2].startswith("On (the default): Aadhaar, PAN, passport and card numbers")
        and v[0][3] == "c-ids"
    )
    assert v[0][4] == [["Save", "Save: What cloud AI apps see", True]]
    assert v[1] == [0, False, "false"]  # the box only chooses: no post and no Saved mark until Save
    assert v[2] == [["/api/privacy", {"hide_ids": False}]] and v[3] == ["Saved."] and v[4] == 2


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
GEN = "#connect-packs #pack-general"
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
    assert i["detail"] == "Nothing to pack yet: add lines to me/core.md or me/preferences.md."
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


# ---- Agent profiles ----

PROFILE_TITLES = [
    "Apps whose name contains “claude”",
    "Apps whose name contains “cursor”",
    "Apps whose name contains “lmstudio”",
    "Any other app",
]
SCOPE_WORDS = ["everything except private" if s == "all" else s for s in access.SCOPES]
BOXES = "[...document.querySelectorAll('#connect-profiles [role=checkbox]')].map((b) => [b.getAttribute('aria-label'), b.getAttribute('aria-checked')])"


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


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_agent_profiles_are_a_table_with_row_and_column_headers_and_every_box_posts_the_whole_set_once(
    tmp_path, url
):
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [
            ADV,
            wait(300),
            ev(
                "(() => { const t = document.querySelector('#connect-profiles table'); return [[...t.querySelectorAll('thead th[scope=col]')].map((h) => h.textContent), [...t.querySelectorAll('tbody th[scope=row]')].map((h) => h.firstChild.textContent), [...t.querySelectorAll('tbody th[scope=row]')].map((h) => h.querySelector('.soft').textContent), t.closest('[role=region]').getAttribute('aria-label'), document.querySelectorAll('#connect-profiles fieldset').length]; })()"
            ),
            ev(BOXES),
            click(
                "#connect-profiles [role=checkbox][aria-label='Apps whose name contains “cursor”: core']"
            ),
            wait(300),
            ev(
                "[window.__posts, !!document.querySelector('#connect-profiles .saved'), document.querySelector('#connect-profiles .saved') && document.querySelector('#connect-profiles .saved').closest('.cn-pbox').querySelector('[role=checkbox]').getAttribute('aria-label')]"
            ),
            click("#connect-profiles [role=checkbox][aria-label='Any other app: core']"),
            wait(300),
            ev("window.__posts.length"),
            ev("window.__posts[1][1].unknown"),
            ev(
                "[...document.querySelectorAll('#connect-profiles .cn-foot')].map((p) => p.textContent)"
            ),
            ev("document.querySelector('#connect-profiles .st-note').textContent"),
        ],
    )
    clean(out)
    v = out["v"]
    heads, rows, subs, region, fs = v[0]
    assert heads == ["Rule", *SCOPE_WORDS]  # the corner has a hidden name
    assert (
        rows == PROFILE_TITLES
        and subs
        == ["The first name that matches the app wins."] * 3 + ["Apps no name above matches."]
        and region == "Agent profiles table"
        and fs == 0
    )
    boxes = dict(v[1])
    assert len(v[1]) == 4 * len(access.SCOPES) and len(boxes) == len(
        v[1]
    )  # a box per rule and scope, each named "<title>: <scope>"
    assert (
        boxes["Apps whose name contains “claude”: everything except private"] == "true"
        and boxes["Apps whose name contains “cursor”: coding"] == "true"
        and boxes["Any other app: core"] == "true"
        and boxes["Any other app: personal"] == "false"
    )
    posted, saved, where = v[2]
    assert (
        len(posted) == 1
        and posted[0][0] == "/api/profiles"
        and set(posted[0][1]) == {"profiles", "unknown"}
    )  # the whole set, once
    assert posted[0][1]["profiles"][1] == {
        "match": "cursor",
        "scopes": ["coding", "core"],
    } and posted[0][1]["unknown"] == ["core"]
    assert (
        saved is True and where == "Apps whose name contains “cursor”: core"
    )  # the Saved mark sits beside the box that changed
    assert (
        v[3] == 2 and v[4] == []
    )  # one post per box; the second built on the first (unknown lost "core")
    assert v[5] == [
        "core: your pinned lines. projects: your project pages. learning: also the teaching contract. Each other scope: that section of your preferences. personal: your profile, goals, journal, people and past chats.",
        "Private pages never go to an AI app over MCP, under any profile.",
    ]
    assert v[6] == "what each AI app may read"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_failed_profile_save_puts_the_box_back_and_under_720_px_each_rule_is_a_fieldset(
    tmp_path, url
):
    boom = {"status": 400, "json": {"error": "boom /api/profiles"}}
    label = "Apps whose name contains “cursor”: core"
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [
            ADV,
            wait(300),
            {
                "op": "eval",
                "js": "window.__stub['/api/profiles'] = " + json.dumps(boom) + "; 0",
                "skip": True,
            },
            click(f"#connect-profiles [role=checkbox][aria-label='{label}']"),
            wait(500),
            ev(
                f"[document.querySelector(\"#connect-profiles [role=checkbox][aria-label='{label}']\").getAttribute('aria-checked'), "
                + TOASTS
                + ", document.querySelectorAll('#connect-profiles .saved').length]"
            ),
            {
                "op": "eval",
                "js": "window.__stub['/api/profiles'] = {profiles: {}}; window.__posts.length = 0; 0",
                "skip": True,
            },
            click(
                "#connect-profiles [role=checkbox][aria-label='Any other app: everything except private']"
            ),
            wait(300),
            ev("window.__posts[0][1]"),
            {"op": "viewport", "w": 600, "h": 900},
            wait(400),
            ev(
                "[document.querySelectorAll('#connect-profiles table').length, [...document.querySelectorAll('#connect-profiles fieldset legend')].map((l) => l.textContent), document.querySelectorAll('#connect-profiles fieldset')[1].querySelector('p').textContent, [...document.querySelectorAll('#connect-profiles fieldset')[1].querySelectorAll('label')].map((l) => l.textContent.replace('Saved', ''))]"
            ),
            ev(BOXES),
            click(
                "#connect-profiles [role=checkbox][aria-label='Apps whose name contains “claude”: core']"
            ),
            wait(300),
            ev("window.__posts.at(-1)[1].profiles[0].scopes"),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] == [
        "false",
        ["boom /api/profiles"],
        0,
    ]  # the box went back, an error toast, and no Saved mark
    assert v[1]["unknown"] == ["core", "all"] and v[1]["profiles"][1]["scopes"] == [
        "coding"
    ]  # the failed change is not in the next post
    n, legends, sub, labels = v[2]
    assert (
        n == 0
        and legends == PROFILE_TITLES
        and sub == "The first name that matches the app wins."
        and labels == SCOPE_WORDS
    )
    assert len(v[3]) == 4 * len(access.SCOPES) and (
        "Apps whose name contains “claude”: core",
        "false",
    ) in [tuple(b) for b in v[3]]  # the same names narrow
    assert v[4] == ["all", "core"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_everything_the_server_says_is_text_a_hostile_name_file_snippet_note_pack_or_rule_draws_nothing_live(
    tmp_path, url
):
    h = HOSTILE
    p = connect_payload(
        targets=[
            tgt(
                "claude-desktop",
                h,
                connected=True,
                paste=h,
                note=h,
                files=[h],
                snippet=h,
                error=h,
                undo=[{"file": h, "backup": "x", "when": h}],
            )
        ],
        skill_stale=[h],
        skill_url=SKILL_URL,
        packs=[
            {
                "id": "general",
                "sizes": [
                    {"chars": 1500, "text": h, "hash": "0" * 16, "changed": False},
                    {"chars": 5000, "text": h, "hash": "1" * 16, "changed": False},
                ],
            }
        ],
        profiles={"profiles": [{"match": h, "scopes": ["all"]}], "unknown": []},
    )
    out = cpage(
        tmp_path,
        url,
        p,
        [
            click("#connect-apps .st-more"),
            wait(350),
            click(f"{GEN} .cn-text-trigger"),
            wait(350),
            click("#connect-apps .kr-acts button:last-of-type"),
            until(DIALOG_OPEN),
            ev(
                "[document.querySelectorAll('main img, .dialog img').length, [...document.querySelectorAll('main .body a[href]')].map((a) => a.getAttribute('href')), typeof window.x, document.querySelector('#connect-apps .kr-head span[id$=\"-l\"]').textContent, document.querySelector('#connect-apps .cn-panel pre').textContent, document.querySelector('#pack-general textarea').value, document.querySelector('.dialog .cn-chg').textContent.includes('<img src=x'), [...document.querySelectorAll('#connect-profiles tbody th')].map((t) => t.firstChild.textContent), document.querySelectorAll('main [onerror]').length]"
            ),
        ],
        ready="!!document.querySelector('#connect-apps')",
    )
    clean(out)
    n, hrefs, x, label, pre, area, dialog, rules, onerror = out["v"][1]
    assert n == 0 and hrefs == [] and x == "undefined" and onerror == 0
    assert (
        label == h
        and pre == h
        and area == h
        and dialog is True
        and rules == [f"Apps whose name contains “{h}”", "Any other app"]
    )


# ---- accessibility: the P2-2 harness on every state, axe on every overlay and open fold ----

NOTHING = connect_payload(
    targets=[tgt("cursor", "Cursor", detected=False), tgt("zed", "Zed", detected=False)],
    packs=[pack("general", empty=True)],
)
STATES = {
    "full": connect_payload(),
    "no-notes-folder": connect_payload(vault=False, packs=None, profiles=None, scopes=None),
    "nothing-found": NOTHING,
    "skill-missing-and-stale": connect_payload(
        skill_zip_found=False,
        skill_stale=[
            "The copy in C:\\Users\\me\\.claude\\skills is 0.6.1; this Keepfold is 0.7.0."
        ],
    ),
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(STATES))
def test_every_connect_state_passes_the_accessibility_harness(tmp_path, url, state):
    init = setup(None, stub("/api/connect", STATES[state]), *DEFAULTS)
    report = check_a11y(
        url + "#connect", tmp_path, ready_js="!!document.querySelector('#connect-apps')", init=init
    )
    assert report["problems"] == [], report["problems"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_connect_overlays_and_open_folds_pass_axe_in_light_and_dark_at_both_widths(
    tmp_path, url
):
    from test_web_egress import axe_both

    steps = [{"op": "eval", "js": AXE.read_text(encoding="utf-8"), "skip": True}]
    folds = [
        click("#connect-apps .cn-t[data-id=claude-code] .st-more"),
        click(f"{GEN} .cn-text-trigger"),
        wait(500),
    ]
    steps += axe_both([wait(300)]) + axe_both(folds)
    steps += axe_both(
        [
            click("#connect-apps .st-head .k-btn[data-variant=primary]"),
            until(DIALOG_OPEN),
        ],
        [key("Escape", "Escape", 27), wait(500)],
    )
    steps += axe_both(
        [click(UNDO_BTN), until(DIALOG_OPEN)],
        [key("Escape", "Escape", 27), wait(500)],
    )
    steps += [ADV, wait(300)]
    steps += axe_both(
        [click("#connect-profiles [role=checkbox]"), until("!!document.querySelector('.saved')")]
    )
    steps += (
        [{"op": "viewport", "w": 320, "h": 800}, wait(400)]
        + axe_both(folds[:1])
        + axe_both(
            [
                click("#connect-apps .st-head .k-btn[data-variant=primary]"),
                until(DIALOG_OPEN),
            ],
            [key("Escape", "Escape", 27), wait(500)],
        )
    )
    steps += axe_both([click("#connect-profiles [role=checkbox]"), wait(300)])
    steps += [{"op": "viewport", "w": 1440, "h": 900}]
    out = cpage(tmp_path, url, connect_payload(), steps)
    clean(out)
    found = [x for x in out["v"] if isinstance(x, list)]
    assert len(found) == 16 and all(x == [] for x in found), found


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_animation_runs_after_any_connect_action_under_reduced_motion(tmp_path, url):
    none = ev(
        "document.getAnimations().map((a) => a.animationName || a.transitionProperty || a.constructor.name)"
    )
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
    more = fnstub(
        "/api/connect/apply",
        "() => { window.__stub['/api/job'] = "
        + json.dumps(done)
        + "; window.__stub['/api/connect'] = "
        + json.dumps(after)
        + "; return {job: true}; }",
    )
    out = cpage(
        tmp_path,
        url,
        base,
        [
            click(cb("claude-code")),
            wait(300),
            none,
            click("#connect-apps .cn-t[data-id=claude-code] .st-more"),
            wait(500),
            none,
            click("#connect-apps .st-head .k-btn[data-variant=primary]"),
            until(DIALOG_OPEN),
            none,
            click("#confirm-ok"),
            until("!!document.querySelector('#connect-last')", 6000),
            wait(700),
            none,
            click(UNDO_BTN),
            until(DIALOG_OPEN),
            none,
            key("Escape", "Escape", 27),
            wait(500),
            none,
            click(f"{GEN} .st-chips button:nth-of-type(2)"),
            wait(300),
            none,
            click(f"{GEN} .cn-text-trigger"),
            wait(500),
            none,
            click(f"{GEN} .kr-acts button"),
            wait(500),
            none,
            click("#connect-profiles [role=checkbox]"),
            wait(500),
            none,
            click("#connect-see [role=checkbox]"),
            wait(300),
            none,
        ],
        more,
        reduced=True,
    )
    clean(out)
    lists = [x for x in out["v"] if isinstance(x, list)]
    assert len(lists) == 11 and all(x == [] for x in lists), lists


# ---- the page against the real server, and the source ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_page_against_the_real_server(tmp_path, url, live):
    """No stub: GET /api/connect is the server's own answer (targets.describe on this machine's fake home)."""
    out = run_page(
        tmp_path,
        url + "#connect",
        [
            READY,
            until("!!document.querySelector('#connect-apps')", 20000),
            wait(300),
            ev("[...document.querySelectorAll('main .st-panel h2')].map((h) => h.textContent)"),
            ev("document.querySelectorAll('#connect-apps .cn-t').length"),
            ev("document.querySelectorAll('#connect-apps .cn-t [role=checkbox]').length"),
        ],
        init=[STUB, "delete window.__stub['/api/status']; 0"],
        limit=150,
    )
    clean(out)
    boards, rows, boxes = out["vals"][-3:]
    assert (
        boards[:5]
        == [
            "Before you connect an app",
            "AI apps",
            "Paste this into your agent",
            "What cloud AI apps see",
            "Claude Desktop skill",
        ]
        and rows > 0
        and boxes == rows
    )


def test_the_connect_source_has_no_html_sinks_no_style_strings_one_way_to_ask_the_app_and_the_id_switch_only_here():
    t = (SRC / "screens" / "connect.tsx").read_text(encoding="utf-8")
    for bad in (
        "innerHTML",
        "dangerouslySetInnerHTML",
        "eval(",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "fetch(",
        "api(",
        "<style",
        "N/A",
    ):
        assert bad not in t, bad
    assert "transition: none" not in t and 'style="' not in t and "<Row " not in t
    for route in (
        "/api/connect/plan",
        "/api/connect/apply",
        "/api/connect/undo",
        "/api/privacy",
        "/api/connect/copied",
        "/api/profiles",
        "/api/open",
        "/api/app/move",
    ):
        assert route in t, route
    # test_app_js.py :2427: the skill zip's path has Copy beside it and the steps name the Code execution switch; the old order of a Connect job stays
    assert (
        "text={() => d.skill_zip}" in t
        and "First turn on Code execution and file creation on that page, then upload" in t
    )
    # :3311 the ID switch lives on Connect, not on Browsing: its words are in exactly one source
    words = [
        f.name
        for f in SRC.rglob("*.tsx")
        if "Hide ID numbers from cloud AI apps" in f.read_text(encoding="utf-8")
    ]
    assert words == ["connect.tsx"]
    # :3179 a finished connect job clears the "your AI apps still use the old folder" flag; the vault screen owns it
    assert "j.section === 'connect') vc.set({ reconnect: false })" in (
        SRC / "screens" / "vault.tsx"
    ).read_text(encoding="utf-8")
    assert not (SRC / "reconnect.ts").exists()
    css = (SRC / "screens" / "connect.css").read_text(encoding="utf-8")
    assert "transition: none" not in css and "vermilion" not in css


# ---- screenshots ----


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots(tmp_path, url):
    SHOTS.mkdir(parents=True, exist_ok=True)
    wide = [(1440, 3000), (375, 5200), (320, 5600)]

    def modes(name, open_steps, p, widths=wide, close=()):
        steps = []
        for scheme in ("light", "dark"):
            for w, h in widths:
                steps += [
                    {
                        "op": "media",
                        "features": [{"name": "prefers-color-scheme", "value": scheme}],
                    },
                    {"op": "viewport", "w": w, "h": h},
                    wait(300),
                ]
                steps += list(open_steps) + [
                    wait(350),
                    {"op": "shot", "path": str(SHOTS / f"{name}-{scheme}-{w}.png")},
                    *close,
                ]
        out = cpage(tmp_path, url, p, steps)
        clean(out)

    modes("apps-and-boards", [], connect_payload())
    modes("nothing-found", [], NOTHING, widths=[(1440, 1800), (375, 2600)])
    modes("no-notes-folder", [], STATES["no-notes-folder"], widths=[(1440, 1400), (375, 2200)])
    modes(
        "changes-open",
        [
            click("#connect-apps .cn-t[data-id=claude-code] .st-more"),
            click("#connect-apps .cn-t[data-id=claude-desktop] .st-more"),
            click(f"{GEN} .cn-text-trigger"),
            wait(400),
        ],
        connect_payload(),
    )
    dlg = [
        click("#connect-apps .st-head .k-btn[data-variant=primary]"),
        until(DIALOG_OPEN),
    ]
    modes(
        "apply-dialog",
        dlg,
        connect_payload(),
        widths=[(1440, 900), (375, 800)],
        close=[key("Escape", "Escape", 27), wait(500)],
    )
    undo = [click(UNDO_BTN), until(DIALOG_OPEN)]
    modes(
        "undo-dialog",
        undo,
        connect_payload(),
        widths=[(1440, 900), (375, 800)],
        close=[key("Escape", "Escape", 27), wait(500)],
    )
    toast = [click(f"{GEN} .kr-acts button"), wait(600)]
    modes(
        "copy-blocked",
        [{"op": "eval", "js": "window.__clip = 'no'; 0", "skip": True}] + toast,
        connect_payload(),
        widths=[(1440, 1100), (375, 1100)],
    )
    modes(
        "profile-saved", [click("#connect-profiles [role=checkbox]"), wait(300)], connect_payload()
    )


@pytest.mark.skipif(not os.environ.get("KEEPFOLD_EVAL"), reason="debug only")
def test_debug_eval(tmp_path, url):
    steps = (
        [wait(400)]
        + (
            [click(os.environ["KEEPFOLD_CLICK"]), wait(500)]
            if os.environ.get("KEEPFOLD_CLICK")
            else []
        )
        + [ev(j) for j in os.environ["KEEPFOLD_EVAL"].split(";;")]
    )
    out = cpage(tmp_path, url, connect_payload(), steps)
    print("RESULT", json.dumps(out["v"], indent=1), out["errors"], out["csp"])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_short_summary_leads_and_the_profiles_and_history_are_folded_under_advanced(
    tmp_path, url
):
    """Before the apps: what a connected app can read, what it cannot, and what Apply changes. The agent profiles and the borrowed-this-week
    history sit under one folded Advanced line, still in the page for a screen reader."""
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [
            ev("[...document.querySelectorAll('#connect-summary dt')].map((d) => d.textContent)"),
            ev(
                "(() => { const h = [...document.querySelectorAll('main .st-panel h2')].map((x) => x.textContent); return [h[0], h.indexOf('AI apps') > 0]; })()"
            ),
            ev(
                "(() => { const a = document.querySelector('#connect-advanced'); const tr = a.querySelector('.st-more'); return [tr.textContent, tr.getAttribute('aria-expanded'), !!a.querySelector('#connect-profiles'), !!a.querySelector('#connect-ledger'), a.querySelector('#connect-profiles').offsetParent === null]; })()"
            ),
            click("#connect-advanced .st-more"),
            wait(300),
            ev("document.querySelector('#connect-profiles').offsetParent !== null"),
        ],
    )
    clean(out)
    terms, lead, fold, opened = out["v"]
    assert terms == ["What a connected app can read", "What it cannot read", "What Apply changes"]
    assert lead == ["Before you connect an app", True]
    assert fold == ["Advanced: profiles and history", "false", True, True, True]
    assert opened is True


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshot_of_connect_desktop_light(tmp_path, url):
    SHOTS.mkdir(parents=True, exist_ok=True)
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [
            {"op": "media", "features": [{"name": "prefers-color-scheme", "value": "light"}]},
            {"op": "viewport", "w": 1440, "h": 1400},
            wait(500),
            {"op": "shot", "path": str(SHOTS / "connect-light-1440.png")},
        ],
    )
    clean(out)
