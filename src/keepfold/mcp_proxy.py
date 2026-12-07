"""`keepfold mcp` as a thin proxy (R71 G): when KEEPFOLD_BRAIN=1 it connects to the vault's brain
(starting one if none runs), sends the preamble (cwd, CLAUDE_PROJECT_DIR, the KEEPFOLD_* names
brain_mcp.ENV_ALLOW lists, the role) and then copies MCP JSON lines between stdin/stdout and the
brain's socket. Stdlib only (keepfold.brain_client, keepfold.brain_proto, keepfold.taint and
keepfold.brain_mcp are stdlib at import): no ruamel, no SDK, so it starts in tens of milliseconds.

It runs today's in-process server (`mcp_server.main_inproc`) instead, before it has read one byte
of stdin, when any of these holds:
- KEEPFOLD_NO_BRAIN=1, or --private (browse search stays in this process: a privacy rule);
- this computer joined a team and no --vault was given (the bridge path);
- the role is not owner or reader, or no vault folder is found (the in-process server says why);
- no brain answers within SPAWN_WAIT_S, or it refuses the preamble, or its version is not ours.
Once the brain has said ok there is no way back: if its stream ends, the proxy exits 1 (G2 adds
the failover).

The proxy never logs or prints a frame. Exit code: 0 when the client ended the session, 1 when the
brain's stream ended first."""

from __future__ import annotations

import os
import socket
import sys
import threading
from importlib.metadata import version
from pathlib import Path

from keepfold import brain_client, brain_mcp, taint

OK_S = 60.0  # the brain's ok: the first client of a new brain waits for it to load the SDK
LINE_MAX = brain_mcp.LINE_MAX


def wanted(private: bool = False) -> bool:
    return os.environ.get("KEEPFOLD_BRAIN") == "1" and os.environ.get("KEEPFOLD_NO_BRAIN") != "1" \
        and not private


def _code() -> str:
    """brain_host.code_id(), without importing the host (anyio): the package version and its
    newest source file's mtime."""
    import hashlib
    m = max((p.stat().st_mtime for p in Path(__file__).parent.rglob("*.py")), default=0.0)
    return hashlib.sha256(f"{version('keepfold')}:{m}".encode()).hexdigest()[:16]


def preamble(role: str) -> dict:
    try:
        cwd = os.getcwd()
    except OSError:  # the folder was removed under the AI app
        cwd = None
    return {"op": "mcp", "cwd": cwd, "project": os.environ.get("CLAUDE_PROJECT_DIR"),
            "env": {k: os.environ[k] for k in brain_mcp.ENV_ALLOW if k in os.environ},
            "role": role, "client_pid": os.getpid(), "version": version("keepfold"),
            "code": _code()}


def _vault(vault: Path | None) -> Path | None:
    """The vault folder as `vault_dir` finds it (--vault, KEEPFOLD_VAULT, else config.yaml's
    `vault:` line) without loading the YAML; None when there is none (the in-process server
    reports that)."""
    if vault is None:
        try:
            m = taint.VAULT_LINE.search(taint._config_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        vault = Path(m[2]) if m else None
    return vault if vault is not None and vault.is_dir() else None


def connect(vault: Path | None, role: str = "owner", private: bool = False):
    """(Conn, the brain's ok frame) once the brain of the vault has accepted this client, or
    None for every case that runs in-process (see the module doc)."""
    if not wanted(private) or role not in brain_mcp.ROLES:
        return None
    if vault is None and taint.joined_team():
        return None
    if (root := _vault(vault)) is None:
        return None
    try:
        conn = brain_client.connect(root, spawn=True, wait_s=brain_client.SPAWN_WAIT_S)
    except OSError:  # the brain could not start
        return None
    if conn is None:
        return None
    try:
        conn.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    got = conn.request(preamble(role), OK_S)
    if not got or got.get("ok") is not True or got.get("app") != version("keepfold"):
        conn.close()  # refused, silent, or another version: the in-process server serves
        return None
    conn.s.settimeout(None)
    return conn, got


def relay(conn, stdin, stdout) -> int:
    """Copy MCP lines: `stdin` to the brain on a thread, the brain's to `stdout` here. 0 once
    the client's stdin ended and the brain closed after it; 1 when the brain's stream ended
    first, or a line was over LINE_MAX."""
    client_done = threading.Event()

    def pump() -> None:
        try:
            while line := stdin.readline(LINE_MAX + 1):
                if len(line) > LINE_MAX:  # never forward half a line
                    return
                conn.s.sendall(line)
            client_done.set()
        except (OSError, ValueError):
            pass
        finally:
            try:
                conn.s.shutdown(socket.SHUT_WR)  # the brain's EOF: its session ends cleanly
            except OSError:
                pass

    threading.Thread(target=pump, daemon=True, name="keepfold-mcp-pump").start()
    try:
        while line := conn.f.readline(LINE_MAX + 1):
            if len(line) > LINE_MAX:
                return 1
            stdout.write(line)
            stdout.flush()
    except (OSError, ValueError):
        pass
    return 0 if client_done.is_set() else 1


def main(vault: Path | None, role: str = "owner", private: bool = False, *,
         hard: bool = True) -> int:
    """`keepfold mcp` through the brain, else in-process. `hard`: after a relay, leave with
    os._exit (stdout flushed): the pump thread may still sit in a blocking stdin read, which
    can hang an ordinary exit on Windows. Tests pass False."""
    got = connect(vault, role, private)
    if got is None:
        from keepfold import mcp_server
        mcp_server.main_inproc(vault, role, private)
        return 0
    conn, ok = got
    if folder := ok.get("excluded"):
        print(f"keepfold: {folder} is excluded; refusing every tool.", file=sys.stderr)
    code = relay(conn, sys.stdin.buffer, sys.stdout.buffer)
    conn.close()
    if hard:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)
    return code
