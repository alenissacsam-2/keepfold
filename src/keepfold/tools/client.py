"""Reads the MCP client's name from a tool call's context.

The one place the core touches the SDK's session shape (`ctx.session.client_params`); it only
reads attributes, so no SDK import is needed.
"""

from __future__ import annotations

from typing import Any


def client_name(ctx: Any) -> str:
    """The MCP client's name from its `initialize` (or a stateless request's _meta envelope,
    which the SDK copies into client_params); "" when the client sent none or there is no ctx."""
    params = getattr(getattr(ctx, "session", None), "client_params", None)
    return str(getattr(getattr(params, "client_info", None), "name", "") or "")
