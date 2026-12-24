"""The MCP `tools/list` every chat pays once stays small: its compact JSON, per edition and tool
set, is held under a cap (the trimmed size plus 5%). Over the cap: trim the new text
(descriptions, defaults); do not raise the cap."""

import json

import anyio
import pytest
from mcp import Client

from keepfold import flags, taint
from keepfold.mcp_server import build_server
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

# (edition, mcp.tools or None for the edition's default) -> cap; the student edition's default is
# the "student" set (ten tools), "five" and "all" are what a config or profile can still pick
CAPS = {
    ("student", None): 12640,  # 12,040 measured
    ("student", "five"): 8865,  # 8,442 measured, before a study session opens
    ("student", "all"): 15020,
    ("personal", None): 11445,
    ("business", None): 11445,
}


@pytest.mark.parametrize(("edition", "tools"), CAPS)
def test_tools_list_stays_under_its_cap(root, edition, tools):
    flags.set_edition(edition)
    if tools:
        taint.write_config({"mcp": {"tools": tools}})

    async def main():
        async with Client(build_server(Vault(root))) as c:
            return (await c.list_tools()).model_dump(mode="json", by_alias=True)["tools"]

    size = len(json.dumps(anyio.run(main), separators=(",", ":"), ensure_ascii=False))
    assert size <= CAPS[edition, tools], (
        f"tools/list is {size} chars for the {edition} edition ({tools or 'default'} tools), cap "
        f"{CAPS[edition, tools]}: every chat pays this. Trim the new description text; do not "
        "raise the cap."
    )
