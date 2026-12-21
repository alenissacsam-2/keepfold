"""Coursework bookkeeping: credits, grades (SGPA), attendance against the 75% rule, internal marks.

A course is a track on the `coursework` path. The notes hold only what the student typed (a
track's `credits`, `grade`, `classes_held`, `classes_attended`; an assessment's `score` and its
`course` link). Every number here is a fold of those fields, never stored. `fold` is pure: the
paths fold gives it the shown (non-private) tracks and assessments. `check_course` is the one
boundary check, used by keepfold_add and by keepfold_patch set_field.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from keepfold.index_cols import edge_targets
from keepfold.planner.placement import _number
from keepfold.vault import invalid

# letter -> grade points on the 10-point scale most Indian universities use
GRADE_POINTS = {"O": 10, "A+": 9, "A": 8, "B+": 7, "B": 6, "C": 5, "P": 4, "F": 0}
# why 75%: most universities bar a student from the end-semester exam below this attendance
ATTENDANCE_RULE = 0.75
COURSE_FIELDS = ("credits", "grade", "classes_held", "classes_attended")
CREDITS_MAX = 30
POINTS_MAX = 10
SGPA_DIGITS, SHARE_DIGITS = 2, 4


@dataclass
class Coursework:
    """`courses`: one dict per course {id, title, credits, grade, points, attendance, marks};
    `sgpa`: credit-weighted grade points over the courses that have both, else None."""

    courses: list[dict]
    sgpa: float | None


# ---- the boundary check --------------------------------------------------------------------


def _whole(number: float) -> float | int:
    """4.0 as 4, so a page keeps the number as the student typed it."""
    return int(number) if number == int(number) else number


def _grade(value) -> str | float | None:
    """A grade as a letter of GRADE_POINTS (upper-cased) or a number 0 to 10, else None."""
    if isinstance(value, str) and (letter := value.strip().upper()) in GRADE_POINTS:
        return letter
    number = _number(value)
    return _whole(number) if number is not None and 0 <= number <= POINTS_MAX else None


def _count(value) -> int | None:
    """A whole number from 0 up, else None."""
    number = _number(value)
    return int(number) if number is not None and number == int(number) and number >= 0 else None


def _parsed(fields: dict, out: dict, name: str, parse, wanted: str) -> None:
    """Replace `out[name]` by its parsed value when `fields` has it; refuse what does not parse."""
    if fields.get(name) is None:
        return
    out[name] = parse(fields[name])
    if out[name] is None:
        raise invalid(f"{name} must be {wanted}.")


def _credits(value) -> float | None:
    number = _number(value)
    return _whole(number) if number is not None and 0 <= number <= CREDITS_MAX else None


def check_course(fields: dict, stored: dict | None = None) -> dict:
    """A course's fields (COURSE_FIELDS) checked and normalized; other fields pass unchanged.

    `stored`: the page's fields, for one field set on its own: the attended count may never pass
    the held one."""
    out, stored = dict(fields), stored or {}
    _parsed(fields, out, "credits", _credits, f"a number from 0 to {CREDITS_MAX}, such as 4")
    _parsed(fields, out, "grade", _grade, f"a letter ({', '.join(GRADE_POINTS)}) or points 0 to 10")
    for name in ("classes_held", "classes_attended"):
        _parsed(fields, out, name, _count, "a whole number, 0 or more")
    held = out.get("classes_held", _count(stored.get("classes_held")))
    attended = out.get("classes_attended", _count(stored.get("classes_attended")))
    if held is not None and attended is not None and attended > held:
        raise invalid("classes_attended cannot be more than classes_held.")
    return out


def course_link(vault, value) -> str:
    """An assessment's `course` as a `[[track-id]]` link; the track must exist."""
    targets = edge_targets(value)
    if len(targets) != 1 or not vault.path_for("track", targets[0]).is_file():
        raise invalid("course must name one existing track, such as [[operating-systems]].")
    return f"[[{targets[0]}]]"


# ---- the fold ------------------------------------------------------------------------------


def attendance(held, attended) -> dict | None:
    """{held, attended, share, can_miss, need} from the two counts; None when either is missing.

    can_miss: classes that can still be skipped with attendance at the rule or above.
    need: classes to attend in a row to get back to the rule."""
    held, attended = _count(held), _count(attended)
    if held is None or attended is None or attended > held:
        return None
    return {
        "held": held,
        "attended": attended,
        "share": round(attended / held, SHARE_DIGITS) if held else None,
        "can_miss": max(0, math.floor(attended / ATTENDANCE_RULE - held)),
        "need": max(0, math.ceil((ATTENDANCE_RULE * held - attended) / (1 - ATTENDANCE_RULE))),
    }


def _mark(test) -> dict | None:
    """An assessment's score as {id, title, score, max, share}: a number, or text like "18/20";
    None when it has no score that reads as one."""
    raw = test.fields.get("score")
    score, _, top = str(raw).partition("/") if raw is not None else ("", "", "")
    score, top = _number(score.strip() or None), _number(top.strip() or None)
    if score is None or score < 0 or (top is not None and top <= 0):
        return None
    return {
        "id": test.id,
        "title": str(test.fields.get("title") or test.id),
        "score": score,
        "max": top,
        "share": round(score / top, SHARE_DIGITS) if top else None,
    }


def _course(track, tests: list) -> dict:
    f = track.fields
    grade, credits = _grade(f.get("grade")), _number(f.get("credits"))
    mine = [t for t in tests if track.id in edge_targets(t.fields.get("course") or [])]
    return {
        "id": track.id,
        "title": str(f.get("title") or track.id),
        "credits": credits,
        "grade": grade,
        "points": GRADE_POINTS[grade] if isinstance(grade, str) else grade,
        "attendance": attendance(f.get("classes_held"), f.get("classes_attended")),
        "marks": [m for t in mine if (m := _mark(t))],
    }


def sgpa(courses: list[dict]) -> float | None:
    """Credit-weighted mean of grade points over the courses with credits and a grade."""
    graded = [c for c in courses if c["credits"] is not None and c["points"] is not None]
    total = sum(c["credits"] for c in graded)
    if not total:
        return None
    return round(sum(c["credits"] * c["points"] for c in graded) / total, SGPA_DIGITS)


def fold(tracks: list, tests: list) -> Coursework:
    """The courses of `tracks` (the shown tracks of the coursework path, in order), each with the
    marks of the `tests` that link it by `course`, and the path's SGPA."""
    courses = [_course(t, tests) for t in tracks]
    return Coursework(courses, sgpa(courses))
