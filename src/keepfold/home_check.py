"""Home's 90-second check: up to three concepts due today or tomorrow, with their one-line
summaries, for the live page's Home box (`GET /api/home/check`) and the cold-check flag of the home.

Only concepts the cloud may see (never a private one) and none a hold-out is keeping back.
`keepfold.home` re-exports `COLD_N`, `cold_due` and `cold_check`."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from keepfold import planner
from keepfold.access import Audience, audience_of_study
from keepfold.events import local_day
from keepfold.render import plain
from keepfold.vault import Vault, VaultError

__all__ = ("COLD_N", "cold_check", "cold_due")

COLD_N = 3  # concepts in one 90-second check


def cold_due(states: dict, catalog, hidden: set[str], day: str) -> list[str]:
    """Concepts the check may offer: cloud-visible, due today or tomorrow (planner.is_due),
    most overdue (earliest next_due) first."""
    tomorrow = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    skip = planner.holdout.held(states)  # held-out concepts are never offered
    due = [
        c
        for c, st in states.items()
        if c in catalog.entries
        and audience_of_study([c], hidden) is Audience.CLOUD
        and planner.is_due(st, tomorrow)
        and c not in skip
    ]
    return sorted(due, key=lambda c: (states[c].next_due or "", c))


def _summary(vault: Vault, cid: str) -> str | None:
    """A concept page's one line: its `summary`, else its first body line that is not a
    heading; plain text (links, images and markup stripped)."""
    try:
        n = vault.read("concept", cid)
    except VaultError:
        return None
    s = str(n.fields.get("summary") or "")
    if not s.strip():
        s = next(
            (ln for ln in n.body.splitlines() if ln.strip() and not ln.lstrip().startswith("#")), ""
        )
        s = s.strip().lstrip("-*+> ").strip()
    return plain(s, 200) or None


def cold_check(vault: Vault, now: datetime) -> list[dict]:
    """The 90-second check's items: up to COLD_N `cold_due` concepts with their titles and
    one-line summaries. Never a private concept."""
    from keepfold.catalog import Catalog

    day = local_day(now)
    catalog = Catalog.load(vault)
    states, _ = planner.current_states(vault, day, catalog)
    ids = cold_due(states, catalog, planner.hidden(vault, catalog), day)[:COLD_N]
    return [
        {"id": c, "title": plain(catalog.entries[c].title) or c, "summary": _summary(vault, c)}
        for c in ids
    ]
