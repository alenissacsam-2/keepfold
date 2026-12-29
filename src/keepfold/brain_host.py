"""The brain host: the listener the app and the `keepfold brain --vault P` daemon share,
and the daemon itself: one brain per vault, elected by an OS lock, found through files under
~/.keepfold/brains/ (keepfold.brain_proto names them and holds the handshake).

- `vault_key(root)`, `paths(key)`: who owns a folder, and its lock, key and discovery files.
- `Election.acquire(vault)`: the OS lock on byte 0 of <key>.lock (msvcrt.locking on Windows,
  fcntl.flock elsewhere). The OS drops it when the process dies, so a crash never leaves a stale
  lock; the loser of two starts at once returns None and exits 0 without binding a port.
  `Election.publish` writes <key>.json once the socket listens; the lock is the truth.
- `Host`: the TCP listener (loopback, SO_EXCLUSIVEADDRUSE on Windows, mutual HMAC before any op,
  PRE_AUTH_MAX and CONN_MAX caps) with an op table: `{name: async handler(Conn, request)}`.
  `register_op` adds to the table every daemon uses.
- `run(vault)`: the daemon. Ops `prime` (the daemon's warm folds), `ping`, `yield`
  (stop taking connections, drain, release the lock, exit), `mcp` (the MCP relay) and `compact`
  (let go of the index store's connection and the vector maps, so a forget or a rebuild
  in another process finds no reader pinning a WAL frame or a mapped file). It exits on its own
  after IDLE_S with no connection, and when the package on disk is newer than the code it loaded.
- `take_over(vault)`: the app's way in: ask a running daemon to `yield`, wait for the lock.

Frames, payloads and the key are never logged: errors log their type name only."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import socket
import sys
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable
from importlib.metadata import version
from logging.handlers import RotatingFileHandler
from pathlib import Path

import anyio
import anyio.from_thread
import anyio.lowlevel
import anyio.to_thread
from anyio.abc import SocketListener
from anyio.streams.buffered import BufferedByteReceiveStream

from keepfold import atomic, ownerfile, prefetch
from keepfold import brain_proto as proto
from keepfold.brain_proto import BrainPaths, paths, vault_key
from keepfold.codemtime import newest_py

IDLE_S = 20 * 60  # no connection and no call this long: exit
DRAIN_S = 5.0  # after the listener stops, how long calls in flight may finish
CODE_SCAN_S = 30.0  # between two looks at the package's mtime
PRIME_LANES = 2  # hook primes at once
BUDGET_MAX_MS = 3000  # prime_hook.BUDGET: no hook asks for more
SLACK_MS = 1800  # brain_client.SLACK_S: past budget + this, the hook stopped waiting
RING = 50
LOCK_WAIT_S = 2.0  # a new brain waits this long for a lock whose holder shows no brain files
QUIET = (
    anyio.EndOfStream,
    anyio.IncompleteRead,
    anyio.DelimiterNotFound,
    anyio.BrokenResourceError,
    anyio.ClosedResourceError,
    OSError,
    TimeoutError,
)


class Conn:
    """One authenticated connection, handed to an op handler after its op line was read. The
    handler owns it until it returns (an MCP relay keeps it for the whole session)."""

    def __init__(self, stream, buf: BufferedByteReceiveStream, host: Host):
        self.stream, self.buf, self.host = stream, buf, host

    async def send(self, obj: dict) -> None:
        await self.stream.send(proto.line(obj))


OpHandler = Callable[[Conn, dict], Awaitable[None]]
OPS: dict[str, OpHandler] = {}  # added with register_op; every daemon's table starts from it


def register_op(name: str, handler: OpHandler) -> None:
    OPS[name] = handler


def _stderr(msg: str) -> None:
    print(msg, file=sys.stderr)


class Host:
    """The listener: bound and listening from construction, served by `serve` on a loop the
    caller runs (the daemon's main thread) or by `start_thread` on its own thread (the app).
    `ops` is read live, so `register_op` after the start still counts."""

    def __init__(
        self,
        key: bytes,
        ops: dict[str, OpHandler],
        *,
        v: int = proto.V,
        challenge_s: float = proto.CHALLENGE_S,
        op_s: float = proto.OP_S,
        pre_max: int = proto.PRE_AUTH_MAX,
        conn_max: int = proto.CONN_MAX,
        drain_s: float = DRAIN_S,
        extra: dict | None = None,
        warn: Callable[[str], None] = _stderr,
    ):
        self.key, self.ops, self.v, self.extra, self.warn = key, ops, v, extra, warn
        self.challenge_s, self.op_s, self.drain_s = challenge_s, op_s, drain_s
        self.pre_max, self.conn_max = pre_max, conn_max
        self.draining = False
        self.last_active = time.monotonic()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows: no second binder on our port
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((proto.HOST, 0))
            sock.listen(pre_max * 2)
        except BaseException:
            sock.close()
            raise
        self._sock = sock
        self.address = sock.getsockname()
        self.port = self.address[1]
        self._pre = self._all = 0  # touched on the loop thread only
        self._scope: anyio.CancelScope | None = None  # everything
        self._accept: anyio.CancelScope | None = None  # the accept loop alone
        self._token: anyio.lowlevel.EventLoopToken | None = None
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None

    # -- lifecycle -------------------------------------------------------------------------

    async def serve(self) -> None:
        """Accept until `drain` or `close`. After a drain, calls in flight get `drain_s` to
        finish; then everything is cut."""
        self._token = anyio.lowlevel.current_token()
        listener = await SocketListener.from_socket(self._sock)
        with anyio.CancelScope() as self._scope:
            self._ready.set()
            async with anyio.create_task_group() as tg:
                with anyio.CancelScope() as self._accept:
                    if self.draining:
                        self._accept.cancel()
                    async with listener:
                        await listener.serve(self._handle, task_group=tg)
                end = time.monotonic() + self.drain_s
                while self._all and time.monotonic() < end:
                    await anyio.sleep(0.05)
                tg.cancel_scope.cancel()

    def drain(self) -> None:
        """Stop taking connections; `serve` returns once the calls in flight finish. Call it on
        the loop thread (an op handler or a loop task)."""
        self.draining = True
        if self._accept is not None:
            self._accept.cancel()

    def touch(self) -> None:
        self.last_active = time.monotonic()

    @property
    def idle(self) -> bool:
        return self._all == 0

    def start_thread(self, name: str = "keepfold-brain") -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name=name)
        self._thread.start()
        self._ready.wait(10)

    def _run(self) -> None:
        try:
            anyio.run(self.serve)
        except Exception as e:  # noqa: BLE001  (the app runs on without a brain)
            self.warn(f"keepfold brain: stopped ({type(e).__name__})")
            self._sock.close()  # nobody accepts: refuse at once rather than hang clients
        finally:
            self._ready.set()

    def close(self) -> None:
        """Stop listening, cut every connection (a thread started by `start_thread`)."""
        t = self._thread
        if self._scope is not None and t is not None and t.is_alive():
            # the loop ended between the check and the call
            with contextlib.suppress(RuntimeError):
                anyio.from_thread.run_sync(self._scope.cancel, token=self._token)
        if t is not None:
            t.join(5)
        self._sock.close()

    # -- one connection --------------------------------------------------------------------

    async def _handle(self, stream) -> None:
        if self._pre >= self.pre_max or self._all >= self.conn_max:
            await stream.aclose()
            return
        self._pre += 1
        self._all += 1
        pre = True
        self.touch()

        def authed() -> None:
            nonlocal pre
            self._pre -= 1
            pre = False

        try:
            async with stream:
                buf = BufferedByteReceiveStream(stream)
                if not await proto.accept(
                    stream,
                    buf,
                    self.key,
                    v=self.v,
                    challenge_s=self.challenge_s,
                    on_auth=authed,
                    extra=self.extra,
                ):
                    return
                req = await proto.read_op(buf, self.op_s)
                if req is None:
                    return  # an authenticated client that never says what it wants
                op = req.get("op")
                handler = self.ops.get(op) if isinstance(op, str) else None
                if handler is None:
                    await stream.send(proto.line({"ok": False, "why": "op"}))
                    return
                await handler(Conn(stream, buf, self), req)
        except QUIET:
            pass
        except Exception as e:  # noqa: BLE001  (one connection's bug never stops the listener)
            self.warn(f"keepfold brain: a connection failed ({type(e).__name__})")
        finally:
            if pre:
                self._pre -= 1
            self._all -= 1
            self.touch()


# -- the election ---------------------------------------------------------------------------


def _lock(path: Path) -> int | None:
    """The OS lock on byte 0 of `path` (a file nobody else reads: a Windows byte-range lock is
    mandatory), or None when another process holds it. The fd is not inherited by children."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.name == "nt":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


class Election:
    """The winner's hold on one vault's brain files. Whoever holds `fd` is the brain."""

    def __init__(self, vault: Path, files: BrainPaths, fd: int, key: bytes):
        self.vault, self.paths, self.fd, self.key = vault, files, fd, key
        self.started = time.time()

    @classmethod
    def acquire(cls, vault: Path) -> Election | None:
        files = paths(vault_key(vault))
        fd = _lock(files.lock)
        if fd is None:
            return None
        key = os.urandom(32)
        try:
            files.json.unlink(missing_ok=True)  # the last brain's: it is gone, the lock is ours
            atomic.replace(files.key, key)  # mkstemp makes it 0600 (POSIX)
            ownerfile.secure(files.key)  # Windows: only you, SYSTEM and Administrators
        except BaseException:
            os.close(fd)
            raise
        return cls(Path(vault), files, fd, key)

    def publish(self, port: int, code: str = "") -> None:
        """Discovery for clients, after the socket listens: <key>.json, atomically."""
        atomic.replace(
            self.paths.json,
            json.dumps(
                {
                    "v": proto.V,
                    "port": port,
                    "pid": os.getpid(),
                    "vault": str(self.vault),
                    "code": code,
                    "started": self.started,
                }
            ),
            newline=None,
        )

    def release(self) -> None:
        """Remove the files while the lock is still held (so the next winner's files are never
        ours to delete), then let the lock go."""
        for p in (self.paths.json, self.paths.key):
            # a client has it open (Windows): the next winner overwrites it
            with contextlib.suppress(OSError):
                p.unlink(missing_ok=True)
        os.close(self.fd)


def _elect(vault: Path) -> Election | None:
    """`Election.acquire`, with a short wait when the holder shows no brain: a leaving brain's
    release() removes its files before it lets the lock go, so a client that sees no brain and
    starts one races the last close(). A live brain's files make this the real loser at once."""
    from keepfold import brain_client

    end = time.monotonic() + LOCK_WAIT_S
    while (el := Election.acquire(vault)) is None:
        if brain_client._brain(paths(vault_key(vault))) is not None or time.monotonic() >= end:
            return None
        time.sleep(0.02)
    return el


def take_over(vault: Path, *, wait_s: float = 10.0) -> Election | None:
    """The app's election: the lock if it is free; else ask the running daemon to `yield` and
    wait up to `wait_s` for the lock. None when it cannot be had (the holder refuses `yield`, as
    another app's brain does, or does not let go): the app then runs without a brain."""
    from keepfold import brain_client

    if (el := Election.acquire(vault)) is not None:
        return el
    asked = True
    if (c := brain_client.connect(vault, spawn=False, wait_s=0)) is not None:
        with c:
            asked = (c.request({"op": "yield"}) or {}).get("ok") is True
    deadline = time.monotonic() + (wait_s if asked else 0)
    while time.monotonic() < deadline:
        time.sleep(0.05)
        if (el := Election.acquire(vault)) is not None:
            return el
    return None


# -- the ops --------------------------------------------------------------------------------


def _code_mtime() -> float:
    """Newest mtime of the keepfold package's .py files (as tools.restart._code_mtime reads it)."""
    return newest_py(Path(__file__).parent)


def code_id(mtime: float | None = None) -> str:
    """The loaded code's hash: the package version and its newest source file's mtime."""
    m = _code_mtime() if mtime is None else mtime
    return hashlib.sha256(f"{version('keepfold')}:{m}".encode()).hexdigest()[:16]


def prime_op(
    root: Callable[[], Path | None],
    ring: deque,
    run: Callable[[], Callable] | None = None,
    keeper: Callable[[], Callable] | None = None,
) -> OpHandler:
    """The `prime` op for the vault `root()` gives (None: not_ready): `prime` runs on
    PRIME_LANES threads, the answer is sent, and the outcome row goes to `ring` and the vault.
    `run` and `keeper` give the functions at each call, so a caller can swap them (tests)."""
    lane: list[anyio.CapacityLimiter] = []

    async def handler(conn: Conn, req: dict) -> None:
        r = root()
        if r is None:
            await conn.send({"ok": False, "why": "not_ready"})
            return
        if not lane:  # made on the loop that uses it
            lane.append(anyio.CapacityLimiter(PRIME_LANES))
        got, row = await anyio.to_thread.run_sync(
            (run() if run else prime), r, req, limiter=lane[0]
        )
        try:
            await conn.send(got)
            prefetch.schedule(r, req, got)  # only now the answer is out; off this lane
        finally:  # a hook gone by now still leaves its row
            if row is not None:
                ring.append(row)
                await anyio.to_thread.run_sync(keeper() if keeper else keep, r, row)

    return handler


_clock = time.monotonic  # the budget check's clock; tests swap it so a paused runner is not "lost"


def _names_ok(names: object) -> bool:
    """Whether `names` is absent or what `keepfold remote-hook` sends: at most MAX_NAMES label
    slugs."""
    from keepfold.remote.label import MAX_NAMES, NAME_RE

    return names is None or (
        isinstance(names, list)
        and len(names) <= MAX_NAMES
        and all(isinstance(n, str) and NAME_RE.fullmatch(n) for n in names)
    )


def prime(root: Path, req: dict) -> tuple[dict, dict | None]:
    """The answer to one `prime` request for the vault `root`, and its outcome row (None when
    nothing ran)."""
    from keepfold import flags, prime_hook, taint

    raw, client, budget = req.get("raw"), req.get("client"), req.get("budget_ms")
    env = [req.get(k) for k in ("cwd", "project", "vault_env")]
    names = req.get("names")  # a remote client's project names (remote-hook prime), else absent
    if not (
        isinstance(raw, str)
        and isinstance(client, str)
        and all(v is None or isinstance(v, str) for v in env)
        and _names_ok(names)
    ):
        return {"ok": False, "why": "op"}, None
    if not flags.warm_hook():
        return {"ok": False, "why": "hook"}, None
    cwd, project, vault_env = env
    if not ((r := prime_hook.root_for(vault_env or "")) and taint._same_dir(r, root)):
        return {"ok": False, "why": "vault"}, {"c": "vault", "ms": 0}
    if type(budget) is not int or not 0 < budget <= BUDGET_MAX_MS:
        budget = BUDGET_MAX_MS
    rank = flags.prime_rank()
    if rank != "words" and not _warm(root):  # by words this once; the next by meaning
        rank = "words"
    start = _clock()
    out, late = prime_hook.answer(
        raw,
        client,
        dirs=(cwd, project),
        vault_env=vault_env or "",
        budget=budget / 1000,
        mark_first=False,
        rank=rank,
        names=names,
    )
    ms = round((_clock() - start) * 1000)
    c = "lost" if ms > budget + SLACK_MS else "late" if late is not None else "warm"
    return (
        {"ok": True, "out": out, "ms": ms, "late": late is not None, "rank": rank},
        {"c": c, "ms": ms},
    )


_WARMING = threading.Lock()  # one warm-up thread at a time


def _warm(root: Path) -> bool:
    """Has this process loaded the embedder (prime.warm)? If not, start loading the one
    of the vault at `root` on a thread (never a download: semantic.load_embedder fetches
    nothing) and say no, so this prompt ranks by words and does not wait."""
    from keepfold import prime

    if prime.warm():
        return True
    if _WARMING.acquire(blocking=False):
        threading.Thread(
            target=_warm_up, args=(root,), daemon=True, name="keepfold-brain-warm"
        ).start()
    return False


def _warm_up(root: Path) -> None:
    try:
        from keepfold import semantic  # numpy and fastembed: off the prime's path

        semantic.embedder_at(root)
    except Exception as e:  # noqa: BLE001  (a broken model shows in search; prime ranks by words)
        print(f"keepfold brain: warm-up failed ({type(e).__name__})", file=sys.stderr)
    finally:
        _WARMING.release()


def keep(root: Path, row: dict) -> None:
    """One outcome row into the vault's ring file; a vault busy past 1 s skips it."""
    from keepfold import prime_hook

    prime_hook.ring_add(root, row, 1.0)


def ping_op() -> OpHandler:
    async def handler(conn: Conn, req: dict) -> None:
        await conn.send(
            {
                "ok": True,
                "v": proto.V,
                "app": version("keepfold"),
                "code": code_id(),
                "pid": os.getpid(),
            }
        )

    return handler


def compact_op(root: Path) -> OpHandler:
    """The `compact` op: a forget in another process asks the brain to let go of the
    files it holds for `root`: the index store's connection (a reader would pin a WAL frame, so
    no checkpoint could truncate) and the vector maps (a mapped file cannot be replaced on
    Windows). Both open again at the next call, so a client never sees an error. The answer
    carries counts only, and `ls`: this brain reads the local-state pointer (the capability the
    mover of keepfold.localstate_move asks for; an older brain answers without it)."""

    def let_go() -> int:
        from keepfold import index_store, semantic

        n = int(index_store.let_go(root))
        semantic.release(root)
        prefetch.clear(root)  # a forget of another process: nothing kept from before it
        return n

    async def handler(conn: Conn, req: dict) -> None:
        n = await anyio.to_thread.run_sync(let_go)
        from keepfold import localstate

        await conn.send({"ok": True, "store": n, "ls": localstate.PROTOCOL})

    return handler


def _yield_op(host: Host) -> OpHandler:
    async def handler(conn: Conn, req: dict) -> None:
        await conn.send({"ok": True})
        host.drain()

    return handler


# -- the daemon -----------------------------------------------------------------------------


def _logger(key: str) -> logging.Logger:
    """~/.keepfold/logs/brain-<key>.log, rotated; types and counts only."""
    log = logging.getLogger(f"keepfold.brain.{key[:8]}")
    log.setLevel(logging.INFO)
    if not log.handlers:
        try:
            d = proto.home() / "logs"
            d.mkdir(parents=True, exist_ok=True)
            h = RotatingFileHandler(
                d / f"brain-{key}.log", maxBytes=200_000, backupCount=2, encoding="utf-8"
            )
            h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            log.addHandler(h)
        except OSError:  # no log file: the brain runs on
            log.addHandler(logging.NullHandler())
    return log


async def _watch(host: Host, idle_s: float, mtime: float) -> None:
    """Drain on idle and on newer code on disk (the upgrade: proxies fail over)."""
    last_scan = time.monotonic()
    while not host.draining:
        await anyio.sleep(min(1.0, max(idle_s / 4, 0.02)))
        now = time.monotonic()
        if host.idle and now - host.last_active >= idle_s:
            host.drain()
        elif now - last_scan >= CODE_SCAN_S:
            last_scan = now
            if await anyio.to_thread.run_sync(_code_mtime) > mtime + 1:
                host.drain()


async def _signals(host: Host) -> None:
    import signal

    with anyio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as sigs:
        async for _ in sigs:
            host.drain()
            return


async def _serve(host: Host, idle_s: float, mtime: float) -> None:
    async with anyio.create_task_group() as tg:
        tg.start_soon(_watch, host, idle_s, mtime)
        if os.name != "nt" and threading.current_thread() is threading.main_thread():
            # Windows ends us with TerminateProcess: the OS drops the lock
            tg.start_soon(_signals, host)
        await host.serve()
        tg.cancel_scope.cancel()


def _fold_slots(log: logging.Logger, on: bool) -> None:
    """At start the brain may write fold checkpoints (`foldcache.persist`); at shutdown
    it writes what is still dirty (`foldcache.flush`). A cache: a failure never stops the brain."""
    try:
        from keepfold import foldcache

        if on:
            foldcache.persist(True)
        else:
            foldcache.flush()
            foldcache.persist(False)
    except Exception as e:  # noqa: BLE001
        log.warning(
            "fold checkpoints: %s failed (%s)", "start" if on else "flush", type(e).__name__
        )


def _local_state(vault: Path, log: logging.Logger) -> None:
    """After the brain is up: move this computer's own stores out of a vault folder that still
    holds them (keepfold.localstate_move; nothing in a source checkout). Never stops the brain."""
    try:
        from keepfold import localstate_move

        got = localstate_move.auto(vault)
        if got["state"] not in ("skipped", "local", "adopted", "fresh"):
            log.info("local-state %s", got["state"])
    except Exception as e:  # noqa: BLE001  (the stores stay where they are)
        log.warning("local-state failed (%s)", type(e).__name__)


def run(
    vault: Path,
    *,
    ops: dict[str, OpHandler] | None = None,
    idle_s: float = IDLE_S,
    drain_s: float = DRAIN_S,
) -> int:
    """The daemon for `vault`: exit code 0 after a drain or when another brain already holds the
    vault (nothing is bound then), 1 when it could not start."""
    vault = Path(vault)
    if (el := _elect(vault)) is None:
        return 0
    log = _logger(vault_key(vault))
    try:
        mtime = _code_mtime()
        ring: deque[dict] = deque(maxlen=RING)
        table: dict[str, OpHandler] = {}
        host = Host(el.key, table, drain_s=drain_s, warn=log.warning)
        from keepfold import brain_mcp  # the SDK loads at the first `mcp` client, not here

        table.update(
            {
                "prime": prime_op(lambda: vault, ring),
                "ping": ping_op(),
                "yield": _yield_op(host),
                "mcp": brain_mcp.op(vault),
                "compact": compact_op(vault),
                **OPS,
                **(ops or {}),
            }
        )
        el.publish(host.port, code_id(mtime))
        log.info("start pid=%d port=%d", os.getpid(), host.port)
        threading.Thread(
            target=_local_state, args=(vault, log), daemon=True, name="keepfold-brain-local-state"
        ).start()
        _fold_slots(log, True)  # this long-lived process writes the fold checkpoints
        try:
            anyio.run(_serve, host, idle_s, mtime)
        finally:
            host._sock.close()
            _fold_slots(log, False)  # the dirty ones are written before the brain exits
        log.info("stop")
        return 0
    except Exception as e:  # noqa: BLE001  (a daemon that cannot start leaves no files behind)
        log.error("failed (%s)", type(e).__name__)
        return 1
    finally:
        el.release()
        for h in list(log.handlers):  # the log file is not held open past the brain
            h.close()
            log.removeHandler(h)
