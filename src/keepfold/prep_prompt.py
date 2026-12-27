"""The morning prep prompt: what to paste into an AI app to start a study day.

Four parts: today's plan (the planner's items, hidden concepts already left out), a 90-second
card (three questions on the nearest dated test, weakest concepts first), a line saying which few
minutes protect that test's worst case (planner.protect; only with `prime.protect` on, and left
out when no refresh would) and the act-grade profile snapshot of `export_context`, so no guessed
line or private page goes out. Note text is untrusted: every title passes `render.plain`. Reads
only; the app counts nothing about a copy.
"""

from __future__ import annotations

from datetime import date, datetime

from keepfold import export_context, flags, levels, planner, render
from keepfold.catalog import Catalog
from keepfold.events import EventLog, local_day
from keepfold.planner import protect

CARD_QUESTIONS = 3
TITLE_MAX = 80


def _today_lines(items: list[dict]) -> list[str]:
    lines = []
    for it in items:
        state = levels.LABEL[it["state"]] if it["state"] else "Plan step"
        lines.append(f"- {render.plain(it['title'], TITLE_MAX)} ({state})")
    return lines


def _card(vault, catalog, states, hidden: set[str], today: date) -> str | None:
    """The 90-second card for the nearest pending test that names a shown concept, else None."""
    for test in planner._upcoming(vault, today):  # soonest first
        if test.get("private"):
            continue
        weights = planner._weights(catalog, test["tests"])
        shown = [c for c in weights if c in catalog.entries and c not in hidden]
        # weakest first: not Solid before Solid, then the heavier weight
        shown.sort(key=lambda c: (getattr(states.get(c), "state", None) == "solid", -weights[c]))
        if shown:
            names = ", ".join(render.plain(catalog.entries[c].title, TITLE_MAX) for c in shown[:5])
            day = date.fromisoformat(test["date"][:10])
            title = render.plain(test.get("title") or test["id"], TITLE_MAX)
            return (
                f"{CARD_QUESTIONS} questions that protect {day:%A}'s {title}: ask me "
                f"{CARD_QUESTIONS} short ones, one at a time, on {names}. Grade each answer "
                "before the next one. It should take about 90 seconds."
            )
    return None


def _protect(vault, catalog, states, now: datetime) -> str | None:
    """The tail rule's line for the nearest pending test that is not private (planner.protect),
    else None."""
    for test in planner._upcoming(vault, date.fromisoformat(local_day(now))):  # soonest first
        if not test.get("private"):
            return protect.line(vault, catalog, states, test, now)
    return None


def build(vault, now: datetime) -> str:
    """The prompt text."""
    catalog, day = Catalog.load(vault), local_day(now)
    states, _ = planner.current_states(vault, day, catalog)
    items = planner.today(vault, catalog, states, now=now)
    events = list(EventLog(vault).iter_events())
    parts = [
        "Good morning. I am studying today. Use the plan and the profile below; ask me before "
        "you assume anything that is not here.",
        "## Today\n" + ("\n".join(_today_lines(items)) or "Nothing planned yet."),
    ]
    card = _card(vault, catalog, states, planner.hidden(vault, catalog), date.fromisoformat(day))
    if card:
        parts.append("## 90-second card\n" + card)
    if flags.protect_line() and (protect_line := _protect(vault, catalog, states, now)):
        parts.append("## Protect\n" + protect_line)
    parts.append(export_context.build(vault, events, now)[0].rstrip())
    return "\n\n".join(parts) + "\n"
