"""The index, links and exports read a vault the same in both layouts. One fixture vault gets a
person, a note, a journal day and a saved chat, then a copy is moved into the room folders by
hand (a stamp with layout rooms-1); what each layout answers must match, as ids and paths."""

import shutil
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from keepfold import export_notes, lint, relink, tombstone, vault_format
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.index import Index
from keepfold.tools.patch.gates import PatchGates
from keepfold.vault import CHAT_ARCHIVE, Vault, logical, page_key

pytestmark = pytest.mark.usefixtures("home")

FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _stamping(monkeypatch):
    monkeypatch.setattr(vault_format, "AUTO_STAMP", True)
    monkeypatch.setattr(vault_format, "READ_GAP_S", 0)


def build(root: Path) -> Vault:
    """The mini vault plus one page of the kinds it lacks, in the legacy layout."""
    shutil.copytree(FIXTURE, root)
    v = Vault(root)
    vault_format.write_stamp(v, created=True)
    v.create_note(
        "person", "alex-kim", {"title": "Alex Kim"}, "Met at the fair. [[two-pointers]]\n"
    )
    v.create_note("person", "sam-lee", {"title": "Sam Lee", "private": False}, "A public one.\n")
    v.create_note("note", "reading-list", {"title": "Reading list"}, "See [[people/alex-kim]].\n")
    v.create_note("journal", "2026-12-20", {"title": "Day"}, "Practised [[arrays-basics]].\n")
    v.create_note(
        "resource", "chat-1", {"title": "Chat one"}, "Talked about pointers.\n", folder=CHAT_ARCHIVE
    )
    return v


def move_to_rooms(v: Vault) -> None:
    """By hand, as the move command will: every kind's folder renamed to its room folder."""
    for kind, room in Vault.ROOM_DIRS.items():
        old = v.root / Vault.KIND_DIRS[kind]
        if old.is_dir():
            (v.root / room).parent.mkdir(parents=True, exist_ok=True)
            old.rename(v.root / room)
    chats = v.root / CHAT_ARCHIVE
    if chats.is_dir():
        (v.root / Vault.ROOM_CHATS).parent.mkdir(parents=True, exist_ok=True)
        chats.rename(v.root / Vault.ROOM_CHATS)
    with v.lock():
        vault_format.save(v, vault_format.with_layout(vault_format.state(v.root).stamp, "rooms-1"))


@pytest.fixture(params=["legacy", "rooms"])
def v(request, tmp_path):
    vault = build(tmp_path / "vault")
    if request.param == "rooms":
        move_to_rooms(vault)
        assert (vault.root / "4-knowledge" / "concepts").is_dir()
        assert not (vault.root / "concepts").exists()
    return vault


# --- the index -------------------------------------------------------------------------------


def test_the_index_holds_every_page_and_keys_it_by_its_legacy_folder(v):
    idx = Index(v, Catalog.load(v))
    assert {"reading-list", "2026-12-20", "chat-1", "profile", "lc-1"} <= set(idx._notes)
    assert "alex-kim" in idx._private  # a people page is private, but indexed for the owner's view
    keys = {idx._rel(p) for p in idx._ids}
    assert {
        "me/profile.md",
        "people/alex-kim.md",
        "notes/reading-list.md",
        "journal/2026-12-20.md",
        "chats/chat-1.md",
        "concepts/two-pointers.md",
    } <= keys


def test_find_answers_the_same_in_both_layouts(v):
    idx = Index(v, Catalog.load(v))
    assert [h["id"] for h in idx.find("two pointers")][0] == "two-pointers"
    assert "chat-1" in [h["id"] for h in idx.find("pointers")]
    assert "reading-list" in [h["id"] for h in idx.find("reading list")]


def test_a_page_written_after_the_index_opened_is_found_on_the_next_sync(v):
    idx = Index(v, Catalog.load(v))
    assert not idx.find("zebra crossing")
    v.create_note("concept", "zebra-crossing", {"title": "Zebra crossing"}, "stripes\n")
    assert [h["id"] for h in Index(v, Catalog.load(v)).find("zebra crossing")] == ["zebra-crossing"]
    assert "zebra-crossing" in [h["id"] for h in idx.find("zebra crossing")]  # the open one too


def test_page_key_is_the_legacy_folder_in_both_layouts():
    assert page_key(Path("/v/1-me/core.md")) == "me/core.md"
    assert page_key(Path("/v/me/core.md")) == "me/core.md"
    assert page_key(Path("/v/4-knowledge/concepts/x.md")) == "concepts/x.md"
    assert page_key(Path("/v/8-episodes/chats/c.md")) == "chats/c.md"
    assert page_key(Path("/v/7-people/a.md")) == "people/a.md"


# --- links -----------------------------------------------------------------------------------


def test_a_path_qualified_link_resolves_in_both_layouts(v):
    files = relink._pages(v.root)
    names = relink._Names(v.root, files)
    here = names.resolve("people/alex-kim")  # the legacy form, as an AI app wrote it
    assert here is not None and here.endswith("alex-kim.md")
    assert names.resolve("alex-kim") == here
    assert names.resolve(Vault.ROOM_DIRS["person"] + "/alex-kim") in (here, None)


def test_the_people_hub_links_each_page_by_the_folder_it_is_in(v):
    folder = v.home("person")
    assert f"[[{folder}/sam-lee]]" in relink.hub_text(v)
    assert "alex-kim" not in relink.hub_text(v)  # a private page is left out
    fixes = relink.people_fixes(v)
    assert {p.name for p in fixes if p.parent.name != "notes"} >= {"alex-kim.md"}
    assert v.path_for("note", relink.HUB) in fixes


def test_relink_reports_no_unresolved_link_for_the_people_path(v):
    out = relink.run(v, dry_run=True)
    assert "people/alex-kim" not in {row["target"] for row in out["unresolved"]}


def test_lint_counts_a_people_path_link_as_a_link_to_the_person(v):
    fm, body = lint._out_edges({}, "see [[people/alex-kim]] and [[7-people/alex-kim]]")
    assert body == {"alex-kim"}


def test_a_note_ref_names_a_folder_in_either_layout(v):
    gates = SimpleNamespace(vault=v, catalog=None)
    ref = PatchGates._note_ref
    assert ref(gates, "concepts/two-pointers") == ("concept", "two-pointers")
    assert ref(gates, "4-knowledge/concepts/two-pointers") == ("concept", "two-pointers")
    assert ref(gates, "1-me/profile") == ("me", "profile")
    assert ref(gates, "me/profile") == ("me", "profile")


# --- forget and export -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "see 4-knowledge/concepts/two-pointers.md",
        "see [[4-knowledge/concepts/two-pointers]]",
        "see concepts/two-pointers",
        "see [[concepts/two-pointers|x]]",
    ],
)
def test_a_forgotten_page_is_found_by_its_room_path_as_by_its_legacy_one(text):
    ids = [
        (m.group(1) or m.group(2) or m.group(3)).removesuffix(".md")
        for m in tombstone.LINK.finditer(text)
    ]
    assert ids == ["two-pointers"]


def test_a_room_path_to_a_chat_or_a_person_page_matches_too():
    got = [m.group(0) for m in tombstone.LINK.finditer("8-episodes/chats/c-1.md and 7-people/amy")]
    assert got == ["8-episodes/chats/c-1.md", "7-people/amy"]


def export_files(v: Vault, tmp_path: Path) -> set[str]:
    dest = tmp_path / "export"
    export_notes.export(v, dest, list(EventLog(v).iter_events()), NOW)
    return {
        logical(p.relative_to(dest).as_posix())
        for p in dest.rglob("*")
        if p.is_file() and p.suffix == ".md"
    }


def test_the_folder_export_holds_the_same_pages_in_both_layouts(v, tmp_path):
    got = export_files(v, tmp_path)
    assert {"me/profile.md", "journal/2026-12-20.md", "concepts/two-pointers.md"} <= got
    assert "archive/chats/chat-1.md" in got
    assert "people/sam-lee.md" in got and "people/alex-kim.md" not in got  # a private page stays


def test_the_export_kinds_follow_the_folder_in_both_layouts():
    assert export_notes._kind("4-knowledge/concepts/x.md") == "concept"
    assert export_notes._kind("concepts/x.md") == "concept"
    assert export_notes._kind("8-episodes/chats/c.md") == "resource"
    assert export_notes._kind("1-me/profile.md") == "me"
