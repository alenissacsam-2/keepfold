"""The warm prime hook's client (D12 B2): `keepfold prime-hook` asks the running app's brain port
(keepfold.app.brain) to prime, so the prompt is served from the app's warm folds instead of a
cold process. Stdlib only (and keepfold.pids): it never imports ruamel or keepfold.vault, so
the warm path pays none of the cold path's imports.

The cold path runs instead only when that is safe, that is when the app has done nothing with
the prompt: no brain.json or app.json, `hook` not true, a dead pid, a refused connection, a
failed challenge, a prompt too big for one op line, or an `ok: false` answer (the app refuses
before it runs anything). Once the op line is sent, a timeout or a dropped connection prints
nothing: the app may already have saved the prompt's //pref lines, and a cold rerun would save
them twice. While Windows logs off, nothing runs at all. 127.0.0.1 only; the prompt is never
logged."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import sys
from pathlib import Path

from keepfold import pids

HOST = "127.0.0.1"
V = 1
CONNECT_S = 0.3  # a live app accepts in about 1 ms
HELLO_S = 1.0  # each read of the challenge
HELLO_MAX = 1024
OP_MAX = 1 << 20  # app.brain.OP_MAX: a longer op line is cut there, so it goes cold here
BUDGET_MS = 1200  # the warm prime's budget in the app
# past the budget plus this, the answer is lost: room for the //tags save and the vault lock
# waits around the prime, within the cold path's own 3 s (prime_hook.BUDGET)
SLACK_S = 1.8
ANSWER_MAX = 1 << 24
_HEX64 = re.compile(r"[0-9a-f]{64}")


def _home() -> Path:
    return Path.home() / ".keepfold"


def _mac(key: bytes, label: str, first: str, second: str) -> str:
    return hmac.new(key, f"{label}\n{first}\n{second}".encode(), hashlib.sha256).hexdigest()


def _line(obj: dict) -> bytes:
    return json.dumps(obj, separators=(",", ":")).encode() + b"\n"


def logging_off() -> bool:
    """Windows is logging off or shutting down (SM_SHUTTINGDOWN, as app/desktop.py asks).
    Elsewhere there is no such signal, so it is never true and the cold path runs."""
    if sys.platform != "win32":
        return False
    import ctypes

    return bool(ctypes.windll.user32.GetSystemMetrics(0x2000))


def _cold() -> str | None:
    return "" if logging_off() else None


def prime(raw: str, client: str = "claude-code") -> str | None:
    """The hook's stdout for one payload, answered by the running app: its answer's `out`
    (byte for byte), "" when the answer is lost after the op was sent or Windows is logging
    off, or None when the caller should run the cold path."""
    try:
        found = json.loads((_home() / "brain.json").read_text(encoding="utf-8"))
        key = json.loads((_home() / "app.json").read_text(encoding="utf-8"))["token"].encode()
        if found.get("hook") is not True or V not in found.get("v", ()) or not pids.alive(
                int(found["pid"])):
            return _cold()
        try:
            cwd = os.getcwd()
        except OSError:  # the folder was removed under the AI app
            cwd = None
        op = _line({"op": "prime", "client": client, "raw": raw, "cwd": cwd,
                    "project": os.environ.get("CLAUDE_PROJECT_DIR"),
                    "vault_env": os.environ.get("KEEPFOLD_VAULT"), "budget_ms": BUDGET_MS})
        if len(op) > OP_MAX:
            return _cold()
        s = socket.create_connection((HOST, int(found["port"])), timeout=CONNECT_S)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return _cold()
    with s, s.makefile("rb") as f:
        try:
            s.settimeout(HELLO_S)
            hello = json.loads(f.readline(HELLO_MAX))
            n_s = hello["n"]
            if hello.get("keepfold") != "brain" or not (isinstance(n_s, str)
                                                         and _HEX64.fullmatch(n_s)):
                return _cold()
            n_c = secrets.token_hex(32)
            s.sendall(_line({"v": V, "n": n_c, "mac": _mac(key, "c", n_s, n_c)}))
            ok = json.loads(f.readline(HELLO_MAX))
            if not (ok.get("ok") is True and isinstance(ok.get("mac"), str) and
                    hmac.compare_digest(ok["mac"].encode(), _mac(key, "s", n_c, n_s).encode())):
                return _cold()  # another program on a stale port, or another app's key
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return _cold()
        try:  # from here the app may act on the prompt: never a second, cold run
            s.settimeout(BUDGET_MS / 1000 + SLACK_S)
            s.sendall(op)
            got = json.loads(f.readline(ANSWER_MAX))
        except (OSError, ValueError):
            return ""
    if isinstance(got, dict) and got.get("ok") is True and isinstance(got.get("out"), str):
        return got["out"]
    if isinstance(got, dict) and got.get("ok") is False:
        return _cold()  # refused before anything ran: another vault, the hook switched off
    return ""
