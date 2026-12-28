"""`keepfold app` updates (only on a click; the network and the installer are faked), What's new
shown once after an update, and Uninstall Keepfold."""

import json
import os
import sys
import time
from pathlib import Path

import pytest
from _app_helpers import _release, call, wait_job
from _app_helpers import app as app
from _app_helpers import fakes as fakes
from _app_helpers import github as github
from _app_helpers import uninstall as uninstall
from _app_helpers import vault as vault

from keepfold import ai_apps, update
from keepfold.app import server

pytestmark = pytest.mark.usefixtures("home")

# ---- updates: only on a click; the network and the installer are faked ----------------------


def test_update_state_and_status_ask_no_one(app, monkeypatch):
    from keepfold import update

    monkeypatch.setattr(update, "latest", lambda: pytest.fail("a GET went to GitHub"))
    monkeypatch.setattr(update, "current", lambda: "0.1.0")
    want = {"current": "0.1.0", "mode": "dev", "ready": None, "auto": False, "previous": None}
    assert call(app, "GET", "/api/update")[1] == want
    assert call(app, "GET", "/api/status")[1]["update"] == want


def test_update_check_newer_same_and_errors(app, github, monkeypatch):
    from keepfold import update

    assert call(app, "POST", "/api/update/check", {})[0] == 200
    j = wait_job(app)
    r = j["result"]
    assert j["section"] == "update" and r["newer"] and r["latest"] == "9.0.0"
    assert r["current"] == "0.1.0" and r["mode"] == "dev" and r["size"] == 32 * 2**20
    assert r["notes_url"].endswith("/v9.0.0") and r["command"] == update.command("v9.0.0")
    monkeypatch.setattr(update, "latest", lambda: _release((0, 1, 0)))
    call(app, "POST", "/api/update/check", {})
    assert wait_job(app)["result"]["newer"] is False
    monkeypatch.setattr(update, "mode", lambda: "installer")
    call(app, "POST", "/api/update/check", {})
    assert "command" not in wait_job(app)["result"]

    def offline():
        raise update.UpdateError("Could not reach GitHub.")

    monkeypatch.setattr(update, "latest", offline)
    call(app, "POST", "/api/update/check", {})
    assert wait_job(app)["error"] == "Could not reach GitHub."
    assert github == []


def test_update_apply_refuses_a_dev_install_with_the_command(app, github):
    code, js, _, _ = call(app, "POST", "/api/update/apply", {})
    assert code == 400 and "KeepfoldSetup.exe" in js["error"] and "uv tool install" in js["error"]
    assert github == [] and app.jobs.cur is None


def test_update_apply_downloads_launches_and_quits(app, github, monkeypatch, tmp_path):
    from keepfold import update

    got = {}

    def download(info, dest, on_progress, cancel):
        got.update(dest=dest, cancel=cancel)
        on_progress(12 * 2**20, 32 * 2**20)
        time.sleep(0.3)  # long enough for a poll to see the progress line
        exe = tmp_path / "KeepfoldSetup.exe"
        exe.write_bytes(b"MZ")
        return exe

    monkeypatch.setattr(update, "mode", lambda: "installer")
    monkeypatch.setattr(update, "install_dir", lambda: tmp_path / "Keepfold")
    monkeypatch.setattr(update, "download", download)
    seen: list = []
    assert call(app, "POST", "/api/update/apply", {})[0] == 200
    j = wait_job(app, seen)
    assert j["result"]["launched"] is True and j["cancellable"] and j["error"] is None
    assert any(b"downloaded 12 of 32 MB" in raw for raw in seen)
    assert got["dest"] == Path.home() / ".keepfold" / "tmp" / "update-9.0.0"
    assert got["cancel"] is app.jobs.cur.cancelled
    assert github == [(tmp_path / "KeepfoldSetup.exe", os.getpid(), tmp_path / "Keepfold")]
    assert app.stop.wait(5)  # the app quits so the installer can replace its files


def test_update_apply_when_already_latest_or_cancelled(app, github, monkeypatch):
    from keepfold import update

    monkeypatch.setattr(update, "mode", lambda: "installer")
    monkeypatch.setattr(update, "download", lambda *a: None)  # Cancel
    call(app, "POST", "/api/update/apply", {})
    assert wait_job(app)["result"] == {"cancelled": True}
    monkeypatch.setattr(update, "latest", lambda: _release((0, 1, 0)))
    monkeypatch.setattr(update, "download", lambda *a: pytest.fail("downloaded the same version"))
    call(app, "POST", "/api/update/apply", {})
    assert wait_job(app)["result"]["launched"] is False
    assert github == [] and not app.stop.is_set()


def _waiting(version=(9, 0, 0)):
    return {**_release(version), "exe_url": None, "sha_url": None, "exe_size": 0, "waiting": True}


def test_update_check_waiting_release_is_not_ready(app, github, monkeypatch):
    """The Mac or Linux file is attached 20-30 minutes after the release: not offered yet."""
    monkeypatch.setattr(update, "mode", lambda: "app")
    monkeypatch.setattr(update, "latest", _waiting)
    call(app, "POST", "/api/update/check", {})
    r = wait_job(app)["result"]
    assert r["newer"] is False and r["waiting"] is True and "command" not in r
    assert r["note"] == (
        "Keepfold 9.0.0 is out; the file for this computer is still being "
        "prepared. Try again in half an hour."
    )


def test_update_quietly_app_mode_never_downloads(app, github, monkeypatch):
    """On Mac and Linux the background check only notifies; nothing downloads unasked."""
    from types import SimpleNamespace

    from keepfold.app import desktop

    desktop._merge_app(lambda a: {**a, "update_check": True})  # off until set (28 Dec)
    monkeypatch.setattr(update, "mode", lambda: "app")
    monkeypatch.setattr(update, "download", lambda *a: pytest.fail("downloaded in the background"))
    notes = []
    app.desktop = SimpleNamespace(notify=notes.append, win=None)
    monkeypatch.setattr(update, "latest", lambda: _waiting((9, 1, 0)))
    app.update_quietly()  # its file is still being built: not told
    assert notes == [] and app.update_ready is None
    monkeypatch.setattr(update, "latest", _release)
    app.update_quietly()
    app.update_quietly()  # every 6 hours: told once per version
    assert notes == ["Keepfold 9.0.0 is available"]
    assert app.update_ready is None and github == []


def test_update_apply_app_mode_swaps_and_quits(app, github, monkeypatch, tmp_path):
    """Mac/Linux Update now: the click downloads this computer's file and swaps it in
    (update.install), then the app quits; Programs in use come back for the user's consent, and
    a lower or equal version is never downloaded."""
    monkeypatch.setattr(update, "mode", lambda: "app")
    monkeypatch.setattr(update, "can_replace", lambda: True)
    got, installs = [], []

    def download_asset(info, dest, on_progress, cancel):
        got.append((dest, cancel))
        on_progress(12 * 2**20, 32 * 2**20)
        return tmp_path / "Keepfold-9.0.0-macos-arm64.zip"

    busy = {
        "busy": [[501, "/Applications/Keepfold.app/Contents/MacOS/keepfold-cli"]],
        "note": "Keepfold is in use by 1 program (...).",
    }
    monkeypatch.setattr(update, "download_asset", download_asset)
    monkeypatch.setattr(
        update,
        "install",
        lambda a, i, close: installs.append((a, i["version"], close)) or ({} if close else busy),
    )
    call(app, "POST", "/api/update/apply", {})
    r = wait_job(app)["result"]
    assert r["launched"] is False and r["busy"] == busy["busy"] and r["note"] == busy["note"]
    assert not app.stop.is_set()
    assert got[0][0] == Path.home() / ".keepfold" / "tmp" / "update-9.0.0"
    for bad in ("all", [501, "502"], [True]):
        assert call(app, "POST", "/api/update/apply", {"close": bad})[0] == 400
    call(app, "POST", "/api/update/apply", {"close": [501]})
    j = wait_job(app)
    assert j["result"]["launched"] is True and j["cancellable"]
    assert installs == [
        (tmp_path / "Keepfold-9.0.0-macos-arm64.zip", (9, 0, 0), []),
        (tmp_path / "Keepfold-9.0.0-macos-arm64.zip", (9, 0, 0), [501]),
    ]
    assert app.stop.wait(5) and github == []  # never the Windows installer


def test_update_apply_app_mode_refuses_a_lower_or_equal_version(app, github, monkeypatch):
    monkeypatch.setattr(update, "mode", lambda: "app")
    monkeypatch.setattr(update, "can_replace", lambda: True)
    monkeypatch.setattr(update, "download_asset", lambda *a: pytest.fail("downloaded"))
    monkeypatch.setattr(update, "install", lambda *a: pytest.fail("installed"))
    for v in ((0, 0, 9), (0, 1, 0)):
        monkeypatch.setattr(update, "latest", lambda v=v: _release(v))
        call(app, "POST", "/api/update/apply", {})
        assert wait_job(app)["result"]["launched"] is False
    assert not app.stop.is_set()


def test_no_write_access_offers_download(app, github, monkeypatch, tmp_path):
    """Review Focus 3: a standard Mac user cannot change /Applications. Update now offers the
    release page instead of failing, and downloads nothing."""
    from keepfold import app_bundle

    monkeypatch.setattr(update, "mode", lambda: "app")
    monkeypatch.setattr(sys, "platform", "darwin")
    mac_app = tmp_path / "Applications" / "Keepfold.app"
    monkeypatch.setattr(app_bundle, "app_path", lambda: mac_app)
    monkeypatch.setattr(update, "_writable", lambda p: p != mac_app.parent)
    monkeypatch.setattr(update, "download_asset", lambda *a: pytest.fail("downloaded"))
    call(app, "POST", "/api/update/apply", {})
    j = wait_job(app)
    r = j["result"]
    assert j["error"] is None and r["launched"] is False
    assert r["download_url"] == "https://github.com/o/r/releases/tag/v9.0.0"
    assert "Download the new version" in r["note"]
    assert not app.stop.is_set() and github == []


@pytest.mark.parametrize(
    "plat,want",
    [
        ("darwin", "Open Keepfold from Applications or Launchpad to reopen it."),
        ("linux", "Open Keepfold from the app menu to reopen it."),
    ],
)
def test_reopen_app_mode_per_os(monkeypatch, plat, want):
    monkeypatch.setattr(update, "mode", lambda: "app")
    monkeypatch.setattr(sys, "platform", plat)
    assert server.reopen() == want


@pytest.mark.parametrize("plat,opener", [("darwin", ["open"]), ("linux", ["xdg-open"])])
def test_open_path_uses_os_opener(monkeypatch, tmp_path, plat, opener):
    """Folders open in Finder or the file manager, not the browser."""
    import webbrowser

    ran = []
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: pytest.fail("opened the browser"))
    monkeypatch.setattr(server, "_open", webbrowser.open)  # the default, not the fakes' recorder
    monkeypatch.setattr(
        ai_apps, "_run", lambda args, timeout=300: ran.append((args, timeout)) or (True, "")
    )
    monkeypatch.setattr(sys, "platform", plat)
    server._open_path(tmp_path)
    assert ran == [([*opener, str(tmp_path)], 10)]


# ---- What's new: shown once after an update -----------------------------------------------


@pytest.fixture
def newsfile(tmp_path, monkeypatch):
    from keepfold.app import news

    p = tmp_path / "whats_new.json"
    p.write_text(
        json.dumps(
            {v: {"items": [f"item {v}"], "do": []} for v in ("0.2.1", "0.2.2", "0.2.3", "0.3.0")}
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(news, "NEWS", p)
    return news


def test_whats_new_fresh_install_records_silently(newsfile, monkeypatch):
    from keepfold import taint, update

    monkeypatch.setattr(update, "current", lambda: "0.2.3")
    assert newsfile.card()["show"] == []  # nothing remembered: nothing shown
    newsfile.start()
    assert taint.config()["app"]["whats_new_seen"] == "0.2.3"
    assert newsfile.card() == {
        "show": [],
        "current": {"version": "0.2.3", "items": ["item 0.2.3"], "do": []},
    }


def test_whats_new_init_before_the_first_app_open_is_a_fresh_install(
    newsfile, tmp_path, monkeypatch
):
    from keepfold import taint, update
    from keepfold.cli import _init

    monkeypatch.setattr(update, "current", lambda: "0.2.3")
    _init(tmp_path / "v")
    newsfile.start()  # the first app open, after `keepfold init` set the vault
    assert taint.config()["app"]["whats_new_seen"] == "0.2.3"
    assert newsfile.card()["show"] == []


def test_whats_new_an_existing_user_without_a_record_sees_everything_since_0_2_1(
    newsfile, tmp_path, monkeypatch
):
    from keepfold import taint, update

    taint.write_config({"vault": str(tmp_path / "v")})  # set up before this card existed
    monkeypatch.setattr(update, "current", lambda: "0.2.3")
    newsfile.start()
    assert taint.config()["app"]["whats_new_seen"] == newsfile.BEFORE_NEWS == "0.2.1"
    assert [e["version"] for e in newsfile.card()["show"]] == ["0.2.3", "0.2.2"]


def test_whats_new_after_an_update_shows_the_versions_between_then_got_it(
    newsfile, app, monkeypatch
):
    from keepfold import taint, update

    taint.write_config({"app": {"other": 1, "whats_new_seen": "0.2.1"}})
    monkeypatch.setattr(update, "current", lambda: "0.2.3")
    newsfile.start()  # something is remembered: left alone
    got = call(app, "GET", "/api/status")[1]["whats_new"]
    assert [e["version"] for e in got["show"]] == ["0.2.3", "0.2.2"]  # newest first, no 0.3.0
    assert got["current"]["version"] == "0.2.3"
    assert taint.config()["app"]["whats_new_seen"] == "0.2.1"  # GET changes nothing
    assert call(app, "POST", "/api/whats_new/seen", {})[0] == 200
    assert taint.config()["app"] == {"other": 1, "whats_new_seen": "0.2.3"}
    assert call(app, "GET", "/api/status")[1]["whats_new"]["show"] == []


@pytest.mark.parametrize("bad", ["not a version", 3, ["0.2.1"], None])
def test_whats_new_a_bad_record_is_ignored(newsfile, monkeypatch, bad):
    from keepfold import taint, update

    taint.write_config({"app": {"whats_new_seen": bad}})
    monkeypatch.setattr(update, "current", lambda: "0.2.3")
    assert newsfile.card()["show"] == []
    newsfile.start()  # treated as a fresh install
    assert taint.config()["app"]["whats_new_seen"] == "0.2.3"


def test_whats_new_ships_plain_entries():
    from keepfold import update
    from keepfold.app import news

    running = news._v(update.current())
    for v, e in news._entries().items():
        # a draft for the next release (ahead of this package, so never shown) may be shorter
        least = 1 if running and update.newer(news._v(v), running) else 3
        assert news._v(v) and least <= len(e["items"]) <= 6 and isinstance(e["do"], list), v
        assert all(isinstance(x, str) and x for x in e["items"] + e["do"]), v


@pytest.mark.parametrize("gone", [ConnectionAbortedError, ConnectionResetError, BrokenPipeError])
def test_a_browser_that_leaves_mid_answer_is_dropped_quietly(vault, gone):
    """Leaving a page mid-response (WinError 10053 on Windows) is no error: `_send` drops it and
    closes the connection instead of raising a traceback into app.log."""
    srv, _ = server.make_server(vault)
    try:
        h = object.__new__(srv.RequestHandlerClass)

        class Gone:
            def write(self, b):
                raise gone(10053, "aborted")

        h.wfile, h.command, h.request_version, h.close_connection = Gone(), "GET", "HTTP/1.1", False
        h.requestline, h.client_address = "GET / HTTP/1.1", ("127.0.0.1", 1)
        h._send(200, {"ok": True})
        assert h.close_connection is True
    finally:
        srv.server_close()


# ---- Uninstall Keepfold… (port Task 25) ---------------------------------------------------


def test_uninstall_refused_outside_the_mac_and_linux_app(app, uninstall, monkeypatch):
    calls, _ = uninstall
    for m in ("installer", "dev"):
        monkeypatch.setattr(update, "mode", lambda m=m: m)
        st, js, _, _ = call(app, "POST", "/api/app/uninstall", {})
        assert st == 400 and "Mac and Linux app" in js["error"]
    assert calls == [] and app.jobs.cur is None


def test_uninstall_mac_trashes_the_app_and_quits(app, uninstall, monkeypatch):
    calls, mac_app = uninstall
    monkeypatch.setattr(sys, "platform", "darwin")
    call(app, "POST", "/api/app/uninstall", {})
    j = wait_job(app)
    assert j["error"] is None and j["result"]["removed"] is True, j
    assert calls == ["steps", ("trash", mac_app)]
    assert app.stop.wait(5)


def test_uninstall_mac_trash_failure_says_so_and_stays(app, uninstall, monkeypatch):
    calls, _ = uninstall

    def no_trash(p):
        raise OSError("not permitted")

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(update, "_trash", no_trash)
    call(app, "POST", "/api/app/uninstall", {})
    r = wait_job(app)["result"]
    assert r["removed"] is False and "not permitted" in r["note"] and "Trash" in r["note"]
    assert not app.stop.wait(2.5)


def _user_copies() -> Path:
    copies = Path.home() / ".local" / "share" / "keepfold" / "app"
    (copies / "9.0.0").mkdir(parents=True)
    (copies / "9.0.0" / "keepfold-app").write_text("x")
    return copies


def test_uninstall_linux_apt_first_then_user_copies_and_quits(app, uninstall, monkeypatch):
    """apt first; the per-user copies (this app may run from one) go last, after apt worked."""
    calls, _ = uninstall
    monkeypatch.setattr(sys, "platform", "linux")
    copies = _user_copies()
    monkeypatch.setattr(
        update, "_apt_remove", lambda: calls.append(("apt", copies.exists())) or (True, "")
    )
    call(app, "POST", "/api/app/uninstall", {})
    r = wait_job(app)["result"]
    assert r["removed"] is True and calls == ["steps", ("apt", True)]  # still there during apt
    assert not copies.exists()
    assert (Path.home() / ".local" / "share" / "keepfold").is_dir()  # only app/ goes
    assert app.stop.wait(5)


def test_uninstall_linux_cancelled_pkexec_says_run_apt(app, uninstall, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    copies = _user_copies()
    monkeypatch.setattr(update, "_apt_remove", lambda: (False, "Request dismissed"))
    call(app, "POST", "/api/app/uninstall", {})
    r = wait_job(app)["result"]
    assert r["removed"] is False and "sudo apt remove keepfold" in r["note"]
    assert (copies / "9.0.0" / "keepfold-app").is_file()  # kept: Keepfold is still installed
    assert not app.stop.wait(2.5)


def test_uninstall_steps_failure_is_reported(app, uninstall, monkeypatch):
    from keepfold import cli

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(cli, "uninstall_steps", lambda say: True)
    call(app, "POST", "/api/app/uninstall", {})
    assert wait_job(app)["result"]["steps_failed"] is True


def test_update_back_reinstalls_the_kept_copy_and_quits(app, github, monkeypatch, tmp_path):
    from keepfold import update

    code, js, _, _ = call(app, "POST", "/api/update/back", {})  # nothing kept yet
    assert code == 400 and "No earlier version" in js["error"] and github == []
    inst = tmp_path / "Keepfold"
    inst.mkdir()
    (inst / update.EXE).write_bytes(b"MZ old")
    monkeypatch.setattr(update, "install_dir", lambda: inst)
    update.keep_previous(inst, tmp_path / "bk.zip")
    code, js, _, _ = call(app, "POST", "/api/update/back", {})
    assert code == 200 and js["launched"] is True and js["backup"] == str(tmp_path / "bk.zip")
    assert github == [(update.previous_dir() / update.EXE, os.getpid(), inst)]
    assert app.stop.wait(5)


def test_update_state_carries_the_kept_previous_version(app, monkeypatch, tmp_path):
    inst = tmp_path / "Keepfold"
    inst.mkdir()
    (inst / update.EXE).write_bytes(b"MZ old")
    monkeypatch.setattr(update, "current", lambda: "0.1.0")
    update.keep_previous(inst, None)
    assert call(app, "GET", "/api/update")[1]["previous"] == "0.1.0"
