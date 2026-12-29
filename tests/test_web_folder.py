# ruff: noqa: E501, F811
"""W3b-folder: Dashboard and notes folder and "Test the newest backup" in the React build, in a
real headless Chrome or Edge under the app's CSP. Ports the old tests (test_app_js.py :3179
reconnect, :3227 labels, :3248 backups line, :3273 change folder, :1826 sweep) and adds the row's
states. The route and the CLI are tested in test_app.py. Same driver as _web_shell_helpers.py; skipped
without node 22+ or a Chromium browser."""

import json
import os
import re
from pathlib import Path

import pytest
from _web_shell_helpers import (  # noqa: F401  (url and live are fixtures)
    ANIMS_DONE,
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
from a11y_harness import AXE, check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src"
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3bfold-shots"))

REC = r"""
window.__posts = []; window.__urls = []; window.__last = ''; window.__dl = []; window.__timers = [];
const f0 = window.fetch;
window.fetch = (u, o) => {
  const p = new URL(u, location.href);
  window.__urls.push((o && o.method || 'GET') + ' ' + p.pathname + p.search);
  if (o && o.method === 'POST') { window.__posts.push([p.pathname, JSON.parse(o.body || 'null')]); window.__last = p.pathname; }
  return f0(u, o);
};
window.__copied = [];
Object.defineProperty(navigator, 'clipboard', { value: { writeText: (t) => (window.__copied.push(t), Promise.resolve()) } });
HTMLAnchorElement.prototype.click = function () { window.__dl.push([this.download, this.href.slice(0, 5)]); };
const st = window.setTimeout.bind(window);
window.setTimeout = (f, ms, ...a) => { if (ms >= 60000) window.__timers.push(ms); return st(f, ms, ...a); };
"""

FOLDER = "D:\\Users\\me\\Documents\\A very long notes folder name that must never be cut off\\Notes"
BACKUPS = "C:\\Users\\me\\.keepfold\\backups\\<b>01JF3Q8M2Y</b>"  # text, never markup
VAULT = {
    "path": FOLDER,
    "ok": True,
    "exists": True,
    "temp": False,
    "notes": 1234,
    "last_index": "2026-12-10 10:00",
    "backups": 3,
    "last_backup": "2026-12-11 09:15",
    "backup_folder": BACKUPS,
    "restore_test": ["PASS", "passed 3 days ago"],
    "embed": {},
    "git": {"enabled": True, "private_browsing": False},
}
NAME = "Testing the newest backup"


def vault(**kw) -> dict:
    return {**VAULT, **kw}


def stub(path: str, value) -> str:
    return f"window.__stub[{json.dumps(path)}] = {json.dumps(value)}; 0"


def fnstub(path: str, js: str) -> str:
    return f"window.__stub[{json.dumps(path)}] = {js}; 0"


def ended(name, section="vault", error=None, **result) -> str:
    """A /api/job answer: the job that ends the moment it is asked about (a function, so the vault answer after it can change)."""
    j = {
        "name": name,
        "section": section,
        "running": False,
        "cancellable": False,
        "line": "",
        "seconds": 2,
        "error": error,
        "result": result or {"ok": True},
        "progress": None,
    }
    return json.dumps({"job": j})


def setup(v=None, *more, **routes) -> list[str]:
    init = [
        STUB,
        stub("/api/vault", v if v is not None else vault()),
        stub("/api/job", {"job": None}),
    ]
    init += [stub(k, val) for k, val in routes.items()]
    return init + list(more) + [REC]


def page(tmp_path, url, init, steps, **cfg) -> dict:
    out = run_page(
        tmp_path,
        url + "#vault",
        [READY, until("!!document.querySelector('#folder')", 8000), *steps],
        init=init,
        limit=150,
        **cfg,
    )
    out["v"] = out["vals"][2:]
    return out


def clean(out):
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
        out["errors"],
        out["csp"],
    )


ROW = """((id) => { const r = document.querySelector(id); const v = r.querySelector('.kr-val');
  return { label: r.querySelector('.kr-label').textContent, value: v && v.textContent, state: (r.querySelector('.k-state') || {}).textContent,
    detail: (r.querySelector('.kr-detail') || {}).textContent, blocks: [...r.querySelectorAll('.kr-detail .block')].map((x) => x.textContent),
    buttons: [...r.querySelectorAll('.kr-acts button, .kr-acts a')].map((b) => b.getAttribute('aria-label') || b.textContent),
    primary: [...r.querySelectorAll('.kr-acts .k-btn[data-variant=primary]')].map((b) => b.textContent) }; })"""
POSTS = "window.__posts"
BACKUP_BTN = "#backups-row .kr-acts button:nth-child(1)"
TEST_BTN = "#backups-row .kr-acts button:nth-child(2)"


# ---- no folder, and the board's rows in today's order ----


# The app draws no mascot of its own: a save's pulse is seen through its one announcement (savePulse says "Saved").
EYES = "(document.querySelector('#announce').textContent === 'Saved' ? 'saving' : 'idle')"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_notes_folder_is_one_row_with_open_setup_as_primary(tmp_path, url):
    out = run_page(
        tmp_path,
        url + "#vault",
        [
            READY,
            until("!!document.querySelector('#row-none')", 8000),
            ev(ROW + "('#row-none')"),
            ev("document.querySelectorAll('.st-panel').length"),
            click("#row-none button"),
            until("location.hash === '#settings/setup'"),
        ],
        init=setup({"path": None, "ok": False}, **{"/api/setup": {}}),
        limit=150,
    )
    clean(out)
    row, boards = out["vals"][2], out["vals"][3]
    assert (
        row["label"] == "No notes folder yet"
        and row["detail"] == "Set one up first."
        and row["buttons"] == ["Open Setup"]
        and row["primary"] == ["Open Setup"]
    )
    assert boards == 1


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_notes_folder_board_shows_its_rows_in_order_with_plain_labels_and_the_whole_path(
    tmp_path, url
):
    """The old test at :3227: Folder (path whole, never truncated), Notes ("N notes" in words), Snapshot, Backups, Health, then History."""
    out = page(
        tmp_path,
        url,
        setup(),
        [
            ev("[...document.querySelectorAll('#folder .kr-row')].map((r) => r.id)"),
            ev(ROW + "('#row-folder')"),
            ev(ROW + "('#row-notes')"),
            ev(ROW + "('#row-snapshot')"),
            ev(ROW + "('#row-health')"),
            ev(
                "(() => { const p = document.querySelector('#row-folder .path'); const s = getComputedStyle(p); return [s.overflowWrap, s.textOverflow, p.scrollWidth <= p.clientWidth + 1, s.fontSize]; })()"
            ),
            ev("[...document.querySelectorAll('.st-panel h2')].map((h) => h.textContent)"),
        ],
    )
    clean(out)
    order, folder, notes, snap, health, wrap, boards = out["v"]
    assert order == [
        "row-folder",
        "row-notes",
        "row-snapshot",
        "backups-row",
        "row-health",
    ]
    assert folder["blocks"] == [FOLDER, "Your notes live here as Markdown files."]
    assert (
        folder["buttons"]
        == [
            "Open notes folder in Obsidian",
            "Open folder: Notes folder",
            "Change folder: Notes folder",
        ]
        and folder["primary"] == []
    )
    assert notes["value"] == "1,234 notes" and notes["detail"] == "Last indexed 2026-12-10 10:00."
    assert snap["buttons"] == ["Export snapshot"]
    assert (
        health["detail"]
        == "Checks that Keepfold and your notes folder are working, and finds common problems."
        and health["buttons"] == ["Check for problems"]
    )
    assert wrap[0] == "anywhere" and wrap[1] == "clip" and wrap[2] and wrap[3] == "15px"
    assert boards == ["Notes folder", "History"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_one_note_reads_in_the_singular_and_a_new_vault_says_not_yet(tmp_path, url):
    out = page(tmp_path, url, setup(vault(notes=1, last_index=None)), [ev(ROW + "('#row-notes')")])
    clean(out)
    assert out["v"][0]["value"] == "1 note" and out["v"][0]["detail"] == "Not indexed yet."


# ---- Backups: the line, the restore-test line and the two buttons ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_backups_row_names_the_folder_outside_the_vault(tmp_path, url):
    """Old :3248: the Backups row says where the zips go (as text), how many and when the last was made; a backup.folder inside the vault
    (null folder) says to pick another; the two buttons stay."""
    cases = [
        (0, None, BACKUPS),
        (1, "2026-11-28 10:00", BACKUPS),
        (3, "2026-11-29 09:15", BACKUPS),
        (0, None, None),
    ]
    lines = []
    for n, last, where in cases:
        out = page(
            tmp_path,
            url,
            setup(vault(backups=n, last_backup=last, backup_folder=where)),
            [ev(ROW + "('#backups-row')")],
        )
        clean(out)
        assert (
            out["v"][0]["buttons"] == ["Back up notes folder", "Test the newest backup"]
            and out["v"][0]["value"] is None
        )
        lines.append(out["v"][0]["blocks"][0])
    assert lines == [
        f"No backup yet; they go to {BACKUPS}",
        f"1 backup, the last on 2026-11-28 10:00, in {BACKUPS}",
        f"3 backups, the last on 2026-11-29 09:15, in {BACKUPS}",
        "backup.folder in config.yaml points inside your notes folder; pick a folder outside it",
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    "rt,glyph,text",
    [
        (["PASS", "passed 3 days ago"], "filled", "Last restore test: passed 3 days ago"),
        (
            ["WARN", "never run: nothing has shown a backup restores"],
            "half",
            "Last restore test: never run: nothing has shown a backup restores",
        ),
    ],
)
def test_the_backups_row_has_a_restore_test_line_with_a_filled_glyph_on_pass_and_a_half_on_warn(
    tmp_path, url, rt, glyph, text
):
    out = page(
        tmp_path,
        url,
        setup(vault(restore_test=rt)),
        [
            ev(
                "(() => { const s = document.querySelector('#backups-row .hrow-sub'); const c = s.querySelectorAll('svg circle'); return [s.textContent, c.length, !!s.querySelector('svg path'), getComputedStyle(s).fontSize, getComputedStyle(s).color === getComputedStyle(document.querySelector('#backups-row .kr-detail')).color, s.querySelector('svg').getAttribute('aria-hidden')]; })()"
            )
        ],
    )
    clean(out)
    t, circles, half, size, soft, hidden = out["v"][0]
    assert t == text and size == "14px" and soft and hidden == "true"
    assert (circles, half) == ((2, False) if glyph == "filled" else (1, True))


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_restore_test_line_when_the_answer_has_none(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup({k: v for k, v in VAULT.items() if k != "restore_test"}),
        [ev("!!document.querySelector('#restore-test')")],
    )
    clean(out)
    assert out["v"][0] is False


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_backup_runs_as_a_job_and_the_row_plays_the_save_pulse_once_when_it_ends(tmp_path, url):
    done = "() => ({job: {name: 'Backing up your notes folder', section: 'vault', running: false, cancellable: false, line: '', seconds: 3, error: null, result: {ok: true}}})"
    out = page(
        tmp_path,
        url,
        setup(None, fnstub("/api/job", done), **{"/api/vault/backup": {"job": True}}),
        [
            click(BACKUP_BTN),
            until(f"{EYES} === 'saving'", 4000),
            ev(POSTS),
            ev("document.querySelector('#jobline').textContent"),
            ev("document.querySelectorAll('[aria-busy=true]').length"),
            until("window.__urls.filter((u) => u === 'GET /api/vault').length >= 2", 4000),
        ],
    )
    clean(out)
    assert (
        out["v"][1] == [["/api/vault/backup", {}]]
        and "Backing up your notes folder: done" in out["v"][2]
    )


# ---- Test the newest backup ----


def verify_job(error=None, **result):
    return fnstub("/api/job", "() => (" + ended(NAME, error=error, **result) + ")")


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_test_the_newest_backup_posts_the_route_plays_the_pulse_on_a_pass_and_re_reads_the_line(
    tmp_path, url
):
    text = "The newest backup restores and matches your notes."
    out = page(
        tmp_path,
        url,
        setup(
            None,
            verify_job(ok=True, pages=3, events=9, text=text),
            **{"/api/backup/verify": {"job": True}},
        ),
        [
            click(TEST_BTN),
            until(f"{EYES} === 'saving'", 4000),
            ev(POSTS),
            until("window.__urls.filter((u) => u === 'GET /api/vault').length >= 2", 4000),
            ev("document.querySelector('#jobline').textContent"),
            ev("[...document.querySelectorAll('.st-panel h2')].map((h) => h.textContent)"),
            ev("document.querySelector('.body').textContent.includes('" + text + "')"),
            ev("document.querySelector('#announce').textContent"),
        ],
    )
    clean(out)
    assert out["v"][1] == [["/api/backup/verify", {}]]
    assert (
        "Testing the newest backup: done" in out["v"][3]
        and out["v"][4][-1] == f"Last action: {NAME}"
    )
    assert out["v"][5] is True and out["v"][6] == "Saved"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_difference_ends_failed_with_the_listed_lines_and_no_pulse(tmp_path, url):
    lines = [
        "missing: people/a.md",
        "changed: notes/b.md",
        "Run `keepfold backup verify` for the full list.",
    ]
    out = page(
        tmp_path,
        url,
        setup(None, verify_job(error="\n".join(lines)), **{"/api/backup/verify": {"job": True}}),
        [
            click(TEST_BTN),
            until("document.querySelector('#jobline').dataset.state === 'bad'", 4000),
            wait(500),
            ev(
                "[...document.querySelectorAll('#s-vault .st-panel:last-of-type .kr-detail .block')].map((b) => b.textContent)"
            ),
            ev(TOASTS),
            ev(EYES),
        ],
    )
    clean(out)
    assert out["v"][1] == lines and out["v"][2] == ["\n".join(lines)] and out["v"][3] == "idle"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("flag", ["needs_passphrase", "no_backup"])
def test_a_sealed_or_missing_backup_says_so_and_a_sealed_one_shows_the_command_with_copy(
    tmp_path, url, flag
):
    sealed = "This backup needs its passphrase. Test it in a terminal:"
    none = "No backup to test yet. Back up notes folder first."
    res = {"ok": False, flag: True, "text": sealed if flag == "needs_passphrase" else none}
    if flag == "needs_passphrase":
        res["command"] = "keepfold backup verify"
    out = page(
        tmp_path,
        url,
        setup(None, verify_job(**res), **{"/api/backup/verify": {"job": True}}),
        [
            click(TEST_BTN),
            until("!!document.querySelector('.st-panel .pad')", 4000),
            ev(
                "[document.querySelector('.st-panel:last-of-type .pad').textContent, document.querySelector('.st-panel:last-of-type .st-code code') && document.querySelector('.st-panel:last-of-type .st-code code').textContent, document.querySelector('.st-panel:last-of-type .st-code button') && document.querySelector('.st-panel:last-of-type .st-code button').textContent]"
            ),
            ev("window.__posts.length"),
            ev(EYES),
        ],
    )
    clean(out)
    text, cmd, btn = out["v"][1]
    assert (
        text == res["text"] and out["v"][2] == 1 and out["v"][3] == "idle"
    )  # the app never asks for a passphrase: one POST, no pulse
    if flag == "needs_passphrase":
        assert cmd == "keepfold backup verify" and btn == "Copy"
        copy = page(
            tmp_path,
            url,
            setup(None, verify_job(**res), **{"/api/backup/verify": {"job": True}}),
            [
                click(TEST_BTN),
                until("!!document.querySelector('.st-code button')", 4000),
                click(".st-code button"),
                until("window.__copied.length === 1"),
                ev("window.__copied"),
            ],
        )
        assert copy["v"][-1] == ["keepfold backup verify"]
    else:
        assert cmd is None


# ---- Change folder (old :3273 and :3179) ----

SET_DONE = (
    "() => ({job: {name: 'Setting up the vault', section: 'setup', running: false, cancellable: false, line: '', seconds: 1, error: null, result: {ok: true, vault: 'D:\\\\Notes\\\\MyVault', reconnect: "
    + "%s"
    + "}}})"
)
FIELD = "(() => { const f = document.querySelector('#vault-change'); const i = f && f.querySelector('input'); return f && [f.querySelector('label').textContent, i.placeholder, f.querySelector('.help').textContent, document.activeElement === i, [...f.querySelectorAll('button')].map((b) => [b.textContent, b.disabled, b.dataset.variant === 'primary']), document.querySelector('#change-folder').getAttribute('aria-expanded')]; })()"
HELP = "Keepfold adds its own folders and a git history there, and never changes notes you already have. Obsidian can open it too. Your current notes folder stays where it is."
TYPE = "((v) => { const i = document.querySelector('#vault-change-path'); const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; set.call(i, v); i.dispatchEvent(new Event('input', { bubbles: true })); return 1; })"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_change_folder_opens_a_field_that_runs_the_setup_job(tmp_path, url):
    """Change folder is aria-expanded and unfolds the field, focus on the input; Use this folder is disabled while it is empty and posts
    /api/setup/vault with the typed path (Enter too); the success toast says the folder; the field closes after it. Cancel and Escape close it
    and send nothing; a temporary folder shows its warning row with its own Change folder."""
    out = page(
        tmp_path,
        url,
        setup(None, fnstub("/api/job", SET_DONE % "false"), **{"/api/setup/vault": {"job": True}}),
        [
            ev("document.querySelector('#vault-change') === null"),
            ev("document.querySelector('#change-folder').getAttribute('aria-expanded')"),
            click("#change-folder"),
            until("!!document.querySelector('#vault-change')"),
            wait(100),
            ev(FIELD),
            ev(TYPE + "('  D:\\\\Notes\\\\MyVault  ')"),
            ev("[...document.querySelectorAll('#vault-change button')].map((b) => b.disabled)"),
            ev(
                "document.querySelector('#vault-change-path').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true})); 0"
            ),
            until("!document.querySelector('#vault-change')", 5000),
            ev(POSTS),
            ev(TOASTS),
            # Cancel and Escape close it and send nothing
            click("#change-folder"),
            until("!!document.querySelector('#vault-change')"),
            click("#vault-change .k-btn[data-variant=ghost]"),
            until("!document.querySelector('#vault-change')"),
            wait(150),
            ev("document.activeElement.id"),
            click("#change-folder"),
            until("!!document.querySelector('#vault-change')"),
            wait(50),
            ev(
                "document.querySelector('#vault-change-path').dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})); 0"
            ),
            until("!document.querySelector('#vault-change')"),
            ev("window.__posts.length"),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] is True and v[1] == "false"
    assert v[3] == [
        "Use another folder for your notes",
        "C:\\Notes\\MyNotes",
        HELP,
        True,
        [["Use this folder", True, True], ["Cancel", False, False]],
        "true",
    ]
    assert v[5] == [False, False]
    assert v[8] == [["/api/setup/vault", {"path": "D:\\Notes\\MyVault"}]] and v[9] == [
        "Keepfold now uses D:\\Notes\\MyVault."
    ]
    assert v[12] == "change-folder" and v[-1] == 1  # Cancel and Escape sent nothing more


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_field_unfolds_by_a_grid_row_over_220_ms_and_only_fades_under_reduced_motion(
    tmp_path, url
):
    anim = "document.getAnimations().filter((a) => a.transitionProperty === 'grid-template-rows').map((a) => [a.transitionProperty, a.effect.getTiming().duration])"
    out = page(
        tmp_path,
        url,
        setup(),
        [click("#change-folder"), until("!!document.querySelector('#vault-change')"), ev(anim)],
    )
    clean(out)
    assert out["v"][1] == [["grid-template-rows", 220]]
    out = page(
        tmp_path,
        url,
        setup(),
        [
            click("#change-folder"),
            until("!!document.querySelector('#vault-change')"),
            wait(100),
            ev(anim),
        ],
        reduced=True,
    )
    clean(out)
    assert out["v"][1] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_temporary_folder_shows_the_warning_row_whose_change_folder_opens_the_field(
    tmp_path, url
):
    out = page(
        tmp_path,
        url,
        setup(vault(temp=True)),
        [
            ev(ROW + "('#row-temp')"),
            click("#row-temp button"),
            until("!!document.querySelector('#vault-change')"),
            ev("document.querySelector('#change-folder').getAttribute('aria-expanded')"),
        ],
    )
    clean(out)
    row = out["v"][0]
    assert (
        row["state"] == "Check"
        and row["label"] == "This notes folder is in a temporary folder"
        and row["detail"]
        == "Windows can empty it at any time. Use Change folder to pick your real notes folder."
    )
    assert (
        row["buttons"] == ["Change folder: temporary notes folder"]
        and row["primary"] == ["Change folder"]
        and out["v"][2] == "true"
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_changed_folder_that_leaves_apps_on_the_old_one_toasts_with_an_action_and_keeps_a_row_until_connect_applies(
    tmp_path, url
):
    """Old :3179: the toast says so with Open Connect AI apps; a lasting row (the board's primary) stays until Connect's Apply succeeds."""
    msg = (
        "Your AI apps still use your old folder. Open Connect AI apps and click Apply to move them."
    )
    out = page(
        tmp_path,
        url,
        setup(
            vault(),
            fnstub("/api/job", SET_DONE % "true"),
            **{"/api/setup/vault": {"job": True}, "/api/connect": NO_APPS},
        ),
        [
            click("#change-folder"),
            until("!!document.querySelector('#vault-change')"),
            ev(TYPE + "('D:\\\\New')"),
            click("#vault-change .k-btn[data-variant=primary]"),
            until("!!document.querySelector('#row-reconnect')", 5000),
            ev(
                "[document.querySelector('.toast .toast-msg').textContent, [...document.querySelectorAll('.toast button')].map((b) => b.textContent).filter(Boolean)]"
            ),
            ev(ROW + "('#row-reconnect')"),
            # Connect's Apply ends well: the row goes
            fnstub_step(
                "/api/job",
                "() => (" + ended("Connecting your AI apps", section="connect", ok=True) + ")",
            ),
            wait(10),
            ev(
                "window.__stub['/api/job'] = () => ("
                + ended("Connecting your AI apps", section="connect", ok=True)
                + "); 0"
            ),
            ev("[...document.querySelectorAll('.toast button')].map((b) => b.textContent)"),
            click(".toast button"),
            until("location.hash === '#settings/connect'"),
        ],
    )
    clean(out)
    toast, row = out["v"][3], out["v"][4]
    assert toast == [f"Keepfold now uses D:\\Notes\\MyVault. {msg}", ["Open Connect AI apps"]]
    assert (
        row["state"] == "Check"
        and row["detail"] == "Open Connect AI apps and click Apply to move them."
        and row["buttons"] == ["Open Connect AI apps"]
        and row["primary"] == ["Open Connect AI apps"]
    )


# The Connect screen is real since the toast's button opens it, so it needs the server's shape
NO_APPS = {
    "targets": [],
    "vault": True,
    "instructions": "",
    "skill_zip": "",
    "skill_zip_found": False,
    "skill_url": "",
    "hide_ids": False,
}


def fnstub_step(path: str, js: str) -> dict:
    return ev(f"window.__stub[{json.dumps(path)}] = {js}; 0")


# ---- Open buttons, Snapshot, History ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_open_buttons_post_what_and_a_missing_obsidian_says_so(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(None, **{"/api/open": {"obsidian": False}}),
        [
            click("#row-folder .kr-acts button:nth-child(1)"),
            until("(" + TOASTS + ").length > 0"),
            ev(TOASTS),
            click("#row-folder .kr-acts button:nth-child(2)"),
            wait(300),
            ev(POSTS),
        ],
    )
    clean(out)
    assert out["v"][1] == ["Obsidian is not installed, so it opened with this computer’s own app."]
    assert out["v"][2] == [["/api/open", {"what": "vault"}], ["/api/open", {"what": "folder"}]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_export_snapshot_downloads_in_the_browser_runs_a_job_on_the_desktop_and_does_nothing_when_cancelled(
    tmp_path, url
):
    snap = "#row-snapshot button"
    out = page(
        tmp_path,
        url,
        setup(
            None,
            **{
                "/api/vault/export": {"download": "/api/vault/snapshot"},
                "/api/vault/snapshot": {"x": 1},
            },
        ),
        [
            click(snap),
            until("(" + TOASTS + ").length > 0"),
            ev(TOASTS),
            ev("window.__dl"),
            ev("window.__timers"),
            ev("window.__urls.filter((u) => u.includes('snapshot'))"),
        ],
    )
    clean(out)
    assert out["v"][1] == ["Snapshot saved to your downloads."] and out["v"][2] == [
        ["keepfold-snapshot.html", "blob:"]
    ]
    assert out["v"][3] == [60000] and out["v"][4] == ["GET /api/vault/snapshot"]
    jobd = page(
        tmp_path,
        url,
        setup(
            None,
            fnstub("/api/job", "() => (" + ended("Exporting a snapshot", ok=True) + ")"),
            **{"/api/vault/export": {"job": True}},
        ),
        [
            click(snap),
            until("window.__urls.includes('GET /api/job')", 4000),
            ev("window.__dl.length"),
            ev("window.__urls.filter((u) => u.includes('snapshot'))"),
        ],
    )
    clean(jobd)
    assert jobd["v"][1] == 0 and jobd["v"][2] == []
    nothing = page(
        tmp_path,
        url,
        setup(None, **{"/api/vault/export": {"cancelled": True}}),
        [
            click(snap),
            wait(600),
            ev(
                "[window.__dl.length, document.querySelectorAll('.toast').length, window.__urls.filter((u) => u.includes('snapshot')).length]"
            ),
        ],
    )
    clean(nothing)
    assert nothing["v"][0] == [0, 0, 0]
    failed = page(
        tmp_path,
        url,
        setup(
            None,
            **{
                "/api/vault/export": {"download": "/api/vault/snapshot"},
                "/api/vault/snapshot": {"status": 500, "json": {"error": "x"}},
            },
        ),
        [click(snap), until("document.querySelectorAll('.toast').length > 0"), ev(TOASTS)],
    )
    clean(failed)
    assert failed["v"][1] == ["x"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_history_checkboxes_post_both_values_show_saved_disable_the_private_one_while_off_and_undo_a_failure(
    tmp_path, url
):
    cb = "#g-on [role=switch]"
    out = page(
        tmp_path,
        url,
        setup(None, **{"/api/vault/git": {}}),
        [
            ev(
                "[...document.querySelectorAll('#history .kr-row')].map((r) => [r.id, r.querySelector('.kr-label').textContent, r.querySelector('[role=switch]').getAttribute('aria-checked'), r.querySelector('[role=switch]').hasAttribute('data-disabled')])"
            ),
            click("#g-private [role=switch]"),
            until("!!document.querySelector('.saved')"),
            ev(POSTS),
            ev("document.querySelector('#announce').textContent"),
            click(cb),
            wait(400),
            ev("window.__posts.slice(-1)"),
            ev("document.querySelector('#g-private [role=switch]').hasAttribute('data-disabled')"),
            ev(
                "(() => { const c = document.querySelector('#g-private [role=switch]'); return [c.getAttribute('aria-describedby') === document.querySelector('#g-private .kr-detail').id, document.querySelector('#g-private .kr-detail').textContent]; })()"
            ),
            fnstub_step("/api/vault/git", "() => ({status: 400, json: {error: 'No.'}})"),
            click(cb),
            until("(" + TOASTS + ").includes('No.')"),
            ev("document.querySelector('#g-on [role=switch]').getAttribute('aria-checked')"),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] == [
        [
            "g-on",
            "Keep your notes folder’s history in git (lets you undo sessions; uses more disk as it grows)",
            "true",
            False,
        ],
        ["g-private", "Include private browsing pages in git history", "false", False],
    ]
    assert (
        v[2] == [["/api/vault/git", {"enabled": True, "private_browsing": True}]]
        and v[3] == "Saved"
    )
    assert (
        v[4] == [["/api/vault/git", {"enabled": False, "private_browsing": True}]] and v[5] is True
    )
    assert v[6][0] is True and v[6][1].startswith(
        "Off (the default): private browsing pages stay out of git."
    )
    assert v[9] == "false"  # the failed save put the box back


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_git_off_at_load_disables_the_private_checkbox(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(vault(git={"enabled": False, "private_browsing": True})),
        [
            ev(
                "[document.querySelector('#g-on [role=switch]').getAttribute('aria-checked'), document.querySelector('#g-private [role=switch]').getAttribute('aria-checked'), document.querySelector('#g-private [role=switch]').hasAttribute('data-disabled')]"
            )
        ],
    )
    clean(out)
    assert out["v"][0] == ["false", "true", True]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_health_and_the_buttons_send_once_show_busy_and_a_failure_is_an_error_toast(tmp_path, url):
    """Old sweep (:1826), Dashboard and vault's buttons: one request while the app holds the answer, aria-busy and never disabled; a refusal is an error toast."""
    out = page(
        tmp_path,
        url,
        setup(
            None,
            fnstub(
                "/api/vault/doctor",
                "() => new Promise((r) => window.__rel = () => r({status: 400, json: {error: 'Not now.'}}))",
            ),
        ),
        [
            click("#row-health button"),
            click("#row-health button"),
            wait(200),
            ev(
                "[document.querySelector('#row-health button').getAttribute('aria-busy'), document.querySelector('#row-health button').disabled, window.__posts.length]"
            ),
            ev("window.__rel(); 0"),
            until("(" + TOASTS + ").includes('Not now.')"),
            ev("document.querySelector('#row-health button').getAttribute('aria-busy')"),
        ],
    )
    clean(out)
    assert out["v"][0] == ["true", False, 1] and out["v"][3] is None


# ---- accessibility, motion, source ----

STATES = {
    "everything": vault(temp=True),
    "no-folder": {"path": None, "ok": False},
    "no-backup-yet": vault(
        backups=0,
        last_backup=None,
        restore_test=["WARN", "never run: nothing has shown a backup restores"],
    ),
    "folder-inside-vault": vault(backups=0, backup_folder=None),
    "git-off": vault(git={"enabled": False, "private_browsing": False}),
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(STATES))
def test_every_folder_state_passes_the_accessibility_harness(tmp_path, url, state):
    report = check_a11y(
        url + "#vault",
        tmp_path,
        ready_js="!!document.querySelector('#folder')",
        init=setup(STATES[state]),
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
def test_the_open_field_the_test_result_and_the_saved_mark_pass_axe_in_light_and_dark(
    tmp_path, url
):
    res = {
        "ok": False,
        "needs_passphrase": True,
        "text": "This backup needs its passphrase. Test it in a terminal:",
        "command": "keepfold backup verify",
    }
    steps = [{"op": "eval", "js": AXE.read_text(encoding="utf-8"), "skip": True}]
    for _name, open_steps in [
        (
            "change field",
            [
                click("#change-folder"),
                until("!!document.querySelector('#vault-change')"),
                wait(400),
            ],
        ),
        (
            "sealed result",
            [
                click("#vault-change .k-btn[data-variant=ghost]"),
                click(TEST_BTN),
                until("!!document.querySelector('.st-code')", 4000),
                wait(300),
            ],
        ),
        (
            "saved mark",
            [click("#g-on [role=switch]"), until("!!document.querySelector('.saved')")],
        ),
    ]:
        for scheme, mode in (("light", LIGHT), ("dark", DARK)):
            if scheme == "light":
                steps += open_steps
            steps += [mode, wait(150), until_skip(ANIMS_DONE), ev(AXE_RUN)]
        steps += [LIGHT]
    out = page(
        tmp_path,
        url,
        setup(
            vault(temp=True),
            verify_job(**res),
            **{"/api/backup/verify": {"job": True}, "/api/vault/git": {}},
        ),
        steps,
    )
    clean(out)
    found = [v for v in out["v"] if isinstance(v, list)]
    assert len(found) == 6 and all(v == [] for v in found), found


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_animation_runs_after_any_action_under_reduced_motion(tmp_path, url):
    none = ev(
        "document.getAnimations().filter((a) => !/^edge-[tb]$/.test(a.animationName || '')).filter((a) => !a.effect || !a.effect.getKeyframes().every((k) => Object.keys(k).every((p) => /^(offset|easing|composite|computedOffset|opacity|backgroundColor|color|borderColor|outlineColor|fill|stroke)$/.test(p)))).map((a) => a.animationName || a.transitionProperty || a.constructor.name)"
    )
    out = page(
        tmp_path,
        url,
        setup(
            None,
            verify_job(ok=True, text="x"),
            **{"/api/backup/verify": {"job": True}, "/api/vault/git": {}},
        ),
        [
            click("#change-folder"),
            until("!!document.querySelector('#vault-change')"),
            wait(500),
            none,
            click("#vault-change .k-btn[data-variant=ghost]"),
            wait(500),
            none,
            click("#g-on [role=switch]"),
            wait(500),
            none,
            click(TEST_BTN),
            wait(1500),
            none,
        ],
        reduced=True,
    )
    clean(out)
    lists = [v for v in out["v"] if isinstance(v, list)]
    assert lists and all(v == [] for v in lists), lists


def test_the_folder_sources_have_no_html_sinks_no_middle_dots_no_arrows_and_no_second_fetch():
    for f in (SRC / "screens" / "vault.tsx", SRC / "lastaction.tsx"):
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
        assert "<Row " not in t
    assert re.search(
        r"^export const vaultScreen",
        (SRC / "screens" / "vault.tsx").read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert "vault: vaultScreen" in (SRC / "screens.ts").read_text(encoding="utf-8")


# ---- screenshots: KEEPFOLD_SHOTS=<folder> (default D:/tmp/pt/w3bfold-shots), light and dark at 1440 and 320 px ----


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    "state", ["everything", "no-folder", "no-backup-yet", "folder-inside-vault", "git-off"]
)
def test_screenshots_of_the_folder_states(tmp_path, url, state):
    SHOTS.mkdir(parents=True, exist_ok=True)
    steps = [wait(500)]
    for scheme in ("light", "dark"):
        for w, h in ((1440, 1500), (320, 3200)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(400),
                {"op": "shot", "path": str(SHOTS / f"folder-{state}-{scheme}-{w}.png")},
            ]
    out = run_page(
        tmp_path,
        url + "#vault",
        [READY, until("!!document.querySelector('#folder, #row-none')", 8000), *steps],
        init=setup(STATES[state]),
        limit=150,
    )
    clean(out)


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_of_the_change_field_and_the_backup_test_results(tmp_path, url):
    SHOTS.mkdir(parents=True, exist_ok=True)
    cases = {
        "change-field": [
            click("#change-folder"),
            until("!!document.querySelector('#vault-change')"),
            wait(500),
        ],
        "test-pass": [
            fnstub_step(
                "/api/job",
                "() => ("
                + ended(NAME, ok=True, text="The newest backup restores and matches your notes.")
                + ")",
            ),
            click(TEST_BTN),
            wait(2500),
        ],
        "test-difference": [
            fnstub_step(
                "/api/job",
                "() => ("
                + ended(
                    NAME,
                    error="missing: people/a.md\nchanged: notes/b.md\nRun `keepfold backup verify` for the full list.",
                )
                + ")",
            ),
            click(TEST_BTN),
            wait(2500),
        ],
        "test-sealed": [
            fnstub_step(
                "/api/job",
                "() => ("
                + ended(
                    NAME,
                    ok=False,
                    needs_passphrase=True,
                    text="This backup needs its passphrase. Test it in a terminal:",
                    command="keepfold backup verify",
                )
                + ")",
            ),
            click(TEST_BTN),
            wait(2500),
        ],
    }
    for name, open_steps in cases.items():
        steps = [*open_steps]
        for scheme in ("light", "dark"):
            for w, h in ((1440, 1700), (320, 3600)):
                steps += [
                    {
                        "op": "media",
                        "features": [{"name": "prefers-color-scheme", "value": scheme}],
                    },
                    {"op": "viewport", "w": w, "h": h},
                    wait(400),
                    {"op": "shot", "path": str(SHOTS / f"folder-{name}-{scheme}-{w}.png")},
                ]
        out = page(
            tmp_path, url, setup(vault(temp=True), **{"/api/backup/verify": {"job": True}}), steps
        )
        clean(out)
