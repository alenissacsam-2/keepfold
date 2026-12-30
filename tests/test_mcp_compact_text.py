"""A tool result's text block is the structured dict as compact JSON (the SDK's copy is
indented): the same information, a fifth fewer characters."""

import json

import anyio
import pytest
from mcp import Client

from keepfold import taint
from keepfold.mcp_server import build_server
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def test_text_block_is_compact_json_of_the_structured_result(root):
    taint.write_config({"mcp": {"tools": "all"}})
    calls = [
        ("keepfold_recall", {"query": "two pointers"}),
        ("keepfold_find", {"query": "two pointers"}),
    ]

    async def main():
        async with Client(build_server(Vault(root))) as c:
            return [await c.call_tool(name, args) for name, args in calls]

    recall, find = anyio.run(main)
    for r in (recall, find):
        assert len(r.content) == 1
        text = r.content[0].text
        assert json.loads(text) == r.structured_content
        assert text == json.dumps(r.structured_content, ensure_ascii=False, separators=(",", ":"))
    assert recall.structured_content["hits"]  # the rows are untouched
