"""Asks the user to confirm a core-rule change through the client."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import anyio
from pydantic import BaseModel, Field

from keepfold import claims, render
from keepfold.vault import VaultError

if TYPE_CHECKING:
    from mcp.server.mcpserver import Context, Elicit


ELICIT_WAIT = 120  # seconds the yes/no dialog of a confirmed claim waits for the user's click


# the ops the dialog asks about, by whether the model says `user_confirmed`: a retire always
ASKED = {True: ("append_to_section", "revise", "retire"), False: ("retire",)}


class _Yes(BaseModel):
    """Idea 11's one-field form; ticked by default, so accept means yes and only an unticked
    box, a decline or a cancel is a no."""

    yes: bool = Field(True, title="Save it")


def _question(core, nid: str, op: str, text: str, target: str) -> str | None:
    """The dialog's words: the line to save, or (a retire) the live line of the user's own that
    `target` names; None when a retire names no such line."""
    if op != "retire":
        return (
            f"Keepfold: save this line about you in me/{nid}.md?\n\n"
            f"{render.plain(text, len(text) + 1)}\n\nAccept to save it; untick or decline "
            "to skip."
        )
    if (row := core._user_line(nid, target)) is None:
        return None
    line = row["text"]
    return (
        f"Keepfold: retire this line about you from me/{nid}.md?\n\n"
        f"{render.plain(line, len(line) + 1)}\n\nAccept to retire it; untick or decline "
        "to keep it."
    )


async def _ask_click(
    ctx: Context, id: str, op: str, text: str, user_confirmed: bool, *, target: str = ""
) -> Elicit[_Yes] | str | None:
    """Idea 11, the resolver of keepfold_patch's `click`: before a `user_confirmed` line on a
    claim page is written, ask the user in a form-elicitation dialog if the client offers one.
    None: no dialog (no capability, or an error or timeout), so the model's relayed yes stands
    as before. Claude Code shows the dialog; Claude Desktop and Chat support is unverified.
    A retire (the line to retire is `target`) is asked whether or not the model says
    `user_confirmed`. The dialog shows the whole line, so nothing hides past a cut; a core line
    over patch.CORE_LINE gets no dialog, since keepfold_patch refuses it."""
    # ty: ignore[missing-attribute] -- build_server sets `keepfold` on the server (mcp_server.py)
    core = ctx.mcp_server.keepfold
    cap = getattr(ctx.client_capabilities, "elicitation", None)
    if not (
        op in ASKED[user_confirmed]
        and core.role == "owner"
        and not core.excluded
        and cap is not None
        and (cap.form is not None or cap.url is None)
    ):  # a url-only client shows no form
        return None
    try:
        kind, nid = core._note_ref(id)
    except VaultError:
        return None  # the call itself reports the bad id
    if kind != "me" or nid not in claims.PAGES:
        return None
    from keepfold.tools.patch import CORE_LINE  # patch imports this module

    if nid == "core" and len(text.strip().removeprefix("- ")) > CORE_LINE:
        return None
    if (message := _question(core, nid, op, text, target)) is None:
        return None  # a guess, or a bad id the call itself reports
    ask = Elicit(message, _Yes)
    if not ctx.session.can_send_request:
        return ask  # 2026-07-28: the SDK asks through input_required and resumes the call
    try:  # the handshake era asks mid-call; on an error or timeout the relayed yes stands
        with anyio.fail_after(ELICIT_WAIT):
            r = await ctx.elicit(ask.message, _Yes)
    except Exception:
        logging.getLogger(__name__).warning("elicitation failed", exc_info=True)
        return None
    return ("yes" if r.data.yes else "no") if r.action == "accept" else r.action
