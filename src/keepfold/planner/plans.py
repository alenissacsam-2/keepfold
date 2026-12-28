"""Plans: the track notes, their next undone steps and their real deadlines.

A plan is a checklist in a note's own order with no dates, so switching subjects only pauses
it and nothing is ever "behind". Real dates belong to assessments and to a track's `deadline`.
"""

from __future__ import annotations

import re
from contextlib import suppress
from datetime import date

from keepfold import levels
from keepfold.planner.assessments import _day
from keepfold.planner.visibility import hidden
from keepfold.vault import (
    CHECKED_RE,
    HEADING_RE,
    UNCHECKED_RE,
    VaultError,
    is_private,
    read_notes,
)

_LINK_RE = re.compile(r"^\[\[([^\]|#^]+)(?:[|#^][^\]]*)?\]\]\s*")  # cut as index._target
DEADLINE_FIELDS = ("deadline", "placement_date")  # a track's real date, first one set wins


def _subject(catalog, id: str | None, pcs: dict | None = None) -> str | None:
    """The subject an id belongs to: a catalog entry's domain, a problem's first concept's
    domain (`pcs`: levels.problem_concepts), else the id itself."""
    pcs = pcs or {}
    if id in pcs and pcs[id]:
        cs = pcs[id]
        id = cs if isinstance(cs, str) else cs[0]
    e = catalog.entries.get(id) if id else None
    return (e.domain or e.id) if e else id


def plans(
    vault,
    catalog,
    private: set[str] | None = None,
    pcs: dict | None = None,
    *,
    include_ended: bool = False,
) -> list[dict]:
    """The non-private plans (track notes): {id, title, subject, steps[{id, title}], done,
    links}, in vault order. A finished or dropped plan is left out unless `include_ended`
    (the learning paths keep finished phases).

    A plan is its checklist in the note's order, with no dates: `steps` are the unchecked
    items, one per linked id or text (a repeat, such as an old `## Owed` copy, is dropped),
    solved problems and private ids left out; `done` counts the checked items. Headings (old
    `## Day N` ones too) and `current_day` or date fields are ignored, so old notes still read
    and nothing is rewritten. `subject` is the track's `subject` field (a domain, area or
    concept name or id, or a list of them: the first known counts) as its domain, else the domain
    most of its links fall in, else the track id. One plan per subject is the usual shape;
    several may share one."""
    from keepfold.index import link_targets  # index imports planner

    private = hidden(vault, catalog) if private is None else private
    pcs = levels.problem_concepts(vault) if pcs is None else pcs
    solved = {n.id for n in read_notes(vault, "problem") if n.fields.get("status") == "solved"}
    out = []
    for track in vault.iter_notes("track"):
        if is_private(track) or track.id in private:
            continue
        if ended(track) and not include_ended:
            continue
        steps, done = _plan_steps(track.body, solved, private)
        links = link_targets(track.body)
        out.append(
            {
                "id": track.id,
                "title": str(track.fields.get("title") or track.id),
                "subject": _plan_subject(catalog, track, links, pcs),
                "steps": steps,
                "done": done,
                "links": links,
            }
        )
    return out


def _plan_steps(body: str, solved: set[str], private: set[str]) -> tuple[list[dict], int]:
    """A track body's unchecked steps and its count of checked ones."""
    steps, seen, done = [], set(), 0
    for line in body.splitlines():
        done += bool(CHECKED_RE.match(line))
        step = _unchecked_step(line, seen, solved, private)
        if step:
            steps.append(step)
    return steps, done


def _unchecked_step(line: str, seen: set, solved: set[str], private: set[str]) -> dict | None:
    """One checklist line as a step {id, title}, or None: not an unchecked item, a repeat of one
    already `seen`, a solved problem (never proposed again) or a private id."""
    if not UNCHECKED_RE.match(line):
        return None
    text = UNCHECKED_RE.sub("", line, count=1).strip()
    link = _LINK_RE.match(text)
    step_id = link.group(1).strip() if link else None
    if (step_id or text) in seen or step_id in solved or step_id in private:
        return None
    seen.add(step_id or text)
    return {"id": step_id, "title": (text[link.end() :].strip() if link else text) or step_id}


def subject_ids(catalog, track) -> list[str]:
    """The catalog ids (domain, area or concept) the track's `subject` names, in order. `subject`
    is one name or a list of names; a name the catalog does not know is skipped."""
    raw = track.fields.get("subject")
    out = []
    for name in raw if isinstance(raw, list) else [raw]:
        if isinstance(name, str) and name.strip():
            with suppress(VaultError):
                out.append(
                    catalog.resolve(name.strip().rpartition(":")[2], ("domain", "area", "concept"))
                )
    return out


def section_of(body: str, step: dict) -> str | None:
    """The heading just above `step` (an item of plans()' `steps`) in a track body, so an old
    `## Day 14` sprint reads as a position. The note's own title and the `## Steps` heading every
    new track starts with say nothing about where the learner is, so they give None."""
    section = None
    for line in body.splitlines():
        heading = HEADING_RE.match(line)
        if heading:
            named = len(heading[1]) > 1 and heading[2].casefold() != "steps"
            section = heading[2] if named else None
        elif _unchecked_step(line, set(), set(), set()) == step:
            return section
    return None


def _plan_subject(catalog, track, links: list[str], pcs: dict) -> str:
    """The first of the track's `subject` names the catalog knows, as its domain, else the
    domain most of its links fall in, else the track id."""
    ids = subject_ids(catalog, track)
    subject = _subject(catalog, ids[0]) if ids else None
    if subject is not None:
        return subject
    subjects = [
        s for t in links if (s := _subject(catalog, t, pcs)) is not None and s in catalog.entries
    ]
    return max(dict.fromkeys(subjects), key=subjects.count) if subjects else track.id


def ended(track) -> bool:
    """A plan its owner finished or dropped (`status: done|dropped`): kept, never shown."""
    return track.fields.get("status") in ("done", "dropped")


def _deadline(track) -> date | None:
    return next((x for f in DEADLINE_FIELDS if (x := _day(track.fields.get(f) or ""))), None)


def deadlines(vault, day: date | str) -> list[dict]:
    """A plan's real deadline (its `deadline`, else old notes' `placement_date`), which stays
    beside exams although plan steps have no dates: {kind: "deadline", id, title, date, days}
    for each non-private track dated `day` or later, soonest first (ties by id)."""
    day = date.fromisoformat(day) if isinstance(day, str) else day
    out = []
    for track in vault.iter_notes("track"):
        d = _deadline(track)
        if d and d >= day and not is_private(track) and not ended(track):
            out.append(
                {
                    "kind": "deadline",
                    "id": track.id,
                    "title": str(track.fields.get("title") or track.id),
                    "date": d.isoformat(),
                    "days": (d - day).days,
                }
            )
    return sorted(out, key=lambda x: (x["date"], x["id"]))


def overdue_plans(vault, day: date | str) -> list[dict]:
    """Active, non-private plans whose deadline is before `day`, oldest first, as unsettled()
    rows: {id, title, kind: "track", date, why: "plan past deadline"}."""
    day = date.fromisoformat(day) if isinstance(day, str) else day
    out = []
    for track in vault.iter_notes("track"):
        d = _deadline(track)
        if d and d < day and not is_private(track) and not ended(track):
            out.append(
                {
                    "id": track.id,
                    "title": str(track.fields.get("title") or track.id),
                    "kind": "track",
                    "date": d.isoformat(),
                    "why": "plan past deadline",
                }
            )
    return sorted(out, key=lambda x: (x["date"], x["id"]))
