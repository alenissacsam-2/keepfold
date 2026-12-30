"""The first keepfold_prime of a chat cost ~1.3 s (lazy imports, 227 regexes compiled on first
use, the first read of the event log), then 50 ms. A daemon thread started right after the MCP
handshake, beside the embedder's, pays that before the user's first message."""

import sys

import anyio
import pytest
from conftest import FakeEmbed
from mcp import Client

from keepfold import dates, events, implicit, langpack, mcp_server, reldates, semantic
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


def test_the_warm_up_imports_what_the_first_prime_imports():
    """A module the first prime imports and this tuple lacks costs that prime its import (numpy
    through browse.items is 0.3-0.7 s);."""
    for name in ("keepfold.query", "keepfold.browse.items", "keepfold.ai_apps"):
        assert name in mcp_server._PRIME_IMPORTS


def test_an_english_text_compiles_none_of_the_pack_rules():
    dates.rx.cache_clear()
    assert dates._pack_rules("what do i know about binary search") == ()
    assert dates.rx.cache_info().misses == 0
    assert dates._pack_rules(
        min(dates._pack()[0])
    )  # a word of a script pack: its rules compile now
    assert dates.rx.cache_info().misses > 0


def test_every_shipped_pack_rule_still_compiles():
    """The rules compile on first use now, so a bad pattern in a pack shows here, not in a prime."""
    for code in ("", *langpack.latin_codes()):
        for pattern, _ in (*dates._pack(code)[1], *reldates._pack(code)[1]):
            dates.rx(pattern)


def test_latin_codes_reads_the_packs_once(monkeypatch):
    reads = []
    real = langpack.load
    monkeypatch.setattr(langpack, "load", lambda code: reads.append(code) or real(code))
    langpack._latin_codes.cache_clear()
    for _ in range(3):
        langpack.latin_codes()
    assert len(reads) == len(langpack.codes())


_FIRST_PRIME = """
import sys, time, anyio
from pathlib import Path
from mcp import Client
from keepfold import mcp_server
from keepfold.vault import Vault
mcp_server.WARM_EMBEDDER = False  # the whole first-call cost, none of it hidden by the warm-up
server = mcp_server.build_server(Vault(Path(sys.argv[1])))
async def main():
    async with Client(server) as c:
        await c.list_tools()
        t = time.process_time()
        prompt = "Hi, I'm starting exam prep. Test on 2027-01-20."
        await c.call_tool("keepfold_prime", {"prompt": prompt})
        print(time.process_time() - t)
anyio.run(main)
"""


@pytest.mark.perf
def test_the_first_prime_of_a_fresh_process_in_cpu_seconds(root, home, capsys):
    """CPU, not wall: wall doubles with the other workers on the PC. In-memory server, warm-up off,
    a tiny vault, every import compiled, 30 Dec: 1.0-1.5 s before the lazy pack rules, the cached
    Latin-pack lists and the lazy update opener, 0.7-0.95 s after."""
    import os
    import subprocess

    env = {**os.environ, "KEEPFOLD_NO_BRAIN": "1"}
    runs = sorted(
        float(
            subprocess.run(
                [sys.executable, "-c", _FIRST_PRIME, str(root)],
                env=env,
                capture_output=True,
                text=True,
                check=True,
                timeout=120,
            ).stdout.split()[-1]
        )
        for _ in range(3)
    )
    with capsys.disabled():
        print(f"\nfirst prime of a fresh process, CPU s: {runs}")
    assert runs[1] < 1.0
