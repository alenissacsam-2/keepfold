"""What the `keepfold app` tests (test_app*.py) share: the fakes that keep every subprocess,
opener and runner probe from running, a served app on a temp home, and the call helpers.
Nothing here is collected as a test."""

import http.client
import io
import json
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from keepfold import ai_apps, update
from keepfold.app import actions, server

ENTRY = {"command": "C:\\tools\\keepfold.exe", "args": ["mcp", "--vault", 'C:\\notes "v"']}


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    """Record what would run; nothing real starts, opens or answers."""
    from keepfold import fde, localllm

    calls: list = []

    def run(args, timeout=300):
        calls.append(list(args))
        return False, "faked"

    def popen(*a, **k):
        raise AssertionError("a test must not start a process")

    def no_runner(*a, **k):
        raise OSError("no runner in tests")

    monkeypatch.setattr(ai_apps, "_which", lambda c: None)
    monkeypatch.setattr(ai_apps, "_run", run)
    monkeypatch.setattr(actions, "_popen", popen)
    monkeypatch.setattr(server, "_open", lambda url: calls.append(["open", url]))
    monkeypatch.setattr(server, "_obsidian", lambda: True)  # never this computer's registry
    monkeypatch.setattr(localllm, "_request", no_runner)
    monkeypatch.setattr(localllm, "_lms_exe", lambda cfg: None)
    monkeypatch.setattr(server, "PORT", 0)  # never the owner's app port
    # the doctor's disk-encryption probe (Copy details runs the doctor) starts PowerShell, which
    # makes its own AppData folders in the temp home; `runner` binds fde.run at definition time
    real_fde = fde.status
    monkeypatch.setattr(
        fde,
        "status",
        lambda path, **k: real_fde(path, **{**k, "runner": lambda args, timeout=20: (1, "faked")}),
    )
    return calls


@pytest.fixture
def vault(root_committed):
    (root_committed / ".keepfold").mkdir(exist_ok=True)
    return root_committed


def _serve(root):
    srv, app = server.make_server(root)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    return srv, app


@pytest.fixture
def app(vault):
    srv, a = _serve(vault)
    yield a
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def unlocked(app):
    """The Private switch open, so a backup or a Chat reply of the fixture vault (it has
    a private page) asks no Hello pass."""
    app.private_until = time.monotonic() + 3600


def call(
    app, method, path, body=None, *, token=True, host=None, origin=None, ctype="application/json"
):
    c = http.client.HTTPConnection("127.0.0.1", app.port, timeout=30)
    headers = {"Host": host or f"127.0.0.1:{app.port}"}
    if token:
        headers["X-Keepfold-Token"] = app.token if token is True else token
    if origin:
        headers["Origin"] = origin
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = ctype
    c.request(method, path, body=data, headers=headers)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        js = json.loads(raw)
    except ValueError:
        js = None
    return r.status, js, raw, r


def wait_job(app, seen: list | None = None) -> dict:
    for _ in range(600):
        _, js, raw, _ = call(app, "GET", "/api/job")
        if seen is not None:
            seen.append(raw)
        if js["job"] and not js["job"]["running"]:
            return js["job"]
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def snapshot(*dirs: Path) -> dict:
    out = {}
    for d in dirs:
        for p in sorted(d.rglob("*")):
            out[str(p)] = p.read_bytes() if p.is_file() else None
    return out


def daytime(monkeypatch):
    """Noon for start_url: by night the link is /manage?t=…#tonight (test_tonight covers it)."""
    import functools

    monkeypatch.setattr(
        server, "start_url", functools.partial(server.start_url, now=datetime(2026, 11, 20, 12))
    )


class FakeProc:
    def __init__(self, out: bytes, block: bool = False):
        self.stopped = threading.Event()
        self.data, self.block, self.rc = io.BytesIO(out), block, 0
        self.stdout = self

    def read1(self, n):
        chunk = self.data.read(n)
        if not chunk and self.block:
            self.stopped.wait(10)
        return chunk

    def wait(self):
        return 1 if self.stopped.is_set() else self.rc

    def terminate(self):
        self.stopped.set()


EXPORTS = Path(__file__).parent / "fixtures" / "exports"


@pytest.fixture
def embed(monkeypatch):
    from conftest import FakeEmbed

    from keepfold import semantic

    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())


@pytest.fixture
def llm(monkeypatch):
    """A fake Ollama streaming an answer that cites passage 1; `localllm.find` returns it."""
    from _chat_helpers import Stream

    from keepfold import cloudllm, localllm

    s = Stream("ollama", ["Move the pointer", " on the smaller side [1]."], delay=0.01)
    monkeypatch.setattr(localllm, "find", lambda config=None, **_: s.runner())
    monkeypatch.setattr(cloudllm, "find", lambda *a, **k: pytest.fail("cloud runner used"))
    yield s
    s.close()


def chat_stream(app, body, *, token=True, origin=None):
    """POST /api/chat; (status, headers, [events]) without the keepalive lines."""
    c = http.client.HTTPConnection("127.0.0.1", app.port, timeout=30)
    headers = {"Host": f"127.0.0.1:{app.port}", "Content-Type": "application/json"}
    if token:
        headers["X-Keepfold-Token"] = app.token
    if origin:
        headers["Origin"] = origin
    c.request("POST", "/api/chat", body=json.dumps(body).encode(), headers=headers)
    r = c.getresponse()
    raw = r.read()
    c.close()
    if r.status != 200:
        return r.status, r, json.loads(raw)
    events = [json.loads(line) for line in raw.decode().splitlines() if line]
    # the {"t": "wait"} keepalive lands wherever the turn was quiet for KEEPALIVE_S (a slow runner)
    return r.status, r, [e for e in events if e.get("t") != "wait"]


def _install(home) -> Path:
    """A fake KeepfoldSetup.exe install in the installer's default folder; its bin\\keepfold.exe."""
    d = home / "LOCALAPPDATA" / "Programs" / "Keepfold"
    (d / "bin").mkdir(parents=True)
    (d / "keepfold-install.txt").write_text("x", encoding="utf-8")
    (d / "bin" / "keepfold.exe").write_bytes(b"")
    return d / "bin" / "keepfold.exe"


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


@pytest.fixture
def github(monkeypatch):
    from keepfold import update

    launched = []
    monkeypatch.setattr(update, "current", lambda: "0.1.0")
    monkeypatch.setattr(update, "latest", _release)
    monkeypatch.setattr(update, "launch", lambda *a: launched.append(a))
    return launched


@pytest.fixture
def uninstall(monkeypatch, tmp_path):
    """Fakes for every step: the shared `keepfold uninstall` steps, the Trash and pkexec."""
    from keepfold import app_bundle, cli

    calls = []
    mac_app = tmp_path / "Applications" / "Keepfold.app"
    monkeypatch.setattr(update, "mode", lambda: "app")
    monkeypatch.setattr(cli, "uninstall_steps", lambda say: calls.append("steps") or False)
    monkeypatch.setattr(app_bundle, "app_path", lambda: mac_app)
    monkeypatch.setattr(update, "_trash", lambda p: calls.append(("trash", p)))
    monkeypatch.setattr(update, "_apt_remove", lambda: calls.append("apt") or (True, ""))
    return calls, mac_app
