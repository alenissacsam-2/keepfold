"""A-078 estoppel-lite: a patch names the accepted decisions that cite the changed page."""

import pytest
from conftest import run

from keepfold import loops
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def _page(root, folder, id, kind, body, status=None):
    head = f"kind: {kind}\ntitle: {id}\n" + (f"status: {status}\n" if status else "")
    (root / folder).mkdir(exist_ok=True)
    (root / folder / f"{id}.md").write_text(f"---\n{head}---\n{body}\n", encoding="utf-8")


def _setup(root):
    _page(root, "notes", "cited", "note", "# Cited\n\n## Notes\n")
    _page(root, "notes", "lonely", "note", "# Lonely\n\n## Notes\n")
    _page(root, "decisions", "d1", "decision", "# D1\n\nBecause of [[cited]].", "accepted")
    _page(root, "decisions", "d2", "decision", "# D2\n\n[[cited]] again.", "accepted")
    _page(root, "decisions", "d-old", "decision", "# Old\n\n[[cited]].", "retired")
    _page(root, "decisions", "d-prop", "decision", "# Prop\n\n[[cited]].", "proposed")


def test_citing_decisions_counts_accepted_only(root):
    _setup(root)
    assert loops.citing_decisions(Vault(root), "cited") == ["d1", "d2"]
    assert loops.citing_decisions(Vault(root), "lonely") == []


def test_patch_names_citing_decisions(root):
    _setup(root)

    async def body(call):
        out = await call(
            "keepfold_patch",
            {"id": "cited", "op": "append_to_section", "target": "Notes", "text": "- new"},
        )
        assert out["cited_by"] == ["d1", "d2"]
        assert "2 decisions cite this page: [[d1]], [[d2]]; review them?" in out["next"]
        out = await call(
            "keepfold_patch",
            {"id": "lonely", "op": "append_to_section", "target": "Notes", "text": "- new"},
        )
        assert "cited_by" not in out and "cite this page" not in out["next"]

    run(root, body)
