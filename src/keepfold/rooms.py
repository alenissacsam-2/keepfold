"""The nine rooms: what each page is for, as a mapping over the page kinds.

Rooms are a mapping first: this file is the one place that decides a page's room, and
`index.md` groups pages by it. A vault in the `rooms-1` layout also has one folder per room
(`4-knowledge/concepts/`), named here by `ROOM_DIR` and `room_dirs`; `Vault.ROOM_DIRS` is that
map. A legacy vault keeps the folders of `Vault.KIND_DIRS`, and AI apps reach a page by its id
either way.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple


class Room(NamedTuple):
    """One room: its id, its display name and the question it answers."""

    id: str
    name: str
    answers: str


ROOMS = (
    Room("me", "Me", "who am I"),
    Room("wants", "Wants", "what do I want"),
    Room("projects", "Projects", "what am I building"),
    Room("knowledge", "Knowledge", "what do I know"),
    Room("ways", "Ways", "how do I do things"),
    Room("toolbox", "Toolbox", "my tools and skills"),
    Room("people", "People", "my people"),
    Room("episodes", "Episodes", "what happened"),
    Room("machine", "Machine", "not for reading"),
)

ROOM_DIR = {room.id: f"{n}-{room.id}" for n, room in enumerate(ROOMS, 1)}  # 1-me ... 9-machine

ROOM_OF_KIND = {
    "me": "me",
    "loop": "wants",
    "track": "wants",
    "application": "wants",
    "project": "projects",
    "decision": "projects",
    "concept": "knowledge",
    "domain": "knowledge",
    "area": "knowledge",
    "problem": "knowledge",
    "mistake": "knowledge",
    "assessment": "knowledge",
    "session": "knowledge",
    "person": "people",
    "journal": "episodes",
    "resource": "episodes",
    "note": "episodes",
    "browse": "episodes",
    "rollup": "machine",
}

# `me/` pages that live in another room than the `me` kind's own
ROOM_OF_ME_PAGE = {"goals": "wants", "preferences": "ways"}


FLAT_KINDS = ("me", "person")  # their pages sit directly in the room folder
UNMOVED_KINDS = ("browse",)  # browse/ keeps its place: the privacy guards key on browse/private


def room_dirs(kind_dirs: dict[str, str]) -> dict[str, str]:
    """Each movable kind's folder in the rooms layout (`1-me`, `4-knowledge/concepts`), from its
    legacy folder name in `kind_dirs`. A kind with no room, or in UNMOVED_KINDS, has none."""
    return {
        kind: ROOM_DIR[ROOM_OF_KIND[kind]]
        if kind in FLAT_KINDS
        else f"{ROOM_DIR[ROOM_OF_KIND[kind]]}/{legacy}"
        for kind, legacy in kind_dirs.items()
        if kind in ROOM_OF_KIND and kind not in UNMOVED_KINDS
    }


def room_of(kind: str, page_id: str | None = None) -> str:
    """The room id of a page kind; a `me/` page may name its own room by id."""
    if kind == "me" and page_id in ROOM_OF_ME_PAGE:
        return ROOM_OF_ME_PAGE[page_id]
    return ROOM_OF_KIND[kind]


def missing_rooms(kinds: Iterable[str]) -> list[str]:
    """The kinds with no room, so a new kind forces a decision before it ships."""
    return [kind for kind in kinds if kind not in ROOM_OF_KIND]
