# ruff: noqa: E501, F811
"""Status in the real browser: the edition card, copy details, updates and go back.
Part 2 of 3; the shared setup is in _web_status_helpers.py."""

import json
import os
import sys

import pytest
from _web_shell_helpers import (  # noqa: F401  (a fixture)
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
from _web_status_helpers import (
    GO_BACK,
    POSTS,
    UPDATE,
    clean,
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
                "[document.querySelector('#edition h2').textContent, document.querySelector('#edition .kr-label').textContent, document.querySelector('#edition .kr-detail').textContent, [...document.querySelectorAll('#edition .kr-acts .k-btn')].map((b) => [b.tagName, b.textContent])]"
            ),
            ev(
                "[document.querySelector('#connects .st-foldtrigger').getAttribute('aria-expanded'), document.querySelectorAll('#connects li').length]"
            ),
            click("#connects .st-foldtrigger"),
            wait(300),
            ev(
                "[document.querySelector('#connects .st-foldtrigger').getAttribute('aria-expanded'), [...document.querySelectorAll('#connects li')].map((l) => l.textContent), document.querySelector('#connects li').getBoundingClientRect().height > 0]"
            ),
            click("#edition .kr-acts .k-btn:nth-child(2)"),
            wait(300),
            ev("[location.hash, document.querySelector('main h1').textContent]"),
        ],
    )
    clean(out)
    ed, closed, opened, jump = out["v"][1:]
    assert ed[:3] == [
        "Edition",
        "Keepfold Teams",  # one word for the edition, not a label and a tag
        "Everything in Personal, plus a team server your firm’s AI apps share. Study and placement screens are off; your notes are unchanged.",
    ]
    assert ed[3] == [
        ["A", "Change in About you"],
        ["BUTTON", "Open Keepfold Teams"],
    ]  # the change is a link to About you
    assert (
        closed[0] == "false"
        and opened[0] == "true"
        and opened[1] == ["GitHub: update checks", "ollama.com: the model you pick"]
        and opened[2] is True
    )
    assert jump == ["#settings/business", "Keepfold Teams"]
    out = page(
        tmp_path,
        url,
        setup(payload(), stub("/api/business", {"edition": "student"})),
        [wait(500), ev("!!document.querySelector('#edition')")],
    )
    clean(out)
    assert out["v"][-1] is True  # Student has its own card now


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
            until(DIALOG_OPEN),
            ev("document.querySelector('.dialog-title').textContent"),
            click("#confirm-no"),
            wait(300),
            ev(POSTS),
            click("#updates .k-btn[data-variant=primary]"),
            until(DIALOG_OPEN),
            click("#confirm-ok"),
            wait(300),
            ev(POSTS),
        ],
    )
    clean(out)
    rows, _, title, cancelled, _, posts = out["v"]
    assert title == "Restart Keepfold to update?" and cancelled == []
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
                + ", !!document.querySelector('#gone'), !!document.querySelector('.dialog'), !!document.querySelector('#go-back'), !!document.querySelector('.toast .toast-ic')]"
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


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_report_is_asked_for_when_copy_details_is_reached_not_when_the_page_opens(
    tmp_path, url
):
    """The report costs the server a second or more: opening Status asks nothing, a pointer on Copy details asks once, and the click uses that
    answer (a click before it would ask by itself)."""
    asked = "window.__urls.filter((u) => u === 'GET /api/status/report').length"
    out = page(
        tmp_path,
        url,
        setup(None),
        [
            wait(800),
            ev(asked),
            {"op": "move", "sel": "#report .kr-acts button"},
            wait(500),
            ev(asked),
            {"op": "moveaway"},
            {"op": "move", "sel": "#report .kr-acts button"},
            wait(300),
            ev(asked),
            click("#report .kr-acts button"),
            wait(300),
            ev(asked),
        ],
    )
    clean(out)
    assert out["v"][-4:] == [0, 1, 1, 1]
