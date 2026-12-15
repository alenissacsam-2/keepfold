"""One long-lived `keepfold mcp` child, called from Hermes's ordinary threads.

A private thread runs an asyncio loop that owns the child through the mcp SDK's stdio client.
Callers never touch the loop: `call` waits at most `timeout` seconds and returns None when
Keepfold is down, slow or answers with an error; `submit` queues a write and returns at once.
When the child dies the loop starts a new one after 1 s, 2 s, 4 s ... up to 30 s.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import logging
import os
import threading
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger("hermes_keepfold")

CLIENT_NAME = "hermes-keepfold"  # Keepfold matches its per-app profiles on this name
CONNECT_TIMEOUT = 20.0  # start + handshake; a cold start takes about 2 s, a busy disk more
BACKOFF_FIRST = 1.0
BACKOFF_MAX = 30.0
HEALTHY_AFTER = 60.0  # a child that lived this long resets the backoff
MAX_PENDING_WRITES = 20  # a dead Keepfold never lets writes pile up without end
JOIN_WAIT = 4.0


class KeepfoldLink:
    """`connect` (tests): a zero-argument factory returning an async context manager that
    yields an object with `async call_tool(name, arguments)`; the default starts the child."""

    def __init__(
        self,
        command: str,
        args: list[str],
        *,
        cwd: str | None = None,
        client_version: str = "0",
        connect: Callable[[], Any] | None = None,
        thread_factory: Callable[..., threading.Thread] | None = None,
    ) -> None:
        self._command, self._args, self._cwd = command, args, cwd
        self._version = client_version
        self._connect = connect or self._mcp_connect
        self._thread_factory = thread_factory or threading.Thread
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._client: Any = None
        self._state = "new"  # new, starting, up, backoff, stopped
        self._stopping = False
        self._fails = 0  # consecutive timeouts of calls that were running
        self._pending: set[concurrent.futures.Future] = set()
        self._guard = threading.Lock()
        self._booted = threading.Event()  # the loop exists
        # asyncio events bind to the loop at first use (3.10+), so they can be made here
        self._wake = asyncio.Event()  # the child looks broken, or close was called
        self._stop = asyncio.Event()  # close was called: end the backoff sleep
        self._up = asyncio.Event()  # a client is connected
        self._wlock = asyncio.Lock()  # writes keep their order
        self.restarts = 0
        self._logged_down = False

    @property
    def state(self) -> str:
        return self._state

    # ---- the loop thread -------------------------------------------------------------

    def start(self) -> None:
        """Returns at once; the thread imports the SDK (about a second) before its loop runs,
        because a blocking import inside the loop would hold up every timeout."""

        def run() -> None:
            if self._connect == self._mcp_connect:
                import mcp  # noqa: F401
                import mcp.client.stdio  # noqa: F401
            loop = asyncio.new_event_loop()
            self._loop = loop
            self._booted.set()
            try:
                loop.run_until_complete(self._supervise())
            except Exception:  # noqa: BLE001  (a dead link must never take Hermes down)
                log.debug("Keepfold link loop ended", exc_info=True)
            finally:
                self._state = "stopped"
                left = asyncio.all_tasks(loop)  # calls still waiting when Hermes shuts down
                for task in left:
                    task.cancel()
                with contextlib.suppress(Exception):
                    loop.run_until_complete(asyncio.gather(*left, return_exceptions=True))
                loop.close()

        self._state = "starting"
        self._thread = self._thread_factory(target=run, name="keepfold-link", daemon=True)
        self._thread.start()

    @contextlib.asynccontextmanager
    async def _mcp_connect(self):
        from mcp import Client
        from mcp.client.stdio import StdioServerParameters, stdio_client
        from mcp.types import Implementation

        params = StdioServerParameters(command=self._command, args=self._args, cwd=self._cwd)
        # the child's stderr goes nowhere: Hermes owns the terminal
        with open(os.devnull, "w", encoding="utf-8") as errlog:
            async with Client(
                stdio_client(params, errlog=errlog),
                client_info=Implementation(name=CLIENT_NAME, version=self._version),
            ) as client:
                yield client

    async def _supervise(self) -> None:
        delay = BACKOFF_FIRST
        while not self._stopping:
            began = time.monotonic()
            self._state = "starting"
            self._wake.clear()  # before connecting, so a close during the connect is not lost
            try:
                async with contextlib.AsyncExitStack() as stack:
                    async with asyncio.timeout(CONNECT_TIMEOUT):
                        self._client = await stack.enter_async_context(self._connect())
                    self._fails = 0
                    self._state = "up"
                    self._up.set()
                    if self._logged_down:
                        log.info("Keepfold memory is back.")
                        self._logged_down = False
                    await self._wake.wait()
                    self._up.clear()  # no new call while the child is being ended
                    self._state = "backoff"
            except Exception as exc:  # noqa: BLE001
                self._went_down(exc)
            finally:
                self._up.clear()
                self._client = None
            if self._stopping:
                break
            if time.monotonic() - began >= HEALTHY_AFTER:
                delay = BACKOFF_FIRST
            self._state = "backoff"
            self.restarts += 1
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(delay):
                    await self._stop.wait()
            delay = min(delay * 2, BACKOFF_MAX)

    def _went_down(self, exc: BaseException) -> None:
        if not self._logged_down and not self._stopping:
            log.warning(
                "Keepfold memory is off for now (%s); Hermes goes on without it and the "
                "link tries again.",
                type(exc).__name__,
            )
            self._logged_down = True
        log.debug("Keepfold link down", exc_info=exc)

    # ---- one call --------------------------------------------------------------------

    async def _do(
        self, name: str, arguments: dict[str, Any], timeout: float, write: bool
    ) -> dict[str, Any] | None:
        if self._state in ("backoff", "stopped", "new"):
            return None  # no memory this turn, and no waiting for a restart
        running = False
        try:
            async with asyncio.timeout(timeout):
                await self._up.wait()
                if write:
                    async with self._wlock:
                        running = True
                        result = await self._client.call_tool(name, arguments)
                else:
                    running = True
                    result = await self._client.call_tool(name, arguments)
        except TimeoutError:
            if running:
                self._fails += 1
                if self._fails >= 2:  # two slow calls in a row: start a fresh child
                    self._wake.set()
            return None
        except Exception as exc:  # noqa: BLE001  (a closed pipe, a protocol error)
            self._went_down(exc)
            self._wake.set()
            return None
        self._fails = 0
        if getattr(result, "is_error", False):
            return None
        data = getattr(result, "structured_content", None)
        return data if isinstance(data, dict) and "error" not in data else None

    def call(
        self, name: str, arguments: dict[str, Any], *, timeout: float
    ) -> dict[str, Any] | None:
        """Run one tool and wait at most `timeout` seconds. None: no answer. Never raises."""
        began = time.monotonic()
        if self._state in ("stopped", "new") or not self._booted.wait(timeout):
            return None
        loop, timeout = self._loop, timeout - (time.monotonic() - began)
        if loop is None or timeout <= 0:
            return None
        try:
            fut = asyncio.run_coroutine_threadsafe(self._do(name, arguments, timeout, False), loop)
        except RuntimeError:  # the loop is closed
            return None
        try:
            return fut.result(timeout + 1.0)
        except Exception:  # noqa: BLE001
            fut.cancel()
            return None

    def submit(self, name: str, arguments: dict[str, Any], *, timeout: float) -> bool:
        """Queue one write and return at once. False: dropped (down, or too many waiting)."""
        # shortcut: a write before the SDK is imported waits 0.5 s, then is dropped
        self._booted.wait(0.5)
        loop = self._loop
        if loop is None or self._state in ("backoff", "stopped", "new"):
            return False
        with self._guard:
            self._pending = {f for f in self._pending if not f.done()}
            if len(self._pending) >= MAX_PENDING_WRITES:
                return False
            try:
                fut = asyncio.run_coroutine_threadsafe(
                    self._do(name, arguments, timeout, True), loop
                )
            except RuntimeError:
                return False
            self._pending.add(fut)
        return True

    def flush(self, timeout: float) -> None:
        """Wait up to `timeout` seconds for the queued writes."""
        with self._guard:
            waiting = [f for f in self._pending if not f.done()]
        if waiting:
            concurrent.futures.wait(waiting, timeout)

    def close(self, flush: float = 3.0) -> None:
        """Flush the writes, then stop the child (the SDK closes its stdin and ends it)."""
        self.flush(flush)
        self._stopping = True
        loop = self._loop
        if loop is not None and not loop.is_closed():

            def wake() -> None:
                self._wake.set()
                self._stop.set()

            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(wake)
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(JOIN_WAIT)
