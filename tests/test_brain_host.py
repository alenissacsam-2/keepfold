"""D: the brain host. One brain per vault, elected by an OS lock; found through the files
under ~/.keepfold/brains/; ops `prime`, `ping` and `yield`; the app takes over by asking a
running daemon to yield. The daemon runs here as a real `keepfold brain` process (killed in
teardown), and in a thread where a test needs its internals."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time

import pytest

from keepfold import brain_client, brain_host, pids, prime_hook
from keepfold import brain_proto as proto
from keepfold.app import brain

pytestmark = pytest.mark.usefixtures("home")

SID = "chat-1"
WINDOWS = sys.platform == "win32"


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    v.mkdir()
    return v


@pytest.fixture
def procs():
    """`keepfold brain` children of a test, all killed at its end."""
    made: list[subprocess.Popen] = []
    yield made
    for js in (proto.home() / "brains").glob("*.json"):  # the real brains: a venv's python.exe
        # on Windows is a launcher, and killing it leaves its child running
        with contextlib.suppress(OSError, ValueError, KeyError):
            hard_kill(json.loads(js.read_text(encoding="utf-8"))["pid"])
    for p in made:
        if p.poll() is None:
            p.kill()
        p.wait(10)


def hard_kill(pid: int) -> None:
    """TerminateProcess on Windows, SIGKILL elsewhere: no cleanup runs in the brain."""
    with contextlib.suppress(OSError):
        os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))


def start(procs, vault) -> subprocess.Popen:
    p = subprocess.Popen(
        [sys.executable, "-m", "keepfold", "brain", "--vault", str(vault)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    procs.append(p)
    return p


def ping(vault, wait_s: float = 30.0) -> dict | None:
    """The brain's answer to `ping`, once one runs (polling up to wait_s)."""
    end = time.monotonic() + wait_s
    while True:
        if (c := brain_client.connect(vault)) is not None:
            with c:
                return c.request({"op": "ping"})
        if time.monotonic() >= end:
            return None
        time.sleep(0.05)


def run_thread(vault, **kw) -> tuple[threading.Thread, list]:
    code: list[int] = []
    t = threading.Thread(target=lambda: code.append(brain_host.run(vault, **kw)), daemon=True)
    t.start()
    return t, code


def lock_free(vault, wait_s: float = 10.0) -> bool:
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        if (el := brain_host.Election.acquire(vault)) is not None:
            el.release()
            return True
        time.sleep(0.05)
    return False


# -- the election ---------------------------------------------------------------------------


def test_single_brain_election(procs, vault):
    ps = [start(procs, vault) for _ in range(10)]  # ten at once
    got = ping(vault)
    assert got and got["ok"] is True
    deadline = time.monotonic() + 90
    while sum(p.poll() is None for p in ps) > 1 and time.monotonic() < deadline:
        time.sleep(0.1)
    live = [p for p in ps if p.poll() is None]
    assert len(live) == 1 and pids.alive(got["pid"])
    assert [p.returncode for p in ps if p is not live[0]] == [0] * 9  # losers: exit 0, quietly
    assert len(list((brain_host.proto.home() / "brains").glob("*.json"))) == 1


def test_lock_released_on_kill(procs, vault):
    first = start(procs, vault)
    assert (was := ping(vault))
    hard_kill(was["pid"])  # no cleanup runs
    first.wait(10)
    assert lock_free(vault)  # the OS dropped the lock
    start(procs, vault)  # the stale json names a dead pid: the next start wins
    deadline = time.monotonic() + 30
    got = None
    while time.monotonic() < deadline:
        got = ping(vault, 0)
        if got and got["pid"] != was["pid"]:
            break
        time.sleep(0.1)
    assert got and got["pid"] != was["pid"] and pids.alive(got["pid"])


def test_files_and_key_are_owner_only(procs, vault):
    start(procs, vault)
    got = ping(vault)
    files = proto.paths(proto.vault_key(vault))
    found = json.loads(files.json.read_text(encoding="utf-8"))
    assert set(found) == {"v", "port", "pid", "vault", "code", "started"}
    assert found["v"] == 2 and found["pid"] == got["pid"] and found["vault"] == str(vault)
    key = files.key.read_bytes()
    assert len(key) == 32 and key.hex() not in files.json.read_text(encoding="utf-8")
    if WINDOWS:  # the key's DACL is only you, SYSTEM and Administrators (S11)
        from keepfold.doctor import acl

        assert acl._owner_only(acl._sddl(files.key), acl._my_sid())
    else:
        assert files.key.stat().st_mode & 0o077 == 0
        assert files.json.stat().st_mode & 0o077 == 0


def test_ping_and_a_stale_json_is_ignored(procs, vault):
    p = start(procs, vault)
    got = ping(vault)
    assert got["ok"] is True and pids.alive(got["pid"]) and got["code"] == brain_host.code_id()
    assert got["app"] and got["v"] == 2
    hard_kill(got["pid"])
    p.wait(10)
    assert proto.paths(proto.vault_key(vault)).json.exists()
    assert brain_client.connect(vault) is None  # the json stays, its pid is dead


# -- the handshake and the limits (a Host in a thread) --------------------------------------


def host(ops, **kw):
    key = os.urandom(32)
    h = brain_host.Host(key, ops, **kw)
    h.start_thread()
    return h, key


def raw(h) -> tuple[socket.socket, dict]:
    s = socket.create_connection(("127.0.0.1", h.port), timeout=5)
    f = s.makefile("rb")
    return s, json.loads(f.readline())


def login(h, key, v=proto.V) -> tuple[socket.socket, object]:
    s = socket.create_connection(("127.0.0.1", h.port), timeout=5)
    f = s.makefile("rb")
    assert proto.client_handshake(s, f, key, v)
    return s, f


def shut(pair) -> None:
    """Close a (socket, makefile) pair: the OS socket stays open while the file does."""
    pair[1].close()
    pair[0].close()


def closed(s) -> bool:
    try:
        return s.recv(4096) == b""
    except ConnectionResetError, ConnectionAbortedError:
        return True


def test_hmac_refuses_bad_mac():
    ran = []

    async def op(conn, req):
        ran.append(req)
        await conn.send({"ok": True})

    h, key = host({"count": op})
    try:
        s, hello = raw(h)
        with s:
            n_c = "a" * 64
            s.sendall(
                proto.line({"v": 2, "n": n_c, "mac": proto.mac(b"x" * 32, "c", hello["n"], n_c)})
            )
            assert json.loads(s.makefile("rb").readline()) == {"ok": False, "why": "auth"}
            assert closed(s)
            # the op sent on anyway must never run (Windows may reset the dead socket)
            with contextlib.suppress(OSError):
                s.sendall(proto.line({"op": "count"}))
        time.sleep(0.2)
        assert ran == []  # refused before any op
        s, f = login(h, key)  # the right key runs the same op
        with s:
            s.sendall(proto.line({"op": "count"}))
            assert json.loads(f.readline()) == {"ok": True}
        assert len(ran) == 1
        s, f = login(h, key)
        with s:
            s.sendall(proto.line({"op": "nope"}))
            assert json.loads(f.readline()) == {"ok": False, "why": "op"}
    finally:
        h.close()


def test_preauth_and_conn_limits():
    async def hold(conn, req):
        await conn.send({"ok": True})
        await conn.buf.receive(1)  # keeps its slot until the client lets go

    h, key = host({"hold": hold}, pre_max=2, conn_max=3, op_s=30)
    held = []
    try:
        pre = [raw(h) for _ in range(2)]  # two sockets past their nonce, before auth
        extra = socket.create_connection(("127.0.0.1", h.port), timeout=5)
        with extra:
            assert closed(extra)  # the third gets no nonce
        for s, _ in pre:
            s.close()
        for _ in range(3):  # three authenticated connections fill CONN_MAX
            for _ in range(100):  # the freed pre-auth slots return on the loop's own time
                try:
                    s, f = login(h, key)
                    break
                except OSError, ValueError, AssertionError:
                    time.sleep(0.05)
            else:
                pytest.fail("a slot never freed")
            s.sendall(proto.line({"op": "hold"}))
            assert json.loads(f.readline()) == {"ok": True}
            held.append((s, f))
        extra = socket.create_connection(("127.0.0.1", h.port), timeout=5)
        with extra:
            assert closed(extra)  # CONN_MAX
        shut(held.pop())
        for _ in range(100):  # one slot is free again
            try:
                shut(login(h, key))
                break
            except OSError, ValueError, AssertionError:
                time.sleep(0.05)
        else:
            pytest.fail("a closed connection's slot was never freed")
    finally:
        for pair in held:
            shut(pair)
        h.close()


def test_a_new_brain_waits_for_a_leaving_brains_lock(vault):
    """release() unlinks the brain's files before it closes the lock, so a client that sees no
    brain in that gap starts one while the lock is still held (POSIX CI: the new brain left at
    once, and the proxy spawned a second, or gave up). The new brain waits and takes over."""
    el = brain_host.Election.acquire(vault)  # the leaving brain: files gone, lock held
    t, code = run_thread(vault, idle_s=0.5)
    time.sleep(0.4)
    assert t.is_alive() and not code  # waiting, not gone
    el.release()
    assert ping(vault, 15)  # it took over
    t.join(20)
    assert not t.is_alive() and code == [0]


def test_a_new_brain_leaves_at_once_when_a_brain_runs(vault):
    t, code = run_thread(vault, idle_s=30)
    assert ping(vault, 15)
    t2, code2 = run_thread(vault)
    t2.join(1.5)  # well inside LOCK_WAIT_S: a live brain's files end the wait
    assert not t2.is_alive() and code2 == [0]
    with brain_client.connect(vault) as c:
        c.request({"op": "yield"})
    t.join(20)
    assert not t.is_alive()


def test_idle_exit(vault):
    async def echo(conn, req):
        await conn.send({"ok": True, "echo": req.get("x")})

    brain_host.register_op("echo", echo)  # what G adds the mcp op with
    try:
        t, code = run_thread(vault, idle_s=1.0)
        got = ping(vault, 15)
        assert got and got["ok"] is True
        with brain_client.connect(vault) as c:
            assert c.request({"op": "echo", "x": 7}) == {"ok": True, "echo": 7}
        t.join(20)
        assert not t.is_alive() and code == [0]  # no connection for idle_s: it left
    finally:
        brain_host.OPS.pop("echo", None)
    files = proto.paths(proto.vault_key(vault))
    assert not files.json.exists() and not files.key.exists()
    assert lock_free(vault)


# -- yield: the app takes the vault over ----------------------------------------------------


def test_yield_hands_over_to_app(procs, vault):
    daemon = start(procs, vault)
    assert pids.alive(ping(vault)["pid"])
    app = brain.Brain("tok", root=lambda: vault, vault=vault)
    try:
        assert daemon.wait(30) == 0  # it was asked to yield and left
        got = ping(vault, 10)
        assert got and got["pid"] == os.getpid()  # the app now answers for the vault
        assert not brain.brain_file().exists()  # not the old window-level file
    finally:
        app.close()
    files = proto.paths(proto.vault_key(vault))
    assert not files.json.exists() and not files.key.exists()
    assert lock_free(vault)
    app = brain.Brain("tok", root=lambda: vault, vault=vault)  # now the app holds the vault
    try:
        other = start(procs, vault)
        assert other.wait(60) == 0  # a daemon starting under an app loses the election
        assert ping(vault, 5)["pid"] == os.getpid()
        t0 = time.monotonic()
        with pytest.raises(OSError):  # a second host: the app refuses `yield`, so no 10 s wait
            brain.Brain("tok", root=lambda: vault, vault=vault)
        assert time.monotonic() - t0 < 5
    finally:
        app.close()


# -- the prime hook through the daemon, no app ----------------------------------------------


def test_hook_prime_via_daemon(procs, root, monkeypatch):
    assert not brain.brain_file().exists() and not (brain_host.proto.home() / "app.json").exists()
    start(procs, root)
    assert pids.alive(ping(root)["pid"])
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
    monkeypatch.setattr(brain_client, "SLACK_S", 30.0)
    monkeypatch.setattr(brain_client, "BUDGET_MS", 3000)  # the max: a slow CI box ran past 1.2 s
    out = brain_client.prime(
        json.dumps(
            {
                "session_id": SID,
                "hook_event_name": "UserPromptSubmit",
                "prompt": "How does a car motor work?",
            }
        )
    )
    assert isinstance(out, str) and prime_hook.HEAD in out  # served by the daemon, not cold
    other = root.parent / "elsewhere"
    other.mkdir()
    monkeypatch.setenv("KEEPFOLD_VAULT", str(other))  # another vault: refused, so cold (None)
    assert brain_client.prime("{}") is None


# -- spawn, and its Windows flags -----------------------------------------------------------


def test_spawn_to_ping_under_5s(procs, vault):
    """The bar is the test's own (no doc promises it): a cold spawn answers a ping in under 5 s.
    A loaded CI runner stalls one run (5.27 s seen on Windows; 1.5 to 2.9 s on a quiet box), so a
    slow first spawn is killed and measured once more; two slow spawns fail."""
    took = got = None
    for _ in range(2):
        start_t = time.monotonic()
        c = brain_client.connect(vault, spawn=True, wait_s=30)
        assert c is not None
        with c:
            got = c.request({"op": "ping"})
        took = time.monotonic() - start_t
        print(f"brain cold start (spawn to ping answered): {took:.2f} s")
        if took < 5:
            break
        for js in (proto.home() / "brains").glob("*.json"):  # the retry must be a cold spawn too
            with contextlib.suppress(OSError, ValueError, KeyError):
                hard_kill(json.loads(js.read_text(encoding="utf-8"))["pid"])
        time.sleep(1)
    assert got and got["ok"] is True and took < 5  # the fixture kills the spawned brain


@pytest.mark.skipif(not WINDOWS, reason="Windows creation flags")
def test_spawn_flags_windows(vault, monkeypatch):
    seen = []

    def fake(cmd, **kw):
        seen.append((cmd, kw))
        if len(seen) == 1:
            raise PermissionError(5, "access denied")  # the AI app's job forbids breakaway

    monkeypatch.setattr(subprocess, "Popen", fake)
    brain_client.spawn(vault)
    (cmd, first), (_, second) = seen
    base = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    assert cmd[1:] == ["-m", "keepfold", "brain", "--vault", str(vault)]
    assert first["creationflags"] == base | subprocess.CREATE_BREAKAWAY_FROM_JOB
    assert second["creationflags"] == base  # retried once without breakaway
    assert first["stdin"] == first["stdout"] == first["stderr"] == subprocess.DEVNULL


@pytest.mark.skipif(WINDOWS, reason="POSIX session")
def test_spawn_new_session_posix(vault, monkeypatch):
    seen = []
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: seen.append(kw))
    brain_client.spawn(vault)
    assert seen[0]["start_new_session"] is True and seen[0]["stdin"] == subprocess.DEVNULL


# -- identity -------------------------------------------------------------------------------


@pytest.mark.skipif(not WINDOWS, reason="case-insensitive paths and junctions")
def test_vault_key_same_for_case_and_junction(tmp_path):
    real = tmp_path / "RealVault"
    real.mkdir()
    link = tmp_path / "link"
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(real)], check=True, capture_output=True
    )
    other = tmp_path / "other"
    other.mkdir()
    key = brain_host.vault_key(real)
    assert brain_host.vault_key(str(real).swapcase()) == key  # another letter case
    assert brain_host.vault_key(link) == key  # a junction to it
    assert brain_host.vault_key(other) != key
    assert len(key) == 64


def test_the_app_hosts_its_vault_brain(root, monkeypatch):
    from keepfold.app import server

    monkeypatch.setattr(server, "PORT", 0)  # never the real app's port
    (root / ".keepfold").mkdir(exist_ok=True)  # a vault the app knows (server.entry)
    srv, app, _ = server.start(root, echo=lambda *_: None)
    try:
        assert ping(root, 5)["pid"] == os.getpid()  # per-vault files, not the window's brain.json
        assert not brain.brain_file().exists()
    finally:
        server.finish(srv, app)
    assert brain_client.connect(root) is None and lock_free(root)


def test_vault_key_without_inodes_uses_the_real_path(tmp_path, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    real = os.stat

    def zero(p, *args, **kw):
        st = real(p, *args, **kw)
        return os.stat_result(
            (
                st.st_mode,
                0,
                st.st_dev,
                st.st_nlink,
                st.st_uid,
                st.st_gid,
                st.st_size,
                st.st_atime,
                st.st_mtime,
                st.st_ctime,
            )
        )

    monkeypatch.setattr(os, "stat", zero)  # FAT and some network drives report inode 0
    assert brain_host.vault_key(a) != brain_host.vault_key(b)
    assert brain_host.vault_key(a) == brain_host.vault_key(a)


def test_cli_brain_command(vault, monkeypatch):
    from typer.testing import CliRunner

    from keepfold import cli

    seen = []
    monkeypatch.setattr(brain_host, "run", lambda v, **kw: seen.append(v) or 0)
    r = CliRunner().invoke(cli.app, ["brain", "--vault", str(vault)])
    assert r.exit_code == 0 and seen == [vault]


def test_the_brain_writes_fold_checkpoints_and_flushes_them_at_shutdown(vault, monkeypatch):
    """T6: the brain turns the disk tier on at start and calls `foldcache.flush` once when
    it stops; a flush that raises does not stop it from leaving cleanly."""
    from keepfold import foldcache

    calls: list[str] = []
    monkeypatch.setattr(foldcache, "persist", lambda on=True: calls.append(f"persist {on}"))
    monkeypatch.setattr(foldcache, "flush", lambda: calls.append("flush") or 0)
    t, code = run_thread(vault, idle_s=0.5)
    assert ping(vault, 15)
    t.join(20)
    assert not t.is_alive() and code == [0]
    assert calls == ["persist True", "flush", "persist False"]
    assert lock_free(vault)

    def boom():
        raise RuntimeError("disk")

    monkeypatch.setattr(foldcache, "flush", boom)
    t, code = run_thread(vault, idle_s=0.5)
    assert ping(vault, 15)
    t.join(20)
    assert not t.is_alive() and code == [0]


def test_yield_works_from_a_daemon_of_older_code(vault, monkeypatch):
    """`take_over` asks over protocol 2, which names no code id: a daemon started before an
    update (its code id differs from today's) still hands the vault over."""
    real = brain_host._code_mtime
    monkeypatch.setattr(brain_host, "_code_mtime", lambda: real() - 10_000)  # older code
    t, code = run_thread(vault, idle_s=60)
    got = ping(vault, 15)
    monkeypatch.setattr(brain_host, "_code_mtime", real)
    assert got and got["code"] != brain_host.code_id()  # started by older code
    el = brain_host.take_over(vault, wait_s=10)
    assert el is not None
    el.release()
    t.join(20)
    assert code == [0]


def test_a_held_vault_logs_one_clean_line_and_the_app_starts_without_a_brain(
    vault, monkeypatch, capsys
):
    from keepfold.app.server import lifecycle

    class App:
        wake_token, root = "tok", vault
        brain = None

    (vault / ".keepfold").mkdir()

    def held(*a, **k):
        raise brain.BrainHeld("another Keepfold brain holds this vault")

    monkeypatch.setattr(brain, "Brain", held)
    lifecycle._quietly(lifecycle._start_brain, App(), False)
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "another Keepfold brain holds this vault" in err[0]
    assert "OSError" not in err[0] and ".py:" not in err[0]  # no exception type, no code place
    assert App.brain is None
