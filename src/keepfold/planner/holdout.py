"""A memory-holdout instrument, off by default (`study.holdout: true` in config.yaml).

When on, a fixed share of concepts (HOLD_PERCENT, picked by a hash of the concept id) is never
scheduled or nudged: Today, Next up and the due-review notice skip them. They are still graded
whenever the learner is tested on them. `readout` later compares, for held and scheduled
concepts, how often the latest graded answer after an earlier one was correct. Membership is a
pure hash rule, so nothing is stored and a rerun gives the same sets.
"""

from __future__ import annotations

import contextlib
import hashlib
from collections.abc import Iterable

from keepfold import levels, taint
from keepfold.events import EventLog, kind_key
from keepfold.vault import VaultError

HOLD_PERCENT = 5
MIN_PER_ARM = 20  # below this many concepts in an arm the rates are not shown
MARKER = "holdout_on"  # the log event that dates the start; it holds no numbers
_SEED = "keepfold-holdout-v1:"


def enabled() -> bool:
    study = taint.config().get("study")  # the literal key keeps `unknown_keys` quiet
    return isinstance(study, dict) and study.get("holdout") is True


def is_held(concept_id: str) -> bool:
    """The hash rule alone (whether the switch is on or not)."""
    digest = hashlib.sha256((_SEED + concept_id).encode()).digest()
    return int.from_bytes(digest[:4], "big") % 100 < HOLD_PERCENT


def held(ids: Iterable[str]) -> set[str]:
    """Which of `ids` planning must skip; empty while the switch is off."""
    return {c for c in ids if is_held(c)} if enabled() else set()


def started_day(events: Iterable[dict]) -> str | None:
    """The day of the first marker event, or None before the holdout was ever on."""
    days = [(e["ts"], e.get("day")) for e in events if kind_key(e) == "log:" + MARKER]
    return min(days)[1] if days else None


def mark_started(vault, events: Iterable[dict]) -> None:
    """With the switch on and no marker yet, log one (a keyed log event, so a retry repeats
    nothing). Planning never fails because the log cannot be written."""
    if enabled() and started_day(events) is None:
        with contextlib.suppress(VaultError, OSError):
            EventLog(vault).append(
                session="cli",
                kind="log",
                source="run",
                key=MARKER,
                fields={"payload": {"kind": MARKER}},
            )


def readout(events: Iterable[dict], problem_concepts=None) -> dict:
    """Per arm, the concepts with two or more graded answers and how many of them were correct
    the last time (the "next assessment" after an earlier one) when it came on or after the day
    the holdout started. `rates` is None below the floor, and before any start marker."""
    events = list(events)
    since = started_day(events)
    graded: dict[str, list[str]] = {}
    last_day: dict[str, str] = {}
    for it in levels._items(events, problem_concepts):
        if it.concept and it.verdict:
            graded.setdefault(it.concept, []).append(it.verdict)
            last_day[it.concept] = str(it.ev.get("day") or "")
    arms = {"held": [0, 0], "scheduled": [0, 0]}  # [concepts, last answer correct]
    for concept, verdicts in graded.items():
        if len(verdicts) > 1 and since and last_day[concept] >= since:
            arm = arms["held" if is_held(concept) else "scheduled"]
            arm[0] += 1
            arm[1] += verdicts[-1] == "correct"
    n_held, n_sched = arms["held"][0], arms["scheduled"][0]
    enough = since is not None and min(n_held, n_sched) >= MIN_PER_ARM
    rates = {k: round(c / n, 3) for k, (n, c) in arms.items()} if enough else None
    return {"n_held": n_held, "n_scheduled": n_sched, "rates": rates}


def readout_line(res: dict) -> str:
    if res["rates"] is None:
        return f"not enough data yet ({res['n_held']} held, {res['n_scheduled']} scheduled)"
    r = res["rates"]
    return (
        f"recall held {r['held']:.0%} (n={res['n_held']}) vs "
        f"scheduled {r['scheduled']:.0%} (n={res['n_scheduled']})"
    )
