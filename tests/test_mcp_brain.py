"""`keepfold mcp` through the vault's brain. The in-process transport (the brain on a thread,
mcp_proxy's own connect and relay over pipes: tests/brain_transport.py) runs the existing MCP tests
unchanged; raw wire frames pin the preamble; real subprocesses cover the spawn, the fallbacks and
the console script."""

import functools
import inspect
import json
import os
import shutil
import subprocess
import sys
import time

import anyio
import conftest
import pytest
import test_mcp_server_sessions
import test_mcp_server_tools
import test_tools5
from brain_transport import BrainTransport, brain_up
from conftest import FIXTURES, _vault, events
from mcp import Client
from mcp.types import ElicitResult, Implementation

from keepfold import brain_client, brain_mcp, chats, mcp_proxy, mcp_server, pids, taint, tools5
from keepfold import brain_proto as proto
from keepfold._proc import NO_WINDOW
from keepfold.tools.write import FIVE
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def brain_env(monkeypatch):
    monkeypatch.setenv("KEEPFOLD_BRAIN", "1")
    monkeypatch.delenv("KEEPFOLD_NO_BRAIN", raising=False)


def info(name):
    return Implementation(name=name, version="1")


# -- the existing suite, over both transports -----------------------------------------------


def suite_tests():
    """The test_mcp_server_* tests that take only `root` (and monkeypatch): the transport
    parametrization runs each as it is, with conftest.run pointed at the transport."""
    return [
        (n, f)
        for part in (test_mcp_server_tools, test_mcp_server_sessions)
        for n, f in inspect.getmembers(part, inspect.isfunction)
        if n.startswith("test_")
        and f.__module__ == part.__name__
        and set(inspect.signature(f).parameters) <= {"root", "monkeypatch"}
    ]


@pytest.mark.parametrize("transport", ["inproc", "brain"])
def test_mcp_suite(transport, tmp_path, monkeypatch):
    """Every root-only test of the test_mcp_server_* files, with `run` going in-process or through
    proxy plus brain: the same assertions pass over both."""
    monkeypatch.setattr(conftest, "TRANSPORT", [transport])
    tests = suite_tests()
    assert len(tests) > 40, "the suite lost its tests"
    # the full tool set these tests are about (test_mcp_server_tools pins it per test)
    taint.write_config({"mcp": {"tools": "all"}})
    failed = []
    for i, (name, fn) in enumerate(tests):
        (tmp_path / f"t{i}").mkdir()
        root = _vault(tmp_path / f"t{i}", commit=True, contract=True)
        with pytest.MonkeyPatch.context() as mp:
            args = {"root": root, "monkeypatch": mp}
            try:
                fn(**{k: v for k, v in args.items() if k in inspect.signature(fn).parameters})
            except Exception as e:  # noqa: BLE001  (every failure is named, not just the first)
                failed.append(f"{name}: {type(e).__name__}: {str(e)[:300]}")
    assert not failed, "\n".join(failed)


# -- behaviour that must match over both transports -----------------------------------------


async def _views(target, name, **kw):
    """What a client named `name` sees: its tools/list and a read of a me/ page."""
    async with Client(target, client_info=info(name), **kw) as c:
        tools = {t.name: t.description for t in (await c.list_tools()).tools}
        read = (await c.call_tool("keepfold_read", {"id": "me/profile"})).structured_content
        find = (await c.call_tool("keepfold_find", {"query": "pointers"})).structured_content
        return tools, read, find, c.instructions


def test_profiles_by_client_name_through_brain(root, brain_env):
    """The MCP client's name decides its profile (what it may read) as in-process: a client the
    profiles name gets the me/ page, one they do not gets the fail-closed answer, and each view
    equals the in-process server's."""
    got = {}
    for name in ("claude-ai", "mystery-app"):
        got[name, "inproc"] = anyio.run(_views, mcp_server.build_server(Vault(root)), name)
        with brain_up(root):
            got[name, "brain"] = anyio.run(_views, BrainTransport(root), name)
    for name in ("claude-ai", "mystery-app"):
        assert got[name, "brain"] == got[name, "inproc"]
    assert got["claude-ai", "brain"][1] != got["mystery-app", "brain"][1]  # the profile bit


def test_private_flag_stays_inproc(root, brain_env, monkeypatch):
    """--private (browse search) is never served by the brain: the proxy refuses it before it
    looks for one, and the in-process server answers (here: its refusal, since the owner's
    setting is off). No brain files appear."""
    assert mcp_proxy.connect(root, "owner", private=True) is None
    assert not (proto.home() / "brains").exists()
    called = []
    monkeypatch.setattr(mcp_server, "main_inproc", lambda *a: called.append(a))
    assert mcp_proxy.main(root, "owner", True, hard=False) == 0
    assert called == [(root, "owner", True)] and not (proto.home() / "brains").exists()
    run = subprocess.run(
        [
            sys.executable,
            "-c",
            "from keepfold.entry import main\nmain()\n",
            "mcp",
            "--vault",
            str(root),
            "--private",
        ],
        capture_output=True,
        text=True,
        timeout=120,
        stdin=subprocess.DEVNULL,
        env=dict(os.environ),
        creationflags=NO_WINDOW,
    )
    assert run.returncode == 1 and "--private is off" in run.stderr
    assert not (proto.home() / "brains").exists()


@pytest.mark.parametrize(
    "why", ["no_brain", "private", "role", "no_vault", "team", "spawn", "version"]
)
def test_every_fallback_runs_in_process(root, brain_env, monkeypatch, home, why):
    """Each case of section 1.6 answers None (the caller serves in-process) and reads no stdin;
    no case leaves a brain behind it."""
    vault, role, private = root, "owner", False
    if why == "no_brain":
        monkeypatch.setenv("KEEPFOLD_NO_BRAIN", "1")
    elif why == "private":
        private = True
    elif why == "role":
        role = "admin"
    elif why == "no_vault":
        vault = None  # no --vault and no config.yaml
    elif why == "team":
        vault = None
        (home / ".keepfold").mkdir()
        (home / ".keepfold" / "team.json").write_text("{}", encoding="utf-8")
    elif why == "spawn":
        monkeypatch.setattr(brain_client, "_spawn", lambda v: (_ for _ in ()).throw(OSError("x")))
    elif why == "version":
        monkeypatch.setattr(mcp_proxy, "version", lambda name: "0.0.0-other")
        with brain_up(root):
            assert mcp_proxy.connect(vault, role, private) is None
        return
    monkeypatch.delenv("KEEPFOLD_VAULT", raising=False)
    assert mcp_proxy.connect(vault, role, private) is None
    assert not list((proto.home() / "brains").glob("*.json"))  # none started (spawn: failed)


@pytest.mark.parametrize(
    "env,private,on",
    [
        ({}, False, True),  # the default
        ({"KEEPFOLD_BRAIN": "1"}, False, True),  # still accepted
        ({"KEEPFOLD_NO_BRAIN": "1"}, False, False),
        ({"KEEPFOLD_BRAIN": "0"}, False, False),
        ({}, True, False),
    ],
)
def test_brain_is_on_by_default(monkeypatch, env, private, on):
    for k in ("KEEPFOLD_BRAIN", "KEEPFOLD_NO_BRAIN"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert mcp_proxy.wanted(private) is on


def test_default_brain_down_serves_in_process(root, monkeypatch):
    """No env at all: an unreachable brain ends in None (the caller serves in-process) within the
    spawn wait, and no connect is tried when the user opted out."""
    for k in ("KEEPFOLD_BRAIN", "KEEPFOLD_NO_BRAIN"):
        monkeypatch.delenv(k, raising=False)
    tried = []
    monkeypatch.setattr(brain_client, "connect", lambda *a, **k: tried.append(k) or None)
    t0 = time.monotonic()
    assert mcp_proxy.connect(root, "owner", False) is None and tried
    assert time.monotonic() - t0 < brain_client.SPAWN_WAIT_S
    tried.clear()
    monkeypatch.setenv("KEEPFOLD_NO_BRAIN", "1")
    assert mcp_proxy.connect(root, "owner", False) is None and not tried


def test_preamble_env_allowlist(root, brain_env, monkeypatch):
    """A variable outside brain_mcp.ENV_ALLOW never reaches the core: not from the proxy (its
    preamble drops it) and not from a raw frame (the brain drops it too). An allowlisted one
    reaches it through `chats.root()` for that client only."""
    monkeypatch.setenv("KEEPFOLD_CHATS_DIR", "/a/chats")
    monkeypatch.delenv("KEEPFOLD_CHAT_EXPORT_DIR")  # conftest sets it: allowlisted too
    monkeypatch.setenv("KEEPFOLD_SECRET", "s3cret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert mcp_proxy.preamble("owner")["env"] == {"KEEPFOLD_CHATS_DIR": "/a/chats"}
    seen = []

    real = mcp_server.Keepfold.keepfold_find

    @functools.wraps(real)  # the tool's signature is read from it
    def find(self, *a, **kw):
        pre = brain_mcp.CONTEXT.get()
        seen.append((dict(pre.env), str(chats.root()), os.environ.get("KEEPFOLD_CHATS_DIR")))
        return real(self, *a, **kw)

    monkeypatch.setattr(mcp_server.Keepfold, "keepfold_find", find)
    with (
        brain_up(root),
        Wire(
            root,
            env={
                "KEEPFOLD_CHATS_DIR": "/b/chats",
                "KEEPFOLD_SECRET": "x",
                "PATH": "/evil",
                "OPENAI_API_KEY": 5,
            },
        ) as w,
    ):
        w.handshake()
        w.call("keepfold_find", {"query": "q"})
    ((env, chats_root, process_env),) = seen
    assert env == {"KEEPFOLD_CHATS_DIR": "/b/chats"}  # the junk is gone, the allowed one kept
    assert chats_root == os.path.normpath("/b/chats") and process_env == "/a/chats"


class Wire:
    """A raw client of the brain's `mcp` op: the frame as given, then MCP lines by hand."""

    def __init__(self, root, **frame):
        self.root, self.frame = root, {"op": "mcp", "role": "owner", **frame}
        self.n = 0

    def __enter__(self):
        self.conn = brain_client.connect(self.root)
        assert self.conn is not None
        self.ok = self.conn.request(self.frame, 60)
        return self

    def __exit__(self, *exc):
        self.conn.close()

    def send(self, msg):
        self.conn.s.sendall(proto.line({"jsonrpc": "2.0", **msg}))

    def recv(self):
        return json.loads(self.conn.f.readline())

    def handshake(self, name="claude-wire"):
        self.conn.s.settimeout(60)
        self.send(
            {
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": name, "version": "0"},
                },
            }
        )
        assert self.recv()["id"] == 1
        self.send({"method": "notifications/initialized"})

    def call(self, tool, args):
        self.n += 1
        self.send(
            {
                "id": 100 + self.n,
                "method": "tools/call",
                "params": {"name": tool, "arguments": args},
            }
        )
        got = self.recv()
        assert got["id"] == 100 + self.n, got
        return got["result"]["structuredContent"]


def test_malformed_preamble_is_refused(root, brain_env):
    with brain_up(root):
        for bad in (
            {"role": "admin"},
            {"cwd": 5},
            {"env": []},
            {"client_pid": "x"},
            {"version": "v" * 100},
        ):
            with Wire(root, **bad) as w:
                assert w.ok == {"ok": False, "why": "preamble"}, bad


def test_preamble_never_stamps_event_fields(root, brain_env):
    """Extra frame keys that look like server-stamped event fields change nothing: the
    event's source and grader come from the core and the MCP client's name."""
    forged = {
        "source": "forged",
        "ts": "1999-01-01T00:00:00Z",
        "day": "1999-01-01",
        "id": "x",
        "predicted_p": 0.99,
        "grader": {"client": "forged"},
        "client": "forged",
        "excluded": None,
    }
    with brain_up(root), Wire(root, **forged) as w:
        w.handshake("honest-client")
        w.call("keepfold_log", {"kind": "taught", "payload": {"concept": "two-pointers"}})
    text = json.dumps(events(root))
    assert "forged" not in text and "1999" not in text and "0.99" not in text
    assert "honest-client" in text


def test_excluded_comes_from_the_brains_config_not_the_wire(
    root, brain_env, monkeypatch, home, tmp_path
):
    """The brain works `excluded` out from the preamble's cwd and its own config: a frame that
    claims an excluded folder is clear gets no help, and an excluded one refuses every tool."""
    bad = tmp_path / "secret"
    bad.mkdir()
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(
        f"exclude:\n  - {bad.as_posix()}\n", encoding="utf-8"
    )
    with brain_up(root):
        with Wire(root, cwd=str(bad), excluded=None) as w:
            assert w.ok["excluded"] == str(bad.resolve())
            w.handshake()
            out = w.call("keepfold_find", {"query": "pointers"})
            assert out.get("error") or not out.get("hits"), out
        with Wire(root, cwd=str(tmp_path), excluded=str(bad)) as w:
            assert w.ok["excluded"] is None


def test_two_clients_isolated_sessions(root, brain_env, monkeypatch, tmp_path):
    """Two clients on one brain: each has its own session, and each reads its own
    KEEPFOLD_CHATS_DIR; one's end never closes the other's session."""
    seen = []
    real = mcp_server.Keepfold.keepfold_find

    @functools.wraps(real)
    def find(self, *a, **kw):
        seen.append((self.sessions.client, str(chats.root())))
        return real(self, *a, **kw)

    monkeypatch.setattr(mcp_server.Keepfold, "keepfold_find", find)

    async def main():
        async with (
            Client(
                BrainTransport(root, env={"KEEPFOLD_CHATS_DIR": "/one"}),
                client_info=info("claude-one"),
            ) as a,
            Client(
                BrainTransport(root, env={"KEEPFOLD_CHATS_DIR": "/two"}),
                client_info=info("claude-two"),
            ) as b,
        ):
            sa = (await a.call_tool("keepfold_start", {"mode": "learn"})).structured_content
            assert (await b.call_tool("keepfold_end", {})).structured_content[
                "error"
            ] == "no_session"  # b has none: a's is not visible to it
            sb = (await b.call_tool("keepfold_start", {"mode": "learn"})).structured_content
            assert sa["session"] != sb["session"]
            await a.call_tool("keepfold_find", {"query": "pointers"})
            await b.call_tool("keepfold_find", {"query": "pointers"})
            ea = (await a.call_tool("keepfold_end", {"summary": "a done"})).structured_content
            assert "error" not in ea
            eb = (await b.call_tool("keepfold_end", {"summary": "b done"})).structured_content
            assert "error" not in eb

    with brain_up(root):
        anyio.run(main)
    assert sorted(seen) == [
        ("claude-one", os.path.normpath("/one")),
        ("claude-two", os.path.normpath("/two")),
    ]
    closes = [e for e in events(root) if e["kind"] == "close"]
    assert len({e["session"] for e in closes}) == 2


def test_disconnect_closes_the_clients_session(root, brain_env):
    """As serve() does on stdin EOF: the client goes, its open session closes."""

    async def main():
        async with Client(BrainTransport(root), client_info=info("claude-gone")) as c:
            await c.call_tool("keepfold_start", {"mode": "learn"})

    with brain_up(root):
        anyio.run(main)
        deadline = time.monotonic() + 10
        while not [e for e in events(root) if e["kind"] == "close"]:
            assert time.monotonic() < deadline, "the session was never closed"
            time.sleep(0.05)
    close = [e for e in events(root) if e["kind"] == "close"][0]
    assert "client disconnected" in json.dumps(close)


# -- elicitation and tools/list_changed, as in-process ---------------------------------------

PREF = {
    "id": "me/preferences",
    "op": "append_to_section",
    "target": "Coding",
    "text": "- Tabs over spaces",
    "user_confirmed": True,
}


@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_elicitation_through_brain(root, brain_env, mode):
    """The click dialog (an elicitation) reaches the client over the relay and its yes stamps the
    claim `clicked`, as in test_elicit."""
    (root / "me" / "preferences.md").write_bytes(b"# Preferences\n\n## Coding\n")
    asked = []

    async def dialog(ctx, params):
        asked.append(params.message)
        return ElicitResult(action="accept", content={"yes": True})

    async def main():
        async with Client(
            BrainTransport(root),
            mode=mode,
            elicitation_callback=dialog,
            client_info=info("claude-elicit"),
        ) as c:
            r = await c.call_tool("keepfold_patch", PREF)
            return r.structured_content

    with brain_up(root):
        out = anyio.run(main)
    assert out["changed"] is True and asked and "Tabs over spaces" in asked[0]
    (change,) = [
        e["payload"]["change"]
        for e in events(root)
        if e["kind"] == "change" and e["payload"].get("change", {}).get("id") == "preferences"
    ]
    assert (change["tier"], change["confirm"]) == ("confirmed", "clicked")


def test_list_changed_through_brain(root, brain_env, home):
    """Under the "five" profile a study session opening and closing sends tools/list_changed to
    the client, over the relay, exactly as in test_tools5 in-process."""
    test_tools5.set_tools(home, "five")
    notes = []

    async def handler(msg):
        if type(msg).__name__.endswith("Notification"):
            notes.append(msg.method)

    async def main():
        async with Client(
            BrainTransport(root),
            mode="legacy",
            message_handler=handler,
            client_info=info("claude-test"),
        ) as c:
            return c.session.server_capabilities.tools.list_changed, await test_tools5._study(
                c, notes
            )

    with brain_up(root):
        changed, (before, started, during, asked, after_ask, after) = anyio.run(main)
    assert changed is True and before == after == set(FIVE) | {tools5.START}
    assert during == set(FIVE) | set(tools5.STUDY)
    assert notes == ["notifications/tools/list_changed"] * 2


# -- the wire ----------------------------------------------------------------------------------


def test_a_line_over_the_cap_closes_the_connection(root, brain_env, monkeypatch):
    monkeypatch.setattr(brain_mcp, "LINE_MAX", 4096)
    with brain_up(root):
        with Wire(root) as w:
            w.handshake()
            w.conn.s.sendall(b'{"jsonrpc":"2.0","id":9,"method":"' + b"x" * 9000 + b'"}\n')
            assert w.conn.f.readline() == b""  # closed, no half answer
        with Wire(root) as w:  # the brain serves the next client
            w.handshake()
            assert "error" not in w.call("keepfold_find", {"query": "pointers"})


def test_the_cap_fits_the_largest_legal_call():
    """A full page of control bytes (each escaped as \\u00XX, six bytes) is the worst legal
    raw_text; its whole call line must still fit LINE_MAX."""
    from keepfold.vault.errors import MAX_PAGE_BYTES

    raw = "\x01" * MAX_PAGE_BYTES
    call = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "keepfold_add",
            "arguments": {"kind": "resource", "title": "x", "raw_text": raw},
        },
    }
    assert len(json.dumps(call).encode("utf-8")) + 1 <= brain_mcp.LINE_MAX


def test_the_cap_fits_two_full_pages_in_one_call():
    """The worst legal call carries raw_text and the resource's summary, each a full page of
    control bytes (six bytes escaped as \\u00XX): two pages escaped, not one, must fit LINE_MAX."""
    from keepfold.vault.errors import MAX_PAGE_BYTES

    full = "\x01" * MAX_PAGE_BYTES
    call = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "keepfold_add",
            "arguments": {
                "kind": "resource",
                "title": "x",
                "raw_text": full,
                "fields": {"summary": full},
            },
        },
    }
    assert len(json.dumps(call).encode("utf-8")) + 1 <= brain_mcp.LINE_MAX


# -- real processes -----------------------------------------------------------------------------


def _send(p, msg):
    p.stdin.write((json.dumps({"jsonrpc": "2.0", **msg}) + "\n").encode())
    p.stdin.flush()


def _stop_brain(vault):
    """Ask the brain of `vault` to yield, then wait for its process to end."""
    files = proto.paths(proto.vault_key(vault))
    try:
        pid = json.loads(files.json.read_text(encoding="utf-8"))["pid"]
    except OSError, ValueError, KeyError:
        return
    if (c := brain_client.connect(vault)) is not None:
        with c:
            c.request({"op": "yield"})
    deadline = time.monotonic() + 20
    while pids.alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    if pids.alive(pid):  # a venv's python.exe launcher: end the tree
        os.kill(pid, 15)


def test_console_script_spawns_the_brain_and_serves(tmp_path, brain_env):
    """`keepfold mcp` with KEEPFOLD_BRAIN=1: no brain runs, so the proxy starts one, serves the
    session through it, and exits 0 on stdin EOF while the brain lives on."""
    vault = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", vault)
    boot = "from keepfold.entry import main\nmain()\n"
    p = subprocess.Popen(
        [sys.executable, "-c", boot, "mcp", "--vault", str(vault)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=tmp_path,
        env=dict(os.environ),
        creationflags=NO_WINDOW,
    )
    try:
        _send(
            p,
            {
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "claude-proxy-test", "version": "0"},
                },
            },
        )
        assert json.loads(p.stdout.readline())["id"] == 1
        _send(p, {"method": "notifications/initialized"})
        _send(
            p,
            {
                "id": 2,
                "method": "tools/call",
                "params": {"name": "keepfold_find", "arguments": {"query": "pointers"}},
            },
        )
        got = json.loads(p.stdout.readline())
        assert got["id"] == 2 and got["result"]["structuredContent"]["hits"]
        files = proto.paths(proto.vault_key(vault))
        brain_pid = json.loads(files.json.read_text(encoding="utf-8"))["pid"]
        assert pids.alive(brain_pid) and brain_pid != p.pid  # a process of its own
        p.stdin.close()
        assert p.wait(30) == 0, p.stderr.read().decode("utf-8", "replace")
        assert pids.alive(brain_pid)  # the brain outlives its client
    finally:
        if p.poll() is None:
            p.kill()
        p.wait(10)
        p.stdout.close()
        p.stderr.close()
        _stop_brain(vault)


def test_a_brain_session_uses_the_clients_folder(root, brain_env, tmp_path, monkeypatch):
    """The session a brain builds for a client runs in that client's cwd (the preamble's), so
    its taint markers match that client's folder, not the brain's own."""
    seen = []
    real = mcp_server.Keepfold.keepfold_find

    @functools.wraps(real)  # the tool's signature is read from it
    def find(self, *a, **kw):
        seen.append(self.sessions.cwd)
        return real(self, *a, **kw)

    monkeypatch.setattr(mcp_server.Keepfold, "keepfold_find", find)
    client_folder = tmp_path / "client-project"
    client_folder.mkdir()
    with brain_up(root), Wire(root, cwd=str(client_folder)) as w:
        w.handshake()
        w.call("keepfold_find", {"query": "q"})
    assert seen == [str(client_folder)] and os.getcwd() != str(client_folder)
