"""A retrieval pack with its gaps: what the user has not shown on a topic yet.

`keepfold_context(topic)` and `keepfold_recall` already give what is known (the pages, with their
dates, and each concept's state). This names, per concept on the topic, what is missing so the AI
app asks instead of guessing: a question asked and never answered, a prerequisite never passed
and a concept page with no summary written. Folded from the level states, the catalog and the
index's pages at call time; nothing is stored. A title is note text: the caller wraps and
escapes it. Pure."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

from keepfold import render

__all__ = ("SAYS", "MAX", "of", "lines")

SAYS = "Not shown yet. Ask the user about these before you assume anything:"
MAX = 4  # concepts with a gap per call
_TAUGHT_LINE = re.compile(r"^\d{4}-\d{2}-\d{2}: \S", re.MULTILINE)  # `taught` appends this to Notes


def of(
    cid: str,
    states: Mapping[str, Any],
    catalog,
    notes: Mapping[str, dict],
    sees: Callable[[str], bool],
) -> list[str]:
    """The gaps of concept `cid`, in words: asked and never answered, prerequisites never passed
    (those `sees` may see) and no summary on its page."""
    st, out = states.get(cid), []
    if n := getattr(st, "asked_not_graded", 0):
        out.append(f"asked {n} time{'s' * (n != 1)}, never answered")
    entry = catalog.entries.get(cid)
    out += [
        f"never passed {render.esc(catalog.entries[r].title, 40)} (needed first)"
        for r in (entry.requires if entry else ())
        if r in catalog.entries
        and sees(r)
        and not getattr(states.get(r), "pass_days", 0)  # no day with a passed answer
    ]
    note = notes.get(cid)
    if (
        note is not None
        and not str(note["fields"].get("summary") or "").strip()
        and not _TAUGHT_LINE.search(note.get("body") or "")  # a taught summary counts
    ):
        out.append("no summary written")
    return out


def lines(
    ids: list[str],
    states: Mapping[str, Any],
    catalog,
    notes: Mapping[str, dict],
    sees: Callable[[str], bool],
) -> list[str]:
    """`- [[id]] title: gap; gap` for each of up to MAX concepts of `ids` that has a gap."""
    out = []
    for cid in ids:
        if gaps := of(cid, states, catalog, notes, sees):
            title = render.esc(catalog.entries[cid].title if cid in catalog.entries else cid, 60)
            out.append(f"- [[{cid}]] {title}: " + "; ".join(gaps))
    return out[:MAX]
