"""Calendars (.ics) as a `sources.Source`: one month page of event lines. Attendees,
organizers and descriptions are never read.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from keepfold import render, sources
from keepfold.vault import Vault, VaultError

from .files import _files
from .plain_text import _EMAIL
from .reporting import REPORT, _tier

__all__ = [
    "_ESC",
    "_events",
    "_text",
    "_when",
    "calendar_source",
    "import_calendar",
]


_ESC = re.compile(r"\\([\\;,nN])")


def _events(text: str):
    """(properties) per VEVENT: name -> (params, value), the first of each name."""
    ev = None
    for line in re.sub(r"\r?\n[ \t]", "", text).splitlines():  # unfold (RFC 5545, section 3.1)
        if line.strip() == "BEGIN:VEVENT":
            ev = {}
        elif line.strip() == "END:VEVENT" and ev is not None:
            yield ev
            ev = None
        elif ev is not None and ":" in line:
            # shortcut: a sub-component's (VALARM) lines land here too; first-wins keeps the
            # event's own, which come first in every export seen
            head, value = line.split(":", 1)
            name, *params = head.split(";")
            ev.setdefault(name.upper(), (params, value))


def _text(prop) -> str:
    v = _ESC.sub(lambda m: " " if m.group(1) in "nN" else m.group(1), prop[1]) if prop else ""
    # other people write these: no addresses, and no remote images or links Obsidian would fetch
    return _EMAIL.sub("[email]", render.plain(v, limit=10_000))


def _when(prop) -> tuple[str, str]:
    """(YYYY-MM-DD, "HH:MM", "HH:MM (TZID)" or "all day"); a UTC time is shown as local."""
    params, v = prop
    v = v.strip()
    if len(v) == 8 or any(p.upper() == "VALUE=DATE" for p in params):
        return datetime.strptime(v[:8], "%Y%m%d").date().isoformat(), "all day"
    t = datetime.strptime(v[:15], "%Y%m%dT%H%M%S")
    if v.endswith("Z"):
        t = t.replace(tzinfo=UTC).astimezone()
    tz = next((p[5:].strip('"') for p in params if p.upper().startswith("TZID=")), "")
    return t.date().isoformat(), t.strftime("%H:%M") + (f" ({tz})" if tz else "")


def calendar_source(path: Path, files: list | None = None) -> sources.Source:
    """One month-page line per event: date, time, title, location and the RRULE as text (not
    expanded). Attendees, organizers and descriptions are never read. `files`: `_files`
    entries already walked (a watched folder's new and changed .ics files)."""
    if files is None:
        files = _files(path)
        if not any(n.lower().endswith(".ics") for n, *_ in files):
            raise VaultError("invalid_argument", f"Found no .ics calendar in {Path(path).name}.")
    # shortcut: an event moved to another day (same UID) keeps its old line beside the new one;
    # lines carry no UID, so replacing it needs a UID -> line store. Build that if moves matter.
    texts = [
        read().decode("utf-8-sig", errors="replace")
        for n, _, _, read in files
        if n.lower().endswith(".ics")
    ]

    def items():
        for ev in (e for t in texts for e in _events(t)):
            try:
                day, time = _when(ev["DTSTART"])
            except KeyError, ValueError:
                yield "no readable start date"
                continue
            rule, title = ev.get("RRULE"), _text(ev.get("SUMMARY")) or "(no title)"
            yield sources.Item(
                title,
                day,
                " · ".join(
                    x
                    for x in (
                        f"{day} {time}",
                        title,
                        _text(ev.get("LOCATION")),
                        f"repeats {rule[1].strip()}" if rule else "",
                    )
                    if x
                ),
            )

    return sources.Source(
        "calendar",
        "Calendar",
        "file",
        items,
        page="month",
        noun="events",
        skips=("no readable start date",),
    )


def import_calendar(
    vault: Vault, path: Path, dry_run: bool = False, private: bool = False, tier: str | None = None
) -> dict:
    """`calendar_source` through `sources.run`: one resource page per month (`calendar-YYYY-MM`,
    or a private `calendar-private-YYYY-MM` with `private`, so a private calendar never joins a
    public month page). Lines already on a page are skipped, so re-importing is safe."""
    r = sources.run(vault, calendar_source(path), _tier(private, tier), dry_run)
    return {
        "events": r["items"],
        "months": r["pages"],
        "new": r["imported"],
        **{k: r[k] for k in REPORT},
    }
