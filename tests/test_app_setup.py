"""`keepfold app` dashboard and vault actions, the Local AI page, the Setup steps (runners, model
pull, start at login, vault folder) with every subprocess faked, and the backup check."""

import os
import sys
import threading
import time
from pathlib import Path

import pytest
from _app_helpers import FakeProc, call, snapshot, wait_job
from _app_helpers import app as app
from _app_helpers import embed as embed
from _app_helpers import fakes as fakes
from _app_helpers import unlocked as unlocked
from _app_helpers import vault as vault

from keepfold import ai_apps, backup
from keepfold.app import actions, server, status, wizard

pytestmark = pytest.mark.usefixtures("home")

# ---- dashboard and vault, open --------------------------------------------------------------


def test_vault_actions(app, unlocked, vault, fakes):
    call(app, "POST", "/api/vault/doctor", {})
    job = wait_job(app)
    assert job["error"] is None and any("Python" in x for x in job["result"]["lines"])
    call(app, "POST", "/api/vault/backup", {})
    job = wait_job(app)
    assert job["result"]["ok"] and list((Path.home() / ".keepfold" / "backups").glob("*/*.zip"))
    assert call(app, "POST", "/api/open", {"what": "vault"})[0] == 200
    assert fakes[-1][1].startswith("obsidian://open?path=")
    assert call(app, "POST", "/api/open", {"what": "../etc"})[0] == 400
    assert call(app, "POST", "/api/open", {"what": "dashboard"})[0] == 400  # Export snapshot now


def test_export_snapshot_downloads_in_the_browser_and_saves_by_dialog_in_the_window(
    app, vault, monkeypatch, tmp_path
):
    from types import SimpleNamespace

    from conftest import note

    note(
        vault,
        "notes/private-thoughts.md",
        'id: "private-thoughts"\ntitle: "PRIVMARKER"\nprivate: true\n',
        "PRIVMARKER diary",
    )
    assert call(app, "POST", "/api/vault/export", {})[1] == {"download": "/api/vault/snapshot"}
    code, _, raw, r = call(app, "GET", "/api/vault/snapshot")
    assert code == 200 and r.getheader("Content-Type").startswith("text/html")
    assert r.getheader("Content-Disposition") == f'attachment; filename="{server.snapshot_name()}"'
    assert b"default-src 'none'" in raw and b"PRIVMARKER" not in raw
    assert call(app, "GET", "/api/vault/snapshot", token=False)[0] == 401
    assert not (vault / ".keepfold" / "dashboard.html").exists()
    dest, asked = tmp_path / "out" / "snap.html", []
    dest.parent.mkdir()
    webview = SimpleNamespace(FileDialog=SimpleNamespace(SAVE=30))
    monkeypatch.setitem(__import__("sys").modules, "webview", webview)

    def dialog(kind, **kw):
        asked.append((kind, kw["save_filename"]))
        return str(dest) if len(asked) == 1 else None

    app.desktop = SimpleNamespace(win=SimpleNamespace(create_file_dialog=dialog))
    assert call(app, "POST", "/api/vault/export", {})[1]["job"] == "Exporting a snapshot"
    assert wait_job(app)["result"] == {"ok": True, "path": str(dest)}
    assert b"default-src 'none'" in dest.read_bytes()
    assert call(app, "POST", "/api/vault/export", {})[1] == {"cancelled": True}
    assert asked == [(30, server.snapshot_name())] * 2


def test_save_picture_downloads_in_the_browser_and_saves_by_dialog_in_the_window(
    app, vault, monkeypatch, tmp_path
):
    """POST /api/brain/picture: the browser app downloads the PNG itself; the desktop window
    asks where (Downloads first, keepfold-brain-<day>.png) and writes only there; a bad payload,
    a non-PNG and one over 8 MB are refused with one sentence; no key, no picture."""
    import base64
    from types import SimpleNamespace

    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    body = {"png": base64.b64encode(png).decode(), "day": "2026-11-24"}
    before = snapshot(vault)
    assert call(app, "POST", "/api/brain/picture", body)[:2] == (200, {"download": True})
    refused = (400, {"error": "That picture could not be saved."})
    over = b"\x89PNG\r\n\x1a\n" + b"\x00" * server.PICTURE_MAX
    for bad in (
        {},
        {"png": 5},
        {"png": "not base64!"},
        {"png": base64.b64encode(b"GIF89a").decode()},
        {"png": base64.b64encode(over).decode()},
    ):
        assert call(app, "POST", "/api/brain/picture", bad)[:2] == refused, list(bad)
    assert call(app, "POST", "/api/brain/picture", body, token=False)[0] == 401
    downloads, dest, asked = tmp_path / "dl", tmp_path / "chosen" / "mine.png", []
    downloads.mkdir()
    dest.parent.mkdir()
    monkeypatch.setenv("KEEPFOLD_DOWNLOADS_DIR", str(downloads))
    monkeypatch.setitem(
        __import__("sys").modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(SAVE=30))
    )

    def dialog(kind, **kw):
        asked.append((kind, kw["directory"], kw["save_filename"]))
        return [str(dest)] if len(asked) == 1 else None

    app.desktop = SimpleNamespace(win=SimpleNamespace(create_file_dialog=dialog))
    assert call(app, "POST", "/api/brain/picture", body)[:2] == (200, {"saved": "mine.png"})
    assert dest.read_bytes() == png
    assert call(app, "POST", "/api/brain/picture", body)[:2] == (200, {"cancelled": True})
    assert asked == [(30, str(downloads), "keepfold-brain-2026-11-24.png")] * 2
    assert list(downloads.iterdir()) == [] and snapshot(vault) == before  # nothing else written
    odd_day = {**body, "day": "../x"}
    assert call(app, "POST", "/api/brain/picture", odd_day)[:2] == (200, {"cancelled": True})
    assert asked[-1][2] == f"keepfold-brain-{time.strftime('%Y-%m-%d')}.png"


def test_llm_page_lists_both_runners_chat_models_and_the_recommendation(app, monkeypatch):
    """Ollama and LM Studio models, embedding models left out by the chat's rule, and the
    model Setup would recommend for this computer."""
    monkeypatch.setattr(status, "ollama_models", lambda: ["nomic-embed-text:latest", "qwen3.5:4b"])
    monkeypatch.setattr(
        status,
        "lms_models",
        lambda: [
            {"key": "qwen/qwen3.5-2b", "name": "Qwen", "size": None, "params": ""},
            {"key": "text-embedding-bge-small", "name": "BGE", "size": None, "params": ""},
        ],
    )
    monkeypatch.setattr(wizard, "hardware", lambda: {"kind": "gpu", "gb": 8.0, "label": "8 GB"})
    _, llm, _, _ = call(app, "GET", "/api/llm")
    assert llm["ollama"] == ["qwen3.5:4b"]
    assert [m["key"] for m in llm["models"]] == ["qwen/qwen3.5-2b"]
    assert llm["hardware"]["gb"] == 8.0 and llm["recommend"]["ollama"] == "qwen3.5:2b"
    assert [m["id"] for m in llm["sizes"]] == ["2b", "4b", "9b"]  # 4B, 9B: More sizes


def test_llm_settings_store_the_runner(app):
    from keepfold import taint

    def saved():
        c = taint.config()["localllm"]
        return c.get("model"), c.get("runner")

    assert (
        call(app, "POST", "/api/llm/settings", {"model": "qwen3.5:4b", "runner": "ollama"})[0]
        == 200
    )
    assert saved() == ("qwen3.5:4b", "ollama")
    assert (
        call(app, "POST", "/api/llm/settings", {"model": "qwen/qwen3.5-2b", "runner": "lmstudio"})[
            0
        ]
        == 200
    )
    assert saved() == ("qwen/qwen3.5-2b", "lmstudio")
    call(app, "POST", "/api/llm/settings", {"model": "qwen3.5:4b", "runner": "ollama"})
    assert call(app, "POST", "/api/llm/settings", {"model": "gemma3:2b"})[0] == 200
    assert saved() == ("gemma3:2b", "lmstudio")  # no runner: an LM Studio choice, as before
    for bad in (
        {"model": "gemma3:2b", "runner": "openai"},
        {"model": "x", "runner": None},
        {"model": "bad name", "runner": "ollama"},
    ):
        assert call(app, "POST", "/api/llm/settings", bad)[0] == 400, bad
    assert saved() == ("gemma3:2b", "lmstudio")
    assert call(app, "POST", "/api/llm/settings", {"background_model": "qwen3.5:9b"})[0] == 200
    assert taint.config()["localllm"]["background_model"] == "qwen3.5:9b"
    assert saved() == ("gemma3:2b", "lmstudio")  # the main choice is left alone
    assert call(app, "POST", "/api/llm/settings", {"background_model": "bad name"})[0] == 400
    assert call(app, "POST", "/api/llm/settings", {"background_model": ""})[0] == 200
    assert "background_model" not in taint.config()["localllm"]


@pytest.mark.parametrize(
    "name",
    [
        "qwen3.5:4b",
        "gemma3:2b",
        "library/qwen3:8b",
        "someone/my-model:q4_k_m",
        "llama3.2",
        "qwen3.5:4b-q4_K_M",
        "a" * 100,
    ],
)
def test_pull_name_accepted(name):
    assert wizard.ollama_name(name) == name


@pytest.mark.parametrize(
    "name",
    [
        "qwen3.5 4b",
        " qwen3.5:4b",
        "qwen3.5:4b\n",
        "https://ollama.com/library/qwen3",
        "ollama.com/qwen3",
        "a/b/c",
        "-flag",
        "--insecure",
        "Qwen3.5:4b",
        "qwen3:-Q4",
        "qwen;rm",
        "qwen&x",
        'q"x',
        "a" * 101,
        "",
        None,
        5,
        "gpt-oss:120b-cloud",
        "deepseek-v3.1:671b-cloud",
        "qwen3:cloud",
    ],
)
def test_pull_name_refused(name):
    with pytest.raises(ValueError):
        wizard.ollama_name(name)


def test_llm_pull_runs_ollama_pull_with_the_name(app, monkeypatch):
    started = []
    monkeypatch.setattr(
        actions,
        "_popen",
        lambda args, **k: (started.append(args), FakeProc(b"pulling 50%\rsuccess\n"))[1],
    )
    monkeypatch.setattr(wizard, "ollama_size", lambda name: 10**9)  # never ollama.com
    monkeypatch.setattr(wizard, "free_space_ok", lambda p, n: (True, ""))
    assert call(app, "POST", "/api/llm/pull", {"name": "-x"})[0] == 400
    assert call(app, "POST", "/api/llm/pull", {"name": "gpt-oss:20b-cloud"})[0] == 400
    call(app, "POST", "/api/llm/pull", {"name": "gemma3:2b"})  # not installed
    assert "not installed" in wait_job(app)["error"] and started == []
    monkeypatch.setattr(ai_apps, "_which", lambda c: "C:\\o\\ollama.exe" if c == "ollama" else None)
    call(app, "POST", "/api/llm/pull", {"name": "gemma3:2b"})  # installed, not answering
    assert wizard.STOPPED.format("Ollama") in wait_job(app)["error"] and started == []
    monkeypatch.setattr(status, "ollama_models", list)
    call(app, "POST", "/api/llm/pull", {"name": "gemma3:2b"})
    job = wait_job(app)
    assert started == [["C:\\o\\ollama.exe", "pull", "gemma3:2b"]]
    assert job["section"] == "llm" and job["cancellable"] and job["result"]["ok"]


def test_one_job_at_a_time(app, unlocked):
    gate = threading.Event()
    app.jobs.start("slow", "vault", lambda job: gate.wait(5))
    code, body, _, _ = call(app, "POST", "/api/vault/backup", {})
    assert code == 409 and "slow" in body["error"]
    gate.set()
    wait_job(app)


# ---- Setup ----------------------------------------------------------------------------------


def test_recommendation_by_memory(monkeypatch):
    assert wizard.recommend() == "2b"  # every computer (owner rule); see test_wizard.py
    monkeypatch.setattr(ai_apps, "_which", lambda c: "nvidia-smi")
    monkeypatch.setattr(ai_apps, "_run", lambda a, timeout=0: (True, "8192\n6144\n"))
    wizard.hardware.cache_clear()  # probed once per app run
    assert wizard.hardware() == {
        "kind": "gpu",
        "gb": 8.0,
        "label": "8 GB of graphics memory (NVIDIA)",
    }
    monkeypatch.setattr(ai_apps, "_which", lambda c: None)
    assert wizard.hardware()["kind"] == "gpu"  # cached
    # no Apple Silicon or AMD card either: a Mac runner's unified memory counts as graphics memory
    monkeypatch.setattr(wizard.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(wizard, "_amd_vram_gb", lambda: None)
    wizard.hardware.cache_clear()
    assert wizard.hardware()["kind"] == "ram"
    wizard.hardware.cache_clear()


def test_setup_pull_streams_progress_and_cancels(app, monkeypatch):
    started = []
    monkeypatch.setattr(ai_apps, "_which", lambda c: "C:\\o\\ollama.exe" if c == "ollama" else None)
    monkeypatch.setattr(
        actions,
        "_popen",
        lambda args, **k: (
            started.append(args),
            FakeProc(b"pulling 10%\rpulling 100%\r\nsuccess\n"),
        )[1],
    )
    call(app, "POST", "/api/setup/pull", {"model": "2b", "runner": "ollama"})  # not serving
    assert wizard.STOPPED.format("Ollama") in wait_job(app)["error"] and started == []
    monkeypatch.setattr(status, "ollama_models", list)
    call(app, "POST", "/api/setup/pull", {"model": "2b", "runner": "ollama"})
    job = wait_job(app)
    assert started == [["C:\\o\\ollama.exe", "pull", "qwen3.5:2b"]]
    assert job["result"]["ok"] and job["result"]["lines"][-1] == "success"
    proc = FakeProc(b"pulling 1%\n", block=True)
    monkeypatch.setattr(actions, "_popen", lambda args, **k: proc)
    call(app, "POST", "/api/setup/pull", {"model": "9b", "runner": "ollama"})
    time.sleep(0.2)
    call(app, "POST", "/api/job/cancel", {})
    job = wait_job(app)
    assert job["result"]["cancelled"] and not job["result"]["ok"]
    assert call(app, "POST", "/api/setup/pull", {"model": "70b", "runner": "ollama"})[0] == 400


def test_setup_install_runs_only_the_shown_command(app, monkeypatch):
    plan = wizard.install_plan()
    assert plan["size"] and plan["source"] and plan["page"].startswith("https://ollama.com")
    if plan.get("fetch"):
        pytest.skip("this platform downloads Ollama itself (tests/test_wizard.py covers it)")
    if plan["run"] is None:  # no winget/brew here: nothing to run
        assert call(app, "POST", "/api/setup/install", {})[0] == 200
        assert "yourself" in wait_job(app)["error"]
        return
    started = []
    monkeypatch.setattr(
        actions, "_popen", lambda args, **k: (started.append(args), FakeProc(b"ok\n"))[1]
    )
    call(app, "POST", "/api/setup/install", {})
    wait_job(app)
    assert started == [plan["run"]]


def test_setup_test_turns_the_model_on(app, monkeypatch):
    from keepfold import localllm, taint

    class Fake:
        def describe(self):
            return "ollama qwen3.5:4b at 127.0.0.1:11434"

        def classify(self, text, labels):
            assert text == actions.TEST_TEXT
            return "programming", 0.9

    seen = []
    monkeypatch.setattr(localllm, "find", lambda config=None, **_: (seen.append(config), Fake())[1])
    call(app, "POST", "/api/setup/test", {"model": "4b", "runner": "ollama"})
    job = wait_job(app)
    assert job["error"] is None and job["result"]["answer"] == "programming"
    assert seen[0]["localllm"]["enabled"] is True
    assert taint.config()["localllm"] == {
        "enabled": True,
        "model": "qwen3.5:4b",
        "runner": "ollama",
    }


def test_runner_states_and_a_stopped_test_says_start(app, monkeypatch):
    from keepfold import localllm

    assert wizard.runner_state("ollama") == "not_installed"
    assert wizard.runner_state("lmstudio") == "not_installed"
    monkeypatch.setattr(ai_apps, "_which", lambda c: "C:\\o\\ollama.exe" if c == "ollama" else None)
    assert wizard.runner_state("ollama") == "stopped"
    _, s, _, _ = call(app, "GET", "/api/setup")
    assert s["runner"]["ollama"]["state"] == "stopped" and not s["runner"]["done"]
    assert s["runner"]["recommend"] == "ollama"
    monkeypatch.setattr(localllm, "find", lambda config=None, **_: None)
    call(app, "POST", "/api/setup/test", {"model": "2b", "runner": "ollama"})
    assert wizard.STOPPED.format("Ollama") in wait_job(app)["error"]
    monkeypatch.setattr(status, "ollama_models", list)
    assert wizard.runner_state("ollama") == "running"
    assert call(app, "GET", "/api/setup")[1]["runner"]["done"]
    call(app, "POST", "/api/setup/test", {"model": "2b", "runner": "ollama"})
    assert "no local runner answered" in wait_job(app)["error"]  # running: the real error


def test_start_ollama_detached_then_waits_until_it_answers(monkeypatch, home):

    started, serving = [], []
    monkeypatch.setattr(ai_apps, "_which", lambda c: "C:\\o\\ollama.exe" if c == "ollama" else None)
    monkeypatch.setattr(status, "ollama_models", lambda: [] if serving else None)
    monkeypatch.setattr(
        actions, "_popen", lambda args, **k: (started.append((args, k)), serving.append(1))
    )
    out = wizard.start("ollama")
    assert out["ok"] and out["state"] == "running"
    args, k = started[0]
    assert args == ["C:\\o\\ollama.exe", "serve"] and "env" not in k  # no OLLAMA_HOST of ours
    assert k["stdin"] == k["stdout"] == k["stderr"] == wizard.subprocess.DEVNULL
    assert k.get("creationflags") or k.get("start_new_session")
    assert wizard.start("ollama")["lines"] == ["Ollama is already running"]
    if sys.platform == "win32":  # the desktop app wins when installed
        app_exe = home / "LOCALAPPDATA" / "Programs" / "Ollama" / "ollama app.exe"
        app_exe.parent.mkdir(parents=True)
        app_exe.write_bytes(b"")
        serving.clear()
        wizard.start("ollama")
        assert started[-1][0] == [str(app_exe)]
    monkeypatch.setattr(ai_apps, "_which", lambda c: None)
    serving.clear()
    with pytest.raises(ValueError, match="not installed"):
        wizard.start("ollama")


def test_start_lmstudio_runs_lms_server_start(monkeypatch, fakes):
    from keepfold import localllm

    ports = [None]
    monkeypatch.setattr(status, "lms_path", lambda: "C:\\lms\\lms.exe")
    monkeypatch.setattr(
        localllm, "lmstudio_state", lambda config=None: {"port": ports[-1], "loaded": []}
    )
    monkeypatch.setattr(
        ai_apps,
        "_run",
        lambda args, timeout=300: (fakes.append(list(args)), ports.append(1234), (True, "started"))[
            -1
        ],
    )
    assert wizard.runner_state("lmstudio") == "stopped"
    out = wizard.start("lmstudio")
    assert out["ok"] and fakes[-1] == ["C:\\lms\\lms.exe", "server", "start"]
    monkeypatch.setattr(ai_apps, "_run", lambda args, timeout=300: (False, "boom"))
    ports.append(None)
    with pytest.raises(ValueError, match="lms server start"):
        wizard.start("lmstudio")
    with pytest.raises(ValueError, match="runner must be"):
        wizard.start("llamacpp")


@pytest.mark.parametrize(
    "plat,systemd,rel,on_cmds",
    [
        (
            "darwin",
            False,
            "Library/LaunchAgents/keepfold-browse-receiver.plist",
            [["launchctl", "load", "-w"]],
        ),
        (
            "linux",
            True,
            ".config/systemd/user/keepfold-browse-receiver.service",
            [
                ["systemctl", "--user", "daemon-reload"],
                ["systemctl", "--user", "enable", "keepfold-browse-receiver.service"],
            ],
        ),
        ("linux", False, ".config/autostart/keepfold-browse-receiver.desktop", []),
    ],
)
def test_start_at_login_outside_windows(monkeypatch, home, fakes, plat, systemd, rel, on_cmds):
    """A LaunchAgent, a systemd user unit, or an XDG autostart entry; shown first, written
    only by the click, and removed again."""
    import plistlib
    from pathlib import PurePosixPath

    monkeypatch.setattr(sys, "platform", plat)
    monkeypatch.setattr(status, "_systemd", lambda: systemd)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(
        ai_apps, "_run", lambda args, timeout=300: (fakes.append(list(args)), (True, ""))[-1]
    )
    root, f = PurePosixPath("/home/sam/my vault 100%"), home / rel
    assert status.login_task() == {"supported": True, "exists": False}
    shown = status.login_shown(root)
    assert str(f) in shown and status.login_text(root).strip() in shown and not f.exists()
    actions.login(type("Job", (), {"say": lambda self, s: None})(), root, True)
    text = f.read_text(encoding="utf-8")
    assert status.login_task() == {"supported": True, "exists": True}
    if plat == "darwin":
        p = plistlib.loads(f.read_bytes())
        assert p["Label"] == "keepfold-browse-receiver" and p["RunAtLoad"] is True
        assert p["ProgramArguments"][1:] == ["browse", "serve", "--vault", str(root)]
        on_cmds = [on_cmds[0] + [str(f)]]
    elif systemd:
        assert '"browse" "serve" "--vault" "/home/sam/my vault 100%%"\n' in text
        assert "ExecStart=" in text and "WantedBy=default.target" in text
    else:
        assert text.startswith("[Desktop Entry]\nType=Application\n")
        assert 'Exec="' in text and '"--vault" "/home/sam/my vault 100%%"\n' in text
    assert fakes == on_cmds
    fakes.clear()
    actions.login(type("Job", (), {"say": lambda self, s: None})(), root, False)
    assert not f.exists() and status.login_task()["exists"] is False
    assert [c[:3] for c in fakes] == (
        [["launchctl", "unload", "-w"]]
        if plat == "darwin"
        else [["systemctl", "--user", "disable"]]
        if systemd
        else []
    )


def test_setup_vault_creates_and_points(app, tmp_path, home):
    target = tmp_path / "new vault"
    call(app, "POST", "/api/setup/vault", {"path": str(target)})
    job = wait_job(app)
    assert job["error"] is None and (target / ".keepfold").is_dir()
    assert app.root == target.resolve()
    from keepfold import taint

    assert Path(taint.config()["vault"]) == target.resolve()
    code, out, _, _ = call(app, "POST", "/api/setup/vault", {"path": "relative/path"})
    assert code == 400 and "full path" in out["error"]  # refused before any job starts


def test_setup_vault_refuses_a_temp_folder_before_making_anything(
    app, vault, tmp_path, home, monkeypatch
):
    """FX1 1: with a real vault in use, a temp folder is refused before `keepfold init` makes
    anything there; a first setup (no vault yet) may still use one (Status warns later)."""
    import tempfile

    from keepfold import cli, taint

    systemp = tmp_path / "systemp"
    systemp.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(systemp))
    cli._write_config(vault=str(vault))
    code, out, _, _ = call(app, "POST", "/api/setup/vault", {"path": str(systemp / "demo")})
    assert code == 400 and out["error"] == wizard.temp_refused()  # one message, no failed job
    assert str(systemp) not in out["error"]
    assert not (systemp / "demo").exists() and app.root == vault
    assert Path(taint.config()["vault"]) == vault
    taint.write_config({"vault": None})  # a new user: their only choice is not blocked
    out = wizard.make_vault(
        type("Job", (), {"say": lambda self, s: None})(), str(systemp / "first")
    )[1]
    assert out["ok"] and (systemp / "first" / ".keepfold").is_dir()


def test_change_folder_leaves_another_installs_start_at_login_alone(
    app, vault, tmp_path, monkeypatch, _no_real_run_key
):
    """A login entry this Keepfold did not make for the old folder (another install's receiver,
    or another vault) is never re-pointed by a vault move: a test copy once took over the
    owner's real entry this way."""
    monkeypatch.setattr(ai_apps, "_which", lambda c: None)
    monkeypatch.setattr(status, "login_file", lambda: None)  # the Run key, as on Windows
    logins = []
    monkeypatch.setattr(actions, "login", lambda job, root, on: logins.append((root, on)))
    theirs = r'"C:\Program Files\Other\keepfold-receiver.exe" --vault "D:\TheirVault"'
    _no_real_run_key[status.LOGIN_TASK] = theirs
    call(app, "POST", "/api/setup/vault", {"path": str(tmp_path / "moved")})
    job = wait_job(app)
    assert job["error"] is None and logins == []
    assert _no_real_run_key[status.LOGIN_TASK] == theirs
    assert not status.login_is_for(vault)
    _no_real_run_key[status.LOGIN_TASK] = status.login_command(vault)
    assert status.login_is_for(vault)


def test_change_folder_asks_to_move_connected_apps_and_moves_start_at_login(
    app, vault, tmp_path, home, monkeypatch, _no_real_run_key
):
    """FX1 6b/6c: after a real vault change the job says `reconnect` while an app still
    names the old folder (Connect's Apply moves it); Start at login is re-registered for the
    new vault (registration mocked). The same folder again changes nothing."""
    monkeypatch.setattr(ai_apps, "_which", lambda c: None)
    monkeypatch.setattr(ai_apps, "_run", lambda *a, **k: (False, "no runs in tests"))
    monkeypatch.setattr(status, "login_file", lambda: None)  # the Run key, as on Windows
    logins = []
    monkeypatch.setattr(actions, "login", lambda job, root, on: logins.append((root, on)))
    (home / ".codeium" / "windsurf").mkdir(parents=True)
    ai_apps.apply_all({"windsurf": True}, app.entry())
    _no_real_run_key[status.LOGIN_TASK] = status.login_command(vault)
    call(app, "POST", "/api/setup/vault", {"path": str(vault)})  # the same folder
    job = wait_job(app)
    assert job["error"] is None and "reconnect" not in job["result"] and logins == []
    new = tmp_path / "new vault"
    call(app, "POST", "/api/setup/vault", {"path": str(new)})
    job = wait_job(app)
    assert job["error"] is None and job["result"]["reconnect"] is True
    assert logins == [(new.resolve(), True)]
    assert "Start at login now uses the new folder." in job["result"]["lines"]
    ai_apps.apply_all({"windsurf": True}, app.entry())  # Connect's Apply
    call(app, "POST", "/api/setup/vault", {"path": str(vault)})  # back: windsurf names `new`
    assert wait_job(app)["result"]["reconnect"] is True


def test_setup_state_and_no_download_without_a_click(app, monkeypatch):
    _, s, _, _ = call(app, "GET", "/api/setup")
    assert s["vault"]["done"] and not s["embed"]["done"] and s["embed"]["size"]
    assert [m["id"] for m in s["model"]["options"]] == ["2b", "4b", "9b"]
    assert all(m["size"] and m["tradeoff"] for m in s["model"]["options"])
    assert s["model"]["recommend"] == "2b"
    started = []
    monkeypatch.setattr(
        actions, "_popen", lambda args, **k: (started.append(args), FakeProc(b"done\n"))[1]
    )
    call(app, "POST", "/api/setup/embed", {})
    wait_job(app)
    assert started[0][1:3] == ["model", "download"]
    assert started[1][1:3] == ["model", "build"]  # the index starts on its own


# ---- Test the newest backup (POST /api/backup/verify) -----------------------------------


def _backed_up(vault):
    from keepfold import backup

    zp = backup.backup(vault)
    os.utime(zp, (zp.stat().st_atime, zp.stat().st_mtime + 5))  # newer than the files
    return zp


def test_backup_verify_with_no_backup_says_so_and_stamps_nothing(app):
    from keepfold import taint

    assert call(app, "POST", "/api/backup/verify", {})[0] == 200
    job = wait_job(app)
    assert job["name"] == "Testing the newest backup" and job["error"] is None
    assert job["line"] == "No backup to test yet. Back up notes folder first."
    assert job["result"]["no_backup"] is True
    assert "verified_vaults" not in (taint.config().get("backup") or {})


def test_backup_verify_match_stamps_and_names_edits_since(app, vault):
    from keepfold import taint

    _backed_up(vault)
    call(app, "POST", "/api/backup/verify", {})
    job = wait_job(app)
    assert job["error"] is None and job["result"]["ok"] is True
    assert job["line"] == "The newest backup restores and matches your notes."
    assert backup.stamp_for(taint.config()["backup"], vault)["ok"] is True
    p = next(vault.glob("concepts/*.md"))
    p.write_text(p.read_text(encoding="utf-8") + "\nlater\n", encoding="utf-8")
    os.utime(p, (time.time() + 60, time.time() + 60))  # an edit after the backup: expected
    call(app, "POST", "/api/backup/verify", {})
    job = wait_job(app)
    assert job["error"] is None
    assert job["line"].startswith("1 file(s) changed since the backup (expected): ")
    assert job["result"]["text"].startswith("The newest backup restores and matches")


def test_backup_verify_difference_fails_with_five_lines_and_a_pointer(app, vault):
    from keepfold import taint

    _backed_up(vault)
    for i, p in enumerate(sorted(vault.glob("concepts/*.md"))[:7]):
        p.write_text(p.read_text(encoding="utf-8") + f"\nx{i}\n", encoding="utf-8")
        os.utime(p, (1, 1))  # not an edit after the backup
    call(app, "POST", "/api/backup/verify", {})
    job = wait_job(app)
    lines = job["error"].splitlines()
    assert lines[-1] == "Run `keepfold backup verify` for the full list."
    assert 1 < len(lines) <= 6 and all(x.startswith(("changed: ", "missing: ")) for x in lines[:-1])
    assert backup.stamp_for(taint.config()["backup"], vault)["ok"] is False


def test_backup_verify_sealed_backup_asks_for_a_terminal_not_a_passphrase(app, vault):
    from test_backup_sealed import _setup

    from keepfold import backup, credstore, seal, taint
    from keepfold import backupkeys as bk

    seal.SCRYPT_LOG2N, old = 10, seal.SCRYPT_LOG2N
    try:
        _setup(vault)
        backup.backup(vault)
        credstore.delete(bk.CRED_NAME)  # this computer no longer holds the key
        call(app, "POST", "/api/backup/verify", {})
        job = wait_job(app)
    finally:
        seal.SCRYPT_LOG2N = old
        credstore.use(None)
    assert job["error"] is None
    assert job["result"] == {
        "ok": False,
        "needs_passphrase": True,
        "command": "keepfold backup verify",
        "text": "This backup needs its passphrase. Test it in a terminal:",
    }
    assert job["line"] == job["result"]["text"]
    assert "verified_vaults" not in (taint.config().get("backup") or {})


def test_vault_payload_carries_the_restore_test_and_verify_runs_read_only(app, vault, monkeypatch):
    assert call(app, "GET", "/api/vault")[1]["restore_test"][0] == "WARN"
    _backed_up(vault)
    monkeypatch.setattr(type(app), "read_only", lambda self: "read only")
    call(app, "POST", "/api/backup/verify", {})
    assert wait_job(app)["result"]["ok"] is True
    assert call(app, "GET", "/api/vault")[1]["restore_test"] == ["PASS", "passed 0 days ago"]


def test_setup_index_job_builds_the_vault_index(app, vault, embed, monkeypatch):
    """The route starts a job that runs `keepfold model build`; here that command runs in this
    process (the fake embedder cannot cross into a subprocess), so the job ends with index.db."""
    from typer.testing import CliRunner

    from keepfold.cli import app as cli_app

    def build(job, root):
        r = CliRunner().invoke(cli_app, ["model", "build", "--vault", str(root)])
        return {"ok": r.exit_code == 0, "cancelled": False, "lines": r.output.splitlines()}

    monkeypatch.setattr(wizard, "index", build)
    db = vault / ".keepfold" / "index.db"
    assert db.resolve().is_relative_to(vault.resolve()) and not db.exists()
    assert call(app, "POST", "/api/setup/index", {})[0] == 200
    job = wait_job(app)
    assert job["error"] is None and job["result"]["ok"], job
    assert any("indexed" in x for x in job["result"]["lines"]) and db.is_file()
