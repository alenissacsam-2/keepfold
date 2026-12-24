"""Every writer creates its pages in the layout the vault's stamp names: `keepfold init`, the
starter pages and bases, and the tools that add, patch and log. A rooms vault never gets a legacy
kind folder back (a stray `me/` would hold duplicate ids). Temp vaults only."""

import json

import pytest
from rooms_util import move_to_rooms

from keepfold import doctor, vault_format
from keepfold.cli import _init
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

LEGACY = ("me", "concepts", "areas", "domains", "notes", "journal", "sessions", "people", "views")
ROOM = {
    "me": "1-me",
    "concepts": "4-knowledge/concepts",
    "sessions": "4-knowledge/sessions",
    "journal": "8-episodes/journal",
    "people": "7-people",
}


@pytest.fixture(autouse=True)
def _stamping(monkeypatch):
    monkeypatch.setattr(vault_format, "AUTO_STAMP", True)
    monkeypatch.setattr(vault_format, "READ_GAP_S", 0)


def legacy_folders(root) -> list[str]:
    return [d for d in (*LEGACY, "archive") if (root / d).exists()]


def test_init_can_still_make_the_old_layout(tmp_path):
    root = tmp_path / "v"
    _init(root, layout="legacy")
    assert (root / "me" / "profile.md").is_file() and (root / "views" / "Due.base").is_file()
    assert vault_format.layout(root) is None
    assert vault_format.state(root).vault_format == 1


def test_init_makes_a_rooms_vault_by_default(tmp_path):
    root = tmp_path / "v"
    _init(root)
    stamp = json.loads((root / ".keepfold" / "format.json").read_text("utf-8"))
    assert stamp["layout"] == "rooms-1" and stamp["format"] == 2
    assert (root / "1-me" / "profile.md").is_file() and (
        root / "1-me" / "teaching-contract.md"
    ).is_file()
    assert legacy_folders(root) == []
    for base in ("4-knowledge/Due.base", "4-knowledge/Weak.base", "3-projects/Projects.base"):
        assert (root / base).is_file()
    assert 'inFolder("4-knowledge/concepts")' in (root / "4-knowledge/Due.base").read_text("utf-8")
    groups = json.loads((root / ".obsidian/graph.json").read_text("utf-8"))["colorGroups"]
    queries = [g["query"] for g in groups]
    assert 'path:"1-me/" OR path:"7-people/"' in queries
    assert 'path:"3-projects/decisions/"' in queries and 'path:"3-projects/projects/"' in queries
    assert not any("views/" in q for q in queries)
    lines = (root / ".gitignore").read_text("utf-8").splitlines()
    assert "8-episodes/chats/" in lines and "archive/chats/" in lines
    assert doctor.check_me_pages(root)[0] == "PASS"


def test_init_rooms_rerun_changes_nothing(tmp_path):
    from keepfold.cli.scaffold import init_vault

    root = tmp_path / "v"
    init_vault(root, layout="rooms")
    did, skipped, _ = init_vault(root, layout="rooms")
    assert not [d for d in did if d.startswith(("me/", "1-me"))]
    assert "me/profile.md" in skipped and legacy_folders(root) == []


def test_init_never_puts_me_back_in_a_moved_vault_and_doctor_passes(tmp_path):
    root = tmp_path / "v"
    _init(root, layout="legacy")
    move_to_rooms(Vault(root))
    _init(root)  # the rerun every upgrade does
    assert not (root / "me").exists() and (root / "1-me" / "profile.md").is_file()
    assert doctor.check_me_pages(root)[0] == "PASS"
    # the colour groups Keepfold wrote for the old layout move to the room paths, bases beside pages
    groups = json.loads((root / ".obsidian/graph.json").read_text("utf-8"))["colorGroups"]
    assert any(g["query"] == 'path:"3-projects/decisions/"' for g in groups)
    assert "8-episodes/chats/" in (root / ".gitignore").read_text("utf-8").splitlines()


def test_init_rooms_on_a_vault_with_notes_keeps_its_layout_and_says_how_to_move(tmp_path):
    from keepfold.cli.scaffold import init_vault

    root = tmp_path / "v"
    init_vault(root, layout="legacy")
    _, _, warned = init_vault(root, layout="rooms")
    assert vault_format.layout(root) is None and any("move-to-rooms" in w for w in warned)


def test_the_tools_write_room_folders_in_a_rooms_vault(tmp_path, monkeypatch):
    root = tmp_path / "v"
    _init(root, layout="rooms")
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
    v = Vault(root)
    c = Keepfold(v)
    c.keepfold_start()
    c.keepfold_add("domain", "Algorithms")
    c.keepfold_add("area", "Sorting", parent="algorithms")
    c.keepfold_add("concept", "Merge sort", parent="algorithms.sorting")
    c.keepfold_add("person", "Alex Kim", fields={"relation": "friend"})
    c.keepfold_log("journal", {"text": "Read about merge sort"})
    c.keepfold_patch("me/profile", "append_to_section", "Background", "- Likes Python.")
    c.keepfold_end("Learned merge sort.")
    assert legacy_folders(root) == []
    assert (root / ROOM["concepts"] / "merge-sort.md").is_file()
    assert (root / ROOM["people"] / "alex-kim.md").is_file()
    assert list((root / ROOM["journal"]).glob("*.md"))
    assert list((root / ROOM["sessions"]).glob("*.md"))
    assert "Likes Python" in (root / ROOM["me"] / "profile.md").read_text("utf-8")
    assert v.read("concept", "merge-sort").kind == "concept"


def test_the_sample_vault_lands_in_the_room_folders_and_leaves_again(tmp_path):
    from keepfold import sample

    root = tmp_path / "v"
    _init(root, layout="rooms")
    v = Vault(root)
    sample.seed(v)
    assert (root / "4-knowledge/concepts/loops.md").is_file()
    assert (root / "8-episodes/journal/2026-01-12.md").is_file()
    assert legacy_folders(root) == []
    removed, _ = sample.remove(v)
    assert "4-knowledge/concepts/loops.md" in removed
    assert not (root / "4-knowledge/concepts/loops.md").exists()
