"""The "age" pass of the night: a future-tense line whose day has passed asks "Still true?".

`lapsed` reads one claim line: when it is said in the future tense ("I will ...", "going to",
"next ...", "due ...") and names a day (night.commitments.day_in, read from the day the line was
written), that day once it is before today. review.aging's stale cards use it (the same
Still true / Retire card and monthly cap as any old line), so nothing is retired silently. A
line older than a year shows its year (`shown`), so "3 Jan" is not read as this January."""

from __future__ import annotations

import re
from datetime import date

from keepfold.night import commitments

YEAR_DAYS = 365  # a line older than this shows its year
_FUTURE = re.compile(
    r"\b(?:will|won't|going to|gonna|plan(?:s|ning)? to|next|upcoming|due|scheduled|"
    r"expect(?:s|ed)? to|aim(?:s|ing)? to)\b|'ll\b",
    re.IGNORECASE,
)
_PAST = re.compile(r"\b(?:was|were|had|did|used to|already|finished|completed)\b", re.IGNORECASE)


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def lapsed(text: str, written: str | None, today: str) -> str | None:
    """The `YYYY-MM-DD` day a future-tense line names when it is before `today`, else None.
    `written`: the day the line was written (None: read as said today, so only a dated line
    with a year can lapse)."""
    now = _day(today)
    if now is None or not _FUTURE.search(text) or _PAST.search(text):
        return None
    said = _day(written or "") or now
    named = commitments.day_in(text, said)
    return named.isoformat() if named and named < now else None


def shown(text: str, day: str | None, today: str) -> str:
    """`text` with "(YEAR)" after it when `day` is over a year before `today`."""
    then, now = _day(day or ""), _day(today)
    if then and now and (now - then).days > YEAR_DAYS:
        return f"{text} ({then.year})"
    return text
