"""The team server's MCP mount and prime-hook relay.

`/mcp` (streamable HTTP) and `/api/team/hook` take `Authorization: Bearer kft_…`. Each request:
1. the token is checked (`tokens.Verifier`: team.db, a 1 s cache that any policy change, from
   any process, drops); unknown, expired, revoked, a disabled user or the kill switch → 401 with
   `WWW-Authenticate` (naming the OAuth resource metadata, so an app can sign in by browser:
   oauth.py), and a rate-limited `auth.fail` audit record;
2. `policy.view_for` gives the View (an error → 403);
3. the rest runs inside `seams.acting_as(Caller(principal, view))`.

`/mcp` then goes to the `Registry`: one core `MCPServer` (built by `mcp_server.build_server` on the
member's personal space, with `hooks.TeamHooks`) and its own `StreamableHTTPSessionManager` per
(token id, `X-Keepfold-Instance`), run in the app's lifespan task group. So an `Mcp-Session-Id`
only exists inside one token's server: another token naming it gets 404. At most MAX_PER_TOKEN
servers per token (least recently used closed first), and a server idle for IDLE_S is closed.
An AI app's browser sign-in (oauth.py) is one `tokens` row whose hash each refresh rotates, so
its token id is the grant's: refreshes keep the same server, and the sweep keeps it from the
access token's expiry to the refresh while the grant's refresh token is live.

`Registry.close(token_ids)` is wired to `tokens.on_revoke`: a revoke or the kill switch in this
process ends those servers (and their open streams) at once. A revoke from another process (the
CLI) is refused at the next request by the token check, and the `mcp.sweep` job closes those
servers within SWEEP_S."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
import weakref
from collections import OrderedDict
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

import anyio
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route

from keepfold import seams, taint
from keepfold_business import audit, policy, spaces, tokens
from keepfold_business.hooks import TeamHooks
from keepfold_business.policy import Caller, Denied, Principal, View
from keepfold_business.store import Store
from keepfold_business.store import now as store_now

log = logging.getLogger("keepfold_business.server")

MCP_PATH, HOOK_PATH = "/mcp", "/api/team/hook"
INSTANCE = "x-keepfold-instance"
INSTANCE_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
MAX_PER_TOKEN = 8
IDLE_S = 20 * 60.0
SWEEP_S = 1.0
AUTH_FAIL_EVERY = 10.0  # seconds between two auth.fail records (one per burst)
REALM = 'Bearer realm="keepfold"'
PRM_PATH = "/.well-known/oauth-protected-resource"  # + MCP_PATH: where an app finds oauth.py
HOST_RE = re.compile(r"^[A-Za-z0-9.\-\[\]:]{1,255}$")  # a Host fit to quote back in a URL


@dataclass(eq=False)
class _Entry:
    key: tuple[str, str]
    caller: Caller
    server: object
    mgr: object
    loop: asyncio.AbstractEventLoop | None = None
    stop: anyio.Event | None = None
    last: float = field(default_factory=time.monotonic)
    busy: int = 0
    closed: bool = False
    hooks: object = None  # the server's TeamHooks (rest.py asks it which tools this caller has)


def _finish(e: _Entry) -> None:
    """What the stdio server does when its client goes: close the open session (it commits) and
    save a dirty index snapshot. Runs as the entry's caller; errors by type only."""
    core = e.server.keepfold
    try:
        if core.sessions.current is not None:
            core.sessions.close(summary="auto-closed: client disconnected")
        if (index := core._index) is not None and index.dirty:
            index.save_snapshot()
    except Exception as x:  # noqa: BLE001  (a page's text can be in the message)
        log.error("closing an MCP server failed: %s", type(x).__name__)


class Registry:
    """The per-(token, instance) MCP servers of one app."""

    def __init__(self, root: Path, store: Store, indexes, hooks_cls=TeamHooks):
        self.root, self.store, self.indexes = Path(root).resolve(), store, indexes
        self.hooks_cls = hooks_cls  # rest.py's subclass audits calls as via="rest"
        self._entries: OrderedDict[tuple[str, str], _Entry] = OrderedDict()
        self._lock = threading.Lock()
        self._make: anyio.Lock | None = None
        ref = weakref.ref(self)
        tokens.on_revoke(lambda ids: (r := ref()) is not None and r.close(ids))

    def __len__(self) -> int:
        return len(self._entries)

    def _build(self, p: Principal, view: View, instance: str) -> _Entry:
        """A server for `p` (in a worker thread, inside the request's acting_as: build_server's
        threads keep that context)."""
        from mcp.server.transport_security import TransportSecuritySettings

        from keepfold.mcp_adapter import add_middleware
        from keepfold.mcp_server import build_server
        from keepfold.vault import Vault

        spaces.ensure_personal(self.root, p.user_id)
        hooks = self.hooks_cls(self.root, self.store, p, view, self.indexes)
        server = build_server(Vault(view.personal), "owner", hooks=hooks)
        add_middleware(server, hooks.tools_list)
        # the app's own Host allowlist guards DNS rebinding; the SDK's would refuse team names
        server.streamable_http_app(
            session_idle_timeout=IDLE_S,
            transport_security=(TransportSecuritySettings(enable_dns_rebinding_protection=False)),
        )
        return _Entry(
            (p.token_id or "", instance),
            Caller(p, view),
            server,
            server.session_manager,
            hooks=hooks,
        )

    async def _run(self, e: _Entry, *, task_status=anyio.TASK_STATUS_IGNORED) -> None:
        e.loop, e.stop = asyncio.get_running_loop(), anyio.Event()
        with seams.acting_as(e.caller):
            try:
                async with e.mgr.run():
                    task_status.started()
                    await e.stop.wait()
            finally:
                with anyio.CancelScope(shield=True):
                    await anyio.to_thread.run_sync(_finish, e)

    async def get(self, tg, p: Principal, view: View, instance: str) -> _Entry:
        """The server entry of this token and instance, built and started on first use."""
        key = (p.token_id or "", instance)
        with self._lock:
            if (e := self._entries.get(key)) is not None:
                self._entries.move_to_end(key)
                e.last = time.monotonic()
                return e
        if self._make is None:
            self._make = anyio.Lock()
        async with self._make:  # two first requests at once build one server
            with self._lock:
                e = self._entries.get(key)
            if e is None:
                e = await anyio.to_thread.run_sync(self._build, p, view, instance)
                await tg.start(self._run, e)
                with self._lock:
                    self._entries[key] = e
                    mine = [k for k in self._entries if k[0] == key[0]]
                    old = [self._entries.pop(k) for k in mine[:-MAX_PER_TOKEN]]
                self._stop(old)
        return e

    def _stop(self, entries) -> None:
        for e in entries:
            e.closed = True
            if e.loop is not None and e.stop is not None:
                # any thread: a revoke can be one; a gone loop means nothing runs any more
                with suppress(RuntimeError):
                    e.loop.call_soon_threadsafe(e.stop.set)

    def close(self, token_ids) -> None:
        """End every server (and its sessions and streams) of these tokens now."""
        ids = set(token_ids)
        with self._lock:
            gone = [self._entries.pop(k) for k in [k for k in self._entries if k[0] in ids]]
        self._stop(gone)

    def sweep(self, now: float | None = None) -> int:
        """Close the servers whose token is no longer live, whose user is no longer active or
        that sat idle for IDLE_S; the kill switch closes them all. How many were closed."""
        with self._lock:
            entries = list(self._entries.values())
        if not entries:
            return 0
        now = time.monotonic() if now is None else now
        killed = tokens.killed(self.store)
        live = {} if killed else {t["id"]: t["user_id"] for t in self.store.tokens_list(live=True)}
        if not killed:
            # an app's sign-in (oauth.py: one tokens row per grant, its hash rotated at each
            # refresh) keeps its server from its access token's expiry to its next refresh
            live |= {
                r["id"]: r["user_id"]
                for r in self.store._all(
                    "SELECT t.id, t.user_id FROM tokens t JOIN oauth_codes c ON c.token_id = t.id "
                    "AND c.kind = 'refresh' AND c.used_at IS NULL AND c.expires_at > ? "
                    "WHERE t.revoked_at IS NULL",
                    store_now(),
                )
            }
        active = {u["id"] for u in self.store.users_list("active")}
        stale = {e.key[0] for e in entries if live.get(e.key[0]) not in active}
        idle = [e.key for e in entries if not e.busy and now - e.last > IDLE_S]
        with self._lock:
            gone = [self._entries.pop(k) for k in list(self._entries) if k[0] in stale or k in idle]
        self._stop(gone)
        return len(gone)


# ---- the bearer check ----------------------------------------------------------------------------

_fails: dict[tuple[Path, str], float] = {}


def _unauthorized(root: Path, code: str, given: bool, host: str = "", via: str = "mcp") -> Response:
    t = time.monotonic()
    if t - _fails.get((root, via), -AUTH_FAIL_EVERY) >= AUTH_FAIL_EVERY:
        _fails[root, via] = t
        try:
            audit.record(root, "auth.fail", actor="-", via=via, result="error", meta={"code": code})
        except Exception as e:  # noqa: BLE001
            log.error("audit record failed: %s", type(e).__name__)
    return JSONResponse(
        {"error": "unauthorized", "message": "A valid team token is needed."},
        401,
        headers={
            "WWW-Authenticate": REALM
            + (
                f', resource_metadata="https://{host}{PRM_PATH}{MCP_PATH}"'
                if HOST_RE.fullmatch(host)
                else ""
            )
            + (', error="invalid_token"' if given else "")
        },
    )


def _host(scope) -> str:
    return next((v.decode("latin-1") for k, v in scope.get("headers", ()) if k == b"host"), "")


def _bearer(scope) -> str | None:
    for k, v in scope.get("headers", ()):
        if k == b"authorization":
            scheme, _, raw = v.decode("latin-1").partition(" ")
            return raw.strip() if scheme.lower() == "bearer" and raw.strip() else None
    return None


class _Auth:
    def __init__(self, root: Path, store: Store, via: str = "mcp"):
        self.root, self.store, self.via = Path(root).resolve(), store, via  # via: audit.fail's
        self.verifier = tokens.Verifier(store)

    def _who(self, raw: str, resource: str | None) -> tuple[Principal, View] | Denied:
        try:
            p = self.verifier.principal(raw, resource)
        except Denied as d:
            return d
        try:
            return p, policy.view_for(self.root, p)
        except Exception:  # noqa: BLE001  (any error → 403, design §1.3 step 3)
            return Denied("policy")

    async def check(self, scope) -> tuple[Principal, View] | Response:
        """(Principal, View) of the request's bearer token, or the 401/403 to send."""
        raw, host = _bearer(scope), _host(scope)
        # the URL this token is used at: an AI app's token is bound to one (RFC 8707, oauth.py)
        resource = f"https://{host.lower()}{scope['path']}" if HOST_RE.fullmatch(host) else None
        got = await anyio.to_thread.run_sync(self._who, raw or "", resource)
        if isinstance(got, Denied):
            if got.code == "policy" and raw is not None:
                return JSONResponse({"error": "forbidden"}, 403)
            return await anyio.to_thread.run_sync(
                _unauthorized, self.root, got.code, raw is not None, host, self.via
            )
        scope.setdefault("state", {})["user_id"] = got[0].user_id  # for the access log
        return got


class Dispatcher(_Auth):
    """The `/mcp` endpoint (an ASGI app): bearer → View → acting_as → this token's server."""

    def __init__(self, root: Path, store: Store, registry: Registry):
        super().__init__(root, store)
        self.registry = registry

    async def __call__(self, scope, receive, send) -> None:
        got = await self.check(scope)
        if isinstance(got, Response):
            return await got(scope, receive, send)
        p, view = got
        instance = next(
            (v.decode("latin-1") for k, v in scope["headers"] if k == INSTANCE.encode()), "default"
        )
        if not INSTANCE_RE.match(instance):
            return await PlainTextResponse("Bad X-Keepfold-Instance.", 400)(scope, receive, send)
        with seams.acting_as(Caller(p, view)):
            e = await self.registry.get(scope["app"].state.task_group, p, view, instance)
            if e.closed:  # revoked between the check and here
                return await _unauthorized(self.root, "auth", True, _host(scope))(
                    scope, receive, send
                )
            e.busy += 1
            try:
                await e.mgr.handle_request(scope, receive, send)
            finally:
                e.busy -= 1
                e.last = time.monotonic()


# ---- the prime hook ------------------------------------------------------------------------------


def _hook_answer(root: Path, indexes, p: Principal, view: View, *, raw: str, client: str) -> str:
    """The core prime hook on the member's personal space, plus the shared spaces' prime block
    for a real prompt (the client's prompt event, a valid session id, not a machine line, the
    chat not turned off). Runs as the caller, under the pinned config with `vault:` naming the
    personal space (so the hook's root is that space, never the team root)."""
    from keepfold import prime_hook

    with (
        seams.acting_as(Caller(p, view)),
        taint.pinned({**taint.config(), "vault": str(view.personal)}),
    ):
        spaces.ensure_personal(root, p.user_id)
        out, _late = prime_hook.answer(raw, client, vault_env=str(view.personal))
        n = 0
        try:
            out, n = _add_shared_prime(root, indexes, view, out, raw=raw, client=client)
        except Exception as e:  # noqa: BLE001  (the personal answer stands; the type only)
            log.error("shared prime for the hook failed: %s", type(e).__name__)
    try:
        audit.record(
            root,
            "mcp.read",
            actor=p.user_id,
            via="mcp",
            result="ok",
            meta={"tool": "hook", **({"shared": n} if n else {})},
        )
    except Exception as e:  # noqa: BLE001
        log.error("audit record failed: %s", type(e).__name__)
    return out


def _add_shared_prime(root: Path, indexes, view: View, out: str, *, raw: str, client: str):
    """(the hook output `out` with the shared prime block appended, 1) when this is a real prompt
    and a readable space or connector has a block for it; else (`out`, 0)."""
    from keepfold import idmask, prime_hook
    from keepfold_business import federate

    hook = json.loads(raw)
    ask = prime_hook.CLIENTS[client][1]
    prompt = hook.get("prompt") if isinstance(hook, dict) else None
    got = (
        json.loads(out)
        if out.startswith("{")
        else {"hookSpecificOutput": {"hookEventName": ask, "additionalContext": ""}}
    )
    spec = got.get("hookSpecificOutput")
    if not (_is_real_prompt(hook, prompt, ask, out) and isinstance(spec, dict)):
        return out, 0
    if not (view.read or federate.has_conns(root)):
        return out, 0
    if block := federate.prime_block(view, indexes, prompt):
        spec["additionalContext"] = "\n\n".join(
            filter(None, (spec.get("additionalContext"), idmask.mask(block, idmask.active())))
        )
        return json.dumps(got), 1
    return out, 0


def _is_real_prompt(hook, prompt, ask: str, out: str) -> bool:
    """Is `hook` the client's prompt event for a real prompt: a valid session id, not a machine
    line, and the chat not turned off (`out` is the core hook's answer)?"""
    from keepfold import prime_hook

    return bool(
        isinstance(prompt, str)
        and prompt.strip()
        and hook.get("hook_event_name") == ask
        and isinstance(sid := hook.get("session_id"), str)
        and prime_hook.SID_RE.fullmatch(sid)
        and not prime_hook.MACHINE.match(prompt)
        and prime_hook.OFF_LINE not in out
    )


def routes(root: Path, store: Store, cfg, indexes) -> list:
    """`/mcp` and `/api/team/hook`, with one Registry (as `routes(...)[0].endpoint.registry`
    through the Dispatcher)."""
    from keepfold import prime_hook

    registry = Registry(root, store, indexes)
    mcp = Dispatcher(root, store, registry)
    auth = _Auth(root, store)

    async def hook(request) -> Response:
        got = await auth.check(request.scope)
        if isinstance(got, Response):
            return got
        client = request.query_params.get("client", "claude-code")
        if client not in prime_hook.CLIENTS:
            return PlainTextResponse("Unknown client.", 400)
        raw = (await request.body()).decode("utf-8", "replace")
        answer = partial(_hook_answer, auth.root, indexes, *got, raw=raw, client=client)
        out = await anyio.to_thread.run_sync(answer)
        return PlainTextResponse(out)

    return [
        Route(MCP_PATH, mcp, methods=["GET", "POST", "DELETE"]),
        Route(HOOK_PATH, hook, methods=["POST"]),
    ]


def team_parts(root, cfg) -> tuple[list, list]:
    """The MCP mount, the hook relay, and the sweep job (revoked, disabled and idle servers)."""
    from keepfold_business.server import Job

    store = Store(Path(root))
    r = routes(root, store, cfg, spaces.Indexes(root))
    registry = r[0].endpoint.registry
    return r, [Job("mcp.sweep", registry.sweep, every=SWEEP_S, on_start=False)]
