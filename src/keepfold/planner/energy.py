"""The tired-day offer: read back the energy a journal line stored (`· energy 2`) and, when it
was low, offer the short plan. A pure fold over the journal pages; nothing is stored, and the
plan is never switched, only offered."""

from __future__ import annotations

import re
from datetime import date, timedelta

LOW_ENERGY = 2  # 1 or 2 of 5 counts as low
_ENERGY = re.compile(r"· energy ([1-5])\b")


def _last_energy(vault, day: str) -> int | None:
    """The energy on the last journal line of `day` that has one."""
    path = vault.path_for("journal", day)
    if not path.is_file():
        return None
    found = _ENERGY.findall(path.read_bytes().decode("utf-8", "replace"))
    return int(found[-1]) if found else None


def offer(vault, today: str) -> str:
    """One line offering the 5-item day when the latest energy of today or yesterday was low,
    else "". Today's own reading wins over yesterday's."""
    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    for day, when in ((today, "today"), (yesterday, "yesterday")):
        energy = _last_energy(vault, day)
        if energy is not None:
            if energy <= LOW_ENERGY:
                return f"Low energy {when}: a 5-item day is ready if you want it."
            return ""
    return ""
