"""Every use of the mcp SDK's internals and provisional APIs, in one file, so an SDK
bump (pinned exactly in pyproject.toml) touches only this module: the tool manager, the
session's `client_params`, the middleware list (provisional: "the signature may change in a 2.x
minor") and the names the tools' string annotations resolve to. The rest of the package uses
the SDK's public API (MCPServer, add_tool, Context, ...) or these helpers; only the client's name
is read in the core (`keepfold.tools.client`), as attributes, with no SDK import."""

from __future__ import annotations

import inspect
import json
import logging
import sys
from collections.abc import Mapping
from dataclasses import replace
from typing import Annotated, Any

from keepfold.tools.client import client_name

SDK_NAMES = ("Context", "Elicit", "ElicitationResult", "MCPServer", "Resolve")
# modules outside the Keepfold MRO that use SDK_NAMES at run time or in a tool's annotations
SDK_MODULES = {"keepfold.tools.confirm", "keepfold.mcp_server", "keepfold.mcp_web_tools"}
FIX_NEXT = "Fix the call as the message says and retry."  # mcp_server's default error `next`
SHOW_NAMES, NAME_MAX = 5, 40  # caller-sent names echoed in the error: a bounded message


def _shown(names: list[str]) -> str:
    """At most SHOW_NAMES of the caller's names, each printable-only and cut to NAME_MAX."""
    out = ", ".join(
        "'" + "".join(c for c in n if c.isprintable())[:NAME_MAX] + "'" for n in names[:SHOW_NAMES]
    )
    return out + (f" and {len(names) - SHOW_NAMES} more" if len(names) > SHOW_NAMES else "")


def inject_sdk_names(cls: type) -> None:
    """Put SDK_NAMES into the globals of `cls`'s module and each base's (the tools mixins), and of
    the server modules whose annotations or calls name them (tools.confirm's `Elicit(...)`, the
    server's own tools): the string annotations (Context, Resolve) resolve there."""
    from mcp.server import mcpserver as sdk

    names = {n: getattr(sdk, n) for n in SDK_NAMES}
    modules = {c.__module__ for c in cls.__mro__[:-1]}  # not `object`
    modules |= SDK_MODULES & sys.modules.keys()
    for name in modules:
        vars(sys.modules[name]).update(names)


def add_params(tool, fn, extra: dict[str, tuple[Any, Any, str]]) -> None:
    """Give the wrapper `tool` of `fn` the keyword-only arguments `extra` ({name: (type,
    default, help)}, a team server's ServerHooks.params) after `fn`'s own: MCPServer builds the
    tool's arguments and its tools/list schema from `tool.__signature__`."""
    from pydantic import Field

    sig = inspect.signature(fn, eval_str=True)
    tool.__signature__ = sig.replace(
        parameters=[
            *sig.parameters.values(),
            *(
                inspect.Parameter(
                    k,
                    inspect.Parameter.KEYWORD_ONLY,
                    default=d,
                    annotation=Annotated[t, Field(description=h)],
                )
                for k, (t, d, h) in extra.items()
            ),
        ]
    )


def input_schemas(server: Any) -> dict[str, dict]:
    """{tool name: its input JSON schema}, the live dicts tools/list serves (edit them in place)."""
    return {t.name: t.parameters for t in server._tool_manager.list_tools()}


async def tools_changed(ctx: Any) -> None:
    """Tell the client of the tool call `ctx` that its tools/list changed: a
    `notifications/tools/list_changed` on a handshake-era session, and an event on the server's
    bus for 2026-07-28's `subscriptions/listen` streams (each a no-op on the other era).
    Best effort: a client gone or a call from Python (no ctx) changes nothing."""
    if ctx is None:
        return
    for send in (lambda: ctx.session.send_tool_list_changed(), ctx.notify_tools_changed):
        try:
            await send()
        except Exception:  # noqa: BLE001  (no request context, or the stream is closed)
            logging.getLogger(__name__).debug("tools/list_changed not sent", exc_info=True)


def add_middleware(server: Any, fn) -> None:
    """Append `fn(ctx, call_next)` to the server's middleware chain (innermost last)."""
    server.middleware.append(fn)


def add_compact_text(server: Any) -> None:
    """Send a tool result's text block as compact JSON. The SDK dumps the structured dict into
    that block with indent=2 (the spec's backwards-compat copy for clients that ignore
    structuredContent), about a fifth bigger than the same JSON without the layout. Only a
    result that reaches here as a wire dict is changed (not add_contract's refusal)."""

    async def compact(ctx, call_next):
        out = await call_next(ctx)
        sc = out.get("structuredContent") if isinstance(out, dict) else None
        blocks = out.get("content") if isinstance(sc, dict) else None
        if ctx.method == "tools/call" and isinstance(blocks, list) and len(blocks) == 1:
            block = blocks[0]
            try:  # only a block that is exactly the structured dict: anything else stays
                same = block.get("type") == "text" and json.loads(block["text"]) == sc
            except AttributeError, KeyError, ValueError:
                same = False
            if same:
                block["text"] = json.dumps(sc, ensure_ascii=False, separators=(",", ":"))
        return out

    add_middleware(server, compact)


def add_instructions(server: Any, extra) -> None:
    """Append `extra(client name)` (text, or "" for none) to the server instructions in an
    `initialize` result, or a 2026-07-28 client's `server/discover` (no handshake there). At
    `initialize` the SDK sets `client_params` only after the chain returns, so the name comes
    from the request's own clientInfo."""

    async def instructions(ctx, call_next):
        out = await call_next(ctx)
        if (
            ctx.method not in ("initialize", "server/discover")
            or not isinstance(out, dict)
            or not isinstance(out.get("instructions"), str)
        ):
            return out
        info = ctx.params.get("clientInfo") if isinstance(ctx.params, Mapping) else None
        name = client_name(ctx)
        if not name and isinstance(info, Mapping):
            name = str(info.get("name") or "")
        if add := extra(name):
            out["instructions"] = f"{out['instructions']}\n\n{add}"
        return out

    add_middleware(server, instructions)


def add_profile(server: Any, pick, shape, route) -> None:
    """Tool profiles. `pick(client name)` names the client's profile;
    `shape(profile, out)` edits the wire dict of `initialize` or 2026-07-28's `server/discover`
    (the instructions) and `tools/list` in place; `route(pick, name, args)` gives the (name,
    args) a `tools/call` runs, calling `pick` only when it needs the profile. Add it before
    add_contract, which checks the routed call."""

    async def profile(ctx, call_next):
        p = ctx.params
        if (
            ctx.method == "tools/call"
            and isinstance(p, Mapping)
            and isinstance(p.get("name"), str)
            and isinstance(p.get("arguments") or {}, Mapping)
        ):
            sent = dict(p.get("arguments") or {})
            name, args = route(lambda: pick(client_name(ctx)), p["name"], sent)
            if (name, args) != (p["name"], sent):
                ctx = replace(ctx, params={**p, "name": name, "arguments": args})
            return await call_next(ctx)
        out = await call_next(ctx)
        if ctx.method in ("initialize", "server/discover", "tools/list") and isinstance(out, dict):
            info = p.get("clientInfo") if isinstance(p, Mapping) else None
            name = (
                (str(info.get("name") or "") if isinstance(info, Mapping) else "")
                if ctx.method == "initialize"
                else client_name(ctx)
            )  # no session params yet
            shape(pick(name), out)
        return out

    add_middleware(server, profile)


def _bad_values(tool: Any, args: Mapping, name: str) -> str:
    """Short text for the first wrong, missing or mistyped argument (naming the allowed values
    of an enum), or "" when the SDK's own validation of `args` passes."""
    from pydantic import ValidationError

    try:
        tool.fn_metadata.validate_arguments(dict(args))
    except ValidationError as e:
        bad = e.errors()[0]
        arg = ".".join(str(x) for x in bad["loc"]) or "arguments"
        if bad["type"] == "missing":
            why = "is required"
        elif bad["type"] == "literal_error":
            why = f"must be one of {bad.get('ctx', {}).get('expected', '')}"
        else:
            why = f"is not valid ({bad['msg']})"
        more = f" ({len(e.errors()) - 1} more problems)" if len(e.errors()) > 1 else ""
        return f"{name}: '{arg}' {why}{more}."
    except Exception:  # noqa: BLE001  (not an input fault: the SDK answers it as before)
        return ""
    return ""


def add_contract(server: Any) -> None:
    """Refuse a `tools/call` with an argument the tool's schema does not name, or a wrong,
    missing or mistyped value, with Keepfold's usual `invalid_argument` error naming the real
    ones or the allowed values. Without this the SDK drops an unknown
    argument silently, or (a misspelt required one) fails pydantic validation with its own text.
    Answered here, before validation: a tool wrapper never sees the call when the misspelling
    leaves a required argument missing."""

    async def contract(ctx, call_next):
        p = ctx.params
        if ctx.method != "tools/call" or not isinstance(p, Mapping):
            return await call_next(ctx)
        name, args = p.get("name"), p.get("arguments")
        tool = server._tool_manager.get_tool(name) if isinstance(name, str) else None
        if tool is None or not isinstance(args, Mapping):  # the SDK answers these itself
            return await call_next(ctx)
        props = tool.parameters.get("properties", {})
        if unknown := sorted(set(args) - set(props)):
            known = ", ".join(props) or "none"
            msg = (
                f"{name} has no argument{'s' * (len(unknown) > 1)} "
                f"{_shown(unknown)}; its arguments are: {known}."
            )
        elif not (msg := _bad_values(tool, args, name)):
            return await call_next(ctx)
        err = {"error": "invalid_argument", "message": msg, "next": FIX_NEXT}
        # the tool's own result conversion: the same wire shape as any tool's error dict
        return tool.fn_metadata.convert_result(err)

    add_middleware(server, contract)


# -- the brain's MCP pipe (keepfold.brain_mcp): the SDK's stdio_server, over any byte lines ------


def line_streams():
    """((read send, read receive), (write send, write receive)): the context-aware memory
    streams mcp.server.stdio.stdio_server makes. The lowlevel server reads `read receive` and
    writes `write send`; each handler runs in the context of the task that sent its message."""
    from mcp.shared._context_streams import create_context_streams
    from mcp.shared.message import SessionMessage

    return (
        create_context_streams[SessionMessage | Exception](0),
        create_context_streams[SessionMessage](0),
    )


def parse_line(line: bytes):
    """A SessionMessage for one JSON-RPC line, or the exception stdio_server would hand the
    server for it (the server then answers with a parse error)."""
    import mcp_types as types
    from mcp.shared.message import SessionMessage

    try:
        return SessionMessage(types.jsonrpc_message_adapter.validate_json(line, by_name=False))
    except Exception as exc:  # noqa: BLE001  (stdio_server does the same)
        return exc


def dump_message(msg) -> bytes:
    """One SessionMessage as a JSON line, as stdio_server writes it."""
    return msg.message.model_dump_json(by_alias=True, exclude_unset=True).encode() + b"\n"


async def run_streams(server: Any, read, write) -> None:
    """Serve one connection of the MCPServer `server` over the streams of `line_streams` until
    the read side ends (what MCPServer.run_stdio_async does once stdio is open)."""
    low = server._lowlevel_server
    await low.run(read, write, low.create_initialization_options())
