"""The tired-day offer: read back the energy a journal line stored (`· energy 2`) and, when it
was low, offer the short plan. A pure fold over the journal pages; nothing is stored, and the
plan is never switched, only offered."""

from __future__ import annotations

import re
from datetime import date, timedelta

LOW_ENERGY = 2  # 1 or 2 of 5 counts as low
SERIES_DAYS = 14  # the About you sparkline's window
_READING = {n: re.compile(rf"· {n} ([1-5])\b") for n in ("mood", "energy")}


def _last(vault, day: str, name: str) -> int | None:
    """The `name` (mood or energy) on the last journal line of `day` that has one."""
    path = vault.path_for("journal", day)
    if not path.is_file():
        return None
    found = _READING[name].findall(path.read_bytes().decode("utf-8", "replace"))
    return int(found[-1]) if found else None


def series(vault, today: str, days: int = SERIES_DAYS) -> list[dict]:
    """[{day, mood, energy}] oldest first for each of the last `days` days up to `today` that
    has a reading (a missing one is None). Counts only; the journal's words are never read."""
    out = []
    for back in range(days - 1, -1, -1):
        day = (date.fromisoformat(today) - timedelta(days=back)).isoformat()
        mood, energy = _last(vault, day, "mood"), _last(vault, day, "energy")
        if mood is not None or energy is not None:
            out.append({"day": day, "mood": mood, "energy": energy})
    return out


def offer(vault, today: str) -> str:
    """One line offering the 5-item day when the latest energy of today or yesterday was low,
    else "". Today's own reading wins over yesterday's."""
    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    for day, when in ((today, "today"), (yesterday, "yesterday")):
        energy = _last(vault, day, "energy")
        if energy is not None:
            if energy <= LOW_ENERGY:
                return f"Low energy {when}: a 5-item day is ready if you want it."
            return ""
    return ""
