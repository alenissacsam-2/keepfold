"""`keepfold app` install, app manager and first run: quiet updates, Obsidian detection, start at
login, Git and disk-space checks, the launcher and a second launch."""

import contextlib
import hashlib
import http.client
import io
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

import pytest
from _app_helpers import ENTRY, _release, call, daytime, wait_job
from _app_helpers import app as app
from _app_helpers import fakes as fakes
from _app_helpers import github as github
from _app_helpers import vault as vault

from keepfold import ai_apps, update
from keepfold.app import actions, desktop, server, status, wizard

pytestmark = pytest.mark.usefixtures("home")

REAL_OBSIDIAN = server._obsidian  # before `fakes` replaces it
# ---- v7 review A: install, app manager, first run --------------------------------------------


def test_quiet_update_prepares_once_notifies_once_and_waits_for_the_click(app, github, monkeypatch):
    """On Windows too the background check only tells that a newer installer exists
    (once per version), downloads nothing and never applies it; Update now downloads it."""
    from types import SimpleNamespace

    from keepfold import update

    desktop._merge_app(lambda a: {**a, "update_check": True})  # off until set (28 Dec)
    got = []

    def download(info, dest, on_progress, cancel):
        got.append(dest)
        dest.mkdir(parents=True, exist_ok=True)
        (dest / update.EXE).write_bytes(b"MZ")
        return dest / update.EXE

    monkeypatch.setattr(update, "mode", lambda: "installer")
    monkeypatch.setattr(update, "install_dir", lambda: None)
    monkeypatch.setattr(update, "download", lambda *a: pytest.fail("downloaded unasked"))
    notes = []
    app.desktop = SimpleNamespace(notify=notes.append, win=None)
    app.update_quietly()
    app.update_quietly()  # every 6 hours: the same version is not told again
    assert github == [] and not app.stop.is_set() and app.update_ready is None
    assert notes == ["Keepfold 9.0.0 is available"]
    assert call(app, "GET", "/api/home/version")[1]["update"] is None  # nothing prepared
    assert call(app, "GET", "/api/update")[1]["ready"] is None
    app.update_quietly()  # a restart: the same version is not notified again
    assert len(notes) == 1
    desktop.save_notify({"updates": False})
    desktop.save_state("update_notified", None)
    app.update_quietly()
    assert len(notes) == 1  # the setting is off
    monkeypatch.setattr(update, "download", download)
    call(app, "POST", "/api/update/apply", {})  # Update now: the click downloads it
    assert wait_job(app)["result"]["launched"] is True
    assert got == [update.dest_dir(_release())]
    assert github == [(got[0] / update.EXE, os.getpid(), None)]
    assert app.stop.wait(5)


def test_quiet_update_in_a_dev_install_notes_the_command(app, github, monkeypatch):
    from keepfold import update

    desktop._merge_app(lambda a: {**a, "update_check": True})  # off until set (28 Dec)
    monkeypatch.setattr(update, "download", lambda *a: pytest.fail("a dev install downloaded"))
    app.update_quietly()
    assert app.update_ready["command"] == update.command("v9.0.0") and github == []
    monkeypatch.setattr(update, "latest", lambda: _release((0, 1, 0)))
    app.update_ready = None
    app.update_quietly()  # not newer: nothing
    assert app.update_ready is None


def test_quiet_update_skipped_while_the_setting_is_off(app, github, monkeypatch):
    """app.update_check false: no GitHub request and no download, read again each pass; the
    Check for updates button still asks. Missing (the default) or false: no pass; true: it runs."""
    from keepfold import update

    asked = []
    real = update.latest
    monkeypatch.setattr(update, "latest", lambda: asked.append(1) or real())
    monkeypatch.setattr(update, "download", lambda *a: pytest.fail("downloaded while off"))
    for bad in ({"enabled": "no"}, {}, {"enabled": False, "extra": 1}):
        assert call(app, "POST", "/api/app/update-check", bad)[0] == 400
    assert call(app, "GET", "/api/update")[1]["auto"] is False  # missing: off
    assert call(app, "POST", "/api/app/update-check", {"enabled": False})[1] == {"enabled": False}
    assert call(app, "GET", "/api/status")[1]["update"]["auto"] is False
    app.update_quietly()
    assert asked == [] and app.update_ready is None
    call(app, "POST", "/api/update/check", {})  # the button works either way
    assert wait_job(app)["result"]["newer"] is True and asked == [1]
    call(app, "POST", "/api/app/update-check", {"enabled": True})
    app.update_quietly()
    assert len(asked) == 2 and app.update_ready["version"] == "9.0.0"


def test_update_check_sweeps_old_installers(app, github):
    tmp = Path.home() / ".keepfold" / "tmp"
    for name in ("update-0.0.9", "update-9.0.0"):
        (tmp / name).mkdir(parents=True)
        (tmp / name / "KeepfoldSetup.exe").write_bytes(b"MZ")
    call(app, "POST", "/api/update/check", {})
    assert wait_job(app)["result"]["newer"] is True
    assert sorted(p.name for p in tmp.iterdir()) == ["update-9.0.0"]  # the one it may launch
    server.make_server(None)[0].server_close()  # a launch sweeps the rest
    assert list(tmp.iterdir()) == []


def test_a_launch_keeps_a_prepared_newer_installer(app, monkeypatch):
    """A restart before Restart to update does not fetch the same installer again."""
    monkeypatch.setattr(update, "current", lambda: "0.2.0")
    tmp = Path.home() / ".keepfold" / "tmp"
    for name in ("update-0.1.0", "update-0.3.0"):
        (tmp / name).mkdir(parents=True)
        (tmp / name / "KeepfoldSetup.exe").write_bytes(b"MZ")
        (tmp / name / "KeepfoldSetup.exe.sha256").write_text(hashlib.sha256(b"MZ").hexdigest())
    server.make_server(None)[0].server_close()
    assert [p.name for p in tmp.iterdir()] == ["update-0.3.0"]


def test_quit_cancels_the_running_job(app):
    """A13: Quit says running jobs are cancelled; a download's process is ended too."""
    ended = threading.Event()

    class Proc:
        def terminate(self):
            ended.set()

    def run(job):
        job.proc = Proc()
        job.cancelled.wait(5)
        return {"ok": False, "cancelled": job.cancelled.is_set()}

    app.jobs.start("Downloading", "setup", run, cancellable=True)
    assert call(app, "POST", "/api/quit", {})[0] == 200
    assert ended.is_set() and app.stop.is_set()
    assert wait_job(app)["result"]["cancelled"] is True


def test_open_without_obsidian_uses_the_default_app(app, vault, fakes, monkeypatch):
    """A14: no obsidian:// handler, so the folder opens with this computer's own app; and a
    plain Open folder."""
    monkeypatch.setattr(server, "_obsidian", lambda: False)
    code, js, _, _ = call(app, "POST", "/api/open", {"what": "vault"})
    assert code == 200 and js == {"ok": True, "obsidian": False}
    assert fakes[-1] == ["open", vault.resolve().as_uri()]
    code, js, _, _ = call(app, "POST", "/api/open", {"what": "folder"})
    assert code == 200 and fakes[-1] == ["open", vault.resolve().as_uri()]
    monkeypatch.setattr(server, "_obsidian", lambda: True)
    assert call(app, "POST", "/api/open", {"what": "vault"})[1]["obsidian"] is True
    assert fakes[-1][1].startswith("obsidian://open?path=")


def test_obsidian_is_found_on_macos_only_as_an_installed_app(monkeypatch, tmp_path):
    present: set[str] = set()
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(Path, "exists", lambda p: p.as_posix() in present)
    assert REAL_OBSIDIAN() is False
    present.add((tmp_path / "Applications" / "Obsidian.app").as_posix())
    assert REAL_OBSIDIAN() is True
    present.clear()
    present.add("/Applications/Obsidian.app")
    assert REAL_OBSIDIAN() is True


@pytest.mark.parametrize(
    ("ran", "found"),
    [((True, "md.obsidian.desktop"), True), ((True, ""), False), ((False, "no xdg-mime"), False)],
)
def test_obsidian_is_found_on_linux_by_its_xdg_handler(monkeypatch, ran, found):
    monkeypatch.setattr(sys, "platform", "linux")
    calls = []
    monkeypatch.setattr(
        ai_apps, "_run", lambda args, timeout=300: calls.append((args, timeout)) or ran
    )
    assert REAL_OBSIDIAN() is found
    assert calls == [(["xdg-mime", "query", "default", "x-scheme-handler/obsidian"], 5)]


def test_search_model_counts_only_a_finished_download(home):
    """A5: a cancelled download (Hugging Face's .incomplete) is not "downloaded"."""
    from keepfold import doctor, semantic

    d = semantic.models_dir() / "models--BAAI--bge" / "blobs"
    d.mkdir(parents=True)
    (d / "abc.incomplete").write_bytes(b"half")
    assert status.embedding()["downloaded"] is False
    assert doctor.check_search_model()[0] == "WARN"
    (semantic.models_dir() / doctor.MODEL_READY).write_text("downloaded\n")
    assert status.embedding()["downloaded"] is True
    assert doctor.check_search_model()[0] == "PASS"


def test_start_at_login_on_windows_is_a_run_value(monkeypatch, fakes, tmp_path, _no_real_run_key):
    """A10: Start at login is an HKCU Run value running the no-console receiver (faked
    registry); the old scheduled task goes on Add, on Remove and at app start."""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(status, "test_copy", lambda: False)  # as the installed Keepfold
    exe = tmp_path / "bin" / "keepfold.exe"
    exe.parent.mkdir()
    (exe.parent / "keepfold-receiver.exe").write_bytes(b"MZ")
    monkeypatch.setattr("keepfold.clients.keepfold_command", lambda: str(exe))
    root = Path("C:/Users/me/Vault")
    want = f'"{exe.with_name("keepfold-receiver.exe")}" --vault "{root}"'
    assert status.login_command(root) == want
    assert status.login_task() == {"supported": True, "exists": False}
    assert want in status.login_shown(root) and "HKCU" in status.login_shown(root)
    job = type("Job", (), {"say": lambda self, s: None})()
    actions.login(job, root, True)
    assert _no_real_run_key == {status.LOGIN_TASK: want} and status.login_task()["exists"] is True
    assert fakes == [["schtasks", "/Delete", "/F", "/TN", status.LOGIN_TASK]]
    actions.login(job, root, False)
    assert _no_real_run_key == {} and status.login_task()["exists"] is False
    # migration: an old task (schtasks /Delete succeeds) becomes the Run value
    monkeypatch.setattr(ai_apps, "_run", lambda a, timeout=300: (fakes.append(a), (True, ""))[1])
    actions.migrate_login(root)
    assert _no_real_run_key == {status.LOGIN_TASK: want}
    fakes.clear()
    actions.migrate_login(root)  # a Run value already there: nothing runs
    assert fakes == []


REAL_RUN = (status.run_set, status.run_delete)  # before conftest fakes them for each test


@pytest.mark.skipif(sys.platform != "win32", reason="the HKCU Run key and Task Scheduler")
def test_a_test_copy_never_changes_windows_start_up_settings(monkeypatch):
    """A Keepfold whose home folder was moved (tests, screenshots, demos) leaves the
    real install's Run values and Task Scheduler entry alone; the real install still may."""
    import winreg

    from keepfold.app import desktop

    writes = []
    for name in ("CreateKey", "SetValueEx", "DeleteValue"):
        monkeypatch.setattr(winreg, name, lambda *a, n=name: writes.append(n))
    monkeypatch.setattr(status, "run_set", REAL_RUN[0])
    monkeypatch.setattr(status, "run_delete", REAL_RUN[1])
    monkeypatch.setattr(ai_apps, "_run", lambda a, timeout=300: (writes.append(a), (True, ""))[1])
    assert status.test_copy() is True  # conftest moved USERPROFILE to a temp folder
    with pytest.raises(OSError, match="test home folder"):
        status.run_set("x")
    with pytest.raises(OSError, match="test home folder"):
        status.run_delete(desktop.AUTOSTART)
    assert actions.drop_old_task() is False
    with pytest.raises((OSError, ValueError)):  # the test home folder, or no keepfold-app
        desktop.set_autostart(True)
    assert writes == []
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Volatile Environment") as k:
        real = Path(winreg.QueryValueEx(k, "USERPROFILE")[0])
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: real))
    assert status.test_copy() is False  # the installed Keepfold, run with the real profile


def test_receiver_falls_back_to_the_console_keepfold(monkeypatch, tmp_path):
    exe = tmp_path / "keepfold.exe"
    monkeypatch.setattr("keepfold.clients.keepfold_command", lambda: str(exe))
    assert status.login_command(Path("C:/V")) == f'"{exe}" browse serve --vault "{Path("C:/V")}"'


def test_vault_refused_inside_the_install_folder(app, tmp_path):
    """A3: a vault inside the folder Keepfold is installed in (uninstall empties it) is refused,
    by the app's Setup and by `keepfold init`."""
    from test_cli import run

    inst = tmp_path / "Keepfold"
    inst.mkdir()
    (inst / "keepfold-install.txt").write_text("x")
    for target in (inst, inst / "notes"):
        call(app, "POST", "/api/setup/vault", {"path": str(target)})
        assert "installed in" in wait_job(app)["error"]
        r = run("init", str(target), ok=False)
        assert r.exit_code == 1 and "installed in" in r.output
    assert sorted(p.name for p in inst.iterdir()) == ["keepfold-install.txt"]


def test_setup_vault_step_warns_onedrive_and_asks_about_a_moved_vault(app, tmp_path, monkeypatch):
    """A15: the OneDrive warning is in the job lines; a vault folder that is gone is a
    question ("moved"), not a silently new vault."""
    monkeypatch.setenv("OneDrive", str(tmp_path / "OneDrive"))
    call(app, "POST", "/api/setup/vault", {"path": str(tmp_path / "OneDrive" / "Keepfold")})
    job = wait_job(app)
    assert job["error"] is None and any("inside OneDrive" in x for x in job["result"]["lines"])
    gone = server.App(tmp_path / "moved-away").setup()["vault"]
    assert gone["moved"] is True and gone["done"] is False
    assert server.App(app.root).setup()["vault"]["moved"] is False


class _Proc:
    def __init__(self, out: bytes, rc: int = 0):
        self.stdout, self.rc = io.BytesIO(out), rc

    def wait(self):
        return self.rc

    def terminate(self):
        pass


def test_git_is_offered_and_doctor_warns_without_it(app, vault, monkeypatch):
    """A16: without git, doctor WARNs (not FAIL) and Setup offers winget's Git. Deps A1/A2:
    winget never asks (stdin is closed), installs for this account only, and the vault's
    history starts right after the install, with no quit and reopen."""
    import shutil
    import sys

    from keepfold import cli, doctor, session

    monkeypatch.setattr(sys, "platform", "win32")
    # no git, and the real which() would ask Windows (_winapi) now, which Linux has not
    monkeypatch.setattr(shutil, "which", lambda c, *a, **k: None)
    monkeypatch.setattr(ai_apps, "_which", lambda c: "winget" if c == "winget" else None)
    monkeypatch.setattr(session, "git_exe", lambda: None)
    monkeypatch.setattr(wizard, "free_space_ok", lambda p, n: (True, ""))
    g = server.App(vault).setup()["git"]
    assert g["found"] is False
    assert g["install"]["run"] == [
        "winget",
        "install",
        "--id",
        "Git.Git",
        "-e",
        "--scope",
        "user",
        "--source",
        "winget",
        "--disable-interactivity",
        "--accept-package-agreements",
        "--accept-source-agreements",
    ]
    assert "Git.Git" in g["install"]["source"] and g["install"]["size"] == "about 70 MB"
    assert g["install"]["license"].startswith("https://")  # shown beside the button
    started, inits = [], []
    monkeypatch.setattr(
        actions,
        "_popen",
        lambda args, **k: (started.append((args, k)), _Proc(b"Successfully installed\n"))[1],
    )
    # git is found where the installer put it (the app's PATH predates the install)
    monkeypatch.setattr(session, "git_exe", lambda: "C:\\Users\\me\\Programs\\Git\\cmd\\git.exe")
    monkeypatch.setattr(
        cli,
        "_init",
        lambda root, default=False: (inits.append((root, default)), (["git init"], [], []))[1],
    )
    call(app, "POST", "/api/setup/git", {})
    job = wait_job(app)
    assert job["section"] == "setup" and job["result"]["ok"]
    assert job["result"]["lines"][-2:] == [
        "git init",
        "Git is installed and your notes folder's history has started.",
    ]
    assert [(r.resolve(), d) for r, d in inits] == [(vault.resolve(), False)]
    assert "Quit Keepfold" not in json.dumps(job)
    assert started[0][0] == g["install"]["run"] and "creationflags" in started[0][1]
    nogit = vault.parent / "nogit"
    nogit.mkdir()
    monkeypatch.setattr(session, "git_exe", lambda: None)
    st, _, detail, fix = doctor.check_git(nogit)
    assert st == "WARN" and "not installed" in detail and "Git.Git" in fix
    assert "Status → Git → Install Git" in fix and "restart Keepfold" not in fix


def test_git_user_scope_failure_offers_the_admin_install(app, vault, monkeypatch):
    """Deps A1: a failed user-scope install says so and offers a second install whose button
    says Windows will ask for admin permission; nothing elevates by itself. The Status row's
    install shows its result on Status."""
    import sys

    from keepfold import cli, session

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ai_apps, "_which", lambda c: "winget" if c == "winget" else None)
    monkeypatch.setattr(session, "git_exe", lambda: None)
    monkeypatch.setattr(wizard, "free_space_ok", lambda p, n: (True, ""))
    monkeypatch.setattr(cli, "_init", lambda *a, **k: pytest.fail("no git, no init"))
    started = []
    monkeypatch.setattr(
        actions,
        "_popen",
        lambda args, **k: (started.append(args), _Proc(b"No applicable installer found\n", rc=1))[
            1
        ],
    )
    call(app, "POST", "/api/setup/git", {"from": "status"})
    job = wait_job(app)
    r = job["result"]
    assert job["section"] == "status" and r["ok"] is False and len(started) == 1
    assert "for your Windows account only" in r["admin"] and r["license"].startswith("https://")
    assert "admin permission" in r["admin"]
    call(app, "POST", "/api/setup/git", {"scope": "machine"})
    job = wait_job(app)
    assert started[1][started[1].index("--scope") + 1] == "machine"
    assert "admin" not in job["result"]  # only the user-scope failure offers it
    with pytest.raises(ValueError, match="scope"):
        wizard.git_plan("everyone")


def test_downloads_check_free_space_first(app, vault, monkeypatch):
    """Deps A6: Install Ollama, Install Git and a model download check the free space first;
    too little starts nothing and says how much, until the owner continues anyway."""
    import sys

    from keepfold import session

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ai_apps, "_which", lambda c: f"C:/bin/{c}.exe")
    monkeypatch.setattr(session, "git_exe", lambda: None)
    monkeypatch.setattr(status, "ollama_models", list)
    asked = []
    monkeypatch.setattr(
        wizard,
        "free_space_ok",
        lambda p, n: (asked.append(n), (False, "Needs about 2.0 GB; 1.1 GB free on C:."))[1],
    )
    for path, body, need in (
        ("/api/setup/install", {}, wizard.OLLAMA_BYTES),
        ("/api/setup/git", {}, wizard.GIT_BYTES),
        ("/api/setup/model", {"model": "2b", "runner": "ollama"}, 2 * 10**9),
        ("/api/llm/pull", {"name": "qwen3.5:2b"}, 2 * 10**9),
    ):
        code, js, _, _ = call(app, "POST", path, body)
        assert code == 200 and js == {"disk": "Needs about 2.0 GB; 1.1 GB free on C:."}, path
        assert asked[-1] == need and app.jobs.cur is None, path
    monkeypatch.setattr(actions, "_popen", lambda args, **k: _Proc(b"done\n"))
    code, js, _, _ = call(app, "POST", "/api/setup/install", {"override": True})
    assert code == 200 and js["job"] == "Installing Ollama" and wait_job(app)["result"]["ok"]
    # a model the runner already holds needs no space
    monkeypatch.setattr(status, "ollama_models", lambda: ["qwen3.5:2b"])
    n = len(asked)
    monkeypatch.setattr(actions, "_popen", lambda args, **k: _Proc(b"up to date\n"))
    assert "job" in call(app, "POST", "/api/llm/pull", {"name": "qwen3.5:2b"})[1]
    wait_job(app)
    assert len(asked) == n


def test_free_name_model_size_comes_from_the_registry_on_click(app, monkeypatch):
    """Deps A7: a Setup model's size is known; another name's is its manifest's total on
    ollama.com, asked once (on the click), never a download."""
    import urllib.error

    seen, policies = [], []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout=None):
        seen.append((req.full_url, req.get_header("Accept")))
        policies.append(req.policy.hosts)
        if "nosuch" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 404, "not found", {}, None)
        if "offline" in req.full_url:
            raise urllib.error.URLError("no network")
        return Resp(
            json.dumps(
                {"config": {"size": 500}, "layers": [{"size": 3_400_000_000}, {"size": 1_000}]}
            ).encode()
        )

    monkeypatch.setattr(wizard._OPENER, "open", urlopen)
    monkeypatch.setattr(wizard, "_SIZES", {})
    assert call(app, "POST", "/api/llm/size", {"name": "qwen3.5:4b"})[1] == {
        "name": "qwen3.5:4b",
        "bytes": 3 * 10**9,
        "size": "about 3.0 GB",
        "source": "ollama.com",
    }
    assert seen == []  # a Setup model: no request
    js = call(app, "POST", "/api/llm/size", {"name": "llama3.2"})[1]
    assert js["bytes"] == 3_400_001_500 and js["size"] == "about 3.4 GB"
    assert seen == [
        (
            "https://registry.ollama.ai/v2/library/llama3.2/manifests/latest",
            "application/vnd.docker.distribution.manifest.v2+json",
        )
    ]
    assert policies == [("registry.ollama.ai",)]  # pinned to the registry's name
    assert wizard.ollama_size("llama3.2") == 3_400_001_500 and len(seen) == 1  # remembered
    wizard.ollama_size("someone/model:7b")
    assert seen[-1][0].endswith("/v2/someone/model/manifests/7b")
    code, js, _, _ = call(app, "POST", "/api/llm/size", {"name": "nosuch:1b"})
    assert code == 400 and "no model named nosuch:1b" in js["error"]
    code, js, _, _ = call(app, "POST", "/api/llm/size", {"name": "offline:1b"})
    assert code == 400 and "could not get the size" in js["error"]
    code, js, _, _ = call(app, "POST", "/api/llm/size", {"name": "--help"})
    assert code == 400 and len(seen) == 4  # a bad name asks nobody


def test_status_git_row_installs_and_llm_row_judges_the_chosen_runner(vault, monkeypatch):
    """Deps A13: Status has a Git row with Setup's Install Git (and its License link).
    Deps A12: the Local model row names the configured runner and is ok only when that runner
    holds the chosen model."""
    import sys

    from keepfold import session

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ai_apps, "_which", lambda c: "winget" if c == "winget" else None)
    monkeypatch.setattr(session, "git_exe", lambda: None)
    row = status.git_row()
    assert row["state"] == "off" and row["value"] == "not installed"
    assert "Git.Git" in row["install"]["label"] and "about 70 MB" in row["install"]["label"]
    assert row["install"]["license"] == wizard.GIT_LICENSE and row["page"] is None
    monkeypatch.setattr(ai_apps, "_which", lambda c: None)  # no winget: the page instead
    assert status.git_row()["install"] is None and status.git_row()["page"] == wizard.GIT_PAGE
    monkeypatch.setattr(session, "git_exe", lambda: "C:/git/cmd/git.exe")
    assert status.git_row()["state"] == "ok" and "install" not in status.git_row()

    def llm(runner, ollama, loaded=(), lms=None, model="qwen3.5:2b"):
        monkeypatch.setattr(
            status,
            "llm",
            lambda quick=False: {
                "enabled": True,
                "runner": runner,
                "model": model,
                "loaded": list(loaded),
                "ollama": ollama,
                "lms": lms,
                "server_port": None,
            },
        )
        r = status.llm_row()
        return r["state"], r["value"]

    monkeypatch.setattr(status, "lms_models", list)
    # LM Studio chosen: Ollama answering with other models does not make it ok
    assert llm("lmstudio", ["llama3:8b"], lms="C:/lms.exe") == ("warn", "LM Studio, qwen3.5:2b")
    assert llm("lmstudio", None, loaded=["qwen3.5:2b"], lms="C:/lms.exe") == (
        "ok",
        "LM Studio, qwen3.5:2b",
    )
    monkeypatch.setattr(status, "lms_models", lambda: [{"key": "qwen3.5:2b", "name": "Q"}])
    assert llm("lmstudio", None, lms="C:/lms.exe")[0] == "ok"  # it loads when needed
    # Ollama chosen: ok only when Ollama holds the model, even with LM Studio installed
    assert llm("ollama", ["llama3:8b"], lms="C:/lms.exe") == ("warn", "Ollama, qwen3.5:2b")
    assert llm("ollama", ["qwen3.5:2b"], lms="C:/lms.exe") == ("ok", "Ollama, qwen3.5:2b")
    assert llm("ollama", None) == ("warn", "Ollama, qwen3.5:2b")
    assert llm("auto", None) == ("warn", "none running, qwen3.5:2b")
    assert llm("auto", ["QWEN3.5:2B"]) == ("ok", "Ollama, qwen3.5:2b")


@pytest.mark.parametrize(
    ("enabled", "runner", "ollama", "lms", "model", "value", "detail"),
    [
        (False, "auto", ["llama3:8b"], None, None, "Ollama, no model chosen", "Off. Optional"),
        (False, "auto", None, None, None, "none running, no model chosen", "Off. Optional"),
        (
            True,
            "auto",
            ["llama3:8b"],
            None,
            None,
            "Ollama, no model chosen",
            "On, but no model is chosen. Open Local model to choose one.",
        ),
        (
            True,
            "ollama",
            None,
            None,
            None,
            "Ollama, no model chosen",
            "On, but no model is chosen.",
        ),
        (
            True,
            "auto",
            None,
            None,
            "q:2b",
            "none running, q:2b",
            "On, but neither Ollama nor LM Studio is running.",
        ),
        (True, "ollama", None, None, "q:2b", "Ollama, q:2b", "On, but Ollama is not running."),
        (
            True,
            "lmstudio",
            None,
            None,
            "q:2b",
            "LM Studio, q:2b",
            "On, but LM Studio is not on this computer.",
        ),
        (
            True,
            "ollama",
            ["llama3:8b"],
            None,
            "q:2b",
            "Ollama, q:2b",
            "On, but Ollama does not have q:2b. Open Local model to get it",
        ),
        (
            True,
            "lmstudio",
            None,
            "C:/lms.exe",
            "q:2b",
            "LM Studio, q:2b",
            "On, but LM Studio does not have q:2b.",
        ),
        (True, "ollama", ["q:2b"], None, "q:2b", "Ollama, q:2b", "On: sorts your browsing"),
    ],
)
def test_status_llm_row_says_what_is_true(
    monkeypatch, enabled, runner, ollama, lms, model, value, detail
):
    """The Local model row names the runner that is set or running and says in plain words
    what is missing: a model, a running runner, LM Studio itself, or the model in it."""
    monkeypatch.setattr(status, "lms_models", list)
    monkeypatch.setattr(
        status,
        "llm",
        lambda quick=False: {
            "enabled": enabled,
            "runner": runner,
            "model": model,
            "loaded": [],
            "ollama": ollama,
            "lms": lms,
            "server_port": None,
        },
    )
    r = status.llm_row()
    assert r["value"] == value and r["detail"].startswith(detail), r
    assert "no runner" not in r["detail"]


def test_installer_wording(app, monkeypatch):
    """A12: an installer install is told to use the Start menu, never `keepfold app` or uv."""
    import shutil

    from keepfold import doctor, update

    _, _, raw, _ = call(app, "GET", f"/manage?t={app.token}", token=False)
    assert b"Run keepfold app again to reopen it." in raw and b"{{REOPEN}}" not in raw
    monkeypatch.setattr(update, "mode", lambda: "installer")
    _, _, raw, _ = call(app, "GET", f"/manage?t={app.token}", token=False)
    assert raw.count(b"Open Keepfold from the Start menu to reopen it.") == 1
    assert b"Start menu" in call(app, "GET", "/manage?t=wrong", token=False)[2]
    for check in (doctor.check_search_model, doctor.check_ai_apps):
        assert "Start menu" in check()[3] and "keepfold app" not in check()[3]
    monkeypatch.setattr(shutil, "which", lambda c, *a, **k: None)
    assert "uv tool" not in doctor.check_on_path()[3]


def test_skill_path(app):
    """A2: the Chat skill links to the latest release when no local zip exists."""
    js = call(app, "GET", "/api/connect")[1]
    assert js["skill_url"].startswith("https://github.com/")
    assert js["skill_url"].endswith("/releases/latest/download/keepfold-skill.zip")


def test_a_second_launch_opens_the_running_app(vault, monkeypatch, fakes):
    """A11: ~/.keepfold/app.json names the running app; a stale file is ignored. The browser app
    has no window to show, so a second launch opens its page in the browser."""
    from keepfold.app import desktop, launch

    daytime(monkeypatch)
    lines: list[str] = []
    t = threading.Thread(
        target=server.run,
        args=(vault,),
        kwargs={"open_browser": False, "echo": lines.append},
        daemon=True,
    )
    t.start()
    for _ in range(100):
        if lines:
            break
        time.sleep(0.05)
    url = lines[0].split(": ", 1)[1]
    port, token = int(url.split(":")[2].split("/")[0]), url.split("?t=")[1]
    wake = server.running_url()  # the wake link: it finds the app, it cannot open the page's data
    assert wake.startswith(f"http://127.0.0.1:{port}/?t=") and wake != url
    monkeypatch.setattr(desktop, "run", lambda *a, **k: pytest.fail("started a second app"))
    assert server.show_window(wake) is False
    launch.main()  # the running app opens its own page: a launch nonce, never the session key
    (opened,) = [c[1] for c in fakes if c[0] == "open"]
    assert "?o=" in opened and token not in opened
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(
        "POST",
        "/api/quit",
        body=b"{}",
        headers={
            "Host": f"127.0.0.1:{port}",
            "X-Keepfold-Token": token,
            "Content-Type": "application/json",
        },
    )
    assert c.getresponse().status == 200
    t.join(15)
    assert not server.state_file().exists() and server.running_url() is None
    server.state_file().write_text(json.dumps({"port": port, "token": token, "pid": 1}))
    assert server.running_url() is None  # stale: nothing answers there
    server.state_file().write_text("not json")
    assert server.running_url() is None


def test_the_launcher_log_never_holds_the_key(monkeypatch, capsys):
    from keepfold.app import desktop, launch

    seen = {}
    monkeypatch.setattr(server, "running_url", lambda: None)
    monkeypatch.setattr(
        desktop,
        "run",
        lambda root, hidden, echo, smoke: (
            echo("Keepfold app: http://127.0.0.1:8790/?t=Abc-_123"),
            seen.setdefault("ok", 1),
        ),
    )
    launch.main()
    out = capsys.readouterr().out
    assert seen and "http://127.0.0.1:8790/" in out and "Abc" not in out and "?t=" not in out


def test_the_browser_app_prints_no_key_when_it_opens_the_page(monkeypatch):
    """The browser opens the link with its key; the printed line drops it."""
    import types

    url = "http://127.0.0.1:8790/?t=Abc-_123"

    def interrupted(**_):
        raise KeyboardInterrupt

    srv = types.SimpleNamespace(serve_forever=interrupted)
    nonce = types.SimpleNamespace(mint_nonce=lambda: "N0nce")
    monkeypatch.setattr(server, "start", lambda *a, **k: (srv, nonce, url))
    monkeypatch.setattr(server, "finish", lambda *a: None)
    opened, lines = [], []
    monkeypatch.setattr(server, "_open", opened.append)
    server.run(None, echo=lines.append)
    assert opened == ["http://127.0.0.1:8790/?o=N0nce"]  # a launch nonce, not the session key
    assert "Abc" not in "".join(lines) and "http://127.0.0.1:8790/" in lines[0]


def test_launcher_failure_shows_a_message_with_the_log(monkeypatch):
    import sys

    from keepfold.app import desktop, launch

    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    said = []
    monkeypatch.setattr(launch, "_alert", said.append)

    def broken(*a, **k):
        raise ImportError("half-done upgrade")

    monkeypatch.setattr(desktop, "run", broken)
    with pytest.raises(SystemExit):
        launch.main()
    log = Path.home() / ".keepfold" / "logs" / "app.log"
    sys.stdout.close()
    assert said and str(log) in said[0] and "half-done upgrade" in log.read_text()


def test_receiver_entry_runs_browse_serve(monkeypatch, vault):
    import sys

    from keepfold import browse_serve
    from keepfold.app import launch

    got = {}
    monkeypatch.setattr(sys, "argv", ["keepfold-receiver.exe", "--vault", str(vault)])
    monkeypatch.setattr(browse_serve, "serve", lambda v: got.update(root=v.root))
    with pytest.raises(SystemExit) as e:
        launch.receiver()
    assert e.value.code == 0 and got == {"root": vault.resolve()}
    got.clear()  # a command line with the --port older versions took still runs
    monkeypatch.setattr(
        sys, "argv", ["keepfold-receiver.exe", "--vault", str(vault), "--port", "8799"]
    )
    with pytest.raises(SystemExit) as e:
        launch.receiver()
    assert e.value.code == 0 and got == {"root": vault.resolve()}


def test_disconnect_removes_keepfold_from_every_app(home):
    from test_cli import run

    p = home / ".cursor" / "mcp.json"
    p.parent.mkdir()
    p.write_text(json.dumps({"mcpServers": {"keepfold": ENTRY, "other": {"command": "x"}}}))
    out = run("disconnect").output
    assert "remove" in out and "Cursor" in out
    assert json.loads(p.read_text()) == {"mcpServers": {"other": {"command": "x"}}}
    assert "No AI app had Keepfold." in run("disconnect").output


def test_a_busy_port_is_refused_not_shared(vault):
    """Windows lets a second server bind a used port; the app would then print its token for a
    server that is not Keepfold. An explicit --port that is taken fails with a plain message."""
    other = socket.socket()  # as http.server and most dev servers do
    other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    other.bind(("127.0.0.1", 0))
    other.listen()
    try:
        busy = other.getsockname()[1]
        with pytest.raises(OSError):
            server.make_server(vault, busy)
        with pytest.raises(SystemExit, match=f"Port {busy} is in use"):
            server.run(vault, open_browser=False, port=busy, echo=lambda *a: None)
    finally:
        other.close()


def test_connections_over_the_cap_are_closed_at_once(home, monkeypatch):
    """A local program cannot exhaust threads with idle connections."""
    monkeypatch.setattr(server, "MAX_CONNECTIONS", 4)
    s = server.make_server(None)[0]
    threading.Thread(target=lambda: s.serve_forever(0.05), daemon=True).start()
    port = s.server_address[1]
    try:
        idle = [socket.create_connection(("127.0.0.1", port), timeout=5) for _ in range(4)]
        extra = [socket.create_connection(("127.0.0.1", port), timeout=5) for _ in range(3)]
        for x in extra:  # closed by the server without a byte sent
            with contextlib.suppress(ConnectionResetError, ConnectionAbortedError):
                assert x.recv(1) == b""
        idle[0].settimeout(0.3)
        with pytest.raises(TimeoutError):  # a connection under the cap stays open
            idle[0].recv(1)
        for x in idle + extra:
            x.close()
        code = None
        for _ in range(50):  # the handlers see EOF and give their slots back
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                c.request("GET", "/manage")
                code = c.getresponse().status
                break
            except ConnectionResetError, ConnectionAbortedError, http.client.HTTPException:
                threading.Event().wait(0.1)
            finally:
                c.close()
        assert code == 200
    finally:
        s.shutdown()
        s.server_close()


def test_a_burst_of_connections_waits_in_the_listen_backlog(home):
    """A page load fires about a dozen requests at once; socketserver's default backlog of 5
    refused the overflow (the shell then showed 'The Keepfold app has stopped'). With the accept
    loop not running, every connection up to the backlog must still be queued, none refused."""
    s = server.make_server(None)[0]
    assert s.request_queue_size >= 64
    port = s.server_address[1]
    socks = []
    try:
        for _ in range(40):
            socks.append(socket.create_connection(("127.0.0.1", port), timeout=2))
    finally:
        for x in socks:
            x.close()
        s.server_close()
    assert len(socks) == 40


def test_open_logs_opens_the_logs_folder_or_says_there_are_none(app, fakes, monkeypatch):
    """P1-09: Status's Open logs folder needs no vault, only ~/.keepfold/logs."""
    code, js, _, _ = call(app, "POST", "/api/open", {"what": "logs"})
    assert code != 200 and "no logs" in str(js)
    logs = Path.home() / ".keepfold" / "logs"
    logs.mkdir(parents=True)
    code, js, _, _ = call(app, "POST", "/api/open", {"what": "logs"})
    assert code == 200 and js == {"ok": True}
    assert fakes[-1] == ["open", logs.as_uri()]
