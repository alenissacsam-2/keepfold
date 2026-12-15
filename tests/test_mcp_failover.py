"""R71 G2: the proxy outlives its brain. The relay's own logic runs against scripted servers on
socket pairs (what is in flight, what is replayed, what is dropped, what is never sent twice);
the brain's end to end behaviour (a code change drains it, the version rule, a killed process)
runs against real brains: on a thread, and as a subprocess."""

import json
import os
import queue
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import types

import pytest
from conftest import FIXTURES

from keepfold import brain_client, brain_host, brain_mcp, mcp_proxy, pids
from keepfold import brain_proto as proto
from keepfold._proc import NO_WINDOW

pytestmark = pytest.mark.usefixtures("home")

INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "claude-failover", "version": "0"},
    },
}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}


@pytest.fixture
def brain_env(monkeypatch):
    monkeypatch.setenv("KEEPFOLD_BRAIN", "1")
    monkeypatch.delenv("KEEPFOLD_NO_BRAIN", raising=False)


def call(i, name="keepfold_find", **args):
    return {
        "jsonrpc": "2.0",
        "id": i,
        "method": "tools/call",
        "params": {"name": name, "arguments": args},
    }


# -- the harness: a client on pipes, the relay on a thread -----------------------------------


class Harness:
    """The client's end of mcp_proxy.relay: `send` writes its stdin, `recv` reads its stdout."""

    def __init__(self, first, reopen=None):
        r1, w1 = os.pipe()
        r2, w2 = os.pipe()
        self.stdin, self.out = os.fdopen(r1, "rb"), os.fdopen(w1, "wb")
        self.inp, self.stdout = os.fdopen(r2, "rb"), os.fdopen(w2, "wb")
        self.q: queue.Queue = queue.Queue()
        self.code: list[int] = []
        self.done = threading.Event()
        threading.Thread(target=self._relay, args=(first, reopen), daemon=True).start()
        threading.Thread(target=self._read, daemon=True).start()

    def _relay(self, first, reopen):
        try:
            self.code.append(mcp_proxy.relay(first, self.stdin, self.stdout, reopen))
        finally:
            self.stdout.close()
            self.done.set()

    def _read(self):
        for line in iter(self.inp.readline, b""):
            self.q.put(json.loads(line))
        self.q.put(None)

    def send(self, msg):
        self.out.write(json.dumps(msg).encode() + b"\n")
        self.out.flush()

    def recv(self, timeout=60):
        got = self.q.get(timeout=timeout)
        assert got is not None, "the relay closed the client's stdout"
        return got

    def quiet(self, wait=0.3):
        """Nothing else reaches the client within `wait` seconds."""
        with pytest.raises(queue.Empty):
            self.q.get(timeout=wait)

    def handshake(self):
        self.send(INIT)
        assert self.recv()["id"] == 1
        self.send(INITIALIZED)

    def close(self):
        self.out.close()
        assert self.done.wait(60), "the relay did not end on the client's EOF"
        return self.code[0]


# -- a scripted server on a socket pair ------------------------------------------------------


class Scripted:
    """A server the test plays: answers initialize, tools/list and tools/call itself (a tool named
    `slow` waits for `release`), records every message it is sent in `seen`, and can ask the
    client something (`ask`), die (`die`) or die half way through a line (`die_half`)."""

    def __init__(self, tools=("a",)):
        self.tools, self.seen = list(tools), []
        self.release = threading.Event()
        self.answer_init = True
        a, b = socket.socketpair()
        self.b = b
        self.conn = brain_client.Conn(a, a.makefile("rb"), {"ok": True})
        self.lock = threading.Lock()
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        try:
            for line in self.b.makefile("rb"):
                m = json.loads(line)
                self.seen.append(m)
                i, method = m.get("id"), m.get("method")
                if method == "initialize" and self.answer_init:
                    self.reply(i, {"protocolVersion": "2025-06-18", "capabilities": {}})
                elif method == "initialize":
                    self.die()
                elif method == "tools/list":
                    self.reply(i, {"tools": [{"name": n} for n in self.tools]})
                elif method == "tools/call":  # on its own thread: a slow call blocks no other
                    threading.Thread(target=self._call, args=(m,), daemon=True).start()
        except OSError, ValueError:
            pass
        self.die()  # the client's EOF: a server ends its side too

    def _call(self, m):
        name = m["params"]["name"]
        if name == "slow":
            self.release.wait(60)
        try:
            self.reply(
                m["id"], {"structuredContent": {"tool": name, "args": m["params"]["arguments"]}}
            )
        except OSError:  # the server died while it worked
            pass

    def send(self, msg):
        with self.lock:
            self.b.sendall(json.dumps({"jsonrpc": "2.0", **msg}).encode() + b"\n")

    def reply(self, i, result):
        self.send({"id": i, "result": result})

    def ask(self, i):
        self.send({"id": i, "method": "elicitation/create", "params": {"message": "ok?"}})

    def wait_handshake(self):
        """The relay has replayed the client's handshake here (so it is this server's session)."""
        end = time.monotonic() + 60
        while not any(m.get("method") == "notifications/initialized" for m in self.seen):
            assert time.monotonic() < end, "the handshake was never replayed"
            time.sleep(0.01)

    def die(self):
        try:
            self.b.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.b.close()

    def die_half(self):
        self.b.sendall(b'{"jsonrpc": "2.0", "id": 9, "res')
        self.die()

    def calls(self):
        return [m for m in self.seen if m.get("method") == "tools/call"]


def servers(*brains):
    """A `reopen` that hands out `brains` in turn (a brain with no more to give: None) and
    records the `no_brain` flag of each ask."""
    it, asked = iter(brains), []

    def reopen(no_brain):
        asked.append(no_brain)
        b = next(it, None)
        return None if b is None else (b.conn, False)

    reopen.asked = asked
    return reopen


def error_for(msg, i):
    assert msg["id"] == i and "result" not in msg, msg
    assert msg["error"] == {"code": -32603, "message": mcp_proxy.RESTARTED}


# -- the relay's own logic -----------------------------------------------------------------


def test_kill_midcall_errors_then_recovers():
    """Two calls are in flight (one slow) when the brain dies: each id gets exactly one error,
    at once, and the next call is answered by the new server, which was told the handshake."""
    one, two = Scripted(), Scripted()
    h = Harness(one.conn, servers(two))
    h.handshake()
    h.send(call(5, "slow"))
    h.send(call(6, "slow"))
    while len(one.calls()) < 2:
        time.sleep(0.01)
    one.die()
    errors = sorted((h.recv(), h.recv()), key=lambda m: m["id"])
    error_for(errors[0], 5)
    error_for(errors[1], 6)
    h.send(call(7, name="keepfold_find", query="x"))
    got = h.recv()
    assert got["id"] == 7 and got["result"]["structuredContent"]["tool"] == "keepfold_find"
    h.quiet()  # no third error, no leaked answer to the replayed initialize
    assert [m.get("method") for m in two.seen] == [
        "initialize",
        "notifications/initialized",
        "tools/call",
    ]
    assert two.seen[0] == INIT  # the client's own initialize, replayed as it sent it
    assert h.close() == 0


def test_upgrade_drain_replays_initialize():
    """The relay replays `initialize` and `initialized` on the new server, swallows its answer to
    the first, and the client's later request goes through at once."""
    one, two = Scripted(), Scripted()
    h = Harness(one.conn, servers(two))
    h.handshake()
    one.die()  # a drain with nothing in flight
    two.wait_handshake()
    h.send(call(2, query="after"))
    assert h.recv()["id"] == 2
    h.quiet()
    assert [m.get("method") for m in two.seen[:2]] == ["initialize", "notifications/initialized"]
    assert two.seen[0]["id"] == 1  # the id the client used, so its answer is swallowed
    assert h.close() == 0


def test_no_resend_of_inflight_write():
    """A write the dead server may have run is answered with the error and never sent again:
    the new server sees no tools/call from it. A notification in flight is dropped, not answered
    and not re-sent either."""
    one, two = Scripted(), Scripted()
    h = Harness(one.conn, servers(two))
    h.handshake()
    write = call(10, "slow", kind="taught", payload={"concept": "x"})
    h.send(write)
    h.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 99}})
    while not any(m.get("method") == "notifications/cancelled" for m in one.seen):
        time.sleep(0.01)
    one.die()
    error_for(h.recv(), 10)
    h.send(call(11, name="keepfold_find", query="x"))
    assert h.recv()["id"] == 11
    h.quiet()
    assert one.calls() == [write]  # sent once
    assert [m["id"] for m in two.calls()] == [11]  # the write is not there
    assert not any(m.get("method") == "notifications/cancelled" for m in two.seen)
    assert h.close() == 0


def test_stale_server_request_reply_dropped():
    """The dead brain asked the client something (id 7); the client's late reply reaches no one.
    A question the new server asks gets its reply through."""
    one, two = Scripted(), Scripted()
    h = Harness(one.conn, servers(two))
    h.handshake()
    one.ask(7)
    assert h.recv()["method"] == "elicitation/create"
    one.die()
    two.wait_handshake()
    h.send({"jsonrpc": "2.0", "id": 7, "result": {"action": "accept"}})  # late: dropped
    two.ask(8)  # the new server asks too
    assert h.recv()["id"] == 8
    h.send({"jsonrpc": "2.0", "id": 8, "result": {"action": "accept"}})  # forwarded
    h.send(call(9, query="x"))  # one socket, in order: once 9 is answered, 7 and 8 were handled
    assert h.recv()["id"] == 9
    replies = [m for m in two.seen if "result" in m]
    assert [m["id"] for m in replies] == [8]
    assert h.close() == 0


def test_stale_id_reused_by_the_new_server_drops_the_first_reply():
    """The new server reuses the dead one's id: the first reply for it is taken as the old
    question's and dropped; a wrong drop times the new question out, a wrong send would answer it
    with the old dialog's yes."""
    one, two = Scripted(), Scripted()
    h = Harness(one.conn, servers(two))
    h.handshake()
    one.ask(7)
    h.recv()
    one.die()
    two.wait_handshake()
    two.ask(7)
    h.recv()
    reply = {"jsonrpc": "2.0", "id": 7, "result": {"action": "accept"}}
    h.send(reply)
    h.send(reply)
    h.send(call(9, query="x"))
    assert h.recv()["id"] == 9
    assert [m["id"] for m in two.seen if "result" in m] == [7]  # one of the two got through
    assert h.close() == 0


def test_tools_list_changed_only_when_the_tools_differ():
    """The client last saw tools [a]. A new server with [a] says nothing; one with [a, b] makes
    the relay send notifications/tools/list_changed."""
    one, same, other = Scripted(["a"]), Scripted(["a"]), Scripted(["a", "b"])
    h = Harness(one.conn, servers(same, other))
    h.handshake()
    h.send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert [t["name"] for t in h.recv()["result"]["tools"]] == ["a"]
    one.die()
    same.wait_handshake()
    h.send(call(3, query="x"))
    assert h.recv()["id"] == 3  # nothing came before it
    h.quiet()
    same.die()
    assert h.recv() == {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
    h.send(call(4, query="x"))
    assert h.recv()["id"] == 4
    h.quiet()
    assert h.close() == 0


def test_no_tools_notice_before_the_client_listed_tools():
    one, two = Scripted(["a"]), Scripted(["a", "b"])
    h = Harness(one.conn, servers(two))
    h.handshake()
    one.die()
    two.wait_handshake()
    h.send(call(2, query="x"))
    assert h.recv()["id"] == 2
    h.quiet()
    assert not any(m.get("method") == "tools/list" for m in two.seen)
    assert h.close() == 0


def test_initialize_in_flight_is_not_replayed():
    """The server dies before it answers `initialize`: the client gets the error and starts over;
    the relay does not replay the request it just failed."""
    one, two = Scripted(), Scripted()
    one.answer_init = False  # dies on initialize
    h = Harness(one.conn, servers(two))
    h.send(INIT)
    error_for(h.recv(), 1)
    h.quiet()
    assert two.seen == []
    h.handshake()  # the client's second try reaches the new server as an ordinary request
    two.wait_handshake()
    assert [m.get("method") for m in two.seen] == ["initialize", "notifications/initialized"]
    assert h.close() == 0


def test_half_a_line_at_the_end_is_dropped():
    one, two = Scripted(), Scripted()
    h = Harness(one.conn, servers(two))
    h.handshake()
    h.send(call(9, "slow"))
    while not one.calls():
        time.sleep(0.01)
    one.die_half()
    error_for(h.recv(), 9)  # the one thing the client reads: no torn line
    h.quiet()
    assert h.close() == 0


def test_replay_failure_asks_for_a_server_without_a_brain():
    """A new brain that fails the replayed initialize is dropped; the next ask is told
    `no_brain`, and its server takes the session."""
    one, bad, child = Scripted(), Scripted(), Scripted()
    bad.answer_init = False
    reopen = servers(bad, child)
    h = Harness(one.conn, reopen)
    h.handshake()
    one.die()
    child.wait_handshake()
    h.send(call(2, query="x"))
    assert h.recv()["id"] == 2
    assert reopen.asked == [False, True]
    assert h.close() == 0


def test_a_crash_loop_ends_the_session():
    """Servers that die at once are not chased for ever: after MAX_DEATHS the relay gives up and
    ends with 1."""
    brains = [Scripted() for _ in range(mcp_proxy.MAX_DEATHS + 3)]
    for b in brains:
        b.die()
    h = Harness(brains[0].conn, servers(*brains[1:]))
    assert h.done.wait(60)
    assert h.code == [1]


def test_the_clients_end_is_not_a_death():
    one = Scripted()
    reopen = servers()
    h = Harness(one.conn, reopen)
    h.handshake()
    assert h.close() == 0
    assert reopen.asked == []  # never asked for another server


def test_without_a_reopen_the_brains_end_ends_the_session():
    """relay(conn, stdin, stdout) as G wrote it: a brain that ends first is exit code 1."""
    one = Scripted()
    h = Harness(one.conn)
    h.handshake()
    one.die()
    assert h.done.wait(60) and h.code == [1]


def test_no_server_to_be_had_ends_the_session():
    one = Scripted()
    h = Harness(one.conn, servers())  # reopen gives None
    h.handshake()
    h.send(call(3, "slow"))
    while not one.calls():
        time.sleep(0.01)
    one.die()
    error_for(h.recv(), 3)  # answered before the search for another server
    assert h.done.wait(60) and h.code == [1]


# -- real brains on threads ----------------------------------------------------------------


class Brains:
    """Brains on threads, as `brain_client._spawn` would start them as processes; `spawn` is
    what the proxy's spawn becomes. Ends every one at exit."""

    def __init__(self, root, **kw):
        self.root, self.kw, self.threads, self.codes = root, kw, [], []

    def spawn(self, vault=None):
        t = threading.Thread(
            target=lambda: self.codes.append(brain_host.run(self.root, **self.kw)), daemon=True
        )
        t.start()
        self.threads.append(t)

    def wait(self):
        end = time.monotonic() + 30
        while (c := brain_client.connect(self.root)) is None:
            assert time.monotonic() < end, "the brain did not start"
            time.sleep(0.02)
        c.close()

    def stop(self):
        if (c := brain_client.connect(self.root)) is not None:
            with c:
                c.request({"op": "yield"})
        for t in self.threads:
            t.join(30)
            assert not t.is_alive()


@pytest.fixture
def brains(root, brain_env, monkeypatch):
    b = Brains(root, drain_s=0.3)
    monkeypatch.setattr(brain_client, "_spawn", b.spawn)
    yield b
    b.stop()


def session(root, **env):
    """A proxy session on the brain of `root` with failover: (Harness, the ok frame)."""
    got = mcp_proxy.connect(root, "owner")
    assert got is not None, "the proxy fell back in-process"
    conn, ok = got
    return Harness(conn, lambda nb: mcp_proxy.reopen_for(root, "owner", False, nb)), ok


def test_a_code_change_drains_the_brain_and_the_session_continues(root, brains, monkeypatch):
    """The brain sees newer code on disk, drains and exits; the proxy's session moves to a new
    brain, which knows the client's name (its profile view of me/profile is the same)."""
    brains.spawn()
    brains.wait()
    h, ok = session(root)
    h.handshake()
    h.send(call(2, "keepfold_read", id="me/profile"))
    before = h.recv()
    assert "error" not in before and before["id"] == 2
    real = brain_host._code_mtime
    monkeypatch.setattr(brain_host, "CODE_SCAN_S", 0.1)
    monkeypatch.setattr(brain_host, "_code_mtime", lambda: real() + 1000)  # the package changed
    first = len(brains.threads)
    deadline = time.monotonic() + 60
    while len(brains.threads) == first:  # the proxy spawned the replacement
        assert time.monotonic() < deadline, "no new brain"
        time.sleep(0.05)
    h.send(call(3, "keepfold_read", id="me/profile"))
    after = h.recv(120)
    assert after["id"] == 3 and after["result"] == before["result"]
    h.quiet()  # nothing was in flight: no error reached the client
    assert h.close() == 0


def test_newer_proxy_replaces_an_older_brain(root, brains, monkeypatch):
    """A proxy whose version is newer sends `yield` to the older brain it finds, waits for it to
    let go and connects to a fresh one."""
    brains.spawn()
    brains.wait()
    monkeypatch.setattr(mcp_proxy, "version", lambda name: "99.0.0")
    real_spawn = brains.spawn

    def spawn(vault=None):  # the fresh brain is the newer code too
        monkeypatch.setattr(brain_mcp, "version", lambda name: "99.0.0")
        real_spawn()

    monkeypatch.setattr(brain_client, "_spawn", spawn)
    got = mcp_proxy.connect(root, "owner")
    assert got is not None and got[1]["app"] == "99.0.0"
    got[0].close()
    assert len(brains.threads) == 2 and not brains.threads[0].is_alive()


def test_older_proxy_falls_back_inproc(root, brains, monkeypatch):
    """A session on a brain of the proxy's own version; the brain ends and the next one is NEWER
    than the proxy: it is not asked to leave, the proxy serves in-process (a child server) and
    the session goes on, with the handshake replayed."""
    monkeypatch.setattr(mcp_proxy, "version", lambda name: "0.0.1")
    monkeypatch.setattr(brain_mcp, "version", lambda name: "0.0.1")
    brains.spawn()
    brains.wait()
    h, ok = session(root)
    assert ok["app"] == "0.0.1"
    h.handshake()
    h.send(call(2, "keepfold_read", id="me/profile"))
    before = h.recv()
    assert "error" not in before

    def spawn(vault=None):
        monkeypatch.setattr(brain_mcp, "version", lambda name: "9.9.9")  # the next brain: newer
        brains.spawn()

    monkeypatch.setattr(brain_client, "_spawn", spawn)
    kids, real_child = [], mcp_proxy._child
    monkeypatch.setattr(mcp_proxy, "_child", lambda v, r: kids.append(1) or real_child(v, r))
    with brain_client.connect(root) as c:  # the brain ends, as an upgrade drain ends it
        c.request({"op": "yield"})
    end = time.monotonic() + 60
    while not kids:  # the failover began: until then the draining brain still answers
        assert time.monotonic() < end, "the proxy never failed over"
        time.sleep(0.02)
    h.send(call(3, "keepfold_read", id="me/profile"))
    after = h.recv(180)  # the child is a fresh process: it loads the SDK
    assert after["id"] == 3 and after["result"] == before["result"]
    assert kids == [1] and len(brains.threads) == 2  # the newer brain was left alone
    assert h.close() == 0


# -- a real brain process, killed -----------------------------------------------------------


def _kill_tree(pid):
    if os.name == "nt":
        try:  # a cleanup must never hang a worker: taskkill can stall under load
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                creationflags=NO_WINDOW,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            pass
    else:
        os.kill(pid, signal.SIGKILL)


def _stop_brain(root):
    files = proto.paths(proto.vault_key(root))
    try:
        pid = json.loads(files.json.read_text(encoding="utf-8"))["pid"]
    except OSError, ValueError, KeyError:
        return
    if (c := brain_client.connect(root)) is not None:
        with c:
            c.request({"op": "yield"})
    end = time.monotonic() + 20
    while pids.alive(pid) and time.monotonic() < end:
        time.sleep(0.1)
    if pids.alive(pid):
        _kill_tree(pid)


@pytest.mark.slow
def test_real_brain_process_killed_then_next_call_succeeds(tmp_path, brain_env, monkeypatch):
    """A real brain process is killed (taskkill /T or SIGKILL): the proxy starts another, the
    session continues, and the next call is answered. The seconds it took are printed."""
    # this test is about the kill, not the spawn speed: a loaded box (-n 8 plus builders) needs
    # far more than the product's 3 s for a brain process and a child server to load the SDK
    monkeypatch.setattr(brain_client, "SPAWN_WAIT_S", 60.0)
    monkeypatch.setattr(mcp_proxy, "REPLAY_S", 100.0)
    root = tmp_path / "mini"
    shutil.copytree(FIXTURES / "vault_mini", root)
    try:
        h, ok = session(root)
        h.handshake()
        h.send(call(2, query="pointers"))
        first = h.recv(120)
        assert first["id"] == 2 and first["result"]["structuredContent"]["hits"]
        t = time.perf_counter()
        _kill_tree(ok["pid"])
        h.send(call(3, query="pointers"))
        got = h.recv(120)
        if got["id"] == 3 and "error" in got:  # the call was sent before the death was seen
            error_for(got, 3)
            h.send(call(4, query="pointers"))
            got = h.recv(120)
        took = time.perf_counter() - t
        assert got["result"]["structuredContent"]["hits"]
        print(f"failover: brain killed to next answer {took:.2f} s")
        assert took < 110
        assert h.close() == 0
    finally:
        _stop_brain(root)


def test_a_child_that_never_answers_ends_the_replay_at_its_cap(monkeypatch):
    """The in-process fallback is a child on pipes, and a pipe has no read timeout: a child that
    never answers the replayed initialize (hung, or still loading under load) must end the
    replay at REPLAY_S, kill the child and end the session with 1, not block the relay for ever."""
    monkeypatch.setattr(mcp_proxy, "REPLAY_S", 0.5)
    one, kids = Scripted(), []

    def reopen(no_brain):
        kids.append(
            subprocess.Popen(  # reads its stdin and says nothing
                [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                creationflags=NO_WINDOW,
            )
        )
        return mcp_proxy._Child(kids[-1]), True

    h = Harness(one.conn, reopen)
    h.handshake()
    t = time.monotonic()
    one.die()
    try:
        assert h.done.wait(30), "the replay on a silent child never ended"
        assert h.code == [1] and time.monotonic() - t < 20
        assert len(kids) == 1 and kids[0].wait(10) is not None  # the child was ended too
    finally:
        for p in kids:
            p.kill()
            p.wait(10)


def test_main_wires_the_failover(root, brain_env, monkeypatch):
    """main() hands relay a reopen that asks reopen_for with the proxy's own arguments."""
    seen = []
    monkeypatch.setattr(
        mcp_proxy, "connect", lambda *a: (types.SimpleNamespace(close=lambda: None), {"app": "x"})
    )
    monkeypatch.setattr(mcp_proxy, "reopen_for", lambda *a: seen.append(a) or None)

    def fake_relay(conn, stdin, stdout, reopen=None):
        reopen(True)
        return 0

    monkeypatch.setattr(mcp_proxy, "relay", fake_relay)
    monkeypatch.setattr(sys, "stdin", type("S", (), {"buffer": None}))
    monkeypatch.setattr(sys, "stdout", type("S", (), {"buffer": None, "flush": lambda s: None}))
    assert mcp_proxy.main(root, "reader", False, hard=False) == 0
    assert seen == [(root, "reader", False, True)]
