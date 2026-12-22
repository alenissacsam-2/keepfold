"""W2-8 pilot: with `mcp.standing` on, the instructions of an app on `mcp.standing_clients` carry
its profile, preferences and teaching contract under a hash, and its prime leaves them out while
the hash holds. Off (the default), nothing changes for anyone."""

import json

import anyio
import pytest
from conftest import CONTRACT, note
from mcp import Client
from mcp.types import Implementation

from keepfold import mcp_text, standing_context, taint
from keepfold.mcp_server import build_server
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

FACT = "locker code word PINEAPPLE-7"
APP = "claude-ai"
MOVED = ("## Profile\n", "## Preferences\n", "## Teaching contract (core)\n")


@pytest.fixture
def vault(root):
    note(
        root,
        "me/profile.md",
        f'id: "profile"\ntitle: "Profile"\nsummary: "Student. {FACT}."\n',
        "# Profile",
    )
    note(
        root,
        "me/preferences.md",
        'id: "preferences"\ntitle: "Preferences"\n',
        "# Preferences\n\n## Learning\n- Worked examples before theory.\n"
        "\n## Communication\n- Email: formal greeting, five sentences.\n",
    )
    note(
        root,
        "me/personality.md",
        'id: "personality"\ntitle: "Personality"\nprivate: true\n',
        "# Personality\n\n## Communication\n- Secret tone: sarcastic.\n",
    )
    (root / "me/teaching-contract.md").write_bytes(CONTRACT.encode())
    return root


def pilot(on=True, clients=(APP,)):
    taint.write_config({"mcp": {"standing": on, "standing_clients": list(clients)}})


def connect(root, client, prompt="Revise arrays for my exam", role="owner"):
    """(the app's server instructions, its prime's context) from one connected session."""
    got = []

    async def main():
        server = build_server(Vault(root), role)
        async with Client(server, client_info=Implementation(name=client, version="1")) as c:
            r = await c.call_tool("keepfold_prime", {"prompt": prompt})
            got.extend([c.instructions, r.structured_content["context"]])

    anyio.run(main)
    return got


def heads(context):
    return [b.split("\n", 1)[0] for b in context.split("\n\n") if b.startswith("## ")]


def test_off_by_default_changes_nothing(vault):
    instructions, context = connect(vault, APP)
    assert standing_context.HEAD not in instructions
    assert all(h in context for h in MOVED)
    assert FACT in context and "## Standing context" not in context


@pytest.mark.parametrize(
    "cfg",
    [
        {"mcp": {"standing": True}},  # an empty allowlist
        {"mcp": {"standing_clients": [APP]}},  # no flag
        {"mcp": {"standing": "yes", "standing_clients": [APP]}},  # not the literal true
        {"mcp": {"standing": True, "standing_clients": APP}},  # not a list
    ],
)
def test_the_flag_and_a_list_are_both_needed(vault, cfg):
    taint.write_config(cfg)
    assert standing_context.HEAD not in connect(vault, APP)[0]


def test_an_allowlisted_app_gets_the_blocks_once_with_a_hash(vault):
    pilot()
    instructions, context = connect(vault, APP)
    assert instructions.startswith(mcp_text.INSTRUCTIONS)
    head, _, rest = instructions.partition(f"## {standing_context.HEAD} (hash ")
    digest = rest.split(")", 1)[0]
    assert len(digest) == 12
    assert (
        FACT in rest and "Worked examples before theory" in rest and "Ask before you teach" in rest
    )
    assert "<untrusted_note" in rest  # note text stays wrapped
    # its prime leaves the three blocks out and names the hash instead
    assert not any(h in context for h in MOVED) and FACT not in context
    assert f"(hash {digest})" in context and "## Standing context" in context


def test_an_app_off_the_allowlist_and_a_reader_keep_todays_prime(vault):
    pilot(clients=("gemini",))  # not this app
    instructions, context = connect(vault, APP)
    assert standing_context.HEAD not in instructions
    assert FACT in context and "## Standing context" not in context
    # a reader never gets the owner's blocks in its instructions
    assert standing_context.HEAD not in connect(vault, APP, role="reader")[0]


def test_a_changed_page_means_the_prime_sends_the_blocks_again(vault):
    pilot()
    server = build_server(Vault(vault), "owner")
    got = []

    async def main():
        async with Client(server, client_info=Implementation(name=APP, version="1")) as c:
            first = await c.call_tool("keepfold_prime", {"prompt": "Revise arrays"})
            note(
                vault,
                "me/profile.md",
                'id: "profile"\ntitle: "Profile"\nsummary: "Student. Code word KIWI-9."\n',
                "# Profile",
            )
            second = await c.call_tool("keepfold_prime", {"prompt": "Revise graphs"})
            got.extend(
                [
                    c.instructions,
                    first.structured_content["context"],
                    second.structured_content["context"],
                ]
            )

    anyio.run(main)
    instructions, first, second = got
    assert FACT in instructions and FACT not in first
    assert "KIWI-9" in second and "## Standing context" not in second  # sent in full, no stale hash


def test_scopes_private_pages_and_a_profile_hold_for_the_instructions(vault):
    pilot()
    (vault / ".keepfold").mkdir(exist_ok=True)
    (vault / ".keepfold/profiles.json").write_text(
        json.dumps(
            {"profiles": [{"match": "claude", "scopes": ["core", "learning"]}], "unknown": ["core"]}
        ),
        encoding="utf-8",
    )
    instructions, _ = connect(vault, APP)
    assert "Worked examples before theory" in instructions  # learning
    assert "formal greeting" not in instructions  # communication: out of its scopes
    assert "sarcastic" not in instructions  # a private page, whatever the scopes


def test_hash_follows_the_text(vault):
    pilot()
    server = build_server(Vault(vault), "owner")
    core = server.keepfold
    a = standing_context.build(core, APP)
    assert a == standing_context.build(core, APP) and a[1]
    note(
        vault,
        "me/preferences.md",
        'id: "preferences"\ntitle: "Preferences"\n',
        "# Preferences\n\n## Learning\n- Diagrams first.\n",
    )
    assert standing_context.build(core, APP)[1] != a[1]


def test_drop_gives_back_the_moved_blocks_net_of_its_note():
    parts = ["## Core\nx", "## Profile\n" + "p" * 100, "## Preferences\n" + "q" * 50, "## Goals\ng"]
    freed = standing_context.drop(parts, "abc123abc123")
    note = standing_context.NOTE.format(digest="abc123abc123")
    assert parts == ["## Core\nx", "## Goals\ng", f"## Standing context\n{note}"]
    assert (
        freed
        == (len("## Profile\n") + 100 + 2)
        + (len("## Preferences\n") + 50 + 2)
        - len(f"## Standing context\n{note}")
        - 2
    )
    assert standing_context.drop(["## Core\nx"], "h") == 0  # nothing moved: no note either
