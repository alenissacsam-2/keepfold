"""The dashboard's `subjects`: what the learner is studying at once, one row per active study plan.

A fold over the track pages, the events and the concept states, never stored. A plan shows while
it is not done or dropped, still has an unchecked step (or has no steps, as a real-world track
does), is not private, and was touched or made in the last ACTIVE_DAYS days.
"""

from __future__ import annotations

from datetime import date, timedelta

from keepfold import planner
from keepfold.render import plain

ACTIVE_DAYS = 30
SHOWN = 12  # rows; the Home tile shows the first few


def _summary(track) -> str | None:
    """A track's `summary` field as plain text (the web cuts it to its first clause)."""
    text = track.fields.get("summary")
    return plain(text, 160) if isinstance(text, str) and plain(text, 160) else None


def _step(done: int, left: int) -> dict | None:
    """The module the learner is on: {n, of}, or None for a plan with no steps."""
    total = done + left
    return {"n": done + 1, "of": total} if total else None


def _due_by_subject(states: dict, catalog, today: date) -> dict[str, int]:
    """How many concepts of each subject are due today."""
    due: dict[str, int] = {}
    for cid, st in states.items():
        if planner.is_due(st, today.isoformat()):
            subject = planner._subject(catalog, cid)
            due[subject] = due.get(subject, 0) + 1
    return due


def subject_rows(
    tracks: list[dict],
    notes: dict,
    *,
    active: dict[str, dict],
    states: dict,
    catalog,
    today: date,
    created,
) -> list[dict]:
    """Rows {id, title, step, summary, last_day, started, due}, most recently studied first.

    `tracks` is planner.plans() (non-private, not ended, unchecked steps); `notes` maps a track
    id to its parsed note; `active` is planner.last_active() (subject -> {ts, day}); `states`
    the concept states; `created` loops.created. `due` counts the subject's concepts due today."""
    due = _due_by_subject(states, catalog, today)
    cutoff = today - timedelta(days=ACTIVE_DAYS)
    rows = []
    for t in tracks:
        step = _step(t["done"], len(t["steps"]))
        if step and not t["steps"]:  # every step checked: the plan is finished
            continue
        if (note := notes.get(t["id"])) is None:  # a page the build did not parse
            continue
        studied = (active.get(t["subject"]) or {}).get("day")
        started = created(note)
        if max(date.fromisoformat(studied) if studied else started, started) < cutoff:
            continue
        rows.append(
            {
                "id": t["id"],
                "title": plain(t["title"]) or t["id"],
                "step": step,
                "summary": _summary(note),
                "last_day": studied,
                "started": started.isoformat(),
                "due": due.get(t["subject"], 0),
            }
        )
    rows.sort(key=lambda r: (max(r["last_day"] or "", r["started"]), r["id"]), reverse=True)
    return rows[:SHOWN]
