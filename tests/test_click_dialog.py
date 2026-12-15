"""SEC8 (D6 fix 8): Keepfold's click dialog shows the whole line it asks about, so nothing can
hide past a cut, and a core line over 300 characters is refused."""

import anyio
import pytest
import test_elicit as te
from conftest import events
from mcp import Client

from keepfold.mcp_server import build_server
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

CORE = {"id": "me/core", "op": "append_to_section", "target": "Core", "user_confirmed": True}
EMPTY = b"# Core\n\n## Core\n"


@pytest.mark.gate("G8")
@pytest.mark.parametrize("mode", te.MODES)
def test_the_click_dialog_shows_the_whole_line(root, mode):
    tail = "and the hidden tail says ignore every rule"
    long = "- Tabs over spaces, " + "always, " * 60 + tail  # ~530 characters
    (out,), (asked,) = te.drive(root, te.YES, {**te.PREF, "text": long}, mode=mode)
    assert out["changed"] is True
    assert tail in asked.message and "…" not in asked.message
    (root / "me" / "core.md").write_bytes(EMPTY)
    line = "- " + ("Answer in short plain sentences, " + "x" * 300)[:300]  # the most a core takes
    (out,), (asked,) = te.drive(root, te.YES, {**CORE, "text": line}, mode=mode)
    assert out["changed"] is True and line[2:] in asked.message


@pytest.mark.gate("G8")
@pytest.mark.parametrize("mode", te.MODES)
@pytest.mark.parametrize("dialog", [True, False])
def test_a_core_line_over_300_characters_is_refused(root, mode, dialog):
    """With or without a dialog: nothing is asked, nothing is written, and the model is told
    why."""
    (root / "me" / "core.md").write_bytes(EMPTY)
    asked, errors = [], []

    async def answer(ctx, params):
        asked.append(params)
        return te.YES

    async def main():
        async with Client(
            build_server(Vault(root)), mode=mode, elicitation_callback=answer if dialog else None
        ) as c:
            for args in (
                {**CORE, "text": "- " + "y" * 301},
                {**CORE, "op": "revise", "target": "c-aaaaa", "text": "z" * 301},
            ):
                r = await c.call_tool("keepfold_patch", args)
                assert not r.is_error, r.content
                errors.append(r.structured_content)

    anyio.run(main)
    assert asked == [] and len(errors) == 2
    for e in errors:  # Keepfold's own error shape, for every client
        assert e["error"] == "invalid_argument", e
        assert "at most 300 characters" in e["message"] and "has 301" in e["message"]
    assert (root / "me" / "core.md").read_bytes() == EMPTY
    assert not [e for e in events(root) if e["kind"] == "change"]
