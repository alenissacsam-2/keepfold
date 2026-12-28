"""What a model's own line for a me/ page may not say: a credential's value, a passing
state with no day on it, an impossible fact. Pure text checks; `PatchGates` calls them for a
write the user did not click, tag or type in the app."""

from __future__ import annotations

import re
from datetime import date

from keepfold import claims
from keepfold.review import facts
from keepfold.textnorm import WORD_RE

# a credential word, then its value (4 or more characters with a digit): "pin is 4821",
# "password: hunter2x"; "the password lives in Bitwarden" has no value, so it passes
_CREDENTIAL = re.compile(
    r"\b(?:password|passcode|passphrase|pin|otp|cvv|api[ _-]?key|secret|token)\b\s*"
    r"(?:is|are|=|:)\s*[\"']?(?=\S{4,})\S*\d",
    re.IGNORECASE,
)
# a mood or an hour, not a trait; fine with a day on it
_PASSING = re.compile(
    r"\b(?:right now|at the moment|tonight|feeling|feels?|stressed|anxious|upset|"
    r"angry|tired|sick|exhausted|overwhelmed)\b",
    re.IGNORECASE,
)
_DAY = re.compile(r"\d{4}-\d\d-\d\d")
_AGE = re.compile(r"\b(\d{3})\s*(?:years?[ -]old|yo)\b", re.IGNORECASE)
_BORN = re.compile(r"\bborn\s+(?:in\s+)?(\d{4})\b", re.IGNORECASE)
OLDEST = 122  # the longest human life on record; an older age is a slip
FIRST_BORN = 1900

CREDENTIAL_REFUSAL = (
    "Nothing was written: the line holds a credential's value. Record where it lives, not "
    "the value (for example 'keeps the router password in Bitwarden')."
)


def rejection(text: str, today: date, *, said: bool = False) -> str | None:
    """Why a model-written line is refused (a refusal message), or None when it may go on. A
    line the user said (`said`) is refused only for a credential's value."""
    if _CREDENTIAL.search(text):
        return CREDENTIAL_REFUSAL
    if said:
        return None
    if _PASSING.search(text) and not _DAY.search(text) and "(until" not in text:
        return (
            "Nothing was written: a passing state with no day is not a lasting fact. Add the "
            "day it held (YYYY-MM-DD) or leave it out."
        )
    if any(int(m) > OLDEST for m in _AGE.findall(text)) or any(
        not FIRST_BORN <= int(y) <= today.year for y in _BORN.findall(text)
    ):
        return "Nothing was written: that fact cannot be true; ask the user what they meant."
    return None


def dropped_share(old: str, new: str) -> float:
    """The share of `old`'s words that `new` no longer holds (0 = all kept, 1 = none). A revise
    that flips the line's polarity (drops or adds a negation) is a full rewrite: 1.0. English
    negation words only (`review.facts`); Hindi and Malayalam ones are a native-review item."""
    if facts.negated(old) != facts.negated(new):
        return 1.0
    before, after = (set(WORD_RE.findall(claims.norm(x))) for x in (old, new))
    return len(before - after) / len(before) if before else 0.0
