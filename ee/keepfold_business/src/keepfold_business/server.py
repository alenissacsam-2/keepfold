"""The team server process: `build_app` makes the Starlette app every other task plugs
its routes and jobs into, and `serve` runs it under uvicorn with TLS 1.3 only.

`build_app(root, cfg, routers, jobs)`:
- `routers`: Starlette routes, or lists of them (`web_auth.routes()`, `mcp_mount.routes(...)`);
  the app serves nothing else (deny by default: an unknown path is a plain 404).
- `jobs`: `Job`s, run in the lifespan's task group, each under the pinned config.
- `app.state.task_group` is that group (the MCP session managers start in it), and
  `app.state.root`, `app.state.cfg` are what the app was built with.
Every request first passes the Host allowlist (DNS rebinding), then gets the pinned config for its
duration, a body cap and the security headers."""

from __future__ import annotations

import inspect
import logging
import time
from collections.abc import Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import anyio
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import BaseRoute

from keepfold import taint
from keepfold_business.config import TeamConfig

log = logging.getLogger("keepfold_business.server")
access = logging.getLogger("keepfold_business.access")
PAGES_PATH = "/api/v1/pages/"  # rest.py: GET {PAGES_PATH}{page id}
SHARE_PATH = "/s/"  # share.py: the open page `/s/{token}`

CSP = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
HEADERS = {
    "content-security-policy": CSP,
    "strict-transport-security": "max-age=31536000; includeSubDomains",
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
}
PINNED = {k.encode() for k in HEADERS} - {b"cache-control", b"referrer-policy"}


@dataclass(frozen=True)
class Job:
    """A background task: `fn()` (sync, run in a worker thread, or async) every `every` seconds;
    `every=None` runs it once at start. An error is logged by type only and the job carries on."""

    name: str
    fn: Callable[[], object] | Callable[[], Awaitable[object]]
    every: float | None = None
    on_start: bool = True


def pinned_config(root: Path, cfg: TeamConfig) -> dict:
    """The config every request and job runs under: git off, imports and the night
    pass off, a `vault:` key naming the team root so `cli._init` never moves the service
    account's `~/.keepfold` pointer. ID masking for serving has no switch: it stays on
    (intake masking of shared-space writes follows team.yaml `privacy`, see `queue._hide`)."""
    return {
        "vault": str(root),
        "git": {"enabled": bool(cfg.git), "private_browsing": False},
        "app": {"night": False, "warm_hook": False, "update_check": False},
        "browse": {"cloud_processing": False},
    }


class _TooBig(Exception):
    pass


def _too_large(scope) -> Response:
    """413: JSON for the REST API (`/api/v1/`, rest.py's error shape), plain text elsewhere."""
    if scope["path"].startswith("/api/v1/"):
        return JSONResponse({"error": {"code": "too_large", "message": "Request too large."}}, 413)
    return PlainTextResponse("Request too large.", 413)


def _with_guard_headers(msg: dict) -> dict:
    """An `http.response.start` message with the guard headers added. ASGI names are bytes:
    compare bytes to bytes. A route may set its own cache-control or referrer-policy; the other
    guard headers always win."""
    h = [(k, v) for k, v in msg.get("headers", []) if k.lower() not in PINNED]
    have = {k.lower() for k, _ in h}
    return {
        **msg,
        "headers": h
        + [(k.encode(), v.encode()) for k, v in HEADERS.items() if k.encode() not in have],
    }


def _log_access(scope, status: int, t0: float) -> None:
    """One access line: method, path (never the query), status, user id (a handler sets
    request.state.user_id), and the time taken."""
    uid = (scope.get("state") or {}).get("user_id", "-")
    path = scope["path"]
    if path.startswith(PAGES_PATH):  # the segment is a page id: never in a log
        path = PAGES_PATH + "*"
    elif path.startswith(SHARE_PATH):  # the segment is the link token
        path = SHARE_PATH + "*"
    access.info(
        "%s %s %s %s %dms", scope["method"], path, status, uid, (time.monotonic() - t0) * 1000
    )


class _Guard:
    """Pure ASGI middleware: the pinned config, the body cap and the security headers. Pure ASGI
    (not BaseHTTPMiddleware) so the ContextVar set here reaches the handler's own context."""

    def __init__(self, app, root: Path, cfg: TeamConfig):
        self.app, self.cap, self.pin = app, cfg.max_body_bytes, pinned_config(root, cfg)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started, status, t0 = False, 0, time.monotonic()

        async def send_h(msg):
            nonlocal started, status
            if msg["type"] == "http.response.start":
                started, status = True, msg["status"]
                msg = _with_guard_headers(msg)
            await send(msg)

        declared = next((v for k, v in scope["headers"] if k == b"content-length"), b"0")
        if not declared.isdigit() or int(declared) > self.cap:
            return await _too_large(scope)(scope, receive, send_h)
        seen = 0

        async def receive_c():
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > self.cap:  # a chunked body that never declared its length
                    raise _TooBig
            return msg

        try:
            with taint.pinned(self.pin):
                await self.app(scope, receive_c, send_h)
        except _TooBig:
            if not started:
                await _too_large(scope)(scope, receive, send_h)
        finally:
            _log_access(scope, status, t0)


def _flatten(routers: Iterable) -> list[BaseRoute]:
    out: list[BaseRoute] = []
    for r in routers:
        out.extend([r] if isinstance(r, BaseRoute) else _flatten(r))
    return out


async def _run_job(job: Job, pin: dict) -> None:
    async def once() -> None:
        try:
            with taint.pinned(pin):  # to_thread copies this context into the worker thread
                if inspect.iscoroutinefunction(job.fn):
                    await job.fn()
                else:
                    await anyio.to_thread.run_sync(job.fn)
        except Exception as e:  # the type only: its text can quote a page or a token
            log.error("job %s failed: %s", job.name, type(e).__name__)

    if job.on_start:
        await once()
    while job.every is not None:
        await anyio.sleep(job.every)
        await once()


def build_app(
    root: Path, cfg: TeamConfig, routers: Iterable = (), jobs: Iterable[Job] = ()
) -> Starlette:
    """The Starlette app: the routes of `routers`, the guard, and `jobs` run in its lifespan."""
    root, jobs = Path(root), list(jobs)
    pin = pinned_config(root, cfg)

    @asynccontextmanager
    async def lifespan(app: Starlette):
        async with anyio.create_task_group() as tg:
            app.state.task_group = tg
            for j in jobs:
                tg.start_soon(_run_job, j, pin)
            try:
                yield
            finally:
                tg.cancel_scope.cancel()

    app = Starlette(
        routes=_flatten(routers),
        middleware=[
            Middleware(_Guard, root=root, cfg=cfg),
            Middleware(TrustedHostMiddleware, allowed_hosts=list(cfg.hosts)),
        ],
        lifespan=lifespan,
    )
    app.state.root, app.state.cfg = root, cfg
    return app


# ---- serve ---------------------------------------------------------------------------------------

PARTS = (
    "web_auth",
    "mcp_mount",
    "rest",
    "oauth",
    "web_member",
    "web_admin",
    "web_home",
    "license",
    "audit",
    "cascade",
    "spaces",
    "webhooks",
    "onboarding",
    "share",
    "conn",
    "scim",
    "teamimport",
)


def collect(root: Path, cfg: TeamConfig) -> tuple[list, list[Job]]:
    """The routes and jobs of every task module that has landed. Each module offers
    `team_parts(root, cfg) -> (routes, jobs)` (either may be empty); one that is not there yet, or
    has no such function, is skipped, so the server runs with whatever is built."""
    import importlib

    routes: list = []
    jobs: list[Job] = []
    for name in PARTS:
        try:
            fn = getattr(importlib.import_module(f"keepfold_business.{name}"), "team_parts", None)
        except ImportError as e:
            if e.name != f"keepfold_business.{name}":
                raise
            continue
        if fn is not None:
            r, j = fn(root, cfg)
            routes += list(r)
            jobs += list(j)
    return routes, jobs


def issuer_is_private(url: str) -> bool:
    """Does the host of `url` (an OIDC issuer) resolve only to private addresses? Unresolvable, or
    no host: not private (fail closed). It asks the OS resolver, the one lookup zero egress
    allows."""
    import socket
    from urllib.parse import urlsplit

    from keepfold.egress import is_private

    host = urlsplit(url).hostname
    if not host:
        return False
    if is_private(host):
        return True
    try:
        found = {a[4][0] for a in socket.getaddrinfo(host, None)}
    except OSError:
        return False
    return bool(found) and all(is_private(a) for a in found)


def _log_to_file(root: Path) -> None:
    """server/logs/server.log: method, path, status, user id, ms, and errors by type only."""
    path = Path(root) / "server" / "logs" / "server.log"
    h = logging.FileHandler(path, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    for name in ("keepfold_business.access", "keepfold_business.server"):
        lg = logging.getLogger(name)
        lg.setLevel(logging.INFO)
        for old in [x for x in lg.handlers if isinstance(x, logging.FileHandler)]:
            lg.removeHandler(old)  # a second serve in one process (tests) logs to its own root
            old.close()
        lg.addHandler(h)


def uvicorn_config(
    app, cfg: TeamConfig, material, *, host: str | None = None, port: int | None = None
):
    """uvicorn's settings: TLS 1.3 only, its own access log off (ours is the middleware's)."""
    import uvicorn

    from keepfold_business import tls

    return uvicorn.Config(
        app,
        host=host or cfg.bind,
        port=cfg.port if port is None else port,
        ssl_certfile=str(material.cert),
        ssl_keyfile=str(material.key),
        ssl_context_factory=tls.ssl_context_factory,
        log_config=None,
        access_log=False,
        server_header=False,
    )


def serve(
    root: Path, *, accept_unencrypted_disk: bool = False, runner=None, system=None, run: bool = True
) -> int:
    """Run the team server on `root` until stopped. Returns 2 when the team root or its settings
    are unusable, 3 when a check refuses to start (an unencrypted disk without the flag; a cloud
    model or an outside OIDC issuer under zero egress). `runner`/`system` fake the disk probe;
    `run=False` does every check and builds the app without listening (tests)."""
    import typer

    from keepfold import egress, fde
    from keepfold_business import config as cfgmod
    from keepfold_business import root as rootmod
    from keepfold_business import tls

    root = Path(root).resolve()
    if not (root / "server").is_dir():
        typer.echo(f"{root} is not a team root: run `keepfold business init {root}`.", err=True)
        return 2
    try:
        cfg = cfgmod.load(root)
    except cfgmod.ConfigError as e:
        typer.echo(f"Cannot start: {e}", err=True)
        return 2
    _log_to_file(root)
    problems = rootmod.disks(root, cfg, runner or fde.run, system)
    if problems and not _disk_accepted(problems, accept_unencrypted_disk):
        return 3
    try:  # after the disk check: a private key is never made on a disk that is refused
        material = tls.ensure(root, cfg)
    except (cfgmod.ConfigError, OSError, ValueError) as e:
        typer.echo(f"Cannot start: {e}", err=True)
        return 2
    guard = None
    if cfg.zero_egress:
        if refusal := _zero_egress_refusal(cfg):
            typer.echo(refusal, err=True)
            return 3
        guard = egress.guard()
    try:
        return _run(root, cfg, material, unencrypted_disk=bool(problems), run=run)
    finally:
        if guard:
            guard.release()


def _disk_accepted(problems: list[str], accept: bool) -> bool:
    """May the server start despite these disk `problems`? Says why not, or warns that it runs
    on an unencrypted disk because the operator passed the flag."""
    import typer

    if not accept:
        typer.echo(
            "Refusing to start:\n  "
            + "\n  ".join(problems)
            + "\nFix that, or pass --accept-unencrypted-disk (audited).",
            err=True,
        )
        return False
    typer.echo(
        "WARNING: running on an UNENCRYPTED disk (--accept-unencrypted-disk). "
        "Anyone with the disk or a backup can read every space.",
        err=True,
    )
    log.warning("server started with an unencrypted disk accepted")
    return True


def _zero_egress_refusal(cfg: TeamConfig) -> str | None:
    """Why the server must not start under zero egress (a cloud model, or an OIDC issuer outside
    the private network), or None."""
    if cfg.cloud_model:
        return "Refusing to start: zero_egress is on and team.yaml names a cloud model."
    for p in cfg.oidc:
        issuer = p.get("issuer", "") if isinstance(p, dict) else ""
        if not issuer_is_private(issuer):
            return (
                "Refusing to start: zero_egress is on and an OIDC issuer is outside "
                "the private network."
            )
    return None


def _run(root: Path, cfg: TeamConfig, material, *, unencrypted_disk: bool, run: bool) -> int:
    """Build the app and, unless `run` is False, serve it under uvicorn, auditing start and stop."""
    import uvicorn

    from keepfold_business import root as rootmod

    routes, jobs = collect(root, cfg)
    app = build_app(root, cfg, routes, jobs)
    if not run:
        return 0
    rootmod.audit(root, "server.start", unencrypted_disk=unencrypted_disk)
    try:
        uvicorn.Server(uvicorn_config(app, cfg, material)).run()
    finally:
        rootmod.audit(root, "server.stop")
    return 0
