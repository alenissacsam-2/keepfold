"""Said versus did: what the user stated (a plan's study days a week, loops with a due date,
decisions with a review date) beside what the record then shows. A pure fold at read time, no
model and nothing stored; each row is two numbers the page words neutrally ("Planned 5, did 3"),
never a verdict."""

from __future__ import annotations

from datetime import timedelta

from keepfold import loops
from keepfold.goal_board import LINK, moves, since
from keepfold.render import plain
from keepfold.vault import is_private, read_notes

PLAN_DAYS = 7  # a plan's `days_per_week` is held against the last week


def _title(n) -> str:
    return plain(str(n.fields.get("title") or n.id), 80)


def _plans(vault, seen: list, today: str) -> list[dict]:
    """A study plan (track note) with a `days_per_week` of 1 to 7: the days of the last week with
    a move on the plan or a page it links."""
    start, out = since(today, PLAN_DAYS), []
    for n in read_notes(vault, "track"):
        want = n.fields.get("days_per_week")
        if (
            is_private(n)
            or isinstance(want, bool)
            or not isinstance(want, int)
            or not 1 <= want <= 7
        ):
            continue
        ids = {n.id, *(m.strip() for m in LINK.findall(n.body))}
        days = {d for d, _, i in seen if i in ids and start <= d <= today}
        out.append({"kind": "plan", "id": n.id, "title": _title(n), "said": want, "did": len(days)})
    return out


def _loops(vault, today: str) -> list[dict]:
    """Loops that fell due in the last two weeks (a dropped one is the user's own call,
    so it is left out): how many were done."""
    start = since(today)
    due = [
        n
        for n in read_notes(vault, "loop")
        if not is_private(n)
        and n.fields.get("status") != "dropped"
        and (d := loops.parse_day(n.fields.get("due")))
        and start <= d.isoformat() <= today
    ]
    done = sum(n.fields.get("status") == "done" for n in due)
    return (
        [{"kind": "loops", "id": None, "title": "", "said": len(due), "did": done}] if due else []
    )


def _decisions(vault, today: str) -> list[dict]:
    """Accepted decisions whose review date fell in the last two weeks: how many have
    an `## Outcome` written."""
    start, due = since(today), []
    for n in read_notes(vault, "decision"):
        if n.fields.get("status") != "accepted" or is_private(n):
            continue
        made = loops.parse_day(n.fields.get("date"))
        review = loops.parse_day(n.fields.get("review_on")) or (
            made + timedelta(days=loops.REVIEW_DAYS) if made else None
        )
        if review and start <= review.isoformat() <= today:
            due.append(n)
    done = sum(bool(loops.section_text(n.body, "Outcome")) for n in due)
    return (
        [{"kind": "decisions", "id": None, "title": "", "said": len(due), "did": done}]
        if due
        else []
    )


def fold(vault, events, today: str) -> list[dict]:
    """[{kind: plan | loops | decisions, id, title, said, did}]: only rows with something said.
    `events` are live events; `vault` serves `iter_notes`."""
    return [*_plans(vault, moves(events), today), *_loops(vault, today), *_decisions(vault, today)]
