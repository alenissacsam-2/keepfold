"""`keepfold remote mcp` (RM-4): the client relay through the fake ssh (tests/remote_fake_ssh.py)
and through a stub server that plays the shell noise and the `roots/list` request. The relay's
promises: a request in flight when ssh dies is answered with the reason and the session goes on;
what is not JSON never reaches the client; the client's folders never leave; a failure ends with
one clear line on stderr and nothing but protocol on stdout."""

import json
import os
import queue
import re
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest
from remote_cfg import make_cfg

from keepfold import brain_proto as proto
from keepfold import entry, mcp_proxy, remote, taint
from keepfold.remote import config, relay, transport

pytestmark = pytest.mark.usefixtures("home")

INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "relay-test", "version": "0"},
    },
}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}
WAIT_S = 60.0  # a slow runner loads the SDK in the server child


def write_cfg(**changes) -> None:
    """remote.json for a made-up server; its ssh is a file in the test home (config checks it
    exists), and the fake replaces it at run time."""
    ssh = Path.home() / "ssh"
    ssh.write_text("", encoding="utf-8")
    config.write(make_cfg(ssh_path=str(ssh), **changes))


def call(i, name="keepfold_recall", **args):
    params = {"name": name, "arguments": args}
    return {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": params}


class Client:
    """The AI app's end of `relay.main`: `send` writes its stdin, `recv` reads its stdout (None at
    the end of the stream). The relay runs on a thread; its exit code lands in `code`."""

    def __init__(self):
        r1, w1 = os.pipe()
        r2, w2 = os.pipe()
        self.stdin, self.to_relay = os.fdopen(r1, "rb"), os.fdopen(w1, "wb")
        self.from_relay, self.stdout = os.fdopen(r2, "rb"), os.fdopen(w2, "wb")
        self.lines: queue.Queue = queue.Queue()
        self.seen: list[bytes] = []  # every line the relay wrote to stdout
        self.code: list[int] = []
        self.thread = threading.Thread(target=self._relay, daemon=True)
        self.thread.start()
        threading.Thread(target=self._read, daemon=True).start()

    def _relay(self):
        try:
            self.code.append(relay.main(self.stdin, self.stdout, hard=False))
        finally:
            self.stdout.close()

    def _read(self):
        for raw in iter(self.from_relay.readline, b""):
            self.seen.append(raw)
            self.lines.put(raw)
        self.lines.put(None)

    def send(self, *messages):
        for m in messages:
            self.to_relay.write(proto.line(m))
        self.to_relay.flush()

    def recv(self, timeout=WAIT_S):
        raw = self.lines.get(timeout=timeout)
        return None if raw is None else json.loads(raw)

    def finish(self, timeout=WAIT_S) -> int:
        """End the client's stdin and wait for the relay's exit code."""
        self.to_relay.close()
        self.thread.join(timeout)
        assert not self.thread.is_alive(), "the relay did not end"
        return self.code[0]


@pytest.fixture
def joined(home, fake_remote, monkeypatch):
    """A joined client whose ssh is the fake; `joined(**changes)` writes remote.json."""
    monkeypatch.setattr(transport, "ssh_cmd", lambda cfg: fake_remote.ssh_cmd)

    def write(**changes):
        write_cfg(**changes)
        return fake_remote

    return write


@pytest.fixture
def client():
    made = []

    def start():
        made.append(Client())
        return made[-1]

    yield start
    for c in made:
        c.to_relay.close()


def drain(c: Client) -> list[dict]:
    """Every message until the stream ends."""
    got = []
    while (m := c.recv(10)) is not None:
        got.append(m)
    return got


# --- no server to relay to: the first request gets the reason --------------------------------


def test_a_bad_remote_json_answers_the_first_request_with_the_reason(home, client, capsys):
    (home / ".keepfold").mkdir()
    (home / ".keepfold" / "remote.json").write_text("{not json", encoding="utf-8")
    c = client()
    c.send(INITIALIZED, INIT)  # a notification first: only a request with an id gets the error
    err = c.recv()
    assert err["id"] == 1 and "remote.json is not valid JSON" in err["error"]["message"]
    assert c.recv() is None
    assert c.finish() == 1
    assert "remote.json is not valid JSON" in capsys.readouterr().err


def test_not_joined_says_so(client):
    c = client()
    c.send(INIT)
    assert "has not joined a server" in c.recv()["error"]["message"]
    assert c.finish() == 1


def test_a_team_and_a_server_clash_is_refused(joined, home, client):
    joined()
    (home / ".keepfold" / "team.json").write_text("{}", encoding="utf-8")
    c = client()
    c.send(INIT)
    assert "both a team and a server" in c.recv()["error"]["message"]
    assert c.finish() == 1


# --- what is sent to the server --------------------------------------------------------------


def test_the_server_gets_the_label_and_the_vault_but_never_a_path(
    joined, client, tmp_path, monkeypatch
):
    fake = joined(vault="/srv/vault", label_mode="names")
    folder = tmp_path / "my-project"
    folder.mkdir()
    monkeypatch.chdir(folder)  # the label comes from this folder
    fake.mode("hostkey")  # one attempt, logged, then the session ends
    c = client()
    c.send(INIT)
    c.recv()
    c.finish()
    argv = fake.log()[0]["argv"]
    tokens = argv[argv.index("--") + 2 :]
    assert tokens[:4] == ["~/.local/bin/keepfold", "mcp", "--vault", "/srv/vault"]
    assert tokens[4:6] == ["--remote-protocol", "1"]
    assert re.fullmatch(r"[0-9a-f]{16}:my-project", tokens[tokens.index("--remote-label") + 1])
    assert str(tmp_path) not in " ".join(argv)


def test_an_excluded_folder_sends_the_exclusion_and_no_label(
    joined, home, client, tmp_path, monkeypatch
):
    fake = joined()
    folder = tmp_path / "secret-project"
    folder.mkdir()
    (home / ".keepfold" / "config.yaml").write_text(
        f"exclude:\n  - '{folder.as_posix()}'\n", encoding="utf-8"
    )
    monkeypatch.chdir(folder)
    fake.mode("hostkey")
    c = client()
    c.send(INIT)
    c.recv()
    c.finish()
    tokens = fake.log()[0]["argv"]
    assert "--remote-excluded" in tokens and "--remote-label" not in tokens
    assert "secret-project" not in " ".join(tokens)


# --- ssh fails -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "text"),
    [
        ("hostkey", "host key is unknown or changed"),
        ("auth", "refused this computer's ssh key"),
        ("notfound", "keepfold was not found on the server"),
    ],
)
def test_a_failure_a_retry_cannot_fix_ends_with_one_clear_line(joined, client, capsys, mode, text):
    fake = joined()
    fake.mode(mode)
    c = client()
    c.send(INIT)
    err = c.recv()
    assert err["id"] == 1 and text in err["error"]["message"]
    assert err["error"]["message"].startswith("Keepfold server unreachable: ")
    assert "keepfold remote test" in err["error"]["message"]
    assert c.finish() == 1
    assert c.seen == [proto.line(err)]  # stdout is protocol and only protocol
    assert len(fake.log()) == 1  # no reconnect storm for a key that will not be accepted
    said = [x for x in capsys.readouterr().err.splitlines() if x.startswith("keepfold: ")]
    assert len(said) == 1 and text in said[0]


def test_an_unreachable_server_errors_and_the_session_ends_quickly(joined, client):
    fake = joined()
    fake.mode("fail255")
    c = client()
    c.send(INIT)
    start = time.monotonic()
    err = c.recv(10)
    assert "cannot reach the server" in err["error"]["message"]
    assert "Connection refused" in err["error"]["message"]
    c.thread.join(10)  # the client says nothing more: the relay gives up by itself
    assert not c.thread.is_alive() and c.code == [1]  # five retries a minute at most
    assert time.monotonic() - start < 10
    assert len(fake.log()) > 1  # a network failure is worth another try
    assert all(json.loads(line)["id"] == 1 for line in c.seen)


def test_a_server_that_died_before_the_first_request_answers_it_when_it_comes(joined, client):
    joined().mode("hostkey")
    c = client()
    time.sleep(1.5)  # the relay has seen ssh end long before the client speaks
    c.send(INIT)
    assert "host key" in c.recv()["error"]["message"]
    assert c.finish() == 1


def test_a_hung_server_does_not_keep_the_relay_once_the_client_is_gone(joined, client, monkeypatch):
    monkeypatch.setattr(mcp_proxy, "CLOSE_GRACE_S", 0.5)
    joined().mode("hang")
    streams = []
    real = transport.open_stream
    monkeypatch.setattr(
        transport, "open_stream", lambda *a: streams.append(real(*a)) or streams[-1]
    )
    c = client()
    c.send(INIT)  # nothing ever answers it
    time.sleep(0.3)
    assert c.finish(15) == 0
    assert all(s.p.wait(5) is not None for s in streams)  # no ssh left behind


# --- a stub server: noise, CRLF, roots/list ----------------------------------------------------

STUB = textwrap.dedent(
    """
    import json, os, sys
    log = open(os.environ["STUB_LOG"], "a", encoding="utf-8")

    def send(obj, eol="\\n"):
        sys.stdout.buffer.write((json.dumps(obj) + eol).encode())  # bytes: no newline translation
        sys.stdout.buffer.flush()

    print("Welcome to the server", flush=True)  # what a chatty .bashrc prints
    for raw in sys.stdin:
        log.write(raw)
        log.flush()
        m = json.loads(raw)
        if m.get("method") == "initialize":
            done = {"jsonrpc": "2.0", "id": m["id"], "result": {"serverInfo": {"name": "stub"}}}
            send(done, "\\r\\n")
            send({"jsonrpc": "2.0", "id": "r1", "method": "roots/list"})
        elif m.get("method") == "ping":
            print("a stray line", flush=True)
            send({"jsonrpc": "2.0", "id": m["id"], "result": {}})
    """
)


@pytest.fixture
def stub(home, tmp_path, monkeypatch):
    path = tmp_path / "stub_server.py"
    path.write_text(STUB, encoding="utf-8")
    log = tmp_path / "stub.log"
    monkeypatch.setenv("STUB_LOG", str(log))
    monkeypatch.setattr(transport, "ssh_cmd", lambda cfg: [sys.executable, str(path)])
    write_cfg()
    return log


def test_noise_is_dropped_once_announced_and_the_session_works(stub, client, capsys):
    c = client()
    c.send(INIT)
    assert c.recv()["id"] == 1
    c.send({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert c.recv()["id"] == 2  # "Welcome ..." and "a stray line" came before and never arrived
    assert c.finish() == 0
    assert all(line.startswith(b"{") and not line.endswith(b"\r\n") for line in c.seen)
    said = capsys.readouterr().err
    assert said.count("dropped text from the server that is not MCP") == 1


def test_the_servers_roots_request_is_answered_here_with_no_roots(stub, client):
    c = client()
    c.send(INIT)
    assert c.recv()["id"] == 1
    c.send({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert c.recv()["id"] == 2  # the next line after the init answer: roots/list never came
    end = time.monotonic() + 10
    while time.monotonic() < end and "roots" not in (
        stub.read_text("utf-8") if stub.exists() else ""
    ):
        time.sleep(0.05)
    sent = [json.loads(x) for x in stub.read_text("utf-8").splitlines()]
    assert {"jsonrpc": "2.0", "id": "r1", "result": {"roots": []}} in sent
    assert c.finish() == 0
    assert not any(b"roots" in line for line in c.seen)


def test_the_clients_roots_changed_notification_is_not_forwarded(stub, client):
    c = client()
    c.send(INIT)
    assert c.recv()["id"] == 1
    c.send({"jsonrpc": "2.0", "method": "notifications/roots/list_changed"})
    c.send({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert c.recv()["id"] == 2
    assert c.finish() == 0
    assert "roots/list_changed" not in stub.read_text("utf-8")


# --- the real server through the fake ssh (loads the SDK) ---------------------------------------


@pytest.mark.slow
def test_initialize_and_tools_list_round_trip(joined, client):
    fake = joined()
    c = client()
    c.send(INIT)
    assert "serverInfo" in c.recv()["result"]
    c.send(INITIALIZED, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools = c.recv()["result"]["tools"]
    assert any(t["name"] == "keepfold_recall" for t in tools)
    assert c.finish() == 0
    argv = fake.log()[0]["argv"]
    assert "--remote-protocol" in argv and "--remote-label" in argv
    assert all(line.startswith(b"{") for line in c.seen)


@pytest.mark.slow
def test_ssh_dying_mid_request_answers_it_then_reconnects_and_replays(joined, client):
    fake = joined()
    fake.mode("die_after:3")  # the link goes down after the third line of the server
    c = client()
    c.send(INIT)
    assert c.recv()["id"] == 1  # line 1
    c.send(INITIALIZED, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert c.recv()["id"] == 2  # line 2
    c.send(call(3, query="x"), call(4, query="y"))  # one is line 3, the other is cut off
    got = {m["id"]: m for m in (c.recv(), c.recv())}
    assert set(got) == {3, 4}
    lost = next(m for m in got.values() if "error" in m)
    assert lost["error"]["message"].startswith("Keepfold server unreachable: ")
    assert any("result" in m for m in got.values())
    c.send(call(5, query="z"))  # the second ssh: the handshake was replayed, so this just works
    assert "result" in c.recv(WAIT_S) and len(fake.log()) >= 2
    c.finish()


# --- the entry points ---------------------------------------------------------------------------


def _argv(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["keepfold", *args])


@pytest.mark.parametrize(
    ("args", "env", "want"),
    [
        (["mcp"], {}, True),
        (["mcp", "--role", "owner"], {}, True),
        (["mcp"], {"KEEPFOLD_VAULT": "/elsewhere"}, True),  # a project's env cannot split memory
        (["mcp", "--vault", "/mine"], {}, False),
        (["mcp", "--private"], {}, False),
        (["mcp", "--remote-protocol", "1"], {}, False),  # this computer is the other's server
    ],
)
def test_keepfold_mcp_hands_over_only_without_a_vault_on_its_command_line(
    monkeypatch, args, env, want
):
    write_cfg()
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    _argv(monkeypatch, *args)
    opts = entry._mcp_options(sys.argv[2:])
    assert entry._joined_to_server(opts) is want


def test_keepfold_mcp_on_a_computer_that_is_not_joined_serves_locally(monkeypatch):
    _argv(monkeypatch, "mcp")
    assert entry._joined_to_server(entry._mcp_options([])) is False
    assert not remote.joined()


@pytest.mark.parametrize("args", [["mcp"], ["remote", "mcp"]])
def test_both_entries_run_the_relay_and_exit_with_its_code(monkeypatch, args):
    write_cfg()
    _argv(monkeypatch, *args)
    monkeypatch.setattr(entry, "_announce", lambda: None)
    calls = []
    monkeypatch.setattr(relay, "main", lambda i, o, **kw: calls.append((i, o)) or 7)
    with pytest.raises(SystemExit) as stop:
        entry.main()
    assert stop.value.code == 7 and len(calls) == 1


def test_the_excluded_check_is_the_taint_modules(monkeypatch):
    """The relay asks taint.excluded, the same check every hook asks."""
    write_cfg()
    monkeypatch.setattr(taint, "excluded", lambda *dirs: "somewhere")
    assert relay._remote_command(make_cfg())[-1] == "--remote-excluded"
