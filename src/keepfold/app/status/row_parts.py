"""Parts every Status board row builder shares."""

from __future__ import annotations

__all__ = [
    "_go",
    "make_row",
]


def _go(section: str, label: str) -> dict:
    """The action that opens another section of the app."""
    return {"go": section, "label": label}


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
