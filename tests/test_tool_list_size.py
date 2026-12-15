"""The MCP `tools/list` every chat pays once stays small: its compact JSON, per edition, is held
under a cap (the trimmed size plus 5%). Over the cap: trim the new text (descriptions, defaults);
do not raise the cap."""

import json

import anyio
import pytest
from mcp import Client

from keepfold import flags
from keepfold.mcp_server import build_server
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

CAPS = {"student": 15020, "personal": 11445, "business": 11445}


@pytest.mark.parametrize("edition", CAPS)
def test_tools_list_stays_under_its_cap(root, edition):
    flags.set_edition(edition)

    async def main():
        async with Client(build_server(Vault(root))) as c:
            return (await c.list_tools()).model_dump(mode="json", by_alias=True)["tools"]

    size = len(json.dumps(anyio.run(main), separators=(",", ":"), ensure_ascii=False))
    assert size <= CAPS[edition], (
        f"tools/list is {size} chars for the {edition} edition, cap {CAPS[edition]}: every chat "
        "pays this. Trim the new description text; do not raise the cap."
    )
