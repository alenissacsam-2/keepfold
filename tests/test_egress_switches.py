"""(PLAN 4.3): every outside call in `egress.REGISTRY` has a switch. Per entry: with its
switch off nothing is attempted, with it on the attempt is recorded (so no case passes
vacuously). Attempts are counted by the `offline` socket guard (test_egress_runtime) and a
`subprocess.Popen` recorder for the downloads that go through a child (winget, uv pip,
`claude plugin marketplace add`). Click-only entries: every background pass ticks with nothing
automatic on and no click, and nothing goes out; then the click is made and its attempt shows.
Temp HOME, temp vault, fake embedder; nothing reaches the network."""

import contextlib
import importlib.util
import json
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest
from conftest import FakeEmbed
from test_egress import NET_COMMANDS, NET_VERBS
from test_egress_runtime import offline  # noqa: F401  (fixture)

from keepfold import ai_apps, cloudllm, egress, semantic, update, voice_memos, webfetch
from keepfold.app import server, status, wizard
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
CLOUD = "cloudllm:\n  provider: openai\n  model: gpt-x\n  api_key_env: TEST_CLOUD_KEY\n"


def _config(text: str) -> None:
    p = Path.home() / ".keepfold" / "config.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


# every automatic call off: Local only
LOCAL_ONLY = "app:\n  update_check: false\nbrowse:\n  cloud_processing: false\n"


class Env:
    """What a case reaches: the app on a temp vault, and the attempts recorded so far."""

    def __init__(self, app, blocked, spawned):
        self.app, self.blocked, self.spawned = app, blocked, spawned

    def attempts(self) -> list:
        net = [
            a
            for a in self.spawned
            if NET_COMMANDS.intersection(a) or NET_VERBS.intersection(a) or "pip" in a
        ]
        return [h for h, _ in self.blocked] + [" ".join(a) for a in net]

    def clear(self) -> None:
        self.blocked.clear()
        self.spawned.clear()


@pytest.fixture
def env(root, offline, monkeypatch):  # noqa: F811
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    (root / ".keepfold").mkdir(exist_ok=True)
    spawned: list = []

    def popen(args, *a, **k):  # recorded, never started
        spawned.append(
            [
                Path(str(x)).name if i == 0 else str(x)
                for i, x in enumerate([args] if isinstance(args, str) else args)
            ]
        )
        raise FileNotFoundError("G19 test: no process starts")

    monkeypatch.setattr(subprocess, "Popen", popen)
    # no system proxy: a proxy on 127.0.0.1 would carry a request past the loopback-only guard
    monkeypatch.setattr(urllib.request, "getproxies", dict)
    monkeypatch.setattr(urllib.request, "_opener", None)
    monkeypatch.setattr(
        update,
        "_opener",
        urllib.request.build_opener(update._NoRedirect, urllib.request.ProxyHandler({})).open,
    )
    monkeypatch.setenv("TEST_CLOUD_KEY", "test-key-123")
    monkeypatch.setattr(update, "current", lambda: "0.1.0")
    app = server.App(root)
    yield Env(app, offline, spawned)
    app.stop.set()


def tick_passes(e: Env, n: int = 2) -> None:
    """The app's background passes (server.start's loops and warm-up), n times, no click."""
    from keepfold import fact_harvest

    a = e.app
    for _ in range(n):
        for fn in (
            a.update_quietly,
            a.auto_import,
            a.watch_auto,
            a.forget_due,
            a.tidy_about_me,
            a.safety_net_auto,
            a.chat_import_auto,
            lambda: fact_harvest.auto(a),
            lambda: ai_apps.refresh_rules(a.entry()),
            a.status,
            a.setup,
        ):
            with contextlib.suppress(Exception):  # as the loops do: the next pass tries again
                fn()
            for _ in range(600):  # a pass may start a job
                if not a.jobs.running():
                    break
                time.sleep(0.05)
        status.forget()


# ---- automatic entries: a config switch ------------------------------------------------------


def update_off(e):
    _config("app:\n  update_check: false\n")
    e.app.update_quietly()


def update_on(e):
    _config("app:\n  update_check: true\n")
    with contextlib.suppress(update.UpdateError):  # offline: "Could not reach GitHub"
        e.app.update_quietly()


def cloud_run(e):
    r = cloudllm.find()
    if r is not None:
        with contextlib.suppress(Exception):
            r.site("x.org", ["A plain title"], ["other"], [], [])


def cloud_off(e):
    _config(CLOUD + "browse:\n  cloud_processing: false\n")
    cloud_run(e)


def cloud_on(e):
    _config(CLOUD + "browse:\n  cloud_processing: true\n")
    cloud_run(e)


def web_off(e):
    _config(LOCAL_ONLY + "web:\n  agent_fetch: false\n")
    assert not webfetch.agent_fetch_on()
    tick_passes(e)  # no background pass fetches a page


def web_on(e):
    _config(LOCAL_ONLY + "web:\n  agent_fetch: true\n")
    assert webfetch.agent_fetch_on()
    with pytest.raises(webfetch.WebFetchError):  # `keepfold clip` or the agent tool: offline here
        webfetch.fetch("http://example.com/")


def bot_run(e):
    from keepfold.bot import client

    with contextlib.suppress(client.BotError):  # offline here: the attempt is what counts
        client.call("123456:" + "A" * 35, "getMe")


def bot_off(e):
    _config(LOCAL_ONLY + "bot:\n  enabled: false\n")
    bot_run(e)


def bot_on(e):
    _config(LOCAL_ONLY + "bot:\n  enabled: true\n")
    bot_run(e)


def git_off(e):
    from keepfold.sync import transports

    _config(LOCAL_ONLY + "sync:\n  git:\n    remote: ''\n")
    ctx = transports.Ctx(Vault(e.app.root), "0" * 16, "1" * 16, Path.home(), transports.settings())
    assert transports._git(ctx) is None  # no remote: no way, so nothing is attempted


def git_on(e, monkeypatch):
    from keepfold.sync import gitrelay, transports

    monkeypatch.setattr(gitrelay, "git_exe", lambda: "git")
    _config(LOCAL_ONLY + "sync:\n  git:\n    remote: ssh://git@git.example.org/r.git\n")
    ctx = transports.Ctx(Vault(e.app.root), "0" * 16, "1" * 16, Path.home(), transports.settings())
    way = transports._git(ctx)
    assert way is not None
    repo = gitrelay.repo_path(ctx.family)  # a repo that exists, so the first call is the fetch
    repo.mkdir(parents=True)
    (repo / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    with contextlib.suppress(OSError):  # `keepfold sync now`: git runs (it cannot start here)
        way.pull(ctx)


def _lan_device(monkeypatch):
    """An enrolled device without a keystore: the LAN modules only ask for its id."""
    from keepfold.sync.lan import client
    from keepfold.sync.lan import server as lan_server

    monkeypatch.setattr(lan_server.dk, "enrolled_kid", lambda vault: "0" * 16)
    monkeypatch.setattr(client.dk, "enrolled_kid", lambda vault: "0" * 16)
    monkeypatch.setattr(lan_server, "_current", None)
    return f"sync:\n  folder: {(Path.home() / 'relay').as_posix()}\n"


def lan_listen_off(e):
    from keepfold.sync.lan import server as lan_server

    _config(LOCAL_ONLY + "sync:\n  lan:\n    listen: false\n")
    assert lan_server.start_if_enabled(Vault(e.app.root)) is None


def lan_listen_on(e, monkeypatch):
    from keepfold.sync.lan import server as lan_server

    folder = _lan_device(monkeypatch)
    _config(LOCAL_ONLY + folder.replace("sync:\n", "sync:\n  lan:\n    listen: true\n", 1))

    def listen(host, port):  # a listening socket is no connect: record it as the attempt
        e.blocked.append(("lan listen", ""))
        raise OSError("G19 test: no socket opens")

    monkeypatch.setattr(lan_server, "_listen", listen)
    assert lan_server.start_if_enabled(Vault(e.app.root)) is None


def lan_client_off(e):
    from keepfold.sync.lan import client

    _config(LOCAL_ONLY + "sync:\n  lan:\n    discover: false\n")
    assert client.sync_peers(Vault(e.app.root)) == []  # nothing looked for, nobody called


def lan_client_on(e, monkeypatch):
    from keepfold.sync.lan import client, discover

    folder = _lan_device(monkeypatch)
    _config(LOCAL_ONLY + folder.replace("sync:\n", "sync:\n  lan:\n    discover: true\n", 1))
    monkeypatch.setattr(discover, "find", lambda vault, port: [("192.168.1.7", port)])
    client.sync_peers(Vault(e.app.root))  # the found peer is called: the socket guard records it


def lan_discover_off(e):
    from keepfold.sync.lan import client
    from keepfold.sync.lan import server as lan_server

    _config(LOCAL_ONLY + "sync:\n  lan:\n    discover: false\n")
    assert client._discovered(Vault(e.app.root), lan_server.settings()) == []


def lan_discover_on(e, monkeypatch):
    from keepfold.sync.lan import client, discover
    from keepfold.sync.lan import server as lan_server

    _config(LOCAL_ONLY + "sync:\n  lan:\n    discover: true\n")

    def probe(vault, port):  # the UDP broadcast: not a connect, so record it here
        e.blocked.append(("lan broadcast", ""))
        return []

    monkeypatch.setattr(discover, "find", probe)
    client._discovered(Vault(e.app.root), lan_server.settings())


# ---- click-only entries: no click, nothing; the click, its attempt -----------------------------


def no_click(e):
    _config(LOCAL_ONLY)
    tick_passes(e)


def click_wizard(e, monkeypatch):
    with pytest.raises(ValueError):  # Local model: the size of a model not in Setup's list
        wizard.ollama_size("g19-test-model:1b")


def click_voice(e, monkeypatch):
    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name, *a: None if name == "faster_whisper" else real(name, *a),
    )
    monkeypatch.setattr(shutil, "which", lambda cmd, *a, **k: cmd)
    monkeypatch.setattr(update, "install_dir", lambda: None)
    with pytest.raises(OSError):  # its Download button: uv pip install faster-whisper
        voice_memos.install(say=lambda s: None)


def click_ann(e, monkeypatch):
    from keepfold import ann_usearch

    monkeypatch.setattr(ann_usearch, "available", lambda: False)
    monkeypatch.setattr(shutil, "which", lambda cmd, *a, **k: cmd)
    monkeypatch.setattr(update, "install_dir", lambda: None)
    with pytest.raises(OSError):  # `keepfold model download --ann`: uv pip install usearch
        ann_usearch.install(say=lambda s: None)


def click_gpu(e, monkeypatch):
    from keepfold.gpu import pack

    monkeypatch.setattr(pack, "refusal", lambda run=None: None)
    monkeypatch.setattr(pack, "_uv", lambda: ("uv", None))
    with pytest.raises(OSError):  # `keepfold model download --gpu`: uv pip install the wheels
        pack.install(say=lambda s: None)


def click_semantic(e, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)  # fastembed's retries wait 3, 9 and 27 s
    with pytest.raises(Exception):  # noqa: B017  (Download search model: fastembed's own error)
        semantic._text_embedding(download=True)


def click_cli(e, monkeypatch):
    from keepfold.cli import connect

    monkeypatch.setattr(shutil, "which", lambda cmd, *a, **k: cmd)
    monkeypatch.setattr("keepfold.session.git_run.git_exe", lambda: "git")
    with contextlib.suppress(OSError):  # `keepfold setup`: yes to the Claude Code plugin
        connect._setup_code(lambda q: True)


def click_targets(e, monkeypatch):
    monkeypatch.setattr(ai_apps, "_which", lambda cmd: cmd)
    t = ai_apps.ClaudeCode()
    with pytest.raises(ValueError):  # Connect AI apps: Claude Code's plugin route
        t._claude(t.commands()[0])


# module: (switch off: no attempt, switch on: the attempt)
SWITCHES = {
    "update.py": (update_off, update_on),
    "cloudllm.py": (cloud_off, cloud_on),
    "webfetch.py": (web_off, web_on),
    "bot/client.py": (bot_off, bot_on),
    "sync/gitrelay.py": (git_off, git_on),
    "sync/lan/server.py": (lan_listen_off, lan_listen_on),
    "sync/lan/client.py": (lan_client_off, lan_client_on),
    "sync/lan/discover.py": (lan_discover_off, lan_discover_on),
    "app/wizard.py": (no_click, click_wizard),
    "voice_memos.py": (no_click, click_voice),
    "ann_usearch.py": (no_click, click_ann),
    "gpu/pack.py": (no_click, click_gpu),
    "semantic/model_load.py": (no_click, click_semantic),
    "cli/connect.py": (no_click, click_cli),
    "ai_apps/claude_code.py": (no_click, click_targets),
}
WANT = {
    "update.py": "api.github.com",
    "cloudllm.py": "api.openai.com",
    "webfetch.py": "example.com",
    "bot/client.py": "api.telegram.org",
    "sync/gitrelay.py": "fetch",
    "sync/lan/server.py": "lan listen",
    "sync/lan/client.py": "192.168.1.7",
    "sync/lan/discover.py": "lan broadcast",
    "app/wizard.py": "registry.ollama.ai",
    "voice_memos.py": "pip install",
    "ann_usearch.py": "pip install",
    "gpu/pack.py": "pip install",
    "semantic/model_load.py": "huggingface.co",
    "cli/connect.py": "marketplace add",
    "ai_apps/claude_code.py": "marketplace add",
}


@pytest.mark.gate("G19")
def test_every_outside_entry_has_a_switch_and_a_case():
    """A new non-loopback entry without a case here fails; loopback entries need no switch."""
    outside = {e.module for e in egress.REGISTRY if not e.loopback}
    assert set(SWITCHES) == outside
    for e in egress.REGISTRY:
        if e.loopback:
            assert e.switch is None, e.module
        else:
            assert e.switch == "click" or (e.switch.count(".") >= 1 and all(e.switch.split("."))), (
                e.module
            )


@pytest.mark.gate("G19")
@pytest.mark.parametrize("module", sorted(SWITCHES))
def test_switch_off_means_no_attempt_and_on_means_one(module, env, monkeypatch):
    off, on = SWITCHES[module]
    off(env)
    assert env.attempts() == [], env.attempts()
    if module not in ("update.py", "cloudllm.py"):  # an automatic one never ran either
        assert egress.last_runs() == {}
    env.clear()
    if on.__code__.co_argcount == 2:
        on(env, monkeypatch)
    else:
        on(env)
    got = env.attempts()
    assert got, f"{module}: switched on, yet nothing was attempted"
    if module in WANT:
        assert any(WANT[module] in a for a in got), got


@pytest.mark.gate("G19")
def test_allowed_reads_each_switch_and_fails_closed(env):
    assert not egress.allowed("update.py") and not egress.allowed("cloudllm.py")  # defaults: off
    assert not egress.allowed("app/wizard.py")  # a click entry never runs by itself
    assert not egress.allowed("webfetch.py")  # web.agent_fetch is off until it is true
    assert egress.allowed("localllm.py")  # loopback: nothing leaves
    _config("app:\n  update_check: true\n")
    assert egress.allowed("update.py") and not egress.allowed("cloudllm.py")
    _config("app:\n  update_check: false\nbrowse:\n  cloud_processing: true\n")
    assert not egress.allowed("update.py") and egress.allowed("cloudllm.py")
    _config("app: [unclosed\n")  # unreadable: every switch off
    assert not egress.allowed("update.py") and not egress.allowed("cloudllm.py")
    assert not egress.allowed("webfetch.py")
    _config("web:\n  agent_fetch: true\n")
    assert egress.allowed("webfetch.py")
    with pytest.raises(KeyError):
        egress.allowed("nowhere.py")


def test_last_run_is_kept_per_machine_atomically_never_in_the_vault(env, root):
    _config("app:\n  update_check: true\n")
    assert egress.allowed("update.py", stamp=True)
    runs = egress.last_runs()
    assert set(runs) == {"update.py"} and runs["update.py"].endswith("Z")
    p = Path.home() / ".keepfold" / egress.RUNS
    assert json.loads(p.read_text(encoding="utf-8")) == runs
    assert not list(root.rglob(egress.RUNS))
    _config("app:\n  update_check: false\n")
    assert not egress.allowed("update.py", stamp=True)  # off: not stamped
    assert egress.last_runs() == runs
    p.write_text("not json", encoding="utf-8")
    assert egress.last_runs() == {}


# ---- the panel ------------------------------------------------------------------------------


@pytest.mark.gate("G19")
def test_every_entry_has_a_panel_row_and_the_apps_are_counted(env, root, monkeypatch):
    app = server.App(root)
    view = app.get["/api/egress"]()
    assert [r["module"] for r in view["rows"]] == [e.module for e in egress.REGISTRY]
    by = {r["module"]: r for r in view["rows"]}
    assert by["update.py"]["on"] is False and by["cloudllm.py"]["on"] is False
    assert by["app/wizard.py"]["on"] is False and by["localllm.py"]["on"] is None
    assert all(r["last_run"] is None for r in view["rows"]) and view["apps"] == 0
    status.forget()
    monkeypatch.setattr(
        ai_apps,
        "describe",
        lambda entry: [
            {"id": "a", "connected": True},
            {"id": "b", "connected": False},
            {"id": "c", "connected": True},
        ],
    )
    _config(LOCAL_ONLY)
    egress._stamp("cloudllm.py")
    view = app.get["/api/egress"]()
    assert view["apps"] == 2
    by = {r["module"]: r for r in view["rows"]}
    assert by["update.py"]["on"] is False and by["cloudllm.py"]["last_run"]
    assert json.dumps(view)  # plain JSON for the page
    assert server.App(None).get["/api/egress"]()["apps"] == 0  # no vault: nothing connected
    status.forget()


@pytest.mark.gate("G19")
def test_the_real_app_answers_get_api_egress(env, root):
    import http.client
    import threading

    srv, app = server.make_server(root, 0)  # an OS-chosen port, never the owner's
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", app.port, timeout=30)
        c.request(
            "GET",
            "/api/egress",
            headers={"Host": f"127.0.0.1:{app.port}", "X-Keepfold-Token": app.token},
        )
        r = c.getresponse()
        body = json.loads(r.read())
        c.close()
    finally:
        srv.shutdown()
        srv.server_close()
    assert r.status == 200
    assert [x["module"] for x in body["rows"]] == [e.module for e in egress.REGISTRY]
    assert body["apps"] == 0
    assert env.attempts() == []


# ---- / the Windows quiet check only tells ------------------------------------------


def _release(version=(9, 0, 0)):
    tag = "v" + ".".join(map(str, version))
    return {
        "tag": tag,
        "version": version,
        "exe_url": "u",
        "sha_url": "s",
        "notes_url": f"https://github.com/o/r/releases/tag/{tag}",
        "exe_size": 32 * 2**20,
    }


@pytest.mark.gate("G19")
def test_the_windows_quiet_check_tells_and_update_now_downloads(env, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(update, "mode", lambda: "installer")
    monkeypatch.setattr(update, "latest", _release)
    monkeypatch.setattr(update, "download", lambda *a: pytest.fail("downloaded unasked"))
    _config("app:\n  update_check: true\n")
    notes = []
    app = env.app
    app.desktop = SimpleNamespace(notify=notes.append, win=None)
    app.update_quietly()
    app.update_quietly()  # every 6 hours: told once per version
    assert notes == ["Keepfold 9.0.0 is available"] and app.update_ready is None
    assert "update.py" in egress.last_runs()
    got, launched = [], []

    def download(info, dest, on_progress, cancel):
        got.append(dest)
        return dest / update.EXE

    monkeypatch.setattr(update, "download", download)
    monkeypatch.setattr(update, "launch", lambda *a: launched.append(a))
    monkeypatch.setattr(update, "install_dir", lambda: None)
    monkeypatch.setattr(type(app), "_backup_first", lambda self, job: None)
    app.update_apply({})  # Update now: the click downloads it
    for _ in range(600):
        if not app.jobs.running():
            break
        time.sleep(0.05)
    assert app.jobs.cur.error is None and app.jobs.cur.result["launched"] is True
    assert got == [update.dest_dir(_release())] and len(launched) == 1
    assert app.stop.wait(5)


def test_the_mac_and_linux_quiet_check_is_unchanged(env, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(update, "mode", lambda: "app")
    monkeypatch.setattr(update, "latest", _release)
    monkeypatch.setattr(update, "download", lambda *a: pytest.fail("downloaded unasked"))
    _config("app:\n  update_check: true\n")
    notes = []
    env.app.desktop = SimpleNamespace(notify=notes.append, win=None)
    env.app.update_quietly()
    assert notes == ["Keepfold 9.0.0 is available"] and env.app.update_ready is None


def test_the_cloud_gate_leaves_an_explicit_config_alone(env):
    """`find(config)` (Settings, tests) is not the automatic path: only `find()` is gated."""
    _config(CLOUD + "browse:\n  cloud_processing: false\n")
    assert cloudllm.find() is None
    assert (
        cloudllm.find(
            {"cloudllm": {"provider": "openai", "model": "gpt-x", "api_key_env": "TEST_CLOUD_KEY"}}
        )
        is not None
    )
    assert "cloudllm.py" not in egress.last_runs()
