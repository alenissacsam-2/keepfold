"""Parts every Status board row builder shares."""

from __future__ import annotations

__all__ = [
    "_go",
]


def _go(section: str, label: str) -> dict:
    return {"go": section, "label": label}
