"""Lists and reads the MCP resources: the pinned core, the packs and the recall card."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from keepfold import claims, idmask, packs, prime, xray
from keepfold.index import _wrap
from keepfold.mcp_adapter import add_middleware
from keepfold.tools.client import client_name
from keepfold.tools.keepfold import Keepfold
from keepfold.vault import Vault

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer


# R32b: read-only MCP resources the person attaches to a chat by hand (an app's + or @ menu):
# the pinned core and each pack (packs.PACKS) at both sizes. Static resources, not a URI
# template: apps put resources/list in their attach menu, while a template's size would have to
# be typed in. Nothing else (notes, pages, search stay tools that record what they serve).
CARD_URI = "ui://keepfold/recall.html"  # the MCP Apps card keepfold_recall is bound to

CARD_FILE = Path(__file__).parent / "assets" / "recall_card.html"
CARD_META = {"ui": {"resourceUri": CARD_URI}}  # no csp: the host's default, no network at all
CORE_URI = "keepfold://core"
PACK_PURPOSE = {
    "general": "any chat",
    "coding": "coding chats",
    "writing": "writing chats",
    "interview": "job interview practice",
    "research": "research chats",
    "review": "code review chats",
}

RESOURCES = {
    CORE_URI: (
        "core",
        "Keepfold: Core",
        "Your pinned core lines, as Keepfold gives every chat first.",
    )
}

for _n, _p in PACK_PURPOSE.items():
    for _s in packs.SIZES:
        _big = _s != packs.SIZES[0]
        RESOURCES[f"keepfold://pack/{_n}" + (f"/{_s}" if _big else "")] = (
            f"pack-{_n}" + (f"-{_s}" if _big else ""),
            f"Keepfold: {_n.title()} pack" + (f" ({_s:,} characters)" if _big else ""),
            f"What Keepfold knows about you for {_p}, at most {_s:,} characters.",
        )

RESOURCE_EMPTY = "Nothing is recorded for this in Keepfold yet."


def _resource_uris(core: Keepfold) -> list[str]:
    """The resources this MCP client may read, by its tools' rules (R12): the core unless
    Keepfold._withheld holds me/core (private, outside the client's profile, or a reader's page
    not shared with work), and a pack only when the client's profile scopes hold all of the
    pack's (packs.PACKS; `general` needs every scope), so an app no profile names gets the core
    only (CORE_ONLY_NEXT). A pack beyond the profile is not listed, never served cut."""
    if core.excluded:
        return []
    core.over_mcp = True  # only MCP reaches a resource: the client's profile applies
    scopes = core._scopes()
    out = [] if "core" in core._withheld() else [CORE_URI]
    return out + [
        u
        for u in RESOURCES
        if u.startswith("keepfold://pack/")
        and (scopes is None or ((s := packs.PACKS[u.split("/")[3]]) is not None and s <= scopes))
    ]


def _served_ids(vault: Vault, text: str) -> dict[str, list[str]]:
    """The X-ray's served ids of a resource's text: the `^c-…` claim id of each list line,
    by block (`core`, `preferences`). shortcut: a line is matched by its text, so a me/setup
    line, which is no claim, is not listed; upgrade if packs.lines ever returns ids."""
    ids: dict[str, tuple[str, str]] = {}
    for (page, _, t), cid in prime.claim_ids(vault).items():
        ids.setdefault(claims.strip_since(t), (page, cid))
    out: dict[str, list[str]] = {}
    for ln in text.splitlines():
        body = ln[2:] if ln.startswith("- ") else None
        hit = body is not None and (ids.get(body) or ids.get(body.partition("] ")[2]))
        if hit:
            out.setdefault("core" if hit[0] == "core" else "preferences", []).append(hit[1])
    return out


def _read_resource(core: Keepfold, uri: str, hide=()) -> str:
    """One resource's text for this client (`_resource_uris`), wrapped as prime wraps note
    text, and its X-ray row (tool `resource:<uri>`). Never written as a pack_copied event: an
    attach is one chat's read, not text pasted into an app's standing instructions. `hide`:
    the ID types masked (idmask.active, or () for `keepfold mcp --private`)."""
    from mcp.server.mcpserver.exceptions import ResourceError, ResourceNotFoundError

    if (refused := core._gate("keepfold_context", {})) is not None:  # a killed reader
        raise ResourceError(refused["message"])
    if uri not in _resource_uris(core):
        raise ResourceNotFoundError(
            f"{uri} is not shared with this app; the user can give it "
            "more in the Keepfold app under Connect AI apps."
        )
    v, now, held = core.vault, core._now(), core._withheld()
    if uri == CORE_URI:
        got = "\n".join(
            idmask.mask_obj(packs.lines(v, frozenset(("core",)), now, withheld=held)[0], hide)
        )
        text = f"## {prime.CORE_HEAD}\n{_wrap('me/core', got)}" if got else ""
    else:
        _, _, _, name, *size = uri.split("/")
        got = packs.sized(v, name, now, withheld=held, hide=hide)[
            int(size[0]) if size else packs.SIZES[0]
        ]
        text = _wrap(f"pack/{name}", got) if got else ""
    xray.record(v, f"resource:{uri}", core.sessions.client, _served_ids(v, text), {}, len(text))
    return text or RESOURCE_EMPTY


def _add_resources(server: MCPServer, core: Keepfold, private: bool, serial) -> None:
    """Register RESOURCES on `server` and the middleware that names the client for them and
    lists each client only its own (`_resource_uris`). `serial`: the server's `_serial`, which
    runs a read under the core's lock."""
    from mcp.server.mcpserver.resources import FunctionResource

    def reader(uri: str):
        async def read() -> str:  # async: on the event-loop thread, as the tools run
            return await serial(
                core, lambda: _read_resource(core, uri, () if private else idmask.active())
            )

        return read

    for uri, (name, title, desc) in RESOURCES.items():
        server.add_resource(
            FunctionResource(
                uri=uri,
                name=name,
                title=title,
                description=desc,
                mime_type="text/plain",
                fn=reader(uri),
            )
        )

    async def resources(ctx, call_next):
        if ctx.method in ("resources/list", "resources/read"):
            if name := client_name(ctx):
                core.sessions.client = name
                core._seen(core.sessions.client)
        out = await call_next(ctx)
        if ctx.method == "resources/list" and isinstance(out, dict):  # the wire dict
            ok = {*_resource_uris(core), CARD_URI}
            out["resources"] = [r for r in out.get("resources", []) if r.get("uri") in ok]
        return out

    add_middleware(server, resources)
