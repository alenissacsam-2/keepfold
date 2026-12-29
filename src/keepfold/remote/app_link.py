"""`keepfold remote app`: the server's Keepfold app on this computer, through an ssh tunnel.

The server runs `keepfold app --no-open --port N` and prints its link; ssh forwards this
computer's 127.0.0.1:N to the server's 127.0.0.1:N (the same number on both ends, because the
app checks the Host header), and the link is opened here with its `?t=` key unchanged. The
forward binds 127.0.0.1 only. The link is never logged. The server's app gets
`--exit-with-stdin` and stops when the ssh session ends (its stdin closes); its 30-minute idle
rule is the fallback."""

from __future__ import annotations

import contextlib
import queue
import re
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from urllib.parse import urlsplit

from keepfold.remote import transport
from keepfold.remote.config import Remote

LINK_WAIT_S = 60  # how long the server may take to print its link
TRIES = 3  # attempts when the port is busy and the owner did not pick one
LINK = re.compile(r"^Keepfold app: (\S+)$")
BUSY = ("address already in use", "cannot listen to port", "is in use")


class AppError(Exception):
    """Something the owner can read: the app was not opened, or could not be reached."""


class _Busy(Exception):
    """The port was taken (here or on the server); another one may work."""


def free_port() -> int:
    """A free local port: binds 127.0.0.1:0, reads the number, closes the socket."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run(cfg: Remote, port: int | None, *, no_open: bool, echo: Callable[[str], object]) -> None:
    """Open the server's app, stay until Ctrl+C or the server's app ends. AppError when it
    could not be opened. Without `port` a busy port is retried with another, TRIES times."""
    tries = 1 if port else TRIES
    for n in range(tries):
        try:
            _serve(cfg, port or free_port(), no_open, echo)
            return
        except _Busy as busy:
            if n == tries - 1:
                raise AppError(f"the port is busy ({busy}); pick a free one with --port") from None


def _pump(pipe, kind: str, out: queue.Queue) -> None:
    for raw in iter(lambda: pipe.readline(4096), b""):
        out.put((kind, transport._clean(raw.decode("utf-8", errors="replace"))))
    out.put((kind, None))  # end of this pipe


def _serve(cfg: Remote, port: int, no_open: bool, echo) -> None:
    vault = ["--vault", cfg.vault] if cfg.vault else []
    tokens = [cfg.keepfold_path, "app", "--no-open", "--exit-with-stdin", "--port", str(port)]
    tokens += vault
    proc = transport.tunnel(cfg, port, port, tokens)
    lines: queue.Queue = queue.Queue()
    for pipe, kind in ((proc.stdout, "out"), (proc.stderr, "err")):
        threading.Thread(target=_pump, args=(pipe, kind, lines), daemon=True).start()
    try:
        _watch(cfg, proc, lines, lambda link: _open(link, port, no_open, echo), echo)
    except KeyboardInterrupt:
        pass
    finally:
        with contextlib.suppress(OSError):
            if proc.stdin:
                proc.stdin.close()  # the server's app sees EOF and stops, even if ssh lingers
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(5)


def _watch(cfg, proc, lines: queue.Queue, show: Callable[[str], None], echo) -> None:
    deadline, shown, ended = time.monotonic() + LINK_WAIT_S, False, 0
    tail: deque[str] = deque(maxlen=transport.TAIL_LINES)
    while ended < 2:  # both pipes closed: ssh is gone
        wait = None if shown else max(0.0, deadline - time.monotonic())
        try:
            kind, line = lines.get(timeout=wait)
        except queue.Empty:
            raise AppError(f"the server did not print a link in {LINK_WAIT_S} s.") from None
        if line is None:
            ended += 1
        elif kind == "err":
            tail.append(line)
            if shown:
                print(f"ssh: {line}", file=sys.stderr, flush=True)
        elif not shown and (found := LINK.match(line)):
            show(found[1])
            shown = True
    if shown:
        echo("The server's app stopped; the tunnel is closed.")
        return
    _failed(cfg, proc, tail)


def _failed(cfg, proc, tail: deque[str]) -> None:
    """ssh ended before the link: say why (or ask for a retry when the port was busy)."""
    code = _exit_code(proc)
    if any(p in "\n".join(tail).lower() for p in BUSY):
        raise _Busy(next((t for t in reversed(tail) if t), "no details"))
    cls = transport.classify(code, list(tail))
    if cls == "ok":
        raise AppError("the server's app ended before it printed a link.")
    raise AppError(transport.message(cls, cfg, code=code, tail=list(tail)))


def _exit_code(proc) -> int:
    try:
        return proc.wait(5)
    except subprocess.TimeoutExpired:
        return transport.TIMED_OUT


def _open(link: str, port: int, no_open: bool, echo) -> None:
    """Check the server's link, then open it here (or print it with --no-open). A server must not
    make this computer open any other address."""
    u = urlsplit(link)
    try:
        local = u.scheme == "http" and u.hostname == "127.0.0.1" and u.port is not None
    except ValueError:
        local = False
    if not local or u.username is not None or u.password is not None:
        raise AppError("the server printed a link that is not a local one; it was not opened.")
    if u.port != port:
        raise AppError(
            f"an app already runs on the server on port {u.port}; "
            f"run `keepfold remote app --port {u.port}`."
        )
    if no_open:
        echo(link)  # carries the ?t= key, as `keepfold app --no-open` does
        return
    echo(f"Keepfold app (on the server): {link.split('?')[0]}")
    from keepfold.app.server import opener

    with contextlib.suppress(OSError):
        opener._open(link)  # the key is in the browser's command line, as in --no-open
