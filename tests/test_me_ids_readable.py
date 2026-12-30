"""An app reads back the page id that prime, context and patch print: `profile`, not `me/profile`
(keepfold_read takes no `me/` prefix, and the Teams edition pins that `me/core` is no id).
keepfold_patch keeps its `me/<page>` targets."""

import re

import pytest
from conftest import FakeEmbed, run

from keepfold import semantic

pytestmark = pytest.mark.usefixtures("home")

PAGE_IDS = {"profile", "preferences", "goals", "teaching-contract"}


@pytest.fixture
def vault(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    (root / "me/profile.md").write_text(
        '---\nid: "profile"\nsummary: "CS student, Python first."\n---\n'
        "# Profile\n\n## Background\n",
        "utf-8",
    )
    (root / "me/teaching-contract.md").write_text(
        "# Teaching contract\n\n- Ask before you teach.\n", "utf-8"
    )
    return root


def note_ids(text: str) -> set[str]:
    return set(re.findall(r'<untrusted_note id="([^"]+)"', text))


async def save_lines(call):
    for page, head, line in (
        ("preferences", "Coding", "Python first."),
        ("goals", "Now", "Pass the DSA midterm."),
    ):
        args = {"id": f"me/{page}", "op": "append_to_section", "target": head, "text": line}
        assert (await call("keepfold_patch", {**args, "user_confirmed": True}))["changed"]


def test_every_page_id_prime_prints_is_readable(vault):
    async def body(call):
        await save_lines(call)
        out = await call("keepfold_prime", {"prompt": "Python and the DSA midterm, teach me"})
        ids = note_ids(out["context"])
        assert PAGE_IDS - {"preferences"} <= ids, ids
        assert not [i for i in ids if i.startswith("me/")], ids
        for i in ids & PAGE_IDS:
            assert "error" not in await call("keepfold_read", {"id": i}), i

    run(vault, body)


def test_context_names_readable_ids(vault):
    async def body(call):
        await save_lines(call)
        ids = note_ids((await call("keepfold_context", {"scope": "all"}))["context"])
        assert ids and not [i for i in ids if i.startswith("me/")], ids

    run(vault, body)


def test_patch_names_the_read_id_and_still_takes_me_targets(vault):
    async def body(call):
        args = {"id": "me/profile", "op": "append_to_section", "target": "Background"}
        out = await call(
            "keepfold_patch", {**args, "text": "Second-year CS.", "user_confirmed": True}
        )
        assert out.get("changed"), out
        assert out["summary"].endswith("on profile"), out  # was "on me profile"
        assert "error" not in await call("keepfold_read", {"id": "profile"})
        assert (await call("keepfold_read", {"id": "me/profile"}))["error"] == "unknown_id"

    run(vault, body)
