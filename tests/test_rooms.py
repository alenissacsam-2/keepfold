"""The nine rooms: every page kind has one room, and index.md groups pages by room."""

from pathlib import Path

from ruamel.yaml.comments import CommentedMap

from keepfold.render import INDEX_HEADER, index_md
from keepfold.rooms import ROOMS, missing_rooms, room_of
from keepfold.vault import Note, Vault

ROOM_IDS = [room.id for room in ROOMS]


def _note(kind: str, id: str, **fields) -> Note:
    return Note(Path(f"{id}.md"), kind, id, CommentedMap(fields), "")


def test_every_kind_maps_to_exactly_one_existing_room():
    assert missing_rooms(Vault.KIND_DIRS) == []
    for kind in Vault.KIND_DIRS:
        assert room_of(kind) in ROOM_IDS


def test_room_ids_are_unique_and_there_are_nine():
    assert len(ROOM_IDS) == 9
    assert len(set(ROOM_IDS)) == 9


def test_a_new_kind_without_a_room_fails_the_coverage_check():
    assert missing_rooms([*Vault.KIND_DIRS, "gadget"]) == ["gadget"]


def test_me_pages_can_sit_in_another_room():
    assert room_of("me", "goals") == "wants"
    assert room_of("me", "preferences") == "ways"
    assert room_of("me", "profile") == "me"


def test_index_groups_pages_under_room_headings_in_room_order():
    notes = [
        _note("journal", "2026-12-01", summary="A day"),
        _note("project", "alpha", summary="Alpha"),
        _note("concept", "sorting", summary="Sorting"),
        _note("me", "goals", summary="Goals"),
        _note("me", "profile", summary="Profile"),
    ]
    text = index_md(notes, {}, {})
    assert text.startswith(INDEX_HEADER)
    order = ["## Me", "## Wants", "## Projects", "## Knowledge", "## Episodes"]
    positions = [text.index(heading) for heading in order]
    assert positions == sorted(positions)
    assert text.index("## Wants") < text.index("[[goals]]") < text.index("## Projects")
    assert "## Ways" not in text  # an empty room gets no heading
    assert "### About me" in text
