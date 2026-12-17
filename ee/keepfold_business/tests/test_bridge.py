"""B7: `keepfold business bridge` (design §6.2): a stdio MCP client talks to the bridge process,
which relays to the real team server over HTTPS (TLS 1.3, the generated CA pinned)."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from functools import partial

import anyio
import pytest
from gate_kit import plant
from keepfold_business import bridge, server, spaces, tls
from keepfold_business.config import TeamConfig
from keepfold_business.store import Store
from kit import token, user


@pytest.fixture
def member(team_root) -> str:
    """ann's raw token, with a note in her personal space."""
    st = Store(team_root)
    uid = user(st, "ann")
    plant(
        spaces.ensure_personal(team_root, uid),
        "ann-note",
        "Note quokkabridge",
        "My quokkabridge note",
        "mine",
    )
    return token(st, uid, "laptop")[1]


@pytest.fixture
def live(team_root, member):
    """The team server with every part mounted, on 127.0.0.1 (an ephemeral port), TLS 1.3; the
    member is made first (team.db is set up before the server opens it)."""
    import uvicorn

    cfg = TeamConfig(hosts=("localhost", "127.0.0.1"))
    m = tls.ensure(team_root, cfg)
    app = server.build_app(team_root, cfg, *server.collect(team_root, cfg))
    srv = uvicorn.Server(server.uvicorn_config(app, cfg, m, host="127.0.0.1", port=0))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    deadline = time.time() + 20
    while not srv.started and time.time() < deadline:
        time.sleep(0.02)
    assert srv.started
    yield f"https://localhost:{srv.servers[0].sockets[0].getsockname()[1]}", m.ca
    srv.should_exit = True
    t.join(10)


def test_settings_need_a_url_and_a_token(tmp_path):
    f = tmp_path / "team.json"
    with pytest.raises(bridge.BridgeError):
        bridge.settings(None, f)  # not joined
    f.write_text(json.dumps({"url": "http://plain:80", "token": "kft_x"}), "utf-8")
    with pytest.raises(bridge.BridgeError):
        bridge.settings(None, f)  # never plain HTTP
    f.write_text(
        json.dumps({"url": "https://team.firm:8443/", "token": "kft_x", "ca": "c.pem"}), "utf-8"
    )
    assert bridge.settings(None, f) == ("https://team.firm:8443/mcp", "kft_x", "c.pem")
    assert bridge.settings("https://other:1/mcp", f)[0] == "https://other:1/mcp"


@pytest.mark.slow
def test_the_bridge_passes_the_handshake_and_a_tool_call(live, member, _no_real_home):
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    from mcp.types import Implementation

    url, ca = live
    raw = member
    (_no_real_home / ".keepfold").mkdir(exist_ok=True)
    (_no_real_home / ".keepfold" / "team.json").write_text(
        json.dumps({"url": url, "token": raw, "ca": str(ca)}), "utf-8"
    )
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "keepfold_business.bridge"],
        env={
            k: os.environ[k]
            for k in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "SYSTEMROOT", "PATH")
            if k in os.environ
        },
    )
    seen = {}
    app = Implementation(name="claude-ai", version="1")  # a named app (core profiles)

    async def main():
        with anyio.fail_after(120):
            async with stdio_client(params) as (r, w), ClientSession(r, w, client_info=app) as s:
                init = await s.initialize()
                seen["server"] = init.server_info.name
                seen["tools"] = {t.name for t in (await s.list_tools()).tools}
                got = await s.call_tool("keepfold_find", {"query": "quokkabridge"})
                seen["find"] = json.dumps(got.structured_content)

    anyio.run(main)
    assert seen["server"] == "keepfold" and "keepfold_find" in seen["tools"]
    assert "ann-note" in seen["find"]


def test_a_bad_token_is_an_error_not_a_hang(live, tmp_path):
    from mcp.shared.message import SessionMessage
    from mcp.types import JSONRPCRequest

    url, ca = live
    got = {}

    async def main():
        to_bridge, app_read = anyio.create_memory_object_stream(10)
        app_write, from_bridge = anyio.create_memory_object_stream(10)
        async with anyio.create_task_group() as tg:
            tg.start_soon(
                partial(
                    bridge.relay,
                    url + "/mcp",
                    "kft_" + "z" * 43,
                    str(ca),
                    app_read,
                    app_write,
                    instance="t",
                )
            )
            await to_bridge.send(
                SessionMessage(
                    JSONRPCRequest(
                        jsonrpc="2.0",
                        id=1,
                        method="initialize",
                        params={
                            "protocolVersion": "2025-06-18",
                            "capabilities": {},
                            "clientInfo": {"name": "claude-ai", "version": "1"},
                        },
                    )
                )
            )
            with anyio.fail_after(30):
                got["msg"] = (await from_bridge.receive()).message
            await to_bridge.aclose()

    anyio.run(main)
    assert got["msg"].id == 1 and getattr(got["msg"], "error", None) is not None
