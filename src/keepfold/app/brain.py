"""The brain listener (D12 B1): a TCP port on 127.0.0.1 where hooks (and later the MCP proxy)
reach the running app. Loopback is shared by every user on the PC, so nothing is served before
a mutual HMAC challenge keyed by the app's per-launch token (kept in app.json, owner-only).

Frames are one UTF-8 JSON object per line:
1. server, on accept: {"keepfold": "brain", "v": [1], "n": <64 hex>}
2. client, within CHALLENGE_S, at most HELLO_MAX bytes:
   {"v": 1, "n": <64 hex>, "mac": hex HMAC-SHA256(key, "c\\n" + n_server + "\\n" + n_client)}
3. server: {"ok": true, "mac": hex HMAC-SHA256(key, "s\\n" + n_client + "\\n" + n_server),
   "app": <version>}, or {"ok": false, "why": "auth" | "version"} and close. A line that is not
   a JSON object (an HTTP request, say) is closed with no answer.
4. client checks the mac, then sends one op line (at most OP_MAX bytes, within OP_S of the
   server's ok, or a silent close); any op but `prime` gets {"ok": false, "why": "op"}.

D12 B2, `prime` (keepfold.brain_client sends it for `keepfold prime-hook`):
   {"op": "prime", "client", "raw": the hook's stdin, "cwd", "project", "vault_env" (the hook
   process's cwd, CLAUDE_PROJECT_DIR and KEEPFOLD_VAULT), "budget_ms"} is answered
   {"ok": true, "out": prime_hook.run's stdout, "ms", "late", "rank"}, run here on PRIME_LANES
   threads (so it gets this process's warm folds), the chat marked primed only once it is
   served. D12 B4: `rank` is "meaning" when `prime.rank` says so and this app's embedder is
   loaded; else "words" (a cold hook's order, byte for byte), and a first "meaning" prompt
   starts the warm-up for the next one. Before
   anything runs it may be refused, and the hook then takes the cold path:
   {"ok": false, "why": "not_ready" (no vault getter), "hook" (app.warm_hook off), "vault" (the
   hook's vault is not app.root) or "op" (a malformed request)}.
   Each answer adds an outcome row {"c": warm|late|lost|vault, "ms"} to `ring` (RING rows) and
   to the vault's prime_hook.RING (through keepfold.vault), where cold hooks add theirs: no
   prompt text, no ids, no paths. `outcomes` gives Status the rows.

~/.keepfold/brain.json {port, v, pid, hook} is discovery only and never holds the key; `hook` is
true when this app can prime (a vault getter) and app.warm_hook is on. Frames, payloads and the
key are never logged: errors log their type name only."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

import anyio
import anyio.from_thread
import anyio.lowlevel
import anyio.to_thread
from anyio.abc import SocketListener, SocketStream
from anyio.streams.buffered import BufferedByteReceiveStream

HOST = "127.0.0.1"
V = 1
PRE_AUTH_MAX = 8  # sockets that have not passed the challenge yet
CONN_MAX = 64  # sockets in all
CHALLENGE_S = 2.0  # from accept to the client's answer (anyio's clock is monotonic)
HELLO_MAX = 1024  # the client's challenge line
OP_MAX = 1 << 20  # an op line
OP_S = 5.0  # from the server's ok to the end of the op line
_HEX64 = re.compile(r"[0-9a-f]{64}")
PRIME_LANES = 2  # hook primes at once
BUDGET_MAX_MS = 3000  # prime_hook.BUDGET: no hook asks for more
SLACK_MS = 1800  # brain_client.SLACK_S: past budget + this, the hook stopped waiting
RING = 50
LIVE: Brain | None = None  # the newest running Brain, for Status's ring (`outcomes`)
_QUIET = (anyio.EndOfStream, anyio.IncompleteRead, anyio.DelimiterNotFound,
          anyio.BrokenResourceError, anyio.ClosedResourceError, OSError, TimeoutError)


def brain_file() -> Path:
    return Path.home() / ".keepfold" / "brain.json"


def mac(key: bytes, label: str, first: str, second: str) -> str:
    return hmac.new(key, f"{label}\n{first}\n{second}".encode(), hashlib.sha256).hexdigest()


def _line(obj: dict) -> bytes:
    return json.dumps(obj, separators=(",", ":")).encode() + b"\n"


def _parse(raw: bytes) -> dict | None:
    try:
        obj = json.loads(raw)
    except ValueError:  # an HTTP request line, binary noise, bad UTF-8
        return None
    return obj if isinstance(obj, dict) else None


class Brain:
    """The listener, serving on its own thread from construction until `close`."""

    def __init__(self, token: str, *, root: Callable[[], Path | None] | None = None,
                 challenge_s: float = CHALLENGE_S, op_s: float = OP_S):
        """`root` gives the app's vault (app.root) at each prime; without it `prime` is not
        ready and brain.json says `hook: false`."""
        self.key = token.encode()
        self.root = root
        self.ring: deque[dict] = deque(maxlen=RING)  # outcome rows, newest last
        self.challenge_s = challenge_s
        self.op_s = op_s
        self.app_version = version("keepfold")
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows: no second binder on our port
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((HOST, 0))
            sock.listen(PRE_AUTH_MAX * 2)
        except BaseException:
            sock.close()
            raise
        self._sock = sock
        self.address = sock.getsockname()
        self.port = self.address[1]
        self._pre = self._all = 0  # touched on the loop thread only
        self._scope: anyio.CancelScope | None = None
        self._token: anyio.lowlevel.EventLoopToken | None = None
        self._lane: anyio.CapacityLimiter | None = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="keepfold-brain")
        self._thread.start()
        self._ready.wait(10)
        global LIVE
        LIVE = self
        try:
            if self._thread.is_alive():  # never point hooks at a listener that died at start
                self._save()
        except OSError:  # no discovery file: hooks take today's cold path
            print("keepfold brain: brain.json not written", file=sys.stderr)

    # -- discovery -------------------------------------------------------------------------

    def _save(self) -> None:
        from keepfold import atomic, flags
        p = brain_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        # owner-only: atomic.replace's temp file is created 0600 (POSIX); on Windows the
        # profile's inherited ACL guards it, as it does app.json
        atomic.replace(p, json.dumps({"port": self.port, "v": [V], "pid": os.getpid(),
                                      "hook": self.root is not None and flags.warm_hook()}),
                       newline=None)

    def _drop(self) -> None:
        try:
            s = json.loads(brain_file().read_text(encoding="utf-8"))
            if s.get("pid") == os.getpid() and s.get("port") == self.port:  # never another app's
                brain_file().unlink()
        except (OSError, ValueError, AttributeError):
            pass

    # -- lifecycle -------------------------------------------------------------------------

    def _run(self) -> None:
        try:
            anyio.run(self._main)
        except Exception as e:  # noqa: BLE001  (the app runs on without a brain)
            print(f"keepfold brain: stopped ({type(e).__name__})", file=sys.stderr)
            self._sock.close()  # nobody accepts: refuse at once rather than hang clients
        finally:
            self._ready.set()

    async def _main(self) -> None:
        self._token = anyio.lowlevel.current_token()
        self._lane = anyio.CapacityLimiter(PRIME_LANES)
        listener = await SocketListener.from_socket(self._sock)
        with anyio.CancelScope() as self._scope:
            self._ready.set()
            async with listener:
                await listener.serve(self._handle)

    def close(self) -> None:
        """Stop listening, cut every connection and remove brain.json."""
        global LIVE
        if LIVE is self:
            LIVE = None
        self._drop()
        if self._scope is not None and self._thread.is_alive():
            try:
                anyio.from_thread.run_sync(self._scope.cancel, token=self._token)
            except RuntimeError:  # the loop ended between the check and the call
                pass
        self._thread.join(5)
        self._sock.close()

    # -- one connection --------------------------------------------------------------------

    async def _handle(self, stream: SocketStream) -> None:
        if self._pre >= PRE_AUTH_MAX or self._all >= CONN_MAX:
            await stream.aclose()
            return
        self._pre += 1
        self._all += 1
        pre = True
        try:
            async with stream:
                buf = BufferedByteReceiveStream(stream)
                n_s = secrets.token_hex(32)
                with anyio.move_on_after(self.challenge_s) as cut:
                    await stream.send(_line({"keepfold": "brain", "v": [V], "n": n_s}))
                    raw = await buf.receive_until(b"\n", HELLO_MAX)
                if cut.cancelled_caught:
                    return
                hello = _parse(raw)
                if hello is None:
                    return  # a silent close: no answer to an HTTP request or noise
                n_c, got = hello.get("n"), hello.get("mac")
                if not (isinstance(n_c, str) and _HEX64.fullmatch(n_c) and isinstance(got, str)
                        and hmac.compare_digest(got.encode(),
                                                mac(self.key, "c", n_s, n_c).encode())):
                    await stream.send(_line({"ok": False, "why": "auth"}))
                    return
                if hello.get("v") != V:
                    await stream.send(_line({"ok": False, "why": "version"}))
                    return
                self._pre -= 1
                pre = False
                await stream.send(_line({"ok": True, "mac": mac(self.key, "s", n_c, n_s),
                                         "app": self.app_version}))
                with anyio.move_on_after(self.op_s) as cut:
                    raw = await buf.receive_until(b"\n", OP_MAX)
                if cut.cancelled_caught:
                    return  # an authenticated client that never says what it wants
                req = _parse(raw)
                if req is None:
                    return
                if req.get("op") != "prime":
                    await stream.send(_line({"ok": False, "why": "op"}))
                    return
                root = self.root() if self.root is not None else None
                if root is None:
                    await stream.send(_line({"ok": False, "why": "not_ready"}))
                    return
                got, row = await anyio.to_thread.run_sync(prime, root, req, limiter=self._lane)
                try:
                    await stream.send(_line(got))
                finally:  # a hook gone by now still leaves its row
                    if row is not None:
                        self.ring.append(row)
                        await anyio.to_thread.run_sync(keep, root, row)
        except _QUIET:
            pass
        except Exception as e:  # noqa: BLE001  (one connection's bug never stops the listener)
            print(f"keepfold brain: a connection failed ({type(e).__name__})", file=sys.stderr)
        finally:
            if pre:
                self._pre -= 1
            self._all -= 1


def prime(root: Path, req: dict) -> tuple[dict, dict | None]:
    """The answer to one `prime` request for the app's vault `root`, and its outcome row (None
    when nothing ran)."""
    from keepfold import flags, prime_hook, taint

    raw, client, budget = req.get("raw"), req.get("client"), req.get("budget_ms")
    env = [req.get(k) for k in ("cwd", "project", "vault_env")]
    if not (isinstance(raw, str) and isinstance(client, str)
            and all(v is None or isinstance(v, str) for v in env)):
        return {"ok": False, "why": "op"}, None
    if not flags.warm_hook():
        return {"ok": False, "why": "hook"}, None
    cwd, project, vault_env = env
    if not ((r := prime_hook.root_for(vault_env or "")) and taint._same_dir(r, root)):
        return {"ok": False, "why": "vault"}, {"c": "vault", "ms": 0}
    if type(budget) is not int or not 0 < budget <= BUDGET_MAX_MS:
        budget = BUDGET_MAX_MS
    rank = flags.prime_rank()
    if rank != "words" and not _warm(root):  # D12 B4: by words this once; the next by meaning
        rank = "words"
    start = time.monotonic()
    out, late = prime_hook.answer(raw, client, dirs=(cwd, project), vault_env=vault_env or "",
                                  budget=budget / 1000, mark_first=False, rank=rank)
    ms = round((time.monotonic() - start) * 1000)
    c = "lost" if ms > budget + SLACK_MS else "late" if late is not None else "warm"
    return ({"ok": True, "out": out, "ms": ms, "late": late is not None, "rank": rank},
            {"c": c, "ms": ms})


_WARMING = threading.Lock()  # one warm-up thread at a time


def _warm(root: Path) -> bool:
    """D12 B4: has this app loaded the embedder (prime.warm)? If not, start loading the one of
    the vault at `root` on a thread (never a download: semantic.load_embedder fetches nothing)
    and say no, so this prompt ranks by words and does not wait."""
    from keepfold import prime

    if prime.warm():
        return True
    if _WARMING.acquire(blocking=False):
        threading.Thread(target=_warm_up, args=(root,), daemon=True,
                         name="keepfold-brain-warm").start()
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


def outcomes(root: Path) -> list[dict]:
    """The prompt hook's outcome rows for the vault `root`, oldest first: the running app's
    when it serves `root` and holds any, else the vault's ring file."""
    from keepfold import prime_hook, taint

    b = LIVE
    if b is not None and b.ring and b.root is not None and (r := b.root()) is not None and \
            taint._same_dir(r, root):
        return list(b.ring)
    return prime_hook.ring(root)
