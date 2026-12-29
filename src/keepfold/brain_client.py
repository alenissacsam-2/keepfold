"""The brain's client: `keepfold prime-hook` asks a running brain to prime, so
the prompt is served from its warm folds instead of a cold process. Stdlib only (and
keepfold.pids and keepfold.brain_proto): it never imports ruamel or keepfold.vault, so the warm
path pays none of the cold path's imports.

Brains are found through the per-vault files of keepfold.brain_proto (~/.keepfold/brains/
<key>.json and <key>.key): the daemon of `keepfold brain --vault P` and the app both write them.
`prime` tries each live brain in turn; a `vault` refusal (the hook's vault is another brain's)
moves it to the next. The app of a window with no vault still serves the legacy pair
(~/.keepfold/brain.json and app.json's token, protocol 1), tried last.

The cold path runs instead only when that is safe, that is when no brain has done anything with
the prompt: no files, `hook` not true, a dead pid, a refused connection, a failed challenge, a
prompt too big for one op line, or an `ok: false` answer (a brain refuses before it runs
anything). Once the op line is sent, a timeout or a dropped connection prints nothing: the
brain may already have saved the prompt's //pref lines, and a cold rerun would save them twice.
While Windows logs off, nothing runs at all. 127.0.0.1 only; the prompt is never logged."""

from __future__ import annotations

import contextlib
import json
import os
import socket
import sys
from pathlib import Path

from keepfold import brain_proto as proto
from keepfold import pids

HOST = proto.HOST
V = proto.V1  # the app's old pair; per-vault brains speak proto.V
CONNECT_S = 0.3  # a live brain accepts in about 1 ms
HELLO_S = 1.0  # each read of the challenge
HELLO_MAX = proto.HELLO_MAX
OP_MAX = proto.OP_MAX  # a longer op line is cut there, so it goes cold here
BUDGET_MS = 1200  # the warm prime's budget in the brain
# past the budget plus this, the answer is lost: room for the //tags save and the vault lock
# waits around the prime, within the cold path's own 3 s (prime_hook.BUDGET)
SLACK_S = 1.8
ANSWER_MAX = 1 << 24
SPAWN_WAIT_S = 3.0  # how long a proxy waits for a brain it just started
_NEXT = object()  # this brain is not the hook's: ask the next one


def _home() -> Path:
    return proto.home()


class Conn:
    """A connection past the handshake: `request` sends one op line and reads the answer."""

    def __init__(self, s: socket.socket, f, ok: dict):
        self.s, self.f, self.ok = s, f, ok

    def request(self, op: dict, timeout: float = 5.0) -> dict | None:
        """The brain's answer frame to `op`, or None (the wire broke or the answer is not an
        object)."""
        try:
            self.s.settimeout(timeout)
            self.s.sendall(proto.line(op))
            got = json.loads(self.f.readline(ANSWER_MAX))
        except OSError, ValueError:
            return None
        return got if isinstance(got, dict) else None

    def close(self) -> None:
        for c in (self.f, self.s):
            with contextlib.suppress(OSError):
                c.close()

    def __enter__(self) -> Conn:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _open(port: int, key: bytes, v: int) -> Conn | None:
    """Connect and pass the mutual challenge; None for a refused port, a stranger, another key."""
    try:
        s = socket.create_connection((HOST, port), timeout=CONNECT_S)
    except OSError, OverflowError:
        return None
    f = s.makefile("rb")
    try:
        s.settimeout(HELLO_S)
        ok = proto.client_handshake(s, f, key, v)
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        ok = None
    if ok is None:
        Conn(s, f, {}).close()
        return None
    return Conn(s, f, ok)


def _brain(files: proto.BrainPaths) -> tuple[int, bytes] | None:
    """(port, key) of the live brain these files name, else None."""
    try:
        found = json.loads(files.json.read_text(encoding="utf-8"))
        if found.get("v") != proto.V or not pids.alive(int(found["pid"])):
            return None
        return int(found["port"]), files.key.read_bytes()
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        return None


def connect(vault: Path, *, spawn: bool = False, wait_s: float = 0.0) -> Conn | None:
    """A connection to the brain of `vault`. With `spawn`, a missing brain is started (without
    waiting for it) and asked for again for up to `wait_s`."""
    import time

    files = proto.paths(proto.vault_key(vault))
    if spawn:
        start = time.monotonic()
        if (got := _brain(files)) and (c := _open(got[0], got[1], proto.V)):
            return c
        _spawn(vault)
        while time.monotonic() - start < wait_s:
            if (got := _brain(files)) and (c := _open(got[0], got[1], proto.V)):
                return c
            time.sleep(0.05)
        return None
    if (got := _brain(files)) is None:
        return None
    return _open(got[0], got[1], proto.V)


def _spawn(vault: Path) -> None:
    """Start `keepfold brain --vault P` detached, its stdio on DEVNULL (it logs to
    ~/.keepfold/logs). On Windows: no console, its own process group, and out of the AI app's
    job object, which would kill it with the app; if the job forbids breakaway (access denied),
    once more without it: then it dies with the job and the next client starts it again."""
    import subprocess

    cmd = [sys.executable, "-m", "keepfold", "brain", "--vault", str(vault)]
    quiet = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name != "nt":
        subprocess.Popen(cmd, start_new_session=True, **quiet)
        return
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(cmd, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **quiet)
    except PermissionError:
        subprocess.Popen(cmd, creationflags=flags, **quiet)


def spawn(vault: Path) -> None:
    """Start the brain of `vault` if none runs, without waiting for it. Never raises."""
    if _brain(proto.paths(proto.vault_key(vault))) is not None:
        return
    # no brain: the caller takes its cold path
    with contextlib.suppress(OSError):
        _spawn(vault)


def logging_off() -> bool:
    """Windows is logging off or shutting down (SM_SHUTTINGDOWN, as app/desktop.py asks).
    Elsewhere there is no such signal, so it is never true and the cold path runs."""
    if sys.platform != "win32":
        return False
    import ctypes

    return bool(ctypes.windll.user32.GetSystemMetrics(0x2000))


def _cold() -> str | None:
    return "" if logging_off() else None


def _candidates() -> list[tuple[int, bytes, int]]:
    """(port, key, protocol) of every live brain: the per-vault ones, then the app's legacy pair."""
    out = []
    try:
        for js in sorted((_home() / "brains").glob("*.json")):
            if got := _brain(proto.BrainPaths(js.with_suffix(".lock"), js.with_suffix(".key"), js)):
                out.append((*got, proto.V))
    except OSError:
        pass
    try:
        found = json.loads((_home() / "brain.json").read_text(encoding="utf-8"))
        key = json.loads((_home() / "app.json").read_text(encoding="utf-8"))["token"].encode()
        if found.get("hook") is True and V in found.get("v", ()) and pids.alive(int(found["pid"])):
            out.append((int(found["port"]), key, V))
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        pass
    return out


def _ask(c: Conn, op: bytes) -> str | None | object:
    """One brain's answer: the hook's stdout, "" (lost after the op was sent), None (cold), or
    _NEXT (it refused: not this vault)."""
    with c:
        try:  # from here the brain may act on the prompt: never a second, cold run
            c.s.settimeout(BUDGET_MS / 1000 + SLACK_S)
            c.s.sendall(op)
            got = json.loads(c.f.readline(ANSWER_MAX))
        except OSError, ValueError:
            return ""
    if isinstance(got, dict) and got.get("ok") is True and isinstance(got.get("out"), str):
        return got["out"]
    if isinstance(got, dict) and got.get("ok") is False:  # refused before anything ran
        return _NEXT if got.get("why") in ("vault", "not_ready") else _cold()
    return ""


def prime(raw: str, client: str = "claude-code", names: list[str] | None = None) -> str | None:
    """The hook's stdout for one payload, answered by a running brain: its answer's `out`
    (byte for byte), "" when the answer is lost after the op was sent or Windows is logging
    off, or None when the caller should run the cold path. `names` (a remote client's project
    names, `keepfold remote-hook prime`) go in the op for the project-first Related block."""
    try:
        cwd = os.getcwd()
    except OSError:  # the folder was removed under the AI app
        cwd = None
    vault_env = os.environ.get("KEEPFOLD_VAULT")
    op = proto.line(
        {
            "op": "prime",
            "client": client,
            "raw": raw,
            "cwd": cwd,
            "project": os.environ.get("CLAUDE_PROJECT_DIR"),
            "vault_env": vault_env,
            "budget_ms": BUDGET_MS,
            **({} if names is None else {"names": names}),
        }
    )
    if len(op) > OP_MAX:
        return _cold()
    # shortcut: the hook never starts a brain: it cannot name the configured vault
    # without ruamel, and KEEPFOLD_VAULT is a project's to set; the app or a proxy does
    for port, key, v in _candidates():
        if (c := _open(port, key, v)) is None:
            continue  # another program on a stale port, or another brain's key
        if (got := _ask(c, op)) is not _NEXT:
            return got
    return _cold()
