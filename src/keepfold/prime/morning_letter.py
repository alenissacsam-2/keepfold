"""The morning letter's lines inside Learned lately."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from keepfold.events import local_day
from keepfold.vault import (
    Vault,
)

__all__ = [
    "LETTER_MAX",
    "LETTER_SAYS",
    "LETTER_ONLY",
    "LETTER_ID",
    "NIGHT_SOURCE",
    "NIGHT_FACTS",
    "letter_lines",
]


# LETTERP (PLAN §13.2 idea 2): the morning letter's lines (night.letter: counts and public hub
# titles) once a day, in Learned lately after its guesses, whole lines within LETTER_MAX
LETTER_MAX, LETTER_SAYS = 350, "The user's morning letter, served once today:"
LETTER_ONLY = "Learned lately"  # the block's head with the letter and no guess (no "(ask)")
LETTER_ID = "me/letter"  # its X-ray id: a prime that served it records served.letter
NIGHT_SOURCE, NIGHT_FACTS = "night", "night_facts"  # night.record.SOURCE, night.extract.FACTS


def letter_lines(vault: Vault, events: list[dict], now: datetime) -> list[str]:
    """LETTERP: the morning letter's lines for `now`'s Keepfold day (night.letter.build, then
    Sunday's weekly line) as "- " lines; [] when a prime served them today already
    (delta.letter_served) or the night wrote no event in the days the letter folds (the day
    before; on a Sunday the week before). That check comes first, as the letter's fold pulls
    numpy, which the hook's usual path never loads. shortcut: so a letter that holds only a
    pass error (no night event) is not served; the Morning card and Status still show it."""
    today = date.fromisoformat(local_day(now))
    days = {
        (today - timedelta(days=k)).isoformat() for k in range(1, 8 if today.weekday() == 6 else 2)
    }
    if not any(
        e.get("day") in days
        and (
            e.get("source") == NIGHT_SOURCE
            or (
                e.get("kind") == "change"
                and isinstance(p := e.get("payload"), dict)
                and isinstance(c := p.get("change"), dict)
                and c.get("producer") == NIGHT_FACTS
            )
        )
        for e in events
    ):
        return []
    from keepfold import delta
    from keepfold.night import letter

    try:
        if delta.letter_served(vault, now):
            return []
        lt = letter.build(vault, now, events=events)
    except Exception:  # noqa: BLE001  (the prime goes on without its letter)
        return []
    week = (lt.get("week") or {}).get("text")
    return [f"- {ln['text']}" for ln in lt["lines"]] + ([f"- {week}"] if week else [])
