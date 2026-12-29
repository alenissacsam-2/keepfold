"""One tool call as the owner's own click, shared by the app's routes and the terminal shell.

The core is an `app_clicks` Keepfold (every write is the user's own), the client is the app's
(server-set, as grader.client always is), the model "self", and the session is closed at once so
the write is committed and `keepfold undo` takes it back. Callers hold their own lock around it
(the app's `reviewing`) so one click runs at a time."""

from __future__ import annotations

from keepfold.levels import APP_CLIENT
from keepfold.tools.keepfold import Keepfold
from keepfold.vault import Vault


def call_as_owner(
    holder, root, tool: str, kwargs: dict, summary: str, *, client: str = APP_CLIENT
) -> dict:
    """`tool(kwargs)` through the core kept on `holder.core` (a `(root, Keepfold)` pair or None,
    rebuilt when the vault root changes). A refusal is a ValueError with the core's own message."""
    if holder.core is None or holder.core[0] != root:
        core = Keepfold(Vault(root))
        core.app_clicks = True  # every write here is the user's own click
        holder.core = (root, core)
    core = holder.core[1]
    previous = core.sessions.client
    core.sessions.client = client
    try:
        core.session = core.sessions.start("ambient", None, "self")
        core._reset()
        out = core._call(tool, getattr(core, tool), kwargs)
    finally:
        core.sessions.client = previous
        if core.sessions.current is not None:
            core.sessions.close(summary=summary)
    if "error" in out:
        raise ValueError(out.get("message") or out["error"])
    return out
