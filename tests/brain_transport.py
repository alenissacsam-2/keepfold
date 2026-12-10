"""R71 G: MCP through the brain, in this process. `brain_up` runs the vault's brain on a thread
(the test's monkeypatches and fake embedder apply to it); `BrainTransport` is an MCP client
transport whose other end is the real proxy: `mcp_proxy.connect` and `mcp_proxy.relay` over OS
pipes standing in for the proxy's stdin and stdout. conftest.run uses both when
KEEPFOLD_TEST_TRANSPORT=brain (or test_mcp_brain's parametrized suite sets it)."""

from __future__ import annotations

import os
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from unittest import mock

import anyio
from mcp.shared.message import SessionMessage

from keepfold import brain_client, brain_host, mcp_adapter, mcp_proxy


@contextmanager
def brain_up(root, **kw):
    """The brain of `root` on a thread until the block ends (then `yield`ed and joined)."""
    code: list[int] = []
    t = threading.Thread(target=lambda: code.append(brain_host.run(root, **kw)), daemon=True)
    t.start()
    end = time.monotonic() + 30
    while (c := brain_client.connect(root)) is None:
        assert time.monotonic() < end and t.is_alive(), "the brain did not start"
        time.sleep(0.02)
    c.close()
    try:
        yield t
    finally:
        if (c := brain_client.connect(root)) is not None:
            with c:
                c.request({"op": "yield"})
        t.join(20)
        assert not t.is_alive() and code == [0]


class BrainTransport:
    """An MCP client transport (an async context manager of (read, write) streams) through
    mcp_proxy to the running brain of `root`; `env` is set around the proxy's start (what the
    proxy's process would have been given)."""

    def __init__(self, root, role: str = "owner", env: dict | None = None):
        self.root, self.role, self.env = root, role, env or {}
        self.relayed = threading.Event()
        self.code: list[int] = []
        self.info: dict = {}

    @asynccontextmanager
    async def _open(self):
        with mock.patch.dict(os.environ, {"KEEPFOLD_BRAIN": "1", **self.env}):
            os.environ.pop("KEEPFOLD_NO_BRAIN", None)  # restored by patch.dict on exit
            got = mcp_proxy.connect(self.root, self.role)
        assert got is not None, "the proxy fell back in-process"
        conn, self.info = got
        c2p_r, c2p_w = os.pipe()
        p2c_r, p2c_w = os.pipe()
        proxy_in, client_out = os.fdopen(c2p_r, "rb"), os.fdopen(c2p_w, "wb")
        client_in, proxy_out = os.fdopen(p2c_r, "rb"), os.fdopen(p2c_w, "wb")

        def proxy() -> None:
            try:
                self.code.append(mcp_proxy.relay(conn, proxy_in, proxy_out))
            finally:
                conn.close()
                proxy_out.close()  # the client's EOF
                self.relayed.set()

        threading.Thread(target=proxy, daemon=True).start()
        read_w, read_r = anyio.create_memory_object_stream[SessionMessage | Exception](0)
        write_w, write_r = anyio.create_memory_object_stream[SessionMessage](0)

        async def reader() -> None:
            async with read_w:
                while line := await anyio.to_thread.run_sync(client_in.readline):
                    await read_w.send(mcp_adapter.parse_line(line))

        def put(data: bytes) -> None:
            client_out.write(data)
            client_out.flush()

        written = anyio.Event()

        async def writer() -> None:
            try:
                async with write_r:
                    async for msg in write_r:
                        await anyio.to_thread.run_sync(put, mcp_adapter.dump_message(msg))
            finally:
                written.set()

        async with anyio.create_task_group() as tg:
            tg.start_soon(reader)
            tg.start_soon(writer)
            try:
                yield read_r, write_w
            finally:
                write_w.close()  # the writer ends, then the proxy's stdin does
                with anyio.move_on_after(10):
                    await written.wait()
                    client_out.close()
                    while not self.relayed.is_set():
                        await anyio.sleep(0.02)
                client_out.close()
                tg.cancel_scope.cancel()
        for f in (proxy_in, client_in):
            f.close()

    async def __aenter__(self):
        self._cm = self._open()
        return await self._cm.__aenter__()

    async def __aexit__(self, *exc):
        return await self._cm.__aexit__(*exc)
