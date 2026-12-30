"""The brain protocol: one handshake and one framing for the app, the
`keepfold brain` daemon and every client. Loopback is shared by every user on the PC, so nothing
is served before a mutual HMAC challenge keyed by the brain's per-start key. Stdlib only at
import (the hook client imports this); the server half imports anyio when it runs.

Frames are one UTF-8 JSON object per line:
1. server, on accept: {"keepfold": "brain", "v": [V], "n": <64 hex>}
2. client, within CHALLENGE_S, at most HELLO_MAX bytes:
   {"v": V, "n": <64 hex>, "mac": hex HMAC-SHA256(key, "c\\n" + n_server + "\\n" + n_client)}
3. server: {"ok": true, "mac": hex HMAC-SHA256(key, "s\\n" + n_client + "\\n" + n_server), ...}
   or {"ok": false, "why": "auth" | "version"} and close. A line that is not a JSON object (an
   HTTP request, say) is closed with no answer.
4. client checks the mac, then sends one op line (at most OP_MAX bytes, within OP_S of the
   server's ok, or a silent close); the server's op table answers or refuses {"why": "op"}.

V is 2: the per-vault daemon and the app's vault brain. V1 is the app's own listener
(token from app.json, ~/.keepfold/brain.json); keepfold.app.brain still serves it for a window
that has no vault.

Per-vault files, under ~/.keepfold/brains/ (`vault_key` names them):
<key>.lock the election lock, <key>.key 32 random bytes (the HMAC key, owner-only),
<key>.json {v: 2, port, pid, vault, code, started} (discovery only; the lock is the truth)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sys
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from keepfold import kfhome

HOST = "127.0.0.1"
V = 2
V1 = 1
PRE_AUTH_MAX = 8  # sockets that have not passed the challenge yet
CONN_MAX = 64  # sockets in all
CHALLENGE_S = 2.0  # from accept to the client's answer (anyio's clock is monotonic)
HELLO_MAX = 1024  # the client's challenge line
OP_MAX = 1 << 20  # an op line (control frames)
OP_S = 5.0  # from the server's ok to the end of the op line
HEX64 = re.compile(r"[0-9a-f]{64}")


class BrainPaths(NamedTuple):
    lock: Path
    key: Path
    json: Path


def home() -> Path:
    return kfhome.home()


class LazyLog:
    """`logging.getLogger(name).warning`, with `logging` imported at the first warning: the
    proxy imports it only on a failure (the module is about 100 ms of a start with the
    traceback and inspect modules behind it)."""

    def __init__(self, name: str):
        self.name = name

    def warning(self, msg: str, *args) -> None:
        import logging

        logging.getLogger(self.name).warning(msg, *args)


_VERSIONS: dict[str, str] = {}


def dist_version(name: str) -> str:
    """importlib.metadata.version(name) without importing importlib.metadata (it pulls zipfile,
    shutil and the compression modules: about 100 ms of the proxy's start). Reads the first
    `<name>-*.dist-info/METADATA` on sys.path, as importlib would find it; anything else (a
    frozen app, an egg) takes importlib's own way."""
    if (got := _VERSIONS.get(name)) is not None:
        return got
    want = f"{name.replace('-', '_').lower()}-"
    for entry in sys.path:
        try:
            with os.scandir(entry or ".") as it:
                for e in it:
                    if e.name.lower().startswith(want) and e.name.endswith(".dist-info"):
                        with open(os.path.join(e.path, "METADATA"), encoding="utf-8") as f:
                            for ln in f:
                                if ln.startswith("Version: "):
                                    _VERSIONS[name] = ln[9:].strip()
                                    return _VERSIONS[name]
        except OSError:
            continue
    from importlib.metadata import version

    _VERSIONS[name] = version(name)
    return _VERSIONS[name]


def vault_key(root: Path | str) -> str:
    """Who owns this folder: sha256 of "{st_dev}:{st_ino}" from os.stat (not DirEntry.stat, whose
    st_ino is 0 on Windows), so a junction, `subst` or another letter case gets the same brain.
    A drive that reports inode 0 (some network and FAT drives) falls back to the normcased
    realpath."""
    try:
        st = os.stat(root)
        ident = f"{st.st_dev}:{st.st_ino}" if st.st_ino else ""
    except OSError:
        ident = ""
    return hashlib.sha256((ident or os.path.normcase(os.path.realpath(root))).encode()).hexdigest()


def paths(key: str) -> BrainPaths:
    d = home() / "brains"
    return BrainPaths(d / f"{key}.lock", d / f"{key}.key", d / f"{key}.json")


def mac(key: bytes, label: str, first: str, second: str) -> str:
    return hmac.new(key, f"{label}\n{first}\n{second}".encode(), hashlib.sha256).hexdigest()


def line(obj: dict) -> bytes:
    return json.dumps(obj, separators=(",", ":")).encode() + b"\n"


def parse(raw: bytes) -> dict | None:
    try:
        obj = json.loads(raw)
    except ValueError:  # an HTTP request line, binary noise, bad UTF-8
        return None
    return obj if isinstance(obj, dict) else None


# -- the server half (anyio) ----------------------------------------------------------------


async def accept(
    stream,
    buf,
    key: bytes,
    *,
    v: int,
    challenge_s: float,
    on_auth: Callable[[], None],
    extra: dict | None = None,
) -> bool:
    """The server's steps 1-3 on `stream` (`buf` reads it). True once the client has proved the
    key and its ok is sent; `on_auth` runs just before that ok, so a caller can stop counting
    the socket as pre-auth. Everything else returns False with the refusal sent (or a silent
    close for noise); no op is ever read before this passes."""
    import anyio

    n_s = secrets.token_hex(32)
    with anyio.move_on_after(challenge_s) as cut:
        await stream.send(line({"keepfold": "brain", "v": [v], "n": n_s}))
        raw = await buf.receive_until(b"\n", HELLO_MAX)
    if cut.cancelled_caught:
        return False
    hello = parse(raw)
    if hello is None:
        return False
    n_c, got = hello.get("n"), hello.get("mac")
    if not (
        isinstance(n_c, str)
        and HEX64.fullmatch(n_c)
        and isinstance(got, str)
        and hmac.compare_digest(got.encode(), mac(key, "c", n_s, n_c).encode())
    ):
        await stream.send(line({"ok": False, "why": "auth"}))
        return False
    if hello.get("v") != v:
        await stream.send(line({"ok": False, "why": "version"}))
        return False
    on_auth()
    await stream.send(line({"ok": True, "mac": mac(key, "s", n_c, n_s), **(extra or {})}))
    return True


async def read_op(buf, op_s: float) -> dict | None:
    """Step 4: the client's one op line within `op_s`, or None (late, oversize, not an object)."""
    import anyio

    with anyio.move_on_after(op_s) as cut:
        raw = await buf.receive_until(b"\n", OP_MAX)
    return None if cut.cancelled_caught else parse(raw)


# -- the client half (sync, stdlib) ---------------------------------------------------------


def client_handshake(s, f, key: bytes, v: int) -> dict | None:
    """The client's steps 2-3 over socket `s` and its binary file `f`: the server's ok frame
    once its mac proves it holds `key`, else None (a stranger on a stale port, another key, a
    version it does not speak). Raises OSError and ValueError on a bad wire."""
    hello = json.loads(f.readline(HELLO_MAX))
    n_s = hello["n"]
    if hello.get("keepfold") != "brain" or not (isinstance(n_s, str) and HEX64.fullmatch(n_s)):
        return None
    n_c = secrets.token_hex(32)
    s.sendall(line({"v": v, "n": n_c, "mac": mac(key, "c", n_s, n_c)}))
    ok = json.loads(f.readline(HELLO_MAX))
    if (
        ok.get("ok") is True
        and isinstance(ok.get("mac"), str)
        and hmac.compare_digest(ok["mac"].encode(), mac(key, "s", n_c, n_s).encode())
    ):
        return ok
    return None


def state(root: Path | str) -> dict:
    """{"running": bool, "pid": int | None} of the vault's brain daemon, read from its discovery
    file and a pid check (no connection, no start). `keepfold status` and the shell show it."""
    from keepfold import pids

    try:
        found = json.loads(paths(vault_key(root)).json.read_text(encoding="utf-8"))
        pid = int(found["pid"])
    except OSError, ValueError, KeyError, TypeError:
        return {"running": False, "pid": None}
    live = pids.alive(pid)
    return {"running": live, "pid": pid if live else None}
