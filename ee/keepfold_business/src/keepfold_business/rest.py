"""The team server's REST API (`/api/v1/*`): the member tools over plain JSON, for scripts and the
SDKs in `sdk/`.

One code path. A REST call runs the same tool as an MCP call by the same token: `Registry.get` gives
the token's own core `MCPServer` (built as `Registry._build` builds it, `TeamHooks` and all), and
the call goes to that server's `call_tool`, under `seams.acting_as(Caller(principal, view))`. So the
View, the queue for shared writes, ID masking, the app policy, the kill switch, the audit and the
`<untrusted_note>` wrapping apply unchanged. REST has its own server per token (instance `rest`), so
a script never shares a study session with the member's AI app; the same registry rules apply
(a revoke closes it, the sweep job drops an idle one).

Bearer only. The token is checked by the same `_Auth.check` as `/mcp` (401 with `WWW-Authenticate`,
a rate-limited `auth.fail` record, now `via=rest`). Cookies are never read here, so there is no CSRF
surface, and no `Access-Control-*` header is ever sent: a page on another origin cannot read a
reply. An AI app's OAuth access token is bound to this server's `/mcp` URL, so `_Auth.check` is
asked about the real path and refuses it here (401), as it does at the prime hook. The REST API
takes the team tokens made in the CLI or the web page, which are bound to no resource.

  POST /api/v1/tools/{name}   JSON object = the tool's arguments; {"result": <the tool's result>}
  GET  /api/v1/find           keepfold_find (q, limit, where, since, until, source, space)
  GET  /api/v1/pages/{ref}    keepfold_read (a bare id or @space/id)
  GET  /api/v1/me             the caller's user id, role and the spaces they read and write
  GET  /api/v1/openapi.json   OpenAPI 3.1 from the tools' input schemas

A call names its program in `X-Keepfold-Client` (as an MCP client does in `clientInfo.name`): the
member's app profiles (which of their personal pages that program may see) match on it. Without
one the name is "keepfold-rest", which no default profile matches, so a script sees the shared
spaces and the pinned core page only until the member's profile names it.

Errors are `{"error": {"code", "message"}}`: 400 bad arguments, 401, 403, 404, 413 (the server's
body cap, answered in server._Guard before any route), 429 (+ Retry-After), 503. A tool's own
error result keeps its code; a page that is missing, forbidden or in a space the caller cannot
see, an unknown tool and an unknown route all answer the same 404 (no oracle)."""

from __future__ import annotations

import copy
import json
import logging
import re
import time
from functools import partial
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from types import SimpleNamespace

import anyio
from mcp.server.mcpserver import Context
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from keepfold import seams
from keepfold_business import local_auth, spaces
from keepfold_business.hooks import TeamHooks
from keepfold_business.mcp_mount import Registry, _Auth, _host, _unauthorized
from keepfold_business.policy import Caller, Denied, Principal, View

log = logging.getLogger("keepfold_business.server")

API = "/api/v1"
INSTANCE = "rest"  # the Registry instance of every REST server (the MCP default is "default")
RATE_PER_MIN = 120  # calls per token per minute (counted per Rest object, key "rest:<token id>")
CLIENT_HEADER = "x-keepfold-client"  # names the calling program for the member's app profile
CLIENT_RE = re.compile(r"^[A-Za-z0-9._ -]{1,64}$")
DEFAULT_CLIENT = "keepfold-rest"  # no profile names it: the "unknown" one, the pinned core only
STATUS = {
    "invalid_argument": 400,
    "unknown_id": 404,
    "not_allowed": 403,
    "app_policy": 403,
    "denied": 401,
    "vault_locked": 503,
    "vault_upgrading": 503,
    "not_available": 503,
}  # any other tool error code: 400
NOT_FOUND = {"error": {"code": "not_found", "message": "Not found."}}
SPACE_HELP = (
    "A shared space to save into (or to search) instead of your own Keepfold; "
    "GET /api/v1/me lists the spaces you may write."
)
STUDY = "keepfold_write"  # listed to the "five" profile only: not part of the REST surface


class RestHooks(TeamHooks):
    """TeamHooks whose audit records say `via=rest` (the same record in every other way)."""

    VIA = "rest"


class RestContext(Context):
    """The SDK context of a call that came over REST: no connection, so no session to ask the user
    anything (a tool that would ask answers as it does for a client with no form support), and the
    client name the tools match against the member's app profiles (`clientInfo.name` over MCP)."""

    _client: str

    def __init__(self, server, client: str):
        super().__init__(mcp_server=server)
        self._client = client

    @property
    def session(self):
        """A stand-in session: it names the client and cannot send a request to the user."""
        return SimpleNamespace(
            client_params=SimpleNamespace(client_info=SimpleNamespace(name=self._client)),
            can_send_request=False,
            client_capabilities=None,
        )

    @property
    def client_capabilities(self):
        """None: a REST call has no client capabilities."""
        return None


def _err(code: str, message: str, status: int, **more) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, **more}}, status)


def _not_found() -> JSONResponse:
    return JSONResponse(NOT_FOUND, 404)


def _wire(out: dict) -> Response:
    """A tool's result dict as the REST answer; an error result as its status."""
    err = out.get("error")
    if not err:
        return JSONResponse({"result": out})
    code = str(err)
    status = STATUS.get(code, 400)
    if status == 404:
        return _not_found()
    resp = _err(
        code,
        str(out.get("message") or code),
        status,
        **({"next": out["next"]} if isinstance(out.get("next"), str) else {}),
    )
    if status == 401:
        resp.headers["WWW-Authenticate"] = 'Bearer realm="keepfold", error="invalid_token"'
    return resp


def _result_dict(res) -> dict:
    """The dict a tool returned, out of the SDK's CallToolResult (as an MCP client reads it)."""
    if res.structured_content is not None:
        return res.structured_content
    return json.loads(res.content[0].text)


def exposed(server) -> dict[str, dict]:
    """{tool: input schema} of what the REST API serves: what tools/list gives a client with no
    profile (the "all" one), so not keepfold_write and not the unlisted study tools."""
    from keepfold import profiles
    from keepfold.mcp_adapter import input_schemas

    skip = {STUDY, *profiles.unlisted()}
    return {n: s for n, s in input_schemas(server).items() if n not in skip}


class Rest(_Auth):
    """The REST API's gate and tool calls: the MCP mount's token check plus a rate limit."""

    def __init__(self, root: Path, store, registry: Registry):
        super().__init__(root, store, via="rest")
        self.registry = registry
        self.rate = local_auth.Limiter(limit=RATE_PER_MIN, window=60.0)
        self._docs: dict[frozenset, dict] = {}
        self._schemas: dict[str, dict] | None = None

    # ---- the gate: bearer, rate limit, this token's server ---------------------------------------

    async def gate(self, request: Request):
        """(principal, view, entry) of a request that may go on, or the response to send."""
        scope = request.scope
        scope.setdefault("state", {})  # check() sets the user id for the access log in it
        got = await self.check(scope)  # the real path: an app's OAuth token is bound to /mcp only
        if isinstance(got, Response):
            return self._shaped(got)
        p, view = got
        if not self.rate.allow(f"rest:{p.token_id}"):
            return self._limited()
        return p, view

    @staticmethod
    def _shaped(r: Response) -> Response:
        """`check`'s 401 or 403 in the REST error shape (the status and WWW-Authenticate kept)."""
        out = (
            _err("unauthorized", "A valid team token is needed.", 401)
            if r.status_code == 401
            else _err("forbidden", "This token may not use the team server.", 403)
        )
        if "www-authenticate" in r.headers:
            out.headers["WWW-Authenticate"] = r.headers["www-authenticate"]
        return out

    @staticmethod
    def _limited() -> JSONResponse:
        r = _err("rate_limited", "Too many requests. Wait a minute.", 429)
        r.headers["Retry-After"] = "60"
        return r

    async def entry(self, request: Request, p: Principal, view: View):
        """The token's own core server (a registry entry), or the 401 for a token just revoked."""
        e = await self.registry.get(request.app.state.task_group, p, view, INSTANCE)
        if e.closed:  # revoked between the check and here
            return self._shaped(
                await anyio.to_thread.run_sync(
                    _unauthorized, self.root, "auth", True, _host(request.scope), "rest"
                )
            )
        return e

    # ---- one tool call ---------------------------------------------------------------------------

    async def call(self, request: Request, name: str, args: dict, got=None) -> Response:
        """Run tool `name` with `args` as the token's user (`got`: the gate's result, if run)."""
        got = got or await self.gate(request)  # `got`: the caller already ran the gate
        if isinstance(got, Response):
            return got
        p, view = got
        with seams.acting_as(Caller(p, view)):
            e = await self.entry(request, p, view)
            if isinstance(e, Response):
                return e
            client = request.headers.get(CLIENT_HEADER, "")
            ctx = RestContext(e.server, client if CLIENT_RE.fullmatch(client) else DEFAULT_CLIENT)
            tools = exposed(e.server)
            if name not in tools:
                return _not_found()
            props = tools[name].get("properties", {})
            if unknown := sorted(set(args) - set(props)):
                return _err(
                    "invalid_argument",
                    unknown_text(name, unknown, props),
                    400,
                    next="Fix the call as the message says and retry.",
                )
            e.busy += 1
            try:
                return _wire(_result_dict(await e.server.call_tool(name, args, ctx)))
            except Exception as x:  # noqa: BLE001  (the type only: its text can quote a page)
                return self._failed(x)
            finally:
                e.busy -= 1
                e.last = time.monotonic()

    @staticmethod
    def _failed(x: Exception) -> Response:
        from mcp.server.mcpserver.exceptions import ToolError

        if isinstance(x, ToolError):  # the SDK's own validation of the arguments' types
            return _err(
                "invalid_argument",
                "The arguments do not fit the tool's schema.",
                400,
                next="Fix the call as the schema says and retry.",
            )
        log.error("a REST tool call failed: %s", type(x).__name__)
        return _err("error", "The call failed.", 500)

    # ---- openapi ---------------------------------------------------------------------------------

    def openapi(self, server, off: frozenset[str]) -> dict:
        """The OpenAPI document for the tools the caller's app has not had turned off (`off`)."""
        if self._schemas is None:
            schemas = copy.deepcopy(exposed(server))
            for s in schemas.values():  # the live text names the first caller's spaces
                if isinstance(s.get("properties", {}).get("space"), dict):
                    s["properties"]["space"]["description"] = SPACE_HELP
            self._schemas = schemas
        names = frozenset(self._schemas) - off
        if (doc := self._docs.get(names)) is None:
            doc = self._docs[names] = _openapi({n: self._schemas[n] for n in sorted(names)})
        return doc


def unknown_text(name: str, unknown: list[str], props: dict) -> str:
    """The message the MCP mount gives for the same call (mcp_adapter.add_contract)."""
    from keepfold.mcp_adapter import _shown

    return (
        f"{name} has no argument{'s' * (len(unknown) > 1)} {_shown(unknown)}; "
        f"its arguments are: {', '.join(props) or 'none'}."
    )


def _openapi(tools: dict[str, dict]) -> dict:
    """The OpenAPI 3.1 document for `tools` (the tool routes, then find, pages and me)."""
    try:
        ver = version("keepfold")
    except PackageNotFoundError:
        ver = "0"
    responses = _responses()
    paths = {
        f"{API}/tools/{n}": {
            "post": {
                "operationId": n,
                "summary": f"Run {n}",
                "security": [{"bearer": []}],
                "requestBody": {"required": True, "content": {"application/json": {"schema": s}}},
                "responses": responses,
            }
        }
        for n, s in tools.items()
    }
    get = {"security": [{"bearer": []}], "responses": responses}
    if "keepfold_find" in tools:
        paths[f"{API}/find"] = {"get": {**get, "operationId": "find", "parameters": _FIND_PARAMS}}
    if "keepfold_read" in tools:
        paths[f"{API}/pages/{{ref}}"] = {
            "get": {**get, "operationId": "page", "parameters": [_REF_PARAM]}
        }
    paths[f"{API}/me"] = {"get": {**get, "operationId": "me"}}
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Keepfold team REST API",
            "version": ver,
            "description": "The member tools over JSON. Bearer token only.",
        },
        "paths": paths,
        "components": {
            "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}},
            "schemas": {"Error": _ERROR_SCHEMA},
        },
    }


def _responses() -> dict:
    """The responses every operation lists: 200 with the tool's result, and the error statuses."""
    err = {
        "description": "An error",
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}},
    }
    ok = {
        "200": {
            "description": "The tool's result",
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "required": ["result"],
                        "properties": {"result": {"type": "object"}},
                    }
                }
            },
        }
    }
    return {**ok, **dict.fromkeys(("400", "401", "403", "404", "429"), err)}


def _query_param(name: str, description: str) -> dict:
    return {
        "name": name,
        "in": "query",
        "required": False,
        "schema": {"type": "string"},
        "description": description,
    }


_FIND_PARAMS = [
    _query_param("q", "The search text."),
    {**_query_param("limit", "At most this many hits."), "schema": {"type": "integer"}},
    _query_param("where", "A field filter."),
    _query_param("since", "From this day."),
    _query_param("until", "To this day."),
    _query_param("source", "Only this source."),
    _query_param("space", "One shared space, or 'personal'."),
]
_REF_PARAM = {
    "name": "ref",
    "in": "path",
    "required": True,
    "schema": {"type": "string"},
    "description": "A page id, or @space/id.",
}
_ERROR_SCHEMA = {
    "type": "object",
    "required": ["error"],
    "properties": {
        "error": {
            "type": "object",
            "required": ["code", "message"],
            "properties": {
                "code": {"type": "string"},
                "message": {"type": "string"},
                "next": {"type": "string"},
            },
        }
    },
}


# ---- routes --------------------------------------------------------------------------------------


async def _tool(rest: Rest, request: Request) -> Response:
    """POST /tools/{name}: the JSON body is the tool's arguments."""
    got = await rest.gate(request)  # before any parsing: no work for a caller with no token
    if isinstance(got, Response):
        return got
    try:
        args = json.loads((await request.body()) or b"{}")
    except ValueError, RecursionError:  # a body nested too deep is no object either
        args = None
    if not isinstance(args, dict):
        return _err("invalid_argument", "Send a JSON object: the tool's arguments.", 400)
    return await rest.call(request, request.path_params["name"], args, got)


async def _find(rest: Rest, request: Request) -> Response:
    """GET /find: keepfold_find with the query string as its arguments."""
    got = await rest.gate(request)
    if isinstance(got, Response):
        return got
    q = request.query_params
    args = {k: q[k] for k in ("where", "since", "until", "source", "space") if k in q}
    if "q" in q:
        args["query"] = q["q"]
    if "limit" in q:
        if not (q["limit"].isascii() and q["limit"].isdigit()):  # "²".isdigit() is True
            return _err("invalid_argument", "limit is a whole number.", 400)
        args["limit"] = int(q["limit"])
    return await rest.call(request, "keepfold_find", args, got)


async def _page(rest: Rest, request: Request) -> Response:
    """GET /pages/{ref}: keepfold_read of a bare id or @space/id."""
    return await rest.call(request, "keepfold_read", {"id": request.path_params["ref"]})


async def _me(rest: Rest, request: Request) -> Response:
    """GET /me: who the token is and which spaces it reads and writes."""
    got = await rest.gate(request)
    if isinstance(got, Response):
        return got
    p, v = got
    return JSONResponse(
        {"user_id": p.user_id, "role": v.role, "read": sorted(v.read), "write": sorted(v.write)}
    )


async def _openapi_route(rest: Rest, request: Request) -> Response:
    """GET /openapi.json: the document for the tools this caller's app may use."""
    got = await rest.gate(request)
    if isinstance(got, Response):
        return got
    p, view = got
    with seams.acting_as(Caller(p, view)):
        e = await rest.entry(request, p, view)
        if isinstance(e, Response):
            return e
        try:
            await anyio.to_thread.run_sync(e.hooks.refresh)
        except Denied:
            return rest._shaped(
                await anyio.to_thread.run_sync(
                    _unauthorized, rest.root, "auth", True, _host(request.scope), "rest"
                )
            )
        except Exception:  # noqa: BLE001  (an unreadable policy lists nothing: fail closed)
            return JSONResponse(_openapi({}))
        return JSONResponse(rest.openapi(e.server, e.hooks.off))


async def _unknown(rest: Rest, request: Request) -> Response:
    """Any other /api/v1 path: 401 without a token, else the same 404 as a missing page."""
    got = await rest.gate(request)
    return got if isinstance(got, Response) else _not_found()


def routes(registry: Registry) -> list:
    """The REST routes, one `Rest` over `registry` behind all of them."""
    rest = Rest(registry.root, registry.store, registry)
    tool = partial(_tool, rest)
    tool.registry = registry  # as the MCP Dispatcher's: tests reach the servers through it
    return [
        Route(f"{API}/tools/{{name}}", tool, methods=["POST"], name="tool"),
        Route(f"{API}/find", partial(_find, rest), methods=["GET"], name="find"),
        Route(f"{API}/pages/{{ref:path}}", partial(_page, rest), methods=["GET"], name="page"),
        Route(f"{API}/me", partial(_me, rest), methods=["GET"], name="me"),
        Route(
            f"{API}/openapi.json", partial(_openapi_route, rest), methods=["GET"], name="openapi"
        ),
        Route(
            f"{API}/{{rest:path}}",
            partial(_unknown, rest),
            methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            name="unknown",
        ),
    ]


def team_parts(root, cfg) -> tuple[list, list]:
    """The REST routes and the sweep job of their own registry (revoked, disabled, idle servers)."""
    from keepfold_business.mcp_mount import SWEEP_S
    from keepfold_business.server import Job
    from keepfold_business.store import Store

    store = Store(Path(root))
    registry = Registry(root, store, spaces.Indexes(root), hooks_cls=RestHooks)
    return routes(registry), [Job("rest.sweep", registry.sweep, every=SWEEP_S, on_start=False)]
