"""The level states and the numbers every level rule reads.

`ConceptState` and `MistakeState` are what a fold returns for each concept and mistake; the
constants (retention targets, the Solid rule, the evidence kinds) are written once here so the
modules that rate, fold and display a level agree. Nothing in this module reads events."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

__all__ = (
    "APP_CLIENT",
    "STATES",
    "GLYPH",
    "LABEL",
    "RETENTION",
    "HIGH_RETENTION",
    "RESOLVE_EXPOSURES",
    "RESOLVE_DAYS",
    "SOLID_STABILITY",
    "SOLID_PASS_DAYS",
    "SOLID_GAP_DAYS",
    "SOLID_REST_DAYS",
    "REMEDIATION_MAX_STABILITY",
    "JITTER",
    "FOLD_VERSION",
    "IMPORT_SPREAD_DAYS",
    "DEPTH",
    "EVIDENCE_LOG_KINDS",
    "FOLD_KINDS",
    "CONFIDENT_MISS_DAYS",
    "LEECH_LAPSES",
    "ConceptState",
    "is_leech",
    "label",
    "state_name",
    "AI_NOTE",
    "PROBE_NOTE",
    "gap_note",
    "MistakeState",
)


# grader.client of the owner's own click in the app (server-set; over MCP the name is renamed)
APP_CLIENT = "keepfold-app"
STATES = ("not_started", "unverified", "learning", "needs_refresh", "solid")
GLYPH = {"not_started": "○", "unverified": "◌", "learning": "◐", "needs_refresh": "↻", "solid": "●"}
LABEL = {
    "not_started": "Not started",
    "unverified": "Unverified",
    "learning": "Learning",
    "needs_refresh": "Needs refresh",
    "solid": "Solid",
}
RETENTION, HIGH_RETENTION = 0.85, 0.90
RESOLVE_EXPOSURES, RESOLVE_DAYS = 3, 2
SOLID_STABILITY, SOLID_PASS_DAYS = 10.0, 2  # Solid needs FSRS stability ≥ 10 d and 2 pass days
SOLID_GAP_DAYS = 7  # (default) Solid also needs a pass day ≥ 7 days after the first pass day
SOLID_REST_DAYS = 3  # (default) ... and ≥ 3 days after the previous graded day
# A Solid concept is "checked" when a pass day holds a verified correct (`_Item.verified`): a key
# match, the owner's own click, an external score or a kept spot_check; else `ai_only`. Both
# are Solid for every gate (unlocks, plan, syllabus); only outward claims tell them apart.
REMEDIATION_MAX_STABILITY = 10.0  # wrong-then-fixed is Hard only below this stability
JITTER = 0.05  # deterministic ± spread of due dates for intervals ≥ 3 d
# The fold rules in force. 2 (22 Dec 2026): a concept graded only by imports is first due
# spread over IMPORT_SPREAD_DAYS from the first live event (`_Acc._spread_imported`); 1 is the
# fold before that, which `fold(..., version=1)` still reproduces.
FOLD_VERSION = 2
IMPORT_SPREAD_DAYS = 14
DEPTH = ("application", "transfer")
# `log` payload kinds _items folds into learning evidence; keep in step with its checks.
# The planner's warm-up gap counts only these logs, not always-on ledger lines (touch, need...).
EVIDENCE_LOG_KINDS = ("taught", "self_report", "problem_status")
# Event kinds `_items` folds (`void` is applied earlier, by `placed`; `remap` through its map).
# Only these count as evidence, so a kind a later Keepfold adds never does.
FOLD_KINDS = ("ask", "grade", "log", "taught")
CONFIDENT_MISS_DAYS = 7  # a confident wrong stops counting this many days later
LEECH_LAPSES = 5  # Anki's leech: forgotten this often after it was learned; rewrite, don't drill


@dataclass
class ConceptState:
    """What a fold says about one concept: its level, schedule and counters."""

    id: str
    state: str = "not_started"
    stability: float | None = None
    pass_days: int = 0
    depth_pass: bool = False
    last_pass_day: str | None = None
    interval_days: int | None = None
    next_due: str | None = None
    retrievability: float | None = None
    last_review: datetime | None = None  # the FSRS card's last review (in memory only)
    open_mistakes: list[str] = field(default_factory=list)
    unchecked: bool = False
    last_taught_day: str | None = None  # local day of the latest `taught` event
    asked_not_graded: int = 0
    attempts: int = 0
    last_seen: str | None = None
    confident_miss: str | None = None  # day of a recent confidence-4 wrong not yet passed
    gap_pass: bool = False  # a pass day ≥ SOLID_GAP_DAYS after the first, ≥ SOLID_REST_DAYS rest
    solid_after: str | None = None  # only the gap blocks Solid: a pass from this day would do
    key_only: bool = False  # Solid, but every checked pass rests on a key the AI app wrote
    ai_only: bool = False  # Solid (or Needs refresh) on the model's verdicts alone: no checked pass
    probe_failed: bool = False  # Solid, but its latest changed-form probe was not passed
    lapses: int = 0  # days rated Again after the card was learned (`_schedule`); never cleared


def is_leech(st) -> bool:
    """Forgotten LEECH_LAPSES times after it was learned: rewrite the concept, do not drill it."""
    return getattr(st, "lapses", 0) >= LEECH_LAPSES


AI_NOTE = "Practiced, not yet checked: one checked answer makes it Solid"
PROBE_NOTE = "Practiced: the same skill asked another way was missed; one pass on it makes it Solid"


def state_name(st) -> str:
    """The state's key (not_started for no state); "practiced" for a Solid concept no checked
    answer backs, so counts and wins keep Solid for checked work only."""
    state = getattr(st, "state", "not_started")
    solid_unproven = getattr(st, "ai_only", False) or getattr(st, "probe_failed", False)
    return "practiced" if state == "solid" and solid_unproven else state


def label(st) -> str:
    """The state's name (Not started for no state); "Practiced" for a Solid concept no checked
    answer backs (the gates still read it as solid), so "Solid" alone means checked."""
    name = state_name(st)
    if getattr(st, "key_only", False) and name == "solid":
        return "Solid (key-checked)"  # the AI app wrote the key
    return "Practiced" if name == "practiced" else LABEL[name]


def gap_note(st) -> str:
    """The learner-facing reason when only the gap rule keeps a concept from Solid, or no
    checked answer backs the Solid one, or its changed-form probe was missed."""
    if getattr(st, "probe_failed", False):
        return PROBE_NOTE
    if getattr(st, "ai_only", False):
        return AI_NOTE
    when = getattr(st, "solid_after", None)
    return f"one more check after a break (from {when})" if when else ""


@dataclass
class MistakeState:
    """What a fold says about one mistake: open or resolved, how often, on which concepts."""

    id: str
    status: str = "open"
    count: int = 0
    last_day: str | None = None
    concepts: list[str] = field(default_factory=list)
    exposures: list[str | None] = field(
        default_factory=list, repr=False
    )  # days since last occurrence
