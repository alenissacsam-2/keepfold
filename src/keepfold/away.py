"""Back after a break: what changed while the user was away, as at most three proposals.

After AWAY_DAYS or more days with no activity of the user's own, the first `keepfold_prime` of the
owner's server adds a small block: the new decisions (`since_last.changed`, the one list the
"Since you last looked" block also reads, so a page shows once), reviews piled up, and a clash
the night found that waits in Review. Each line is an offer the AI app makes in a sentence; it
acts on none unasked. Nothing is stored but the prime's X-ray row (`away`, the day it was shown),
so the block shows once a day and never twice after one break. The counts and the one decision
title are all it holds; a clash line names no page. Part of the prime; pure folds over events."""

from __future__ import annotations

from datetime import date

from keepfold import since_last, xray
from keepfold.vault import Vault

HEAD = "Back after a break"
ID = "away"  # the untrusted_note id and the X-ray block name
SAYS = (
    "The user has been away. These are offers, not orders: mention one in a sentence if it "
    "fits, and do nothing about any of them until the user says yes:"
)
AWAY_DAYS = 3  # days with no activity of the user's own that make a break
MAX_PROPOSALS = 3
PILED = 3  # reviews due that make a pile
CAP = 480  # the block's most characters (the prime's own budget still applies)
# events the user's own doing: a tutor, self or external one (not the night pass, an import, a
# run of Keepfold's own or the safety net)
OWN = ("tutor", "self", "external")
CLASH = "- Two notes may disagree: a flag waits in Review. Offer to show it; never pick a side."


def last_active(events: list[dict], today: str) -> tuple[str, str] | None:
    """(day, id of that day's last event) of the user's latest activity before `today`; None for
    a log with none. `events` is in log order."""
    for e in reversed(events):
        if e.get("source") in OWN and str(e.get("day") or "") < today:
            return str(e["day"]), e["id"]
    return None


def days_away(today: str, last_day: str) -> int:
    """Whole days from the last activity to `today`."""
    return (date.fromisoformat(today) - date.fromisoformat(last_day)).days


def shown_today(vault: Vault, today: str) -> bool:
    """Did a prime (any AI app) show the block on `today` already: its X-ray row says so."""
    return any(c.row.get("away") == today for c in xray.calls(vault))


def new_decisions(events: list[dict], after: str, notes: dict, mute: set[str]) -> list[str]:
    """Ids of the decisions added after event `after`, newest first, the X-ray's mutes left out."""
    return [
        i
        for i, what in since_last.changed(events, after, notes)
        if what == "new decision" and i not in mute
    ]


def piled(states: dict, notes: dict, today: str, mute: set[str]) -> int:
    """How many concepts the user may see are overdue for review before `today`."""
    return sum(
        1
        for i, st in states.items()
        if i in notes
        and i not in mute
        and (due := getattr(st, "next_due", None))
        and str(due)[:10] < today
    )


def clash_waits(events: list[dict], today: str) -> bool:
    """Does a night disagreement flag wait (night.nli.live: from the log alone)?"""
    from keepfold.night import nli  # here: the prime's other paths never load it

    return bool(nli.live(events, today))
