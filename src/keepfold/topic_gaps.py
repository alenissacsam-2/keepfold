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
# the Notes line `keepfold_add(track, syllabus=...)` writes on each lesson; since 1.0.1 it carries
# SUGGESTED and the lesson has no `requires` from the list (tools/track_syllabus.py)
LESSON = re.compile(r"^Lesson in \[\[([^\]|#^]+)\]\], unit .*$", re.MULTILINE)
SUGGESTED = "Suggested order"


def _body(notes: Mapping[str, dict], cid: str) -> str:
    return str((notes.get(cid) or {}).get("body") or "")


def _hard(cid: str, entry, notes: Mapping[str, dict]) -> list[str]:
    """The prerequisites of `cid` that are real: a syllabus's lesson order is a suggestion. Before
    1.0.1 a syllabus also wrote each lesson's `requires` as the lesson before it; those edges are
    told by the lesson line on both pages (a page with the SUGGESTED line has none to forgive)."""
    line = LESSON.search(_body(notes, cid))
    if not line or SUGGESTED in line[0]:
        return list(entry.requires)
    mark = f"Lesson in [[{line[1]}]]"
    return [r for r in entry.requires if mark not in _body(notes, r)]


def _worked_on(st) -> bool:
    """Has the user been taught the concept of state `st`, or answered a question on it?"""
    return bool(getattr(st, "attempts", 0) or getattr(st, "last_taught_day", None))


_TAUGHT_LINE = re.compile(r"^\d{4}-\d{2}-\d{2}: \S", re.MULTILINE)  # `taught` appends this to Notes


def of(
    cid: str,
    states: Mapping[str, Any],
    catalog,
    notes: Mapping[str, dict],
    sees: Callable[[str], bool],
) -> list[str]:
    """The gaps of concept `cid`, in words: asked and never answered, prerequisites never passed
    (those `sees` may see; only once the user was taught or answered on `cid`) and no summary
    on its page."""
    st, out = states.get(cid), []
    if n := getattr(st, "asked_not_graded", 0):
        out.append(f"asked {n} time{'s' * (n != 1)}, never answered")
    entry = catalog.entries.get(cid)
    out += [
        f"never passed {render.esc(catalog.entries[r].title, 40)} (needed first)"
        for r in (_hard(cid, entry, notes) if entry and _worked_on(st) else ())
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
