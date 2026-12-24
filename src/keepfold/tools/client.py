"""Reads the MCP client's name from a tool call's context.

The one place the core touches the SDK's session shape (`ctx.session.client_params`); it only
reads attributes, so no SDK import is needed.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any

# True while Keepfold.`_call` runs a tool an MCP client sent (not a pass of Keepfold's own that
# calls the same method in process)
MCP_CALL: ContextVar[bool] = ContextVar("keepfold_mcp_call", default=False)


def client_name(ctx: Any) -> str:
    """The MCP client's name from its `initialize` (or a stateless request's _meta envelope,
    which the SDK copies into client_params); "" when the client sent none or there is no ctx."""
    params = getattr(getattr(ctx, "session", None), "client_params", None)
    return str(getattr(getattr(params, "client_info", None), "name", "") or "")
