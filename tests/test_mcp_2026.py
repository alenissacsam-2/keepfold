"""A29 (PLAN-0.7): a client speaking MCP 2026-07-28 sends no `initialize`; its name and
capabilities ride in each request's `_meta`, which the SDK turns into `client_params` per
request. The per-client parts still work for it: the core in the server instructions (from
`server/discover`) and in keepfold_prime's description, the profile's scopes in a prime, and
the confirm dialog (elicitation through input_required and a retried call). Never Sampling."""

import json

import anyio
import pytest
from conftest import events, note
from mcp import Client
from mcp.types import ElicitResult, Implementation

from keepfold import mcp_server, mcp_text
from keepfold.mcp_adapter import add_middleware
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

MODERN = "2026-07-28"
CORE = f"{mcp_text.CORE_RULES_HEAD}\n- Call me Sam."
STUDENT_INSTRUCTIONS = mcp_text.instructions_for("student", True)  # the default edition and set


@pytest.fixture
def vroot(tmp_path):
    r = tmp_path / "vault"
    (r / ".keepfold").mkdir(parents=True)
    (r / "catalog.yaml").write_text("schema: 1\ndomains: []\n", encoding="utf-8")
    note(r, "me/core.md", "id: core\n", "# Core\n\n## Core\n- Call me Sam.\n")
    note(
        r,
        "me/preferences.md",
        "id: preferences\n",
        "# Preferences\n\n## Coding\n- CANARY-CODE-4Q Python first.\n\n"
        "## Personal\n- CANARY-PERS-4Q likes long walks.\n",
    )
    return r


def session(root, client, body, mode=MODERN, **kw):
    """`body(c)` on a fresh owner server from a client named `client` in `mode`; returns
    (body's result, the methods the server saw, the negotiated protocol version)."""
    server = mcp_server.build_server(Vault(root))
    seen = []

    async def spy(ctx, call_next):
        seen.append(ctx.method)
        return await call_next(ctx)

    add_middleware(server, spy)

    async def main():
        async with Client(
            server, mode=mode, client_info=Implementation(name=client, version="1"), **kw
        ) as c:
            return await body(c), c.protocol_version

    out, version = anyio.run(main)
    return out, seen, version


async def _instructions(c):
    return c.instructions


async def _prime_description(c):
    return next(t.description for t in (await c.list_tools()).tools if t.name == "keepfold_prime")


def test_discover_not_initialize_carries_the_core(vroot):
    """`auto` probes server/discover and adopts 2026-07-28: no handshake, and the discover
    result's instructions hold the client's core below the unchanged INSTRUCTIONS."""
    got, seen, version = session(vroot, "claude-ai", _instructions, mode="auto")
    assert version == MODERN and "initialize" not in seen and "server/discover" in seen
    assert got == f"{STUDENT_INSTRUCTIONS}\n\n{CORE}"
    got, seen, _ = session(vroot, "claude-code", _instructions, mode="auto")
    assert got == STUDENT_INSTRUCTIONS  # its prime hook gives Claude Code the core


@pytest.mark.parametrize(
    "client, core",
    [
        ("claude-ai", True),
        ("cursor-vscode", True),
        ("some-new-app", True),  # an unknown app: the core only
        ("claude-code", False),
    ],
)  # the name is read from this request's _meta, not a fallback
def test_per_client_tools_list(vroot, client, core):
    got, seen, version = session(vroot, client, _prime_description)
    assert version == MODERN and "initialize" not in seen and "tools/list" in seen
    plain = mcp_text.DESCRIPTIONS["keepfold_prime"]
    assert got == (f"{plain}\n\n{CORE}" if core else plain)


@pytest.mark.parametrize(
    "client, seen",
    [("claude-ai", {"CODE", "PERS"}), ("cursor-vscode", {"CODE"}), ("some-new-app", set())],
)  # an unknown app: the core only (fail closed)
def test_scoped_prime(vroot, client, seen):
    async def prime(c):
        r = await c.call_tool("keepfold_prime", {"prompt": "help me write python code and walk"})
        assert not r.is_error, r.content
        return json.dumps(r.structured_content)

    out, methods, _ = session(vroot, client, prime)
    assert "initialize" not in methods
    assert "Call me Sam." in out
    for canary in ("CODE", "PERS"):
        assert (f"CANARY-{canary}-4Q" in out) == (canary in seen), (client, canary)


def test_elicitation_without_initialize(vroot):
    """A user_confirmed line asks through the 2026-07-28 dialog (input_required, then the
    client retries the call with the answer); the yes is stamped `clicked` server-side."""
    asked = []

    async def dialog(ctx, params):
        asked.append(params)
        return ElicitResult(action="accept", content={"yes": True})

    async def patch(c):
        r = await c.call_tool(
            "keepfold_patch",
            {
                "id": "me/preferences",
                "op": "append_to_section",
                "target": "Coding",
                "text": "- Tabs over spaces",
                "user_confirmed": True,
            },
        )
        assert not r.is_error, r.content
        return r.structured_content

    out, seen, version = session(vroot, "claude-ai", patch, elicitation_callback=dialog)
    assert version == MODERN and "initialize" not in seen
    assert out["changed"] is True and len(asked) == 1
    assert "Tabs over spaces" in asked[0].message
    (change,) = [
        e["payload"]["change"]
        for e in events(vroot)
        if e["kind"] == "change" and e["payload"].get("change", {}).get("id") == "preferences"
    ]
    assert (change["tier"], change["confirm"]) == ("confirmed", "clicked")
