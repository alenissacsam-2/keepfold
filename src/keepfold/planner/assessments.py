"""Assessments: reading them, weighting the concepts they test, readiness."""

from __future__ import annotations

from datetime import UTC, date, datetime, time

from keepfold import levels
from keepfold.planner.visibility import hidden
from keepfold.vault import VaultError, is_private

WINDOW = 14  # days: the exam clock and the fail / felt-weak boost


def _day(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _concepts(catalog, key) -> list[str]:
    """Concept ids for a `domain:x` / `area:x` / `concept:x` key or a bare name ([] if unknown)."""
    id = str(key).rpartition(":")[2].strip()
    if id not in catalog.entries:
        try:
            id = catalog.resolve(id, ("concept", "area", "domain"))
        except VaultError:
            return []
    e = catalog.entries[id]
    if e.kind == "concept":
        return [id]
    if e.kind == "area":  # polyhierarchy: extra `areas` count as well as the parent
        return [
            c.id
            for c in catalog.entries.values()
            if c.kind == "concept" and (c.parent == id or id in c.areas)
        ]
    return [
        c.id
        for c in catalog.entries.values()
        if c.kind == "concept"
        and (
            c.domain == id
            or any(catalog.entries[a].domain == id for a in c.areas if a in catalog.entries)
        )
    ]


def _weights(catalog, tests) -> dict[str, float]:
    """An assessment's `tests` map as concept -> weight; keys hitting one concept add up."""
    out: dict[str, float] = {}
    for key, w in (tests if isinstance(tests, dict) else {}).items():
        try:
            w = float(w)
        except TypeError, ValueError:
            continue
        for c in _concepts(catalog, key):
            out[c] = out.get(c, 0.0) + w
    return out


def _upcoming(vault, today: date) -> list[dict]:
    """Pending assessments dated today or later, soonest first, each with `days` to go."""
    out = []
    for a in assessments(vault):
        d = _day(a["date"]) if a["date"] else None
        if (a["outcome"] or "pending") == "pending" and d and d >= today:
            out.append({**a, "days": (d - today).days})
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
    """Weighted share of the assessment's tested concepts that are Solid (§15a.14).

    `assessment` is an id or a dict from assessments(); None when it tests nothing known.
    """
    return readiness_parts(vault, catalog, states, assessment)["weighted"]


def readiness_parts(vault, catalog, states, assessment) -> dict:
    """D3: {solid, total, weighted}: the plain count of tested concepts that are Solid, of how
    many, and readiness's weighted share (None when it tests nothing known), so a view can
    label each honestly. Hidden concepts count in none of them."""
    _, w, total = _tested(vault, catalog, assessment)
    solid = [c for c in w if getattr(states.get(c), "state", None) == "solid"]
    return {
        "solid": len(solid),
        "total": len(w),
        "weighted": sum(w[c] for c in solid) / total if total else None,
    }


def recall_on_day(vault, catalog, states, assessment, now: datetime) -> float | None:
    """Forecast: the weighted mean FSRS recall of the tested concepts at local noon of the
    assessment day (or `now`, if later), with readiness's weights. None when it tests nothing
    known or has no date. A prediction from default FSRS parameters, never a score."""
    a, w, total = _tested(vault, catalog, assessment)
    d = _day(a["date"]) if a.get("date") else None
    if not total or d is None:
        return None
    when = max(
        datetime.combine(d, time(12)).astimezone(UTC),  # naive -> system zone, as fold
        now.replace(tzinfo=UTC) if now.tzinfo is None else now,
    )
    # shortcut: a never-reviewed concept counts as 0, not predicted_p's 0.5 prior: there is no
    # memory to forecast, and first reviews passed only 27% (eval/learning-baseline.md); this
    # undercounts what a student knows from before Keepfold; revisit at >= 30 first-review pairs
    return sum(x * levels.recall_at(states.get(c), when) for c, x in w.items()) / total


def _tested(vault, catalog, assessment) -> tuple[dict, dict[str, float], float]:
    """(assessment dict, positive weights of its known, non-hidden concepts, their sum);
    `assessment` is an id or dict."""
    a = (
        assessment
        if isinstance(assessment, dict)
        else next((x for x in assessments(vault) if x["id"] == assessment), {})
    )
    hide = hidden(vault, catalog)
    w = {
        c: x for c, x in _weights(catalog, a.get("tests")).items() if x > 0 and c not in hide
    }  # <=0 breaks 0..1
    return a, w, sum(w.values())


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
