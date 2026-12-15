"""The placement pipeline: unsettled tests, applications, eligibility rules and where marks went."""

from __future__ import annotations

import re
from datetime import date

from keepfold.events import live
from keepfold.planner.assessments import _day
from keepfold.vault import invalid, is_private

TAKEN_ASK_DAYS = 14  # a `taken` test with no result this many days on is asked about again


def unsettled(assessments: list[dict], today: date | str, overdue: list[dict] = ()) -> list[dict]:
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
        outcome, d = a.get("outcome") or "pending", _day(a.get("date") or "")
        if outcome == "pending" or outcome == "taken" and d is None:  # no date, no result clock
            why = "no date" if d is None else "date passed" if d < today else None
        else:
            why = (
                "result not out"
                if outcome == "taken" and d and (today - d).days > TAKEN_ASK_DAYS
                else None
            )
        if why:
            out.append(
                {
                    "id": a["id"],
                    "title": a.get("title") or label(a),
                    "kind": "assessment",
                    "date": d.isoformat() if d else None,
                    "why": why,
                }
            )
    return out + list(overdue)


def label(a) -> str:
    """An assessment's name from its company and kind: "Acme OA", the kind said once
    ("Practice OA" + oa), else its id."""
    company, kind = str(a.get("company") or ""), str(a.get("kind") or "")
    if kind.lower() in company.lower().split():
        kind = ""
    elif kind.lower() == "oa":
        kind = "OA"
    return f"{company} {kind}".strip() or a.get("id", "")


# W1 (PLAN-1.0 §9): the placement pipeline. An application's `status` is its stage, in this
# order (`interview` is the interview rounds); no status yet is "not applied". Rejected,
# withdrawn and a joining letter take it off the pipeline.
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


def _number(v) -> float | None:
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

    out = {"cgpa": None, "branch": None, "backlogs": None}
    for r in claims.rows(vault):
        if r["page"] != "profile" or not claims.is_live(r, today):
            continue
        text = claims.bare(r["text"])
        if m := _CGPA_RE.search(text):  # a decimal first: "CGPA after sem 6 is 8.1"
            n = re.search(r"\d{1,2}\.\d{1,2}", m.group(1)) or re.search(r"\b\d{1,2}\b", m.group(1))
            out["cgpa"] = float(n.group()) if n else out["cgpa"]
        if m := _BACKLOGS_RE.search(text):
            n = (m.group(1) or m.group(2)).lower()
            out["backlogs"] = int(n) if n.isdigit() else 0
        if m := _BRANCH_RE.search(text):
            out["branch"] = m.group(1).strip()
    return out


def _same_branch(a: str, b: str) -> bool:
    """Two branch names for one branch: one inside the other in whole words (CSE in B.Tech
    CSE), or a word of one the initials of the other (CSE and Computer Science and
    Engineering)."""

    def initials(w):
        return "".join(v[0] for v in w if v not in ("and", "of")) if len(w) > 1 else None

    x, y = re.findall(r"[a-z0-9]+", a.casefold()), re.findall(r"[a-z0-9]+", b.casefold())
    if not x or not y:
        return False
    sx, sy = f" {' '.join(x)} ", f" {' '.join(y)} "
    return sx in sy or sy in sx or initials(x) in y or initials(y) in x


def eligibility(rules: dict, me: dict) -> dict | None:
    """An application's rules (RULE_FIELDS) against the student's figures (student()):
    {verdict: eligible | not eligible | unknown, why}; None when it has no rules. A failed rule
    wins over a missing figure. `why` holds raw profile text; the caller escapes it."""
    fails, missing = [], []
    floor, cap = _number(rules.get("min_cgpa")), _number(rules.get("max_backlogs"))
    branches = _branches(rules.get("branches"))
    if floor is not None:
        if me.get("cgpa") is None:
            missing.append("CGPA")
        elif me["cgpa"] < floor:
            fails.append(f"CGPA {me['cgpa']:g} is below {floor:g}")
    if branches:
        if not me.get("branch"):
            missing.append("branch")
        elif not any(_same_branch(me["branch"], b) for b in branches):
            fails.append(f"branch {me['branch']} is not one of {', '.join(branches)}")
    if cap is not None:
        if me.get("backlogs") is None:
            missing.append("backlog count")
        elif me["backlogs"] > cap:
            fails.append(f"{me['backlogs']} backlogs, {cap:g} allowed")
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


def applications(vault, today: date | str | None = None) -> list[dict]:
    """The placement pipeline: each non-private application still open (CLOSED_STAGES end
    one) as {id, title, stage, stage_word, rounds, eligibility, why}; rows with a `why` first,
    then the furthest stage, then id. `rounds` counts its linked interview assessments;
    `eligibility` is eligibility()'s. `why` asks for a missing next stage, as unsettled() asks
    for a date: an offer with no answer, an accepted offer with no joining letter, or a linked
    OA or interview (the latest dated one) with a result while the stage has not moved past
    it. Titles and `why` are raw untrusted text; the caller escapes them."""
    from keepfold.index import _edge_targets  # index imports planner

    apps = [
        n
        for n in vault.iter_notes("application")
        if not is_private(n) and n.fields.get("status") not in CLOSED_STAGES
    ]
    if not apps:
        return []
    me = student(vault, None if today is None else str(today)[:10])
    tests = {n.id: n for n in vault.iter_notes("assessment") if not is_private(n)}
    out = []
    for n in apps:
        f = n.fields
        stage = f.get("status") if f.get("status") in STAGES else None
        rank = STAGES.index(stage) + 1 if stage else 0
        links = set(_edge_targets(f.get("assessments") or []))
        mine = sorted(
            (
                a
                for i, a in tests.items()
                if i in links or n.id in _edge_targets(a.fields.get("application") or [])
            ),
            key=lambda a: (str(a.fields.get("date") or ""), a.id),
        )
        rounds = sum(str(a.fields.get("kind") or "").lower() == "interview" for a in mine)
        why = None
        if stage == "offer":
            why = "no answer to the offer yet"
        elif stage == "accepted":
            why = "no joining letter yet"
        elif dated := [a for a in mine if _day(a.fields.get("date") or "")]:
            a = dated[-1]
            k, res = str(a.fields.get("kind") or "").lower(), a.fields.get("outcome")
            if k in ("oa", "interview") and res in ("pass", "fail") and rank <= STAGES.index(k) + 1:
                word = "passed" if res == "pass" else "failed"
                why = f"{label({**a.fields, 'id': a.id})} {word}, stage not updated"
        word = STAGE_WORDS.get(stage, stage)
        if stage == "interview" and rounds:
            word = f"{rounds} round{'s' * (rounds != 1)}"
        out.append(
            {
                "id": n.id,
                "title": str(f.get("title") or n.id),
                "stage": stage,
                "stage_word": word,
                "rounds": rounds,
                "eligibility": eligibility(f, me),
                "why": why,
            }
        )
    return sorted(
        out,
        key=lambda r: (
            r["why"] is None,
            -(STAGES.index(r["stage"]) + 1 if r["stage"] else 0),
            r["id"],
        ),
    )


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
