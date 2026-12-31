"""What one `keepfold_log` kind wrote, shared by `tools.log` and the kinds that live beside it."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

__all__ = ["_Logged", "_concept_id"]


@dataclass
class _Logged:
    """What one `keepfold_log` kind wrote: the line to show, the concept it concerns (None:
    none, or one parked in the inbox) and the extra result fields (the new row's `id`)."""

    line: str
    cid: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    say: str = ""  # one more sentence for the reply's `next`


def _concept_id(obj: str) -> str | None:
    """The concept id of a log object ('concept:<id>'); None for one parked in the inbox."""
    return obj.split(":", 1)[1] if obj.startswith("concept:") else None
