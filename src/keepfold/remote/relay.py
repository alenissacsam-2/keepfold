"""`keepfold remote mcp`: what an AI app starts on a computer that joined a server. It opens an ssh
stream to the server's `keepfold mcp --remote-*` and relays MCP lines both ways, through
`mcp_proxy.relay` (the brain proxy's relay, with three switches on). It does not exec ssh: on
Windows there is no exec, and a relay can tell the app why the server went away.

What it adds over a bare pipe:
- when ssh ends, every request in flight is answered with one JSON-RPC error that says why (the
  ssh failure's class, see transport.classify), then ssh is started again and the client's
  `initialize` is replayed (mcp_proxy's failover). A failure a retry cannot fix (host key, key
  refused, keepfold missing, guard, protocol) ends the session after that answer, and a server
  that never came up answers the client's first request, whenever it comes;
- text on the server's stdout that is not JSON (a shell start-up file's banner) is dropped;
- the server's `roots/list` is answered here with no roots, so the client's paths never leave;
- the folder label (or its exclusion) goes to the server as `--remote-*` flags, never a path.

stdout carries only protocol lines. Everything for a person goes to stderr (the AI app logs it)."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time

from keepfold import brain_proto as proto
from keepfold import mcp_proxy, taint
from keepfold.remote import config, label, transport
from keepfold.remote.label import RemoteArgs

ANSWER_WAIT_S = 30.0  # answer_error waits this long for the client's first request
EXIT_WAIT_S = 2.0  # a dead stream's ssh gets this long to show its exit code
DRAIN_WAIT_S = 1.0  # ... and its stderr this long to be read, so the error names the cause
MESSAGE_MAX = 500
HINT = " Run `keepfold remote test` for details."
# a retry cannot fix these: the session ends after the in-flight answer instead of reconnecting
PERMANENT = frozenset({"host_key", "auth", "not_found", "guard", "protocol"})
NOT_JOINED = (
    "this computer has not joined a server (there is no ~/.keepfold/remote.json); run "
    "`keepfold remote join [USER@]HOST` first."
)
TEAM_CLASH = (
    "this computer joined both a team and a server, which would split its memory in two; leave "
    "one of them (`keepfold business leave` or `keepfold remote leave`)."
)


def local_answers(request: dict) -> dict | None:
    """The result for a server request this side answers itself, else None (it goes to the
    client). `roots/list`: no roots, because the client's folders are paths that stay here."""
    return {"roots": []} if request.get("method") == "roots/list" else None


def answer_error(stdin, stdout, text: str) -> int:
    """Tell the client why there is no server: read lines until its first JSON-RPC request with an
    id (at most ANSWER_WAIT_S in all), answer it with one error and return 1. The text goes to
    stderr too. An AI app shows the error of its `initialize`; a bare exit shows only
    "disconnected"."""
    print(f"keepfold: {text}", file=sys.stderr)
    done = threading.Event()

    def read() -> None:
        try:
            while line := stdin.readline(mcp_proxy.LINE_MAX + 1):
                if len(line) > mcp_proxy.LINE_MAX:
                    return
                m, key = mcp_proxy._parse(line)
                if m is not None and key is not None and isinstance(m.get("method"), str):
                    reply = {"code": -32603, "message": text[:MESSAGE_MAX]}
                    stdout.write(proto.line({"jsonrpc": "2.0", "id": m["id"], "error": reply}))
                    stdout.flush()
                    return
        except OSError, ValueError:
            pass
        finally:
            done.set()

    threading.Thread(target=read, daemon=True, name="keepfold-remote-answer").start()
    done.wait(ANSWER_WAIT_S)  # a client that sends nothing must not keep this process
    return 1


class _Link:
    """The ssh stream to the server and what is known about its last end: `reopen` and `message`
    are the relay's two hooks. `message` runs first on every failover, so `reopen` reads the
    class it found."""

    def __init__(self, cfg: config.Remote, cmd: list[str]):
        self.cfg, self.cmd = cfg, cmd
        self.stream = None
        self.cls = "ok"  # the class of the last end (transport.classify)
        self.text: str | None = None  # the error text of the last end, until a reconnect works

    def open(self):
        """A new stream (OSError when ssh cannot start, ValueError for a bad token)."""
        self.stream = transport.open_stream(self.cfg, self.cmd)
        return self.stream

    def reopen(self, no_brain: bool):
        """(a new stream, False) for the relay's failover, or None: the relay has no in-process
        fallback (no_brain), the last end was permanent, or ssh cannot start."""
        if no_brain or self.cls in PERMANENT:
            return None
        try:
            conn = self.open()
        except OSError, ValueError:
            return None
        self.text = None
        return conn, False

    def message(self) -> str:
        """The text for requests in flight, from how the last ssh ended."""
        if (stream := self.stream) is None:  # no ssh was started: nothing ended
            self.cls = transport.classify(transport.NOT_STARTED, [])
            self.text = f"Keepfold server unreachable: ssh did not start.{HINT}"[:MESSAGE_MAX]
            return self.text
        try:
            code = stream.p.wait(EXIT_WAIT_S)
        except subprocess.TimeoutExpired:  # stdout closed but ssh lives on: it is killed next
            code = -1
        end = time.monotonic() + DRAIN_WAIT_S
        while not stream.p.stderr.closed and time.monotonic() < end:
            time.sleep(0.01)  # the drain thread has the last stderr lines when it closes the pipe
        tail = list(getattr(stream, "stderr_tail", ()))  # an SshStream, typed as its _Child base
        self.cls = transport.classify(code, tail)
        why = (
            "the server ended the connection."
            if self.cls == "ok"
            else transport.message(self.cls, self.cfg, code=code, tail=tail)
        )
        self.text = f"Keepfold server unreachable: {why}{HINT}"[:MESSAGE_MAX]
        return self.text


def _remote_command(cfg: config.Remote) -> list[str]:
    """What runs on the server: its keepfold, the vault if remote.json names one, and the
    `--remote-*` flags for this folder. The label is made from the folder name and a salted key
    (never a path); an excluded folder sends the exclusion and no label."""
    try:
        dirs = taint.session_dirs()
    except OSError:  # the folder was removed under the AI app
        dirs = (None, os.environ.get("CLAUDE_PROJECT_DIR"))
    remote = (
        RemoteArgs(excluded=True)
        if taint.excluded(*dirs)
        else RemoteArgs(label=label.make(cfg, dirs))
    )
    return [
        cfg.keepfold_path,
        "mcp",
        *(["--vault", cfg.vault] if cfg.vault else []),
        *remote.to_args(),
    ]


def _serve(stdin, stdout) -> int:
    try:
        cfg = config.load()
    except config.RemoteConfigError as e:
        return answer_error(stdin, stdout, f"remote.json cannot be used: {e.reason.rstrip('.')}.")
    if cfg is None:
        return answer_error(stdin, stdout, NOT_JOINED)
    if taint.joined_team():
        return answer_error(stdin, stdout, TEAM_CLASH)
    link = _Link(cfg, _remote_command(cfg))
    try:
        conn = link.open()
    except (OSError, ValueError) as e:
        text = f"Keepfold server unreachable: ssh could not start ({type(e).__name__}).{HINT}"
        return answer_error(stdin, stdout, text)
    code = mcp_proxy.relay(
        conn, stdin, stdout, link.reopen, message=link.message, strict=True, local=local_answers
    )
    if code and link.text:
        print(f"keepfold: {link.text}", file=sys.stderr)
    return code


def main(stdin, stdout, *, hard: bool = True) -> int:
    """Relay `stdin` and `stdout` (binary streams) to the joined server. Exit code: 0 when the
    client ended the session, 1 when the server could not be had. `hard`: leave with os._exit,
    as mcp_proxy.main does (the pump thread may sit in a blocking stdin read, which can hang an
    ordinary exit on Windows). Tests pass False."""
    code = _serve(stdin, stdout)
    if hard:
        stdout.flush()
        sys.stderr.flush()
        os._exit(code)
    return code
