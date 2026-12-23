"""The first keepfold_prime of a chat cost ~1.3 s (lazy imports, 227 regexes compiled on first
use, the first read of the event log), then 50 ms. A daemon thread started right after the MCP
handshake, beside the embedder's, pays that before the user's first message."""

import sys

import anyio
import pytest
from conftest import FakeEmbed
from mcp import Client

from keepfold import dates, events, implicit, mcp_server, semantic
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def test_warm_prime_pays_the_first_call_costs(root, monkeypatch):
    dates._pack.cache_clear()
    implicit.values.cache_clear()
    events._VIEWS.clear()
    mcp_server._warm_prime(Vault(root))
    assert dates._pack.cache_info().currsize >= 1  # the date rules, compiled
    assert implicit.values.cache_info().currsize >= 1  # the implicit rules, compiled
    assert events._VIEWS  # the merged event log, read once
    for name in ("keepfold.harvest", "keepfold.semantic", "keepfold.prime_specs"):
        assert name in sys.modules  # the lazy imports of the first prime


def test_a_failing_warm_up_is_logged_and_never_raised(root, monkeypatch, caplog):
    monkeypatch.setattr(dates, "_pack", lambda: 1 / 0)
    mcp_server._warm_prime(Vault(root))
    assert "prime warm-up failed" in caplog.text


@pytest.mark.parametrize("warm", [True, False])
def test_the_handshake_starts_the_warm_up_once_behind_the_same_switch(root, monkeypatch, warm):
    started = []
    monkeypatch.setattr(mcp_server, "WARM_EMBEDDER", warm)
    monkeypatch.setattr(mcp_server, "_warm_prime", lambda v: started.append("prime"))
    monkeypatch.setattr(mcp_server, "_warm_embedder", lambda root=None: started.append("model"))
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    server = mcp_server.build_server(Vault(root))
    core = server.keepfold

    async def main():
        async with Client(server) as client:
            await client.list_tools()
            await client.list_tools()  # a second message starts nothing more
            if warm:
                with anyio.fail_after(10):
                    while len(started) < 2:
                        await anyio.sleep(0.01)
                await anyio.to_thread.run_sync(core.warming.join)
            await anyio.sleep(0.2)

    anyio.run(main)
    assert sorted(started) == (["model", "prime"] if warm else [])
