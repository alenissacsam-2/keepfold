"""Plans: the track notes, their next steps and their real deadlines."""

from __future__ import annotations

import re
from datetime import date

from keepfold import levels
from keepfold.planner.assessments import _day
from keepfold.planner.visibility import hidden
from keepfold.vault import CHECKED_RE, UNCHECKED_RE, VaultError, is_private, read_notes

_LINK_RE = re.compile(r"^\[\[([^\]|#^]+)(?:[|#^][^\]]*)?\]\]\s*")  # cut as index._target


def _subject(catalog, id: str | None, pcs: dict | None = None) -> str | None:
    """The subject an id belongs to: a catalog entry's domain, a problem's first concept's
    domain (`pcs`: levels.problem_concepts), else the id itself."""
    if id in (pcs or {}) and pcs[id]:
        cs = pcs[id]
        id = cs if isinstance(cs, str) else cs[0]
    e = catalog.entries.get(id) if id else None
    return (e.domain or e.id) if e else id


def plans(
    vault,
    catalog,
    private: set[str] | None = None,
    pcs: dict | None = None,
) -> list[dict]:
    """The non-private plans (track notes): {id, title, subject, steps[{id, title}], done,
    links}, in vault order.

    A plan is its checklist in the note's order, with no dates: `steps` are the unchecked
    items, one per linked id or text (a repeat, such as an old `## Owed` copy, is dropped),
    solved problems and private ids left out; `done` counts the checked items. Headings (old
    `## Day N` ones too) and `current_day` or date fields are ignored, so old notes still read
    and nothing is rewritten. `subject` is the track's `subject` field (a domain, area or
    concept name or id) as its domain, else the domain most of its links fall in, else the
    track id. One plan per subject is the usual shape; several may share one."""
    from keepfold.index import link_targets  # index imports planner

    private = hidden(vault, catalog) if private is None else private
    pcs = levels.problem_concepts(vault) if pcs is None else pcs
    solved = {n.id for n in read_notes(vault, "problem") if n.fields.get("status") == "solved"}
    out = []
    for track in vault.iter_notes("track"):
        if is_private(track) or track.id in private or ended(track):  # D1: its lines too
            continue
        steps, seen, done = [], set(), 0
        for line in track.body.splitlines():
            done += bool(CHECKED_RE.match(line))
            if not UNCHECKED_RE.match(line):
                continue
            text = UNCHECKED_RE.sub("", line, count=1).strip()
            m = _LINK_RE.match(text)
            id = m.group(1).strip() if m else None
            if (id or text) in seen or id in solved or id in private:
                continue  # SPEC §5: never propose a solved problem
            seen.add(id or text)
            steps.append({"id": id, "title": (text[m.end() :].strip() if m else text) or id})
        links = link_targets(track.body)
        subject, name = None, track.fields.get("subject")
        if isinstance(name, str) and name.strip():
            try:
                subject = _subject(
                    catalog,
                    catalog.resolve(name.strip().rpartition(":")[2], ("domain", "area", "concept")),
                )
            except VaultError:
                pass
        if subject is None:
            subs = [s for t in links if (s := _subject(catalog, t, pcs)) in catalog.entries]
            subject = max(dict.fromkeys(subs), key=subs.count) if subs else track.id
        out.append(
            {
                "id": track.id,
                "title": str(track.fields.get("title") or track.id),
                "subject": subject,
                "steps": steps,
                "done": done,
                "links": links,
            }
        )
    return out


def ended(track) -> bool:
    """A plan its owner finished or dropped (`status: done|dropped`): kept, never shown."""
    return track.fields.get("status") in ("done", "dropped")


DEADLINE_FIELDS = ("deadline", "placement_date")  # a track's real date, first one set wins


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
