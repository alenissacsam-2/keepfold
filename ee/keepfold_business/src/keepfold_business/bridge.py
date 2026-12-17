"""`keepfold business bridge`: a member's AI app speaks MCP over stdio to this process, which
relays every message to the team server's `/mcp` over streamable HTTP, through the SDK's own
transports (`stdio_server`, `streamable_http_client`).

It runs on the member's computer, never on the server. It reads `~/.keepfold/team.json`
(written by `keepfold business join`; owner-only): `url` (the team server, e.g.
`https://team.firm:8443`), `token` (`kft_…`) and `ca` (the pinned CA: a PEM file's path or the
PEM text; none: the system's trust store). Each process sends one random `X-Keepfold-Instance`,
so two apps on one token get two servers. After `initialize` it stamps the negotiated
`MCP-Protocol-Version` on the messages that follow, as the SDK's own client session does."""

from __future__ import annotations

import json
import ssl
import sys
import uuid
from pathlib import Path

import anyio

TEAM_FILE = (".keepfold", "team.json")
VERSION_HEADER = "mcp-protocol-version"


class BridgeError(Exception):
    """The bridge cannot start: no usable team.json."""


def settings(url: str | None = None, path: Path | None = None) -> tuple[str, str, str | None]:
    """(the /mcp URL, the token, the CA) from team.json; `url` overrides its `url`."""
    path = path or Path.home().joinpath(*TEAM_FILE)
    try:
        data = json.loads(path.read_text("utf-8")) if path.is_file() else {}
    except (OSError, ValueError) as e:
        raise BridgeError(f"{path} cannot be read ({type(e).__name__}).") from None
    url = url or data.get("url")
    token = data.get("token")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise BridgeError("No team server URL (https://…): run `keepfold business join` first.")
    if not isinstance(token, str) or not token.startswith("kft_"):
        raise BridgeError(f"No team token in {path}: run `keepfold business join` first.")
    url = url.rstrip("/")
    return (url if url.endswith("/mcp") else url + "/mcp"), token, data.get("ca") or None


def _tls(ca: str | None) -> ssl.SSLContext:
    """TLS 1.3 only, trusting the pinned CA (a PEM file's path or PEM text), else the system's."""
    if ca is None:
        return ssl.create_default_context()
    if ca.lstrip().startswith("-----BEGIN"):
        ctx = ssl.create_default_context(cadata=ca)
    else:
        ctx = ssl.create_default_context(cafile=ca)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3  # the server speaks nothing older
    return ctx


def _going_up(m, seen: dict):
    """The app's message as it goes to the server: `initialize` starts a new negotiation, and once
    the server has named a protocol version, every later message carries it."""
    from mcp.shared.message import ClientMessageMetadata, SessionMessage
    from mcp.types import JSONRPCRequest

    msg = m.message
    if isinstance(msg, JSONRPCRequest) and msg.method == "initialize":
        seen["init"], seen["version"] = msg.id, None
    elif seen["version"]:
        return SessionMessage(
            msg, metadata=ClientMessageMetadata(headers={VERSION_HEADER: seen["version"]})
        )
    return m


def _note_version(msg, seen: dict) -> None:
    """Remember the protocol version in the server's answer to `initialize`."""
    from mcp.types import JSONRPCResponse

    if isinstance(msg, JSONRPCResponse) and msg.id == seen["init"] and isinstance(msg.result, dict):
        seen["version"] = msg.result.get("protocolVersion")


async def _pump_up(app_read, srv_write, seen: dict, end_session) -> None:
    """App to server, until the app closes its side; then `end_session` ends the whole relay."""
    async for m in app_read:
        if isinstance(m, Exception):  # a line the app sent that is not JSON-RPC
            print(
                f"keepfold bridge: bad message from the app ({type(m).__name__})",
                file=sys.stderr,
            )
            continue
        await srv_write.send(_going_up(m, seen))
    end_session()  # the app closed stdin: end the session (DELETE)


async def _pump_down(srv_read, app_write, seen: dict) -> None:
    """Server to app, until the server's side ends."""
    from mcp.shared.message import SessionMessage

    async for m in srv_read:
        if isinstance(m, Exception):
            print(f"keepfold bridge: {type(m).__name__}: {m}", file=sys.stderr)
            continue
        _note_version(m.message, seen)
        await app_write.send(SessionMessage(m.message))


async def relay(
    url: str, token: str, ca: str | None, app_read, app_write, *, instance: str | None = None
) -> None:
    """Pump messages between the app's streams (`app_read` yields SessionMessage or Exception,
    `app_write` takes SessionMessage) and the server, until the app's side ends."""
    # skips egress.opener on purpose: the SDK transport is async httpx, it connects only to the one
    # team server the member joined (pinned CA, TLS 1.3); docs/NETWORK.md names this exception
    import httpx2
    from mcp.client.streamable_http import streamable_http_client

    headers = {
        "Authorization": f"Bearer {token}",
        "X-Keepfold-Instance": instance or uuid.uuid4().hex,
    }
    seen = {"init": None, "version": None}
    async with (
        httpx2.AsyncClient(
            headers=headers, verify=_tls(ca), timeout=httpx2.Timeout(30.0, read=300.0)
        ) as http,
        streamable_http_client(url, http_client=http) as (srv_read, srv_write),
        anyio.create_task_group() as tg,
    ):
        tg.start_soon(_pump_up, app_read, srv_write, seen, tg.cancel_scope.cancel)
        tg.start_soon(_pump_down, srv_read, app_write, seen)


def run(url: str | None = None) -> int:
    """The CLI's `bridge`: stdio ↔ the team server until the app closes stdin."""
    from mcp.server.stdio import stdio_server

    try:
        mcp_url, token, ca = settings(url)
    except BridgeError as e:
        print(f"keepfold bridge: {e}", file=sys.stderr)
        return 2

    async def main() -> None:
        async with stdio_server() as (read, write):
            await relay(mcp_url, token, ca, read, write)

    anyio.run(main)
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1] if len(sys.argv) > 1 else None))
