"""`keepfold mcp` as a thin proxy: it connects to the vault's
brain (starting one if none runs), sends the preamble (cwd, CLAUDE_PROJECT_DIR, the KEEPFOLD_* names
brain_mcp.ENV_ALLOW lists, the role) and then copies MCP JSON lines between stdin/stdout and the
brain's socket. Stdlib only (keepfold.brain_client, keepfold.brain_proto, keepfold.taint and
keepfold.brain_mcp are stdlib at import): no ruamel, no SDK, so it starts in tens of milliseconds.

It runs today's in-process server (`mcp_server.main_inproc`) instead, before it has read one byte
of stdin, when any of these holds:
- KEEPFOLD_NO_BRAIN=1, KEEPFOLD_BRAIN=0, or --private (browse search stays in this process: a
  privacy rule);
- this computer joined a team and no --vault was given (the bridge path);
- the role is not owner or reader, or no vault folder is found (the in-process server says why);
- no brain answers within SPAWN_WAIT_S, or it refuses the preamble, or its version is not ours and
  cannot be replaced: a brain OLDER than this proxy is sent `yield` and a fresh one started; a
  brain NEWER than this proxy stays, and this proxy serves in-process.

Failover. Once the brain has said ok, the session survives the brain: when its stream ends (a
crash, `yield`, an upgrade drain) the proxy
1. answers every request still in flight with one JSON-RPC error ("Keepfold restarted, please
   retry"), at once, before it looks for a new brain;
2. connects to a new brain (waiting for the old one to let go, spawning one), else serves from a
   child `keepfold mcp` with KEEPFOLD_NO_BRAIN=1 on pipes (the in-process fallback, see _Child);
3. replays the client's `initialize` and `initialized` to it and swallows the replayed answer;
4. sends `notifications/tools/list_changed` if the new server's tool list differs from the one the
   client last saw;
5. drops the client's late replies to the dead brain's own requests (elicitation), which no new
   server knows.
The proxy NEVER re-sends a request by itself: a call the dead brain may have run is answered with
the error and the client decides (a keyed write is idempotent when it retries). Lines the client
writes while the failover runs wait, then go to the new server after the replay, so none is lost
or sent twice.

The proxy never logs or prints a frame; it logs exception type names and counts. Exit code: 0 when
the client ended the session, 1 when no server could be had."""

from __future__ import annotations

import contextlib
import json
import os
import queue
import re
import socket
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from keepfold import brain_client, brain_mcp, taint
from keepfold import brain_proto as proto
from keepfold.brain_proto import LazyLog
from keepfold.brain_proto import dist_version as version  # not importlib.metadata: see there

if TYPE_CHECKING:
    from keepfold.remote.label import RemoteArgs

OK_S = 60.0  # the brain's ok: the first client of a new brain waits for it to load the SDK
LINE_MAX = brain_mcp.LINE_MAX
FAIL_WAIT_S = 6.0  # a failover looks for a brain this long before it serves in-process
REPLACE_WAIT_S = 10.0  # an older brain gets this long to let go after `yield` (the app's wait)
REPLAY_S = 30.0  # the replayed initialize on the new server
MAX_DEATHS = 5  # servers lost within DEATH_WINDOW_S: stop failing over (a crash loop)
DEATH_WINDOW_S = 60.0
LINGER_S = 30.0  # with no server, how long the remote relay waits for a request to answer
CLOSE_GRACE_S = 5.0  # after the client ended, a remote server gets this long to end, then is killed
ROOTS_CHANGED = "notifications/roots/list_changed"
STALE_MAX = 1000  # remembered ids of the dead brain's requests
RESTARTED = "Keepfold restarted, please retry"
PROBE = "keepfold-proxy-tools"  # the id of the proxy's own tools/list after a replay
log = LazyLog("keepfold.mcp_proxy")


def wanted(private: bool = False) -> bool:
    """On by default. Off for --private, KEEPFOLD_NO_BRAIN=1 and KEEPFOLD_BRAIN=0;
    KEEPFOLD_BRAIN=1 is accepted and means the default."""
    return (
        os.environ.get("KEEPFOLD_BRAIN") != "0"
        and os.environ.get("KEEPFOLD_NO_BRAIN") != "1"
        and not private
    )


def _code() -> str:
    """brain_host.code_id(), without importing the host (anyio): the package version and its
    newest source file's mtime."""
    import hashlib

    m = max((p.stat().st_mtime for p in Path(__file__).parent.rglob("*.py")), default=0.0)
    return hashlib.sha256(f"{version('keepfold')}:{m}".encode()).hexdigest()[:16]


def _tail(remote: RemoteArgs | None) -> tuple:
    """`remote` as an optional last argument: nothing when there is none, so a call without a
    remote is exactly the call as before `--remote-*` existed."""
    return () if remote is None else (remote,)


def preamble(role: str, remote: RemoteArgs | None = None) -> dict:
    """The first frame a proxy sends the brain: who it is, from where, and which version.
    `remote` (`keepfold mcp --remote-*`) adds the client's folder label or its exclusion."""
    try:
        cwd = os.getcwd()
    except OSError:  # the folder was removed under the AI app
        cwd = None
    return {
        "op": "mcp",
        "cwd": cwd,
        "project": os.environ.get("CLAUDE_PROJECT_DIR"),
        "env": {k: os.environ[k] for k in brain_mcp.ENV_ALLOW if k in os.environ},
        "role": role,
        "client_pid": os.getpid(),
        "version": version("keepfold"),
        "code": _code(),
        **(
            {}
            if remote is None
            else {"remote": {"label": remote.label, "excluded": remote.excluded}}
        ),
    }


def _vault(vault: Path | None) -> Path | None:
    """The vault folder as `vault_dir` finds it (--vault, KEEPFOLD_VAULT, else config.yaml's
    `vault:` line) without loading the YAML; None when there is none (the in-process server
    reports that)."""
    if vault is None:
        try:
            m = taint.VAULT_LINE.search(taint._config_path().read_text(encoding="utf-8"))
        except OSError, ValueError:
            return None
        vault = Path(m[2]) if m else None
    return vault if vault is not None and vault.is_dir() else None


def _vkey(v: str) -> tuple[int, ...]:
    """A version's numbers, to tell older from newer. shortcut: a pre-release tag is ignored
    (0.9.1rc1 reads as 0.9.1.1), when releases carry one compare with `packaging`."""
    return tuple(int(n) for n in re.findall(r"\d+", v))


def _replace(root: Path) -> bool:
    """Ask the older brain of `root` to `yield` and wait until it has let go of its files; False
    when it refuses or does not let go in REPLACE_WAIT_S (this proxy then serves in-process)."""
    if (c := brain_client.connect(root)) is None:
        return False
    with c:
        if (c.request({"op": "yield"}) or {}).get("ok") is not True:
            return False
    files = proto.paths(proto.vault_key(root))
    end = time.monotonic() + REPLACE_WAIT_S
    while brain_client._brain(files) is not None:
        if time.monotonic() >= end:
            return False
        time.sleep(0.05)
    return True


def _connect(
    vault: Path | None,
    role: str,
    private: bool,
    remote: RemoteArgs | None = None,
    *,
    spawn: bool = True,
    again: bool = True,
):
    """(Conn, the brain's ok frame) once the brain of the vault has accepted this client, else why
    not: "off" (this case never uses a brain), "refused" (it said no, or its version is not ours
    and stays) or "down" (no brain answered, or it was draining: worth asking again)."""
    if (root := _brain_root(vault, role, private)) is None:
        return "off"
    conn = _dial(root, spawn)
    got = conn if isinstance(conn, str) else _greet(conn, role, remote)  # why not, or its ok
    if isinstance(got, str):
        return got
    ours = version("keepfold")
    if (theirs := got.get("app")) != ours:
        conn.close()
        if again and _is_older(theirs, ours) and _replace(root):
            # a newer proxy replaces an older brain, once
            return _connect(vault, role, private, remote, spawn=spawn, again=False)
        return "refused"  # a newer brain stays: this older proxy serves in-process
    if remote is not None and remote.excluded and not got.get("excluded"):
        conn.close()  # a brain that did not apply the exclusion: never serve the folder from it
        return "refused"
    conn.s.settimeout(None)
    return conn, got


def _brain_root(vault: Path | None, role: str, private: bool) -> Path | None:
    """The vault folder whose brain this session would use, None for every case that never
    uses a brain."""
    if not wanted(private) or role not in brain_mcp.ROLES:
        return None
    if vault is None and taint.joined_team():
        return None
    return _vault(vault)


def _dial(root: Path, spawn: bool):
    """A connection to the vault's brain (started when `spawn`), or why there is none: "off"
    when the brain could not start, "down" when none answers."""
    try:
        conn = (
            brain_client.connect(root, spawn=True, wait_s=brain_client.SPAWN_WAIT_S)
            if spawn
            else brain_client.connect(root)
        )
    except OSError:  # the brain could not start
        return "off"
    if conn is None:
        return "down"
    # only a latency hint
    with contextlib.suppress(OSError):
        conn.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return conn


def _greet(conn, role: str, remote: RemoteArgs | None = None):
    """The brain's ok frame after the preamble, or "down" / "refused" (the connection is then
    closed and the caller decides)."""
    got = conn.request(preamble(role, remote), OK_S)
    if got and got.get("ok") is True:
        return got
    conn.close()  # refused, silent, or draining
    return "down" if not got or got.get("why") == "draining" else "refused"


def _is_older(theirs, ours: str) -> bool:
    """Whether the brain's version `theirs` reads as a version older than `ours`."""
    return isinstance(theirs, str) and bool(_vkey(theirs)) and _vkey(theirs) < _vkey(ours)


def connect(
    vault: Path | None, role: str = "owner", private: bool = False, remote: RemoteArgs | None = None
):
    """(Conn, the brain's ok frame) once the brain of the vault has accepted this client, or
    None for every case that runs in-process (see the module doc)."""
    got = _connect(vault, role, private, remote)
    return got if isinstance(got, tuple) else None


class _Child:
    """The in-process fallback under a live session: `keepfold mcp` with KEEPFOLD_NO_BRAIN=1 as a
    child on pipes, shaped like brain_client.Conn (s.sendall, s.shutdown, s.settimeout, f.readline,
    close). Why a child: the SDK's stdio server is bound to this process's stdin and stdout, which
    the relay owns; a thread would need its own stream adapter (what the brain has) for no gain.
    The child inherits the cwd and environment, so its context is the proxy's own, and it ends on
    its stdin's EOF if this process dies. Its server speaks the same MCP lines as the brain's.

    A pipe has no read timeout, so a thread reads the child's stdout into a queue and `readline`
    waits on that queue for the time `settimeout` set: a silent child (still loading the SDK under
    load, or hung) ends the replay with a TimeoutError instead of blocking the session for ever,
    and nothing waits on the pipe itself, so a child that cannot be killed (Windows: its launcher
    dies, the real python stays) cannot hold a lock on it."""

    def __init__(self, p):
        self.p, self.f, self.s = p, self, self
        self.timeout: float | None = None
        self.q: queue.SimpleQueue[bytes] = queue.SimpleQueue()
        threading.Thread(target=self._pump, daemon=True, name="keepfold-mcp-child").start()

    def _pump(self) -> None:
        try:
            while line := self.p.stdout.readline(LINE_MAX + 1):
                self.q.put(line)
        except OSError, ValueError:
            pass
        self.q.put(b"")
        with contextlib.suppress(OSError):
            self.p.stdout.close()  # here, not in close(): this thread holds the buffer's lock

    def readline(self, n: int = -1) -> bytes:
        try:
            line = self.q.get(timeout=self.timeout)
        except queue.Empty:
            raise TimeoutError("the child server did not answer") from None
        if not line:
            self.q.put(b"")  # the end stays the end
        return line

    def sendall(self, data: bytes) -> None:
        self.p.stdin.write(data)
        self.p.stdin.flush()

    def settimeout(self, t) -> None:
        self.timeout = t

    def shutdown(self, how) -> None:
        with contextlib.suppress(OSError):
            self.p.stdin.close()  # EOF: the server ends its session cleanly

    def close(self) -> None:
        import subprocess

        with contextlib.suppress(OSError):
            self.p.stdin.close()
        try:
            self.p.wait(3)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait(3)


def _child(vault: Path | None, role: str, remote: RemoteArgs | None = None) -> _Child:
    import subprocess

    cmd = [sys.executable, "-m", "keepfold", "mcp", "--role", role]
    if vault is not None:
        cmd += ["--vault", str(vault)]
    if remote is not None:  # a failover must keep the label and the exclusion: never fail open
        cmd += remote.to_args()
    return _Child(
        subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            close_fds=True,
            env={**os.environ, "KEEPFOLD_NO_BRAIN": "1"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    )


def _next_brain(vault: Path | None, role: str, private: bool, remote: RemoteArgs | None = None):
    """The conn of a brain after the last one ended: ask a live one, wait while the old one lets
    go (its files are still there but nothing answers), spawn only when no brain's files show.
    None when FAIL_WAIT_S passes or the case is `off` or `refused`."""
    end = time.monotonic() + FAIL_WAIT_S
    files = None
    while True:
        if files is None and (root := _vault(vault)) is not None:
            files = proto.paths(proto.vault_key(root))
        live = files is not None and brain_client._brain(files) is not None
        got = _connect(vault, role, private, remote, spawn=not live)
        if isinstance(got, tuple):
            return got[0]
        if got != "down" or time.monotonic() >= end:
            return None
        time.sleep(0.1)


def reopen_for(
    vault: Path | None,
    role: str = "owner",
    private: bool = False,
    no_brain: bool = False,
    remote: RemoteArgs | None = None,
):
    """(conn, in_process) to serve a session after its server ended: a brain, else the child
    server; None when neither starts. `remote` goes to either."""
    if not no_brain and (conn := _next_brain(vault, role, private, remote)) is not None:
        return conn, False
    try:
        return _child(vault, role, *_tail(remote)), True
    except OSError as e:
        log.warning("no in-process server could start (%s)", type(e).__name__)
        return None


def _parse(line: bytes):
    """(message, the key of its id) of one JSON line; (None, None) when it is not a JSON object.
    The key tells 1 from "1"; None when there is no usable id."""
    try:
        m = json.loads(line)
    except ValueError:  # also a bad UTF-8: the server answers it, the proxy only forwards it
        return None, None
    if not isinstance(m, dict):
        return None, None
    i = m.get("id")
    return m, json.dumps(i) if type(i) in (int, str) else None


def _sig(m: dict) -> str | None:
    """A tools/list answer's tools, as one comparable string."""
    try:
        return json.dumps(m["result"]["tools"], sort_keys=True)
    except KeyError, TypeError:
        return None


class _Relay:
    """One session's two directions and what a failover needs. `lock` guards the state and the
    server `conn`: the pump's bookkeeping (client to server) and the failover (server ended) never
    overlap; the pump's send itself runs outside it (see `up`)."""

    def __init__(self, conn, stdout, reopen, *, message=None, strict=False, local=None):
        self.conn, self.out, self.reopen = conn, stdout, reopen
        # the remote relay's extras (keepfold.remote.relay); the brain path leaves them off:
        self.message = message  # () -> the text of the error for requests in flight
        self.strict = strict  # drop server lines that are not JSON, and the roots notification
        self.local = local  # (server request) -> a result to answer it here, or None
        self.dropped = 0  # server lines dropped for not being JSON
        self.text: str | None = None  # the last failover's error text (the remote relay only)
        self.errors = 0  # requests answered with an error so far
        self.gone: str | None = None  # set once no server is to be had: the error to answer with
        self.told = threading.Event()  # a request got `gone` as its answer, or the client ended
        self.lock = threading.Lock()
        self.inflight: dict[str, object] = {}  # id key -> id: client requests with no answer yet
        self.srv: set[str] = set()  # id keys of the server's requests the client has not answered
        self.stale: set[str] = set()  # the same, for servers that ended: their replies are dropped
        self.lists: set[str] = set()  # id keys of the client's tools/list requests in flight
        self.init: tuple[bytes, str] | None = None  # the client's initialize line and its id key
        self.inited: bytes | None = None  # the client's `initialized` line
        self.tools: str | None = None  # the tools the client last saw
        self.closed = threading.Event()  # the client's side ended: the server's end is not a death
        self.client_done = threading.Event()
        self.deaths: list[float] = []

    def up(self, line: bytes) -> None:
        """One client line to the server (the pump thread)."""
        m, k = _parse(line)
        if self.strict and m is not None and m.get("method") == ROOTS_CHANGED:
            return  # the client's folders are never the server's business (a path leak)
        with self.lock:
            if m is not None and not self._note_client_line(m, k, line):
                return
            if self.gone is not None and k is not None and isinstance(m.get("method"), str):
                self._answer_gone(m["id"])  # no server is left: tell the client why, once
                return
            conn = self.conn
        # sent outside the lock: a server that stops reading while it writes to us must not hold
        # down() (which needs the lock) and so the whole session. A failover that swaps `conn`
        # meanwhile has already answered this request with its error; this send then fails on
        # the closed old server, never reaching the new one.
        # ended (ValueError: the child's closed pipe): run() sees it
        with contextlib.suppress(OSError, ValueError):
            conn.s.sendall(line)

    def _note_client_line(self, m: dict, k: str | None, line: bytes) -> bool:
        """Remember what a client line changes (call with `lock` held). False for a reply to a
        request of a dead server: it is dropped."""
        method = m.get("method")
        if isinstance(method, str) and k is not None:  # a request
            self.inflight[k] = m["id"]
            if method == "initialize":
                self.init = (line, k)
            elif method == "tools/list":
                self.lists.add(k)
        elif method == "notifications/initialized":
            self.inited = line
        elif method is None and k is not None:  # the reply to a request of the server's
            if k in self.stale:  # the dead brain asked; no live server knows this id.
                self.stale.discard(k)  # Checked first: if a new request reuses the id,
                return False  # a wrong drop only times that one out; a wrong send would answer
                # the new question with the old dialog's yes
            self.srv.discard(k)
        return True

    def down(self, line: bytes) -> None:
        """One server line to the client (the main thread)."""
        if self.strict:
            line = line[:-2] + b"\n" if line.endswith(b"\r\n") else line
        m, k = _parse(line)
        if self.strict and m is None:
            self._drop()  # text a shell start-up file printed: never MCP, never the client's
            return
        if self._answered_here(m, k):
            return  # a request only this side answers never reaches the client
        if m is not None and k is not None:
            with self.lock:
                if isinstance(m.get("method"), str):
                    self.srv.add(k)
                else:
                    self.inflight.pop(k, None)
                    if k in self.lists:
                        self.lists.discard(k)
                        self.tools = _sig(m) or self.tools
        self.out.write(line)
        self.out.flush()

    def _answered_here(self, m: dict | None, k: str | None) -> bool:
        """Whether `m` is a server request that `local` answered: the answer goes back to the
        server."""
        if self.local is None or m is None or k is None or not isinstance(m.get("method"), str):
            return False
        if (got := self.local(m)) is None:
            return False
        reply = proto.line({"jsonrpc": "2.0", "id": m["id"], "result": got})
        with contextlib.suppress(OSError, ValueError):  # a dead server: run() sees it
            self.conn.s.sendall(reply)
        return True

    def _drop(self) -> None:
        """Count a server line dropped for not being JSON; say so on stderr the first time."""
        self.dropped += 1
        if self.dropped == 1:
            print(
                "keepfold: dropped text from the server that is not MCP (a shell start-up file "
                "prints it?); see docs/REMOTE.md",
                file=sys.stderr,
            )

    def run(self) -> int:
        """0 once the client's stdin ended and the server closed after it; 1 when the server
        ended first and no other could be had, or a line was over LINE_MAX."""
        while True:
            line = self._read_server_line()
            if len(line) > LINE_MAX:
                return 1
            if line.endswith(b"\n"):
                if not self._forward(line):
                    return self._exit_code()
                continue
            # the stream ended; a half line is dropped, never forwarded
            if self.closed.is_set():
                return self._exit_code()
            if self.reopen is None or not self.failover():
                self._linger()
                return 1

    def _read_server_line(self) -> bytes:
        """The server's next line (b"" when its stream ended or failed)."""
        try:
            return self.conn.f.readline(LINE_MAX + 1)
        except OSError, ValueError:
            return b""

    def _forward(self, line: bytes) -> bool:
        """`line` to the client; False when the client's stdout is gone."""
        try:
            self.down(line)
        except OSError, ValueError:
            return False
        return True

    def _exit_code(self) -> int:
        """0 when the client ended the session, else 1."""
        return 0 if self.client_done.is_set() else 1

    def _error(self, key_id, text: str = RESTARTED) -> None:
        self.errors += 1
        self.out.write(
            proto.line({"jsonrpc": "2.0", "id": key_id, "error": {"code": -32603, "message": text}})
        )
        self.out.flush()

    def _answer_gone(self, key_id) -> None:
        """Answer a request with the reason no server is left (call with `lock` held)."""
        with contextlib.suppress(OSError, ValueError):  # the client is gone too: nothing to tell
            self._error(key_id, self.gone)
        self.told.set()

    def _linger(self) -> None:
        """The session ends with no server. When the client was never given an error (the server
        died before its first request: a refused ssh), wait up to LINGER_S for its next request
        and answer it with the reason, so the AI app shows that, not a bare "disconnected". Only
        the remote relay (`message`) lingers."""
        if self.text is None or self.errors or self.closed.is_set():
            return
        with self.lock:
            self.gone = self.text
            for i in list(self.inflight.values()):  # asked since the failover ended
                self._answer_gone(i)
        self.told.wait(LINGER_S)

    def failover(self) -> bool:
        """Answer what was in flight, get a new server, replay the handshake. False when the
        server cannot be replaced (the caller ends the session)."""
        now = time.monotonic()
        self.deaths = [t for t in self.deaths if now - t < DEATH_WINDOW_S] + [now]
        giving_up = len(self.deaths) > MAX_DEATHS
        if giving_up:
            log.warning("%d servers ended within %ds: giving up", len(self.deaths), DEATH_WINDOW_S)
            if self.message is None:  # the brain path ends at once, as it always has
                return False
        text = self.message() if self.message else RESTARTED  # once per failover
        with self.lock:
            log.warning("server ended: %d requests answered with an error", len(self.inflight))
            try:
                for i in self.inflight.values():
                    self._error(i, text)
            except OSError, ValueError:
                return False
            self.text = text if self.message else None
            self._forget_dead_server()
            return not giving_up and self._switch_server()

    def _forget_dead_server(self) -> None:
        """Drop what only the ended server knew (call with `lock` held)."""
        if self.init is not None and self.init[1] in self.inflight:
            self.init = self.inited = None  # its answer never came: the client starts over
        self.inflight.clear()
        self.lists.clear()
        self.stale = (self.stale | self.srv) if len(self.stale) < STALE_MAX else set(self.srv)
        self.srv.clear()
        self.conn.close()

    def _switch_server(self) -> bool:
        """Replay the handshake on a brain, else on the child server; False when neither takes it
        (call with `lock` held)."""
        for no_brain in (False, True):
            got = self.reopen(no_brain)
            if got is None:
                return False
            conn, in_process = got
            if self._replay(conn):
                self.conn = conn
                log.warning(
                    "session continues on %s", "a child server" if in_process else "a brain"
                )
                return True
            conn.close()
            if in_process:
                return False
        return False

    def _await(self, conn, key: str, end: float):
        """The server's answer to request `key`, other lines dropped; None when the stream ends,
        a TimeoutError when `end` passes (a socket's timeout is per read: lines that never answer
        `key` must not keep it for ever)."""
        while line := conn.f.readline(LINE_MAX + 1):
            if time.monotonic() > end:
                raise TimeoutError("no answer in time")
            if len(line) > LINE_MAX or not line.endswith(b"\n"):
                return None
            m, k = _parse(line)
            if m is not None and k == key and not isinstance(m.get("method"), str):
                return m
        return None

    def _replay(self, conn) -> bool:
        """The client's handshake on the new server; its answers are swallowed. Tells the client
        when the tool list differs."""
        try:
            conn.s.settimeout(REPLAY_S)
            end = time.monotonic() + REPLAY_S
            if self.init is not None:
                line, key = self.init
                conn.s.sendall(line)
                if (m := self._await(conn, key, end)) is None or "error" in m:
                    return False
                if self.inited is not None:
                    conn.s.sendall(self.inited)
                if self.tools is not None:
                    conn.s.sendall(
                        proto.line({"jsonrpc": "2.0", "id": PROBE, "method": "tools/list"})
                    )
                    got = self._await(conn, json.dumps(PROBE), end)
                    if got is not None and (sig := _sig(got)) is not None and sig != self.tools:
                        self.tools = sig
                        self.out.write(
                            proto.line(
                                {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
                            )
                        )
                        self.out.flush()
            conn.s.settimeout(None)
            return True
        except (OSError, ValueError) as e:  # TimeoutError is an OSError: a silent server
            log.warning("the replay on the new server failed (%s)", type(e).__name__)
            return False


def relay(conn, stdin, stdout, reopen=None, *, message=None, strict=False, local=None) -> int:
    """Copy MCP lines: `stdin` to the server on a thread, the server's to `stdout` here. 0 once
    the client's stdin ended and the server closed after it; 1 when the server's stream ended
    first (and `reopen(no_brain)` gave no other: None keeps the pre-failover rule that it ends the
    session), or a line was over LINE_MAX. The rest is for the remote relay (keepfold.remote.relay)
    and defaults to the brain's behaviour: `message()` is the text of the error that requests in
    flight get when the server ends; `strict` drops server lines that are not JSON and the client's
    roots notification, and kills a server that has not ended CLOSE_GRACE_S after the client did;
    `local(request)` answers a server's request here (a result dict) or returns None."""
    r = _Relay(conn, stdout, reopen, message=message, strict=strict, local=local)

    def pump() -> None:
        try:
            while line := stdin.readline(LINE_MAX + 1):
                if len(line) > LINE_MAX:  # never forward half a line
                    return
                r.up(line)
            r.client_done.set()
        except OSError, ValueError:
            pass
        finally:
            r.closed.set()
            r.told.set()  # a relay lingering for a request to answer stops waiting
            with r.lock:
                server = r.conn
                with contextlib.suppress(OSError):
                    server.s.shutdown(socket.SHUT_WR)  # the server's EOF: its session ends cleanly
            if strict:  # a hung link must not keep this process: ssh gets a grace, then dies
                timer = threading.Timer(CLOSE_GRACE_S, server.close)
                timer.daemon = True
                timer.start()

    threading.Thread(target=pump, daemon=True, name="keepfold-mcp-pump").start()
    try:
        return r.run()
    finally:
        r.conn.close()


def main(
    vault: Path | None,
    role: str = "owner",
    private: bool = False,
    remote: RemoteArgs | None = None,
    *,
    hard: bool = True,
) -> int:
    """`keepfold mcp` through the brain, else in-process. `remote`: `--remote-*`, the label (or
    exclusion) of a client on another computer, sent in the preamble and kept on every failover.
    `hard`: after a relay, leave with os._exit (stdout flushed): the pump thread may still sit
    in a blocking stdin read, which can hang an ordinary exit on Windows. Tests pass False."""
    tail = _tail(remote)
    got = connect(vault, role, private, *tail)
    if got is None:
        from keepfold import mcp_server

        mcp_server.main_inproc(vault, role, private, *tail)
        return 0
    conn, ok = got
    if folder := ok.get("excluded"):
        print(f"keepfold: {folder} is excluded; refusing every tool.", file=sys.stderr)
    code = relay(
        conn,
        sys.stdin.buffer,
        sys.stdout.buffer,
        lambda no_brain: reopen_for(vault, role, private, no_brain, *tail),
    )
    conn.close()
    if hard:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)
    return code
