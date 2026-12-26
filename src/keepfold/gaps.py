"""About you's gap map: per area of the user's me/ pages, how many live lines Keepfold holds and
the day the newest was written, thinnest area first. A pure fold of the pages and the log:
nothing is stored. Counts and a day only, never a line's text; a private me/ page's areas are
left out, so a private page is never named."""

from __future__ import annotations

from collections.abc import Iterable

from keepfold import claims
from keepfold.vault import is_private, read_notes

# area id -> (me/ page, its `## ` sections; None is every section). The one table the web
# screen names its labels from.
AREAS = (
    ("study_work", "profile", ("background", "current focus")),
    ("goals", "goals", None),
    ("learning", "preferences", ("learning", "workflow")),
    ("communication", "preferences", ("communication",)),
    ("coding", "preferences", ("coding", "environment")),
    ("career", "preferences", ("career",)),
    ("personal", "preferences", ("personal",)),
    ("strengths", "personality", None),
    ("setup", "setup", None),
)


def gaps(vault, events: Iterable[dict], today: str) -> list[dict]:
    """[{area, live, last}] for each area whose page is public; `last` is the day a change
    event last wrote one of its live lines (None when none did). Fewest live lines first."""
    private = {n.id for n in read_notes(vault, "me") if is_private(n)}
    rows = [r for r in claims.rows(vault) if claims.is_live(r, today) and r["page"] not in private]
    written = claims.written_days(events)
    out = []
    for area, page, sections in AREAS:
        if page in private:
            continue
        mine = [
            r
            for r in rows
            if r["page"] == page and (sections is None or r["section"].lower() in sections)
        ]
        days = [written[k] for r in mine if (k := (page, r["id"])) in written]
        out.append({"area": area, "live": len(mine), "last": max(days, default=None)})
    return sorted(out, key=lambda a: a["live"])  # stable: the table's order among equals
