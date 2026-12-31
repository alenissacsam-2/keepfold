"""The placement pipeline: unsettled tests, applications, eligibility rules and where marks went.

An application's `status` is its stage, in the order of STAGES (`interview` covers the
interview rounds); no status yet is "not applied". Rejected, withdrawn and a joining letter take
it off the pipeline. Titles and `why` lines here hold raw note text: the caller escapes them.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date

from keepfold.events import live
from keepfold.planner.assessments import _day
from keepfold.vault import invalid, is_private

TAKEN_ASK_DAYS = 14  # a `taken` test with no result this many days on is asked about again
STAGES = ("applied", "oa", "interview", "offer", "accepted", "joining_letter")
STAGE_WORDS = {None: "not applied", "oa": "OA", "joining_letter": "joining letter"}
CLOSED_STAGES = ("rejected", "withdrawn", "joining_letter")
RULE_FIELDS = ("min_cgpa", "branches", "max_backlogs")  # an application's eligibility rules
# an assessment_result's `error_type`: where most marks went
ERROR_TYPES = {
    "approach": "wrong approach",
    "time": "ran out of time",
    "edge_case": "missed an edge case",
    "careless": "careless slip",
}
_CGPA_RE = re.compile(r"\b(?:c?gpa|cpi)\b(.{0,40})", re.IGNORECASE)
_BACKLOGS_RE = re.compile(
    r"\b(no|zero|\d{1,2})\s+(?:\w+\s+)?backlogs?\b|\bbacklogs?\b\W{0,3}"
    r"(?:(?:is|are)\s+)?(none|nil|no|zero|\d{1,2})\b",
    re.IGNORECASE,
)
_BRANCH_RE = re.compile(r"\bbranch\b\s*(?::|=|\bis\b)\s*([^.;,()\n]{1,60})", re.IGNORECASE)


# ---- unsettled tests ----------------------------------------------------------------------


def unsettled(
    assessments: list[dict], today: date | str, overdue: Sequence[dict] = ()
) -> list[dict]:
    """Tests the exam clock cannot place, so someone has to ask: non-private assessments
    (rows of assessments()) pending with no date (`why` "no date") or a past one ("date
    passed"), or `taken` on a day more than TAKEN_ASK_DAYS ago ("result not out") or with no
    date ("no date": once dated, its result is asked about in time); then
    `overdue` (overdue_plans rows). Each {id, title, kind: "assessment", date (or None), why}."""
    today = date.fromisoformat(today) if isinstance(today, str) else today
    out = []
    for a in assessments:
        if a.get("private"):
            continue
        day = _day(a.get("date") or "")
        why = _why_unsettled(a.get("outcome") or "pending", day, today)
        if why:
            out.append(
                {
                    "id": a["id"],
                    "title": a.get("title") or label(a),
                    "kind": "assessment",
                    "date": day.isoformat() if day else None,
                    "why": why,
                }
            )
    return out + list(overdue)


def _why_unsettled(outcome: str, day: date | None, today: date) -> str | None:
    """Why an assessment needs asking about, or None when the exam clock covers it."""
    if outcome == "pending" or outcome == "taken" and day is None:  # no date, no result clock
        return "no date" if day is None else "date passed" if day < today else None
    if outcome == "taken" and day and (today - day).days > TAKEN_ASK_DAYS:
        return "result not out"
    return None


def label(a) -> str:
    """An assessment's name from its company and kind: "Acme OA", the kind said once
    ("Practice OA" + oa); with no company its title, else its kind or id."""
    company, kind = str(a.get("company") or ""), str(a.get("kind") or "")
    if not company and a.get("title"):
        return str(a["title"])
    if kind.lower() in company.lower().split():
        kind = ""
    elif kind.lower() == "oa":
        kind = "OA"
    return f"{company} {kind}".strip() or a.get("id", "")


# ---- eligibility rules --------------------------------------------------------------------


def _number(v) -> float | None:
    """`v` as a finite number, or None (a bool, text that is no number, nan, infinity)."""
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except TypeError, ValueError:
        return None
    return x if x == x and abs(x) != float("inf") else None


def _branches(v) -> list[str]:
    """A rule's branches: a list of names, or one comma-separated string (set_field's form)."""
    items = v.split(",") if isinstance(v, str) else v if isinstance(v, list) else []
    return [b.strip() for b in items if isinstance(b, str) and b.strip()]


def check_rules(fields: dict) -> dict:
    """An application's eligibility rules checked at the boundary and normalized: min_cgpa a
    number 0 to 100, max_backlogs a whole number 0 to 99, branches 1 to 20 names (a comma
    string is split). Other fields pass unchanged."""
    out = dict(fields)
    if fields.get("min_cgpa") is not None:
        x = _number(fields["min_cgpa"])
        if x is None or not 0 <= x <= 100:
            raise invalid("min_cgpa must be a number, such as 7.5.")
        out["min_cgpa"] = x
    if fields.get("max_backlogs") is not None:
        x = _number(fields["max_backlogs"])
        if x is None or x != int(x) or not 0 <= x <= 99:
            raise invalid("max_backlogs must be a whole number, such as 0.")
        out["max_backlogs"] = int(x)
    if fields.get("branches") is not None:
        v, names = fields["branches"], _branches(fields["branches"])
        if (
            not names
            or len(names) > 20
            or any(len(b) > 60 for b in names)
            or isinstance(v, list)
            and len(names) != len(v)
        ):
            raise invalid("branches must be a list of branch names, such as CSE and IT.")
        out["branches"] = names
    return out


def student(vault, today: str | None = None) -> dict:
    """The student's own figures for eligibility from me/profile's live lines (a later line
    wins): {cgpa, branch, backlogs}, each None when no line gives it. `branch` is raw untrusted
    text; the caller escapes it."""
    from keepfold import claims  # claims imports reflect, which imports planner

    figures = {"cgpa": None, "branch": None, "backlogs": None}
    for row in claims.rows(vault):
        if row["page"] == "profile" and claims.is_live(row, today):
            _read_figures(claims.bare(row["text"]), figures)
    return figures


def _read_figures(text: str, figures: dict) -> None:
    """Take the CGPA, backlog count and branch a profile line states into `figures`."""
    if m := _CGPA_RE.search(text):  # a decimal first: "CGPA after sem 6 is 8.1"
        n = re.search(r"\d{1,2}\.\d{1,2}", m.group(1)) or re.search(r"\b\d{1,2}\b", m.group(1))
        figures["cgpa"] = float(n.group()) if n else figures["cgpa"]
    if m := _BACKLOGS_RE.search(text):
        n = (m.group(1) or m.group(2)).lower()
        figures["backlogs"] = int(n) if n.isdigit() else 0
    if m := _BRANCH_RE.search(text):
        figures["branch"] = m.group(1).strip()


def _same_branch(a: str, b: str) -> bool:
    """Two branch names for one branch: one inside the other in whole words (CSE in B.Tech
    CSE), or a word of one the initials of the other (CSE and Computer Science and
    Engineering)."""

    def initials(words):
        return "".join(w[0] for w in words if w not in ("and", "of")) if len(words) > 1 else None

    x, y = re.findall(r"[a-z0-9]+", a.casefold()), re.findall(r"[a-z0-9]+", b.casefold())
    if not x or not y:
        return False
    sx, sy = f" {' '.join(x)} ", f" {' '.join(y)} "
    return sx in sy or sy in sx or initials(x) in y or initials(y) in x


def eligibility(rules: dict, me: dict) -> dict | None:
    """An application's rules (RULE_FIELDS) against the student's figures (student()):
    {verdict: eligible | not eligible | unknown, why}; None when it has no rules. A failed rule
    wins over a missing figure. `why` holds raw profile text; the caller escapes it."""
    floor, cap = _number(rules.get("min_cgpa")), _number(rules.get("max_backlogs"))
    branches = _branches(rules.get("branches"))
    checks = (_check_cgpa(floor, me), _check_branch(branches, me), _check_backlogs(cap, me))
    missing = [name for name, _ in checks if name]
    fails = [failure for _, failure in checks if failure]
    if fails:
        return {"verdict": "not eligible", "why": "; ".join(fails)}
    if missing:
        names = ", ".join(missing[:-1]) + " and " + missing[-1] if len(missing) > 1 else missing[0]
        return {"verdict": "unknown", "why": f"your profile does not give your {names}"}
    return (
        {"verdict": "eligible", "why": ""}
        if floor is not None or branches or cap is not None
        else None
    )


# Each rule check returns (name of the missing figure, failure line); at most one is set.
def _check_cgpa(floor: float | None, me: dict) -> tuple[str | None, str | None]:
    if floor is None:
        return None, None
    if me.get("cgpa") is None:
        return "CGPA", None
    if me["cgpa"] < floor:
        return None, f"CGPA {me['cgpa']:g} is below {floor:g}"
    return None, None


def _check_branch(branches: list[str], me: dict) -> tuple[str | None, str | None]:
    if not branches:
        return None, None
    if not me.get("branch"):
        return "branch", None
    if not any(_same_branch(me["branch"], b) for b in branches):
        return None, f"branch {me['branch']} is not one of {', '.join(branches)}"
    return None, None


def _check_backlogs(cap: float | None, me: dict) -> tuple[str | None, str | None]:
    if cap is None:
        return None, None
    if me.get("backlogs") is None:
        return "backlog count", None
    if me["backlogs"] > cap:
        return None, f"{me['backlogs']} backlogs, {cap:g} allowed"
    return None, None


# ---- the pipeline -------------------------------------------------------------------------


def applications(vault, today: date | str | None = None) -> list[dict]:
    """The placement pipeline: each non-private application still open (CLOSED_STAGES end
    one) as {id, title, stage, stage_word, rounds, eligibility, why}; rows with a `why` first,
    then the furthest stage, then id. `rounds` counts its linked interview assessments;
    `eligibility` is eligibility()'s. `why` asks for a missing next stage, as unsettled() asks
    for a date: an offer with no answer, an accepted offer with no joining letter, or a linked
    OA or interview (the latest dated one) with a result while the stage has not moved past
    it. Titles and `why` are raw untrusted text; the caller escapes them."""
    apps = [
        n
        for n in vault.iter_notes("application")
        if not is_private(n) and n.fields.get("status") not in CLOSED_STAGES
    ]
    if not apps:
        return []
    me = student(vault, None if today is None else str(today)[:10])
    tests = {n.id: n for n in vault.iter_notes("assessment") if not is_private(n)}
    rows = [_application_row(n, tests, me) for n in apps]
    return sorted(rows, key=lambda r: (r["why"] is None, -_stage_rank(r["stage"]), r["id"]))


def _stage_rank(stage: str | None) -> int:
    """How far along the pipeline a stage is: 0 for not applied, 1 for applied, and so on."""
    return STAGES.index(stage) + 1 if stage else 0


# the stage a taken round proves was reached
_ROUND_STAGE = {"oa": "oa", "online assessment": "oa", "interview": "interview"}


def furthest_stage(statuses: list, round_kinds: list[str], has_rounds: bool = False) -> str | None:
    """The one stage a company shows: the furthest of its applications' statuses and its taken
    rounds' kinds (an OA done is at least `oa`, whatever the status says); `rejected` or
    `withdrawn` when every application ended there before any offer; `applied` for a round alone;
    None for nothing."""
    reached = [s for s in statuses if s in STAGES]
    reached += [_ROUND_STAGE[k] for k in round_kinds if k in _ROUND_STAGE]
    offered = any(_stage_rank(s) > STAGES.index("interview") + 1 for s in reached)
    # ended only when every application ended: one rejected beside one interviewing is still live
    done = bool(statuses) and all(s in ("rejected", "withdrawn") for s in statuses)
    ended = next((s for s in ("rejected", "withdrawn") if s in statuses), None) if done else None
    if ended and not offered:
        return ended
    if has_rounds and not reached:
        reached = ["applied"]
    return max(reached, key=STAGES.index) if reached else None


def _linked_tests(application, tests: dict) -> list:
    """The assessment notes an application links, or that link it, oldest date first."""
    from keepfold.index import _edge_targets  # index imports planner

    links = set(_edge_targets(application.fields.get("assessments") or []))
    return sorted(
        (
            a
            for i, a in tests.items()
            if i in links or application.id in _edge_targets(a.fields.get("application") or [])
        ),
        key=lambda a: (str(a.fields.get("date") or ""), a.id),
    )


def _application_row(application, tests: dict, me: dict) -> dict:
    """One pipeline row for an open application."""
    f = application.fields
    stage = f.get("status") if f.get("status") in STAGES else None
    linked = _linked_tests(application, tests)
    rounds = sum(str(a.fields.get("kind") or "").lower() == "interview" for a in linked)
    word = STAGE_WORDS.get(stage, stage)
    if stage == "interview" and rounds:
        word = f"{rounds} round{'s' * (rounds != 1)}"
    return {
        "id": application.id,
        "title": str(f.get("title") or application.id),
        "stage": stage,
        "stage_word": word,
        "rounds": rounds,
        "eligibility": eligibility(f, me),
        "why": _missing_next_stage(stage, linked),
    }


def _missing_next_stage(stage: str | None, linked: list) -> str | None:
    """Why the stage looks out of date, or None: an offer or acceptance with nothing after it, or
    the latest dated OA or interview has a result but the stage has not moved past it."""
    if stage == "offer":
        return "no answer to the offer yet"
    if stage == "accepted":
        return "no joining letter yet"
    dated = [a for a in linked if _day(a.fields.get("date") or "")]
    if not dated:
        return None
    latest = dated[-1]
    kind, result = str(latest.fields.get("kind") or "").lower(), latest.fields.get("outcome")
    if (
        kind in ("oa", "interview")
        and result in ("pass", "fail")
        and _stage_rank(stage) <= STAGES.index(kind) + 1
    ):
        word = "passed" if result == "pass" else "failed"
        return f"{label({**latest.fields, 'id': latest.id})} {word}, stage not updated"
    return None


def oa_errors(events) -> list[dict]:
    """Where test marks went: live assessment results by `error_type`, as [{type, label, n}],
    most first (ties in ERROR_TYPES order)."""
    n: dict[str, int] = {}
    for e in live(events):
        p = e.get("payload")
        if (
            isinstance(p, dict)
            and p.get("kind") == "assessment_result"
            and isinstance(t := p.get("error_type"), str)
            and t in ERROR_TYPES
        ):
            n[t] = n.get(t, 0) + 1
    return [
        {"type": t, "label": w, "n": n[t]}
        for t, w in sorted(ERROR_TYPES.items(), key=lambda kv: -n.get(kv[0], 0))
        if t in n
    ]
