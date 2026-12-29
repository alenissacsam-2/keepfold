"""How this computer talks to the server: ssh, and nothing else knows ssh's details. Every ssh
option is built in `SshTransport.argv`; the rest of the package calls `run` (one command, bytes in,
bytes out, a wall clock), `open_stream` (a live MCP stream) and `tunnel` (a port forward). A second
transport (https) would add a class and change no caller. Stdlib only at import (`open_stream`
imports `mcp_proxy` for its stream base class).

Rules it keeps:
- argv is a list and never a shell string. `--` comes right before the host.
- ssh joins the remote tokens with spaces and the server's login shell splits them, so each token
  is allow-listed (no shell metacharacter) and `argv` raises ValueError on a breach. They are not
  quoted, because quoting would stop the server expanding the leading `~` of ~/.local/bin/keepfold.
- an unknown or changed host key stops the connection (StrictHostKeyChecking=yes, BatchMode=yes:
  no prompt, no silent trust on first use), and no agent, X11 or port forwarding is allowed except
  the one `tunnel` asks for.
- ssh's stderr is shown and kept as class names only: no payload, no label and no salt is logged."""

from __future__ import annotations

import collections
import contextlib
import functools
import os
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from keepfold import _proc
from keepfold.remote import HOOK_CAP_S, config, state_dir
from keepfold.remote.config import Remote

if TYPE_CHECKING:
    from keepfold.mcp_proxy import _Child

TOKEN_RE = re.compile(r"[A-Za-z0-9._~/:,=+-]+")
# the only remote tokens that may start with "-": Keepfold's own flags
FIXED_FLAGS = frozenset(
    {"--vault", "--client", "--json", "--no-open", "--port", "--exit-with-stdin"}
    | {"--remote-protocol", "--remote-label", "--remote-excluded"}
)
CONNECT_MAX_S = 10  # ConnectTimeout for streams and probes; a shorter cap (a hook's) lowers it
ALIVE_S, ALIVE_MAX = 15, 3  # a dead link ends ssh within about 45 s, so the relay can fail over
CONTROL_PERSIST_S = 120
TAIL_LINES, LINE_CUT = 20, 300  # what is kept of ssh's stderr
TIMED_OUT = -1000  # RunResult.code: our wall clock expired and ssh was killed
NOT_STARTED = -1001  # RunResult.code: ssh itself could not be started
TOO_BIG = -1002  # RunResult.code: stdout passed RUN_OUT_CAP and ssh was ended
RUN_OUT_CAP = 1 << 20  # most stdout bytes `run` keeps (version and status JSON are far smaller)
TUNNEL_PORTS = range(1024, 65536)

# class -> text for a person. Placeholders: {line} (last stderr line), {code}, {path}
# (keepfold_path), {n} (seconds), {hand} (the ssh command to run once by hand).
MESSAGES = {
    "host_key": "the server's host key is unknown or changed. If you just set the server up, run "
    "`{hand}` once in a terminal and check the fingerprint; if it changed and you did not "
    "reinstall the server, do not connect.",
    "auth": "the server refused this computer's ssh key. Load it into ssh-agent (`ssh-add`); on "
    "Windows start the OpenSSH Authentication Agent service first.",
    "network": "cannot reach the server: {line}",
    "not_found": "keepfold was not found on the server at {path}; install it there (`uv tool "
    "install keepfold`) or fix the path with `keepfold remote join --keepfold-path`.",
    "guard": "{line}",
    "protocol": "this computer's and the server's Keepfold do not speak the same remote "
    "protocol; update the older one (`uv tool upgrade keepfold`).",
    "noise": "the server's shell prints text for non-interactive logins, which breaks MCP; make "
    "your shell start-up files quiet when not interactive (docs/REMOTE.md).",
    "timeout": "the server did not answer in {n} s.",
    "too_big": "the server sent far more text than a reply should hold; it was cut off.",
    "other": "ssh failed (exit {code}): {line}",
}
# class -> lower-case stderr phrases, checked in this order (the first class that matches wins)
_SIGNALS = (
    ("guard", ("refusing to start over ssh",)),
    ("host_key", ("host key verification failed", "remote host identification has changed")),
    ("auth", ("permission denied",)),
    (
        "network",
        (
            "could not resolve hostname",
            "connection refused",
            "connection timed out",
            "no route to host",
            "network is unreachable",
            "operation timed out",
            "connection closed by",
            "broken pipe",
        ),
    ),
)
_OURS = {TIMED_OUT: "timeout", TOO_BIG: "too_big"}  # our own codes, not ssh's
_NOT_FOUND = ("command not found", "no such file")


class RunResult(NamedTuple):
    """One finished `run`: ssh's exit code (TIMED_OUT or NOT_STARTED when there was none), the
    server's stdout bytes, and the last lines of ssh's stderr."""

    code: int
    stdout: bytes
    stderr_tail: list[str]


def ssh_cmd(cfg: Remote) -> list[str]:
    """The ssh executable and nothing else. Tests replace this to run a fake ssh; production
    never reads a test switch from the environment."""
    return [cfg.ssh_path]


def find_ssh(explicit: str | None = None) -> str | None:
    """The ssh to record at join: `explicit` when given and usable (no fallback: a wrong --ssh is
    an error, not a different ssh), else on Windows the built-in OpenSSH (it talks to the Windows
    agent service), else the first `ssh` on PATH. Never a .cmd or .bat. None when none is found."""
    if explicit is not None:
        return explicit if config.ssh_path_problem(explicit) is None else None
    candidates = []
    if config.is_windows() and (root := os.environ.get("SystemRoot")):
        # a 32-bit Python is redirected away from System32
        system = "Sysnative" if sys.maxsize <= 2**32 else "System32"
        candidates.append(str(Path(root, system, "OpenSSH", "ssh.exe")))
    if on_path := shutil.which("ssh"):
        candidates.append(on_path)
    return next((c for c in candidates if config.ssh_path_problem(c) is None), None)


class SshTransport:
    """The ssh argv for one server. All option choices live in `argv`."""

    def __init__(self, cfg: Remote):
        self.cfg = cfg

    def argv(
        self,
        tokens: Sequence[str],
        *,
        connect_timeout: int = CONNECT_MAX_S,
        forward: tuple[int, int] | None = None,
        control_op: str | None = None,
    ) -> list[str]:
        """`ssh <options> -- host <tokens>`. `forward` is (local port, remote port) for `tunnel`,
        the one case that does not clear forwardings; `control_op` ("exit") talks to the shared
        connection instead of running tokens. ValueError for a token that is not allow-listed
        or a port outside 1024..65535: a bug in the caller, never user input."""
        cfg = self.cfg
        _check_tokens(tokens)
        opts = [
            "-T",  # no pty: no CRLF, no echo
            "-o", "BatchMode=yes",  # never prompt: an AI app has no TTY
            "-o", "StrictHostKeyChecking=yes",  # beats a lax ~/.ssh/config
            "-o", f"ConnectTimeout={connect_timeout}",
            "-o", f"ServerAliveInterval={ALIVE_S}",
            "-o", f"ServerAliveCountMax={ALIVE_MAX}",
            "-o", "ForwardAgent=no",  # a compromised server must not use the agent
            "-o", "ForwardX11=no",
            "-o", "PermitLocalCommand=no",
            "-o", "LogLevel=ERROR",  # no banners, no "Permanently added" noise
        ]  # fmt: skip
        if forward is None:
            opts += ["-o", "ClearAllForwardings=yes"]
        else:
            opts += ["-o", "ExitOnForwardFailure=yes", "-L", _forward(forward)]
        if cfg.multiplex:
            control = f"{state_dir()}/cm-%C"
            opts += ["-o", "ControlMaster=auto", "-o", f"ControlPath={control}"]
            opts += ["-o", f"ControlPersist={CONTROL_PERSIST_S}"]
        if control_op:
            opts += ["-O", control_op]
        if cfg.port:
            opts += ["-p", str(cfg.port)]
        if cfg.user:
            opts += ["-l", cfg.user]
        return [*ssh_cmd(cfg), *opts, "--", cfg.host, *tokens]


def _check_tokens(tokens: Sequence[str]) -> None:
    for token in tokens:
        if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
            raise ValueError("a remote token has a character the server's shell could read")
        if token.startswith("-") and token not in FIXED_FLAGS:
            raise ValueError(f"a remote token looks like an option: {token[:20]!r}")


def _forward(ports: tuple[int, int]) -> str:
    local, remote = ports
    for port in ports:
        if isinstance(port, bool) or port not in TUNNEL_PORTS:
            raise ValueError("a tunnel port must be a whole number from 1024 to 65535")
    return f"127.0.0.1:{local}:127.0.0.1:{remote}"


def _tail(raw: bytes | str) -> list[str]:
    """The last TAIL_LINES lines of `raw`, each cleaned like `_clean`."""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    return [_clean(line) for line in text.splitlines()[-TAIL_LINES:]]


def _clean(line: str) -> str:
    """One stderr line safe to show: control characters other than tab removed, cut to LINE_CUT."""
    return "".join(c for c in line if c == "\t" or c.isprintable())[:LINE_CUT].strip()


def _ensure_state(cfg: Remote) -> None:
    if cfg.multiplex:  # ssh will not create the folder its control socket lives in
        state_dir(create=True)


def run(cfg: Remote, tokens: Sequence[str], stdin_bytes: bytes | None, cap_s: float) -> RunResult:
    """Run `tokens` on the server and wait at most `cap_s` seconds in all. `stdin_bytes` is fed
    to the command (stdin is a pipe, on purpose: it carries a hook's payload so it never sits in
    argv); None gives it DEVNULL. On the cap ssh is killed and the code is TIMED_OUT. Never
    raises for a failed or missing ssh (NOT_STARTED); ValueError only for a bad token."""
    connect = max(1, min(CONNECT_MAX_S, int(cap_s)))  # a hook's 3 s cap gives ConnectTimeout=3
    argv = SshTransport(cfg).argv(tokens, connect_timeout=connect)
    _ensure_state(cfg)
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL if stdin_bytes is None else subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            close_fds=True,
            creationflags=_proc.NO_WINDOW,
        )
    except OSError as e:
        return RunResult(NOT_STARTED, b"", [_clean(f"could not start ssh: {type(e).__name__}")])
    out, err, over = bytearray(), bytearray(), threading.Event()
    threads = [
        threading.Thread(target=_drain, args=(proc.stdout, out, over, proc), daemon=True),
        threading.Thread(target=_drain, args=(proc.stderr, err, None, proc), daemon=True),
    ]
    if stdin_bytes is not None:
        threads.append(threading.Thread(target=_feed, args=(proc.stdin, stdin_bytes), daemon=True))
    for t in threads:
        t.start()
    try:
        proc.wait(cap_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(1)
        return RunResult(TIMED_OUT, b"", [])
    for t in threads:
        t.join(1)  # the pipes are at EOF once ssh is gone
    if over.is_set():
        return RunResult(TOO_BIG, b"", _tail(bytes(err)))
    return RunResult(proc.returncode, bytes(out), _tail(bytes(err)))


def _drain(pipe, sink: bytearray, over: threading.Event | None, proc) -> None:
    """Read `pipe` to its end. stdout (`over` given) keeps at most RUN_OUT_CAP bytes and, past
    that, ends ssh; stderr keeps only its last RUN_OUT_CAP bytes."""
    with contextlib.suppress(OSError, ValueError):
        while (chunk := pipe.read1(65536)) and not (over and over.is_set()):
            sink += chunk
            if over is None:
                del sink[:-RUN_OUT_CAP]
            elif len(sink) > RUN_OUT_CAP:
                over.set()
                proc.kill()


def _feed(pipe, data: bytes) -> None:
    with contextlib.suppress(OSError, ValueError), pipe:
        pipe.write(data)


@functools.cache
def _stream_class():
    """SshStream, defined on first use: its base class is in mcp_proxy, which this module must
    not import at start-up."""
    from keepfold.mcp_proxy import _Child

    class SshStream(_Child):
        """An ssh process shaped like the brain's connection (readline, sendall, settimeout,
        shutdown, close), so mcp_proxy's relay drives it unchanged. stdin is a pipe on purpose:
        it carries the MCP stream. A thread keeps ssh's last stderr lines in `stderr_tail`
        and shows them on our stderr prefixed `ssh: `; nothing is written to a file. Closing
        ends our ssh only: a shared connection stays up for the next one (ControlPersist)."""

        def __init__(self, proc):
            super().__init__(proc)
            self.stderr_tail: collections.deque[str] = collections.deque(maxlen=TAIL_LINES)
            threading.Thread(target=self._drain, daemon=True, name="keepfold-ssh-stderr").start()

        def _drain(self) -> None:
            try:
                for raw in iter(lambda: self.p.stderr.readline(LINE_CUT * 4), b""):
                    line = _clean(raw.decode("utf-8", errors="replace"))
                    self.stderr_tail.append(line)
                    with contextlib.suppress(OSError, ValueError):
                        print(f"ssh: {line}", file=sys.stderr, flush=True)
            except OSError, ValueError:
                pass  # the pipe closed under us: the process is gone, there is nothing to drain
            with contextlib.suppress(OSError):
                self.p.stderr.close()

    return SshStream


def __getattr__(name: str):  # `transport.SshStream` for isinstance checks, built on first use
    if name == "SshStream":
        return _stream_class()
    raise AttributeError(name)


def open_stream(cfg: Remote, tokens: Sequence[str]) -> _Child:
    """Start `tokens` on the server and return its stream (an SshStream). stdin and stdout are
    the MCP stream; OSError if ssh cannot start."""
    argv = SshTransport(cfg).argv(tokens)
    _ensure_state(cfg)
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        close_fds=True,
        creationflags=_proc.NO_WINDOW,
    )
    return _stream_class()(proc)


def tunnel(
    cfg: Remote, local_port: int, remote_port: int, tokens: Sequence[str]
) -> subprocess.Popen:
    """Run `tokens` on the server and forward 127.0.0.1:local_port to its 127.0.0.1:remote_port
    for as long as the process lives (`remote app`). stdin is a pipe nothing is written to: the
    server's command sees EOF when ssh ends (`--exit-with-stdin`); read stdout and stderr from
    the returned process. ssh exits when the forward cannot be made."""
    argv = SshTransport(cfg).argv(tokens, forward=(local_port, remote_port))
    _ensure_state(cfg)
    return subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        close_fds=True,
        creationflags=_proc.NO_WINDOW,
    )


def close_master(cfg: Remote) -> None:
    """End the shared connection (`ssh -O exit`) when this computer uses one, within 5 s. Errors
    are ignored: with no master running there is nothing to end."""
    if not cfg.multiplex or config.is_windows():
        return
    argv = SshTransport(cfg).argv([], connect_timeout=5, control_op="exit")
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            close_fds=True,
            creationflags=_proc.NO_WINDOW,
        )


def classify(
    returncode: int, stderr_tail: Iterable[str] | str, stdout_head: bytes | str = b""
) -> str:
    """Which MESSAGES class a finished ssh belongs to, from its exit code, the tail of its
    stderr (matched case-insensitively, first matching class wins) and, for join's probes only,
    the start of its stdout (text before the JSON is `noise`). "ok" for a clean exit 0."""
    if returncode in _OURS:
        return _OURS[returncode]
    lines = [stderr_tail] if isinstance(stderr_tail, str) else list(stderr_tail)
    text = "\n".join(lines).lower()
    for name, phrases in _SIGNALS:
        if any(p in text for p in phrases):
            return name
    if returncode == 3 and "remote protocol" in text:
        return "protocol"
    if returncode == 127 or any(p in text for p in _NOT_FOUND):
        return "not_found"
    if returncode == 0:
        return "noise" if _is_noise(stdout_head) else "ok"
    return "other"


def _is_noise(head: bytes | str) -> bool:
    text = head.decode("utf-8", errors="replace") if isinstance(head, bytes) else head
    return bool(text.strip()) and not text.lstrip().startswith("{")


def message(
    cls: str,
    cfg: Remote | None = None,
    *,
    code: int | None = None,
    tail: Sequence[str] = (),
    seconds: float = HOOK_CAP_S,
) -> str:
    """The text for a person for class `cls`: MESSAGES filled in from `cfg`, the exit `code`,
    the stderr `tail` (the line that gave the class, else its last) and the wall clock `seconds`."""
    phrases = dict(_SIGNALS).get(cls, ())
    line = next((t for t in reversed(tail) if any(p in t.lower() for p in phrases)), None)
    line = line or (tail[-1] if tail else "no details")
    port = ["-p", str(cfg.port)] if cfg and cfg.port else []
    return MESSAGES[cls].format(
        line=line,
        code="none" if code is None or code < 0 else code,
        path=cfg.keepfold_path if cfg else "its usual path",
        n=f"{seconds:g}",
        hand=" ".join(["ssh", *port, _target(cfg)]),
    )


def _target(cfg: Remote | None) -> str:
    if cfg is None:
        return "[user@]host"
    return f"{cfg.user}@{cfg.host}" if cfg.user else cfg.host
