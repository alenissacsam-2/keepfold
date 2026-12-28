"""A parsed page and the question of whether it is private."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "Note",
    "TRUTHY",
    "truthy",
    "is_private",
]


@dataclass
class Note:
    """One parsed page: its file, kind, id, front matter fields and body text."""

    path: Path
    kind: str
    id: str
    fields: dict[str, Any]  # CommentedMap from a file, a plain dict from the index
    body: str


TRUTHY = {"true", "yes", "y", "on", "1"}


def truthy(v) -> bool:
    """A frontmatter flag set in any truthy form a person might type: true, yes, y, on, 1
    (any case, quoted or not)."""
    return v is True or str(v).strip().casefold() in TRUTHY


def is_private(note: Note) -> bool:
    """Is the page private: flagged `private`, or a people page that does not say otherwise?"""
    # people pages are private unless their frontmatter says `private: false`
    p = note.fields.get("private")
    return truthy(p) or (note.kind == "person" and p is not False)
