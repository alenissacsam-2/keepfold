"""The brain's `mcp` op: one real MCPServer per proxy connection, over the brain's loopback
socket. The proxy (keepfold.mcp_proxy) sends one op line, the preamble; the brain answers one ok
line; from then on both sides carry raw MCP JSON lines (what stdio carries), at most LINE_MAX
bytes each. The SDK's `stdio_server` is the model for the stream adapter (keepfold.mcp_adapter
holds the SDK parts), so `initialize`, `clientInfo`, elicitation and `tools/list_changed` behave as
over stdio.

The preamble is what the proxy's process knew and a shared process does not: `cwd`, `project`
(CLAUDE_PROJECT_DIR), an allowlist of KEEPFOLD_* variables (ENV_ALLOW), the `role`, the proxy's
pid, version and code hash. It reaches the core through the CONTEXT contextvar of the connection's
task (each handler runs in the context of the task that read its message). `excluded` is not taken
from the wire: the brain works it out from `cwd` and `project` with the config it reads itself, so
a proxy cannot claim a folder is not excluded. The role is trusted: only a process that can read
the owner-only key file connects, and it could run `keepfold mcp --role owner` itself.

Nothing from the preamble or the wire ever sets an event field (`id`, `ts`, `day`, `source`,
`predicted_p`, `grader.client`): the core stamps them, and the client name for profiles comes from
the MCP `initialize` as before. Logs carry exception type names and counts only.

Stdlib at import (keepfold.chats reads `getenv`); anyio and the SDK load at the first
connection."""

from __future__ import annotations

import contextlib
import contextvars
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from keepfold import brain_proto as proto
from keepfold.brain_proto import LazyLog
from keepfold.brain_proto import dist_version as version

if TYPE_CHECKING:
    from keepfold.brain_host import Conn, OpHandler
    from keepfold.remote.label import RemoteArgs

ENV_ALLOW = frozenset({"KEEPFOLD_CHATS_DIR", "KEEPFOLD_CHAT_EXPORT_DIR"})  # read per client
ROLES = ("owner", "reader")
FIELD_MAX = 4096  # one preamble string
LINE_MAX = 16 << 20  # one MCP line; two 1 MiB pages escaped 6x (12 MiB) fit
CALL_LOCK = threading.Lock()  # one tool call at a time across every client of this brain
# shortcut: one call at a time across clients (as each process did); upgrade to per-vault
# read/write locks when queueing is measured
LOCK_WAIT_S = 30.0
log = LazyLog("keepfold.brain.mcp")


class Preamble(NamedTuple):
    cwd: str | None
    project: str | None
    env: dict[str, str]
    role: str
    excluded: str | None
    client_pid: int | None
    version: str
    code: str
    remote: RemoteArgs | None = None  # a `keepfold remote` client's label, or that it is excluded


CONTEXT: contextvars.ContextVar[Preamble | None] = contextvars.ContextVar(
    "keepfold_brain_client", default=None
)


def getenv(name: str, default: str | None = None) -> str | None:
    """os.environ.get(name), except that on a brain's connection an ENV_ALLOW name comes from
    that client's preamble (and is unset when the client did not send it), never from the brain's
    own environment, which is whoever started the brain first."""
    pre = CONTEXT.get()
    if pre is None or name not in ENV_ALLOW:
        return os.environ.get(name, default)
    return pre.env.get(name, default)


def _text(v, n: int = FIELD_MAX) -> bool:
    return isinstance(v, str) and len(v) <= n


def parse_preamble(req: dict) -> Preamble | None:
    """The preamble in an `mcp` op line; None when it is malformed. Only ENV_ALLOW names are
    kept from `env`, and only string values. `remote`, when present, must be exactly
    {"label": str | None, "excluded": bool} with a label of the folder-label form and not both."""
    cwd, project, env = req.get("cwd"), req.get("project"), req.get("env", {})
    pid, ver, code, role = (
        req.get("client_pid"),
        req.get("version", ""),
        req.get("code", ""),
        req.get("role"),
    )
    if not (
        (cwd is None or _text(cwd))
        and (project is None or _text(project))
        and isinstance(env, dict)
        and role in ROLES
        and _text(ver, 64)
        and _text(code, 64)
        and (pid is None or type(pid) is int)
    ):
        return None
    if (remote := _remote(req.get("remote"))) is False:
        return None
    return Preamble(
        cwd,
        project,
        {k: v for k, v in env.items() if k in ENV_ALLOW and _text(v)},
        role,
        None,
        pid,
        ver,
        code,
        remote,
    )


def _remote(raw) -> RemoteArgs | None | bool:
    """The RemoteArgs of a preamble's `remote` entry; None when there is none, False when it is
    malformed (the preamble is then refused: a bad label never goes unnoticed)."""
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) != {"label", "excluded"}:
        return False
    from keepfold.remote.label import LABEL_RE, RemoteArgs

    label, excluded = raw["label"], raw["excluded"]
    if (
        type(excluded) is not bool
        or (label is not None and not (isinstance(label, str) and LABEL_RE.fullmatch(label)))
        or (label is not None and excluded)
    ):
        return False
    return RemoteArgs(label, excluded)


def op(vault: Path) -> OpHandler:
    """The `mcp` op for the brain of `vault`."""

    async def handler(conn: Conn, req: dict) -> None:
        await serve(conn, req, vault)

    return handler


def _load():
    from keepfold import mcp_server  # the SDK: a second or two, once per brain

    return mcp_server


def excluded_folder(remote: RemoteArgs | None, cwd: str | None, project: str | None):
    """The `exclude:` folder a session is refused for, else None. A remote client that says its
    folder is excluded is refused (its exclude list is the one on its own computer); otherwise
    this server's own list is checked against `cwd` and `project`. A label never lifts either."""
    if remote is not None and remote.excluded:
        from keepfold.remote import REMOTE_EXCLUDED

        return REMOTE_EXCLUDED
    from keepfold import taint

    return taint.excluded(cwd, project)


def _excluded(pre: Preamble) -> str | None:
    return excluded_folder(pre.remote, pre.cwd, pre.project)


def _nodelay(conn: Conn) -> None:
    import socket

    from anyio.abc import SocketAttribute

    # Nagle may add a few ms a line: nothing breaks
    with contextlib.suppress(OSError, LookupError):
        conn.stream.extra(SocketAttribute.raw_socket).setsockopt(
            socket.IPPROTO_TCP, socket.TCP_NODELAY, 1
        )


async def serve(conn: Conn, req: dict, vault: Path) -> None:
    """One proxy's session: the ok line, then the MCP lines until either side ends."""
    import anyio

    from keepfold import brain_host

    pre = parse_preamble(req)
    if pre is None:
        await conn.send({"ok": False, "why": "preamble"})
        return
    if conn.host.draining:
        await conn.send({"ok": False, "why": "draining"})
        return
    mcp_server = await anyio.to_thread.run_sync(_load)
    excluded = await anyio.to_thread.run_sync(_excluded, pre)
    pre = pre._replace(excluded=excluded)
    _nodelay(conn)
    token = CONTEXT.set(pre)  # the tasks below copy it; each handler runs in its sender's
    try:
        # built in a thread (the tools' module work is slow the first time) with the context
        # copied in, so the core's own threads (core._ctx) carry the preamble too
        server = await anyio.to_thread.run_sync(
            lambda: mcp_server.build_server(
                mcp_server.Vault(vault),
                pre.role,
                excluded,
                private=False,
                call_lock=CALL_LOCK,
                cwd=pre.cwd,  # the client's folder, not the brain's own
                remote=pre.remote,
            )
        )
        await conn.send(
            {
                "ok": True,
                "v": proto.V,
                "app": version("keepfold"),
                "code": brain_host.code_id(),
                "pid": os.getpid(),
                "excluded": excluded,
            }
        )
        if not excluded:  # the index build (a scan when none is fresh) runs while the client's
            server.keepfold.start_index()  # `initialize` is on its way: it is not left to wait
        if not excluded and pre.role == "owner":  # as serve() does at start
            from keepfold import forget

            forget.sweep_synced(mcp_server.Vault(vault), wait=False)
        try:
            await _pump(conn, server)
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(_close, server)
    finally:
        CONTEXT.reset(token)


async def _pump(conn: Conn, server) -> None:
    """MCP lines between the socket and `server` until the client ends (EOF), a line is over
    LINE_MAX, the socket breaks or the server stops."""
    import anyio

    from keepfold import mcp_adapter as sdk

    (read_send, read_recv), (write_send, write_recv) = sdk.line_streams()
    ended = (
        anyio.EndOfStream,
        anyio.IncompleteRead,
        anyio.BrokenResourceError,
        anyio.ClosedResourceError,
        OSError,
    )

    async def reader() -> None:
        try:
            async with read_send:
                while True:
                    line = await conn.buf.receive_until(b"\n", LINE_MAX)
                    if len(line) > LINE_MAX:  # receive_until checks per chunk: a line found in
                        raise anyio.DelimiterNotFound(LINE_MAX)  # the last chunk can still be over
                    conn.host.touch()
                    if line.strip():
                        await read_send.send(sdk.parse_line(line))
        except anyio.DelimiterNotFound:  # a line over LINE_MAX: close, never answer half of it
            log.warning("mcp line over the cap: closing")
        except ended:
            pass

    async def writer(scope: anyio.CancelScope) -> None:
        try:
            async with write_recv:
                async for msg in write_recv:
                    await conn.stream.send(sdk.dump_message(msg))
                    conn.host.touch()
        except ended:
            scope.cancel()  # the client is gone: stop the server too

    async with anyio.create_task_group() as tg:
        tg.start_soon(reader)
        tg.start_soon(writer, tg.cancel_scope)
        try:
            await sdk.run_streams(server, read_recv, write_send)
        finally:
            tg.cancel_scope.cancel()


def _close(server) -> None:
    """The end of one client's session, as mcp_server.serve() does it on stdin EOF: close its
    open session (the index store is persistent: nothing to save). Under the call lock, so it
    never overlaps another client's tool call. Logs the exception type only."""
    if not CALL_LOCK.acquire(timeout=LOCK_WAIT_S):
        log.warning("session close skipped: a call held the lock for %ds", LOCK_WAIT_S)
        return
    try:
        core = server.keepfold
        if core.sessions.current is not None:
            try:
                core.sessions.close(summary="auto-closed: client disconnected")
            except Exception as e:  # noqa: BLE001  (never leave the brain over one client)
                log.warning("closing the session failed (%s)", type(e).__name__)
    finally:
        CALL_LOCK.release()
