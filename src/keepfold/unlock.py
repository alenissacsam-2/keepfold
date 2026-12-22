"""Unlock by attempt: a problem page's answer is served after the student tries.

A problem page's `## Solution` (and `## Rubric`) section, and the mistakes it lists (`##
Mistakes`, `## Past mistakes`), are held back from a read over MCP until the student has made an
attempt on that problem in the same session (a graded answer) or asked to be told (`revealed`,
a log event the server writes for `keepfold_read(reveal=true)`). The rule is a read-time fold
over the session's events: nothing is stored in the note. Pure functions, no vault access.
"""

from __future__ import annotations

from collections.abc import Iterable

from keepfold.vault.schema import HEADING_RE

# a page is held only when it has one of these (an answer to hide); the mistake headings
# go with them but never hold a page on their own
ANSWER_HEADINGS = frozenset({"solution", "solutions", "rubric"})
HELD_HEADINGS = ANSWER_HEADINGS | {"mistake", "mistakes", "past mistake", "past mistakes"}
REVEALED = "revealed"  # the payload kind of the log event keepfold_read(reveal=true) writes


def _name(heading: str) -> str:
    return heading.strip().rstrip(":").strip().lower()


def split(body: str) -> tuple[str, str]:
    """(the body without its held sections, the held sections). A section runs from its heading
    to the next heading of the same or a higher level; a `#` line inside a code fence is no
    heading."""
    kept, held, level, fence = [], [], 0, False
    for ln in body.splitlines(keepends=True):
        if ln.lstrip().startswith(("```", "~~~")):
            fence = not fence
        m = None if fence else HEADING_RE.match(ln.rstrip("\r\n"))
        if m and level and len(m.group(1)) <= level:
            level = 0  # the held section ended
        if m and not level and _name(m.group(2)) in HELD_HEADINGS:
            level = len(m.group(1))
        (held if level else kept).append(ln)
    return "".join(kept), "".join(held)


def without_held(body: str) -> str:
    """`body` less its held sections: the `drop` of a read."""
    return split(body)[0]


def is_held_heading(heading: str) -> bool:
    """Is `heading` (with or without #s) the name of a held section?"""
    return _name(heading.lstrip("#")) in HELD_HEADINGS


def is_held(body: str) -> bool:
    """Does the page have an answer section (a Solution or a Rubric) to hold back?"""
    _, held = split(body)
    return any(
        (m := HEADING_RE.match(ln.rstrip("\r\n"))) and _name(m.group(2)) in ANSWER_HEADINGS
        for ln in held.splitlines()
    )


def released(session_events: Iterable[dict], problem: str) -> bool:
    """Has this session attempted `problem` (a graded answer on it, directly or through its
    ask), or revealed it? `session_events`: the session's live events."""
    asked: dict[str, str] = {}
    target = f"problem:{problem}"
    for ev in session_events:
        kind, payload = ev.get("kind"), ev.get("payload")
        if kind == "ask":
            asked[ev["id"]] = ev.get("problem", "")
        elif kind == "grade":
            on = ev.get("problem") or asked.get(ev.get("ref"), "")
            if on == target and str(ev.get("learner_answer") or "").strip():
                return True
        elif (
            kind == "log"
            and isinstance(payload, dict)
            and (payload.get("kind"), payload.get("page")) == (REVEALED, problem)
        ):
            return True
    return False
