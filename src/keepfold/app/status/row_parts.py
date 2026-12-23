"""Parts every Status board row builder shares."""

from __future__ import annotations

__all__ = [
    "_go",
    "make_row",
]


def _go(section: str, label: str, at: str | None = None) -> dict:
    """The action that opens another section of the app; `at` is the id of the row it scrolls to."""
    return {"go": section, "label": label, **({"at": at} if at else {})}


def make_row(
    row_id: str, label: str, state: str, value, detail, *, action: dict | None = None
) -> dict:
    """A Status row with its keys in the order the page and the report read them."""
    return {
        "id": row_id,
        "label": label,
        "state": state,
        "value": value,
        "detail": detail,
        "action": action,
    }
