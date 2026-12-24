"""Assessments (exams, interviews, deadlines): reading them, weighting the concepts they test,
and how ready or how well recalled each one is.

The planner, the dashboard and the week summary all weigh concepts the same way, so the rule
lives here once.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time

from keepfold import levels
from keepfold.events import live
from keepfold.planner.visibility import hidden
from keepfold.vault import VaultError, is_private

WINDOW = 14  # days: the exam clock and the fail / felt-weak boost
FORECAST = "forecast"  # the payload kind of the server-written exam forecast
RESULTS = ("pass", "fail")  # the outcomes a forecast is checked against


def _day(value) -> date | None:
    """The calendar day a stored value starts with (a date or a timestamp), else None."""
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _concepts(catalog, key) -> list[str]:
    """Concept ids for a `domain:x` / `area:x` / `concept:x` key or a bare name ([] if unknown)."""
    entry_id = str(key).rpartition(":")[2].strip()
    if entry_id not in catalog.entries:
        try:
            entry_id = catalog.resolve(entry_id, ("concept", "area", "domain"))
        except VaultError:
            return []
    entry = catalog.entries[entry_id]
    if entry.kind == "concept":
        return [entry_id]
    if entry.kind == "area":  # polyhierarchy: extra `areas` count as well as the parent
        return [
            c.id
            for c in catalog.entries.values()
            if c.kind == "concept" and (c.parent == entry_id or entry_id in c.areas)
        ]
    return [
        c.id
        for c in catalog.entries.values()
        if c.kind == "concept"
        and (
            c.domain == entry_id
            or any(catalog.entries[a].domain == entry_id for a in c.areas if a in catalog.entries)
        )
    ]


def _weights(catalog, tests) -> dict[str, float]:
    """An assessment's `tests` map as concept -> weight; keys hitting one concept add up."""
    out: dict[str, float] = {}
    for key, weight in (tests if isinstance(tests, dict) else {}).items():
        try:
            weight = float(weight)
        except TypeError, ValueError:
            continue
        for concept in _concepts(catalog, key):
            out[concept] = out.get(concept, 0.0) + weight
    return out


def _upcoming(vault, today: date) -> list[dict]:
    """Pending assessments dated today or later, soonest first, each with `days` to go."""
    out = []
    for a in assessments(vault):
        day = _day(a["date"]) if a["date"] else None
        if (a["outcome"] or "pending") == "pending" and day and day >= today:
            out.append({**a, "days": (day - today).days})
    return out


def exam_concepts(vault, catalog, today: str) -> set[str]:
    """Concepts tested by a pending assessment within 14 days: replay's `high_retention`."""
    return {
        c
        for a in _upcoming(vault, date.fromisoformat(today))
        if a["days"] <= WINDOW
        for c in _weights(catalog, a["tests"])
    }


def readiness(vault, catalog, states, assessment) -> float | None:
    """Weighted share of the assessment's tested concepts that are Solid on a checked answer.

    `assessment` is an id or a dict from assessments(); None when it tests nothing known.
    """
    return readiness_parts(vault, catalog, states, assessment)["weighted"]


def readiness_parts(vault, catalog, states, assessment) -> dict:
    """{solid, practiced, total, weighted}: the tested concepts that are Solid on a checked answer,
    the ones Solid on AI grades alone (Practiced, never counted as Solid), of how many, and the
    weighted share of the checked ones (None when it tests nothing known). Hidden concepts count
    in none."""
    _, weights, total = _tested(vault, catalog, assessment)
    solid = [c for c in weights if getattr(states.get(c), "state", None) == "solid"]
    checked = [c for c in solid if not getattr(states[c], "ai_only", False)]
    return {
        "solid": len(checked),
        "practiced": len(solid) - len(checked),
        "total": len(weights),
        "weighted": sum(weights[c] for c in checked) / total if total else None,
    }


def _payloads(events, kind: str):
    """The payloads of the live `log` events of one payload kind, oldest first."""
    for e in live(events):
        p = e.get("payload")
        if e.get("kind") == "log" and isinstance(p, dict) and p.get("kind") == kind:
            yield p


def forecast_payload(vault, catalog, states, assessment) -> dict | None:
    """The `forecast` log payload of an assessment: its checked-Solid tested concepts and the
    weighted share they make of what it tests (the predicted pass; Practiced counts for nothing).
    None when it tests nothing known."""
    a, weights, total = _tested(vault, catalog, assessment)
    if not total:
        return None
    checked = sorted(
        c
        for c in weights
        if getattr(states.get(c), "state", None) == "solid" and not states[c].ai_only
    )
    return {
        "kind": FORECAST,
        "assessment": a["id"],
        "predicted": round(sum(weights[c] for c in checked) / total, 4),
        "concepts": checked,
        "tested": len(weights),
    }


def has_forecast(events, assessment_id: str) -> bool:
    """Whether a live `forecast` event of this assessment exists (one is stored per test)."""
    return any(p.get("assessment") == assessment_id for p in _payloads(events, FORECAST))


def forecast_check(events) -> dict | None:
    """Stored forecasts against the pass or fail logged after them: {n, passed, mean} (mean of
    the predicted passes, 0..1), or None when no forecast has a result yet. The first forecast
    of a test and the latest result after it count; a read-only fold, never fed to levels."""
    made: dict[str, float] = {}
    outcome: dict[str, str] = {}
    for e in live(events):
        p = e.get("payload")
        if e.get("kind") != "log" or not isinstance(p, dict):
            continue
        a = p.get("assessment")
        if p.get("kind") == FORECAST and isinstance(p.get("predicted"), (int, float)):
            made.setdefault(a, float(p["predicted"]))
        elif p.get("kind") == "assessment_result" and a in made and p.get("outcome") in RESULTS:
            outcome[a] = p["outcome"]
    if not outcome:
        return None
    return {
        "n": len(outcome),
        "passed": sum(o == "pass" for o in outcome.values()),
        "mean": round(sum(made[a] for a in outcome) / len(outcome), 4),
    }


def forecast_line(check: dict | None) -> str | None:
    """`forecast_check` in words ("Test forecasts said 60% on average; you passed 1 of 2."),
    or None before any result."""
    if not check:
        return None
    return (
        f"Test forecasts said {round(100 * check['mean'])}% on average; "
        f"you passed {check['passed']} of {check['n']}."
    )


def recall_on_day(vault, catalog, states, assessment, now: datetime) -> float | None:
    """Forecast: the weighted mean FSRS recall of the tested concepts at local noon of the
    assessment day (or `now`, if later), with readiness's weights. None when it tests nothing
    known or has no date. A prediction from default FSRS parameters, never a score."""
    a, weights, total = _tested(vault, catalog, assessment)
    day = _day(a["date"]) if a.get("date") else None
    if not total or day is None:
        return None
    when = max(
        datetime.combine(day, time(12)).astimezone(UTC),  # naive -> system zone, as fold
        now.replace(tzinfo=UTC) if now.tzinfo is None else now,
    )
    # shortcut: a never-reviewed concept counts as 0, not predicted_p's 0.5 prior: there is no
    # memory to forecast, and first reviews passed only 27% (eval/learning-baseline.md); this
    # undercounts what a student knows from before Keepfold; revisit at >= 30 first-review pairs
    return sum(x * levels.recall_at(states.get(c), when) for c, x in weights.items()) / total


def _tested(vault, catalog, assessment) -> tuple[dict, dict[str, float], float]:
    """(assessment dict, positive weights of its known, non-hidden concepts, their sum);
    `assessment` is an id or dict."""
    a = (
        assessment
        if isinstance(assessment, dict)
        else next((x for x in assessments(vault) if x["id"] == assessment), {})
    )
    hide = hidden(vault, catalog)
    weights = {
        c: x for c, x in _weights(catalog, a.get("tests")).items() if x > 0 and c not in hide
    }  # <=0 breaks 0..1
    return a, weights, sum(weights.values())


def assessments(vault) -> list[dict]:
    """Assessment notes as {id, company, kind, date, outcome, title} strings (or None) plus
    `tests` and `private`, by date."""
    out = []
    for note in vault.iter_notes("assessment"):
        f = note.fields
        tests = f.get("tests")
        out.append(
            {
                "id": note.id,
                **{
                    k: str(f[k]) if f.get(k) is not None else None
                    for k in ("company", "kind", "date", "outcome", "title")
                },
                "tests": dict(tests) if isinstance(tests, dict) else {},
                "private": is_private(note),
            }
        )
    return sorted(out, key=lambda a: (a["date"] is None, a["date"] or "", a["id"]))


def days_phrase(days: int) -> str:
    """How far off a day is in words: "today", "tomorrow" or "in N days"."""
    return "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
