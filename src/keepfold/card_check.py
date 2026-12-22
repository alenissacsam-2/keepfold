"""Quality check for a flashcard the AI drafted (`/keepfold cards`): the reasons a card fails.

A card passes when it has a front and a back, is at most MAX_CHARS characters together, asks one
thing, and has no broken formatting. It only reports; the caller shows the reasons and the
learner decides, so a card is never dropped here."""

from __future__ import annotations

import re

MAX_CHARS = 300
_ESCAPED_DOLLAR = re.compile(r"\\\$")


def _broken_formatting(text: str) -> bool:
    """An unclosed code fence, math span or cloze (`{{c1::...}}`)."""
    dollars = _ESCAPED_DOLLAR.sub("", text)
    return (
        text.count("```") % 2 == 1
        or dollars.count("$$") % 2 == 1
        or dollars.replace("$$", "").count("$") % 2 == 1
        or text.count("{{") != text.count("}}")
    )


def check(front: str, back: str) -> list[str]:
    """The reasons the card fails, empty when it is fine. Text is not changed."""
    reasons = []
    if not front.strip():
        reasons.append("the front is empty")
    if not back.strip():
        reasons.append("the back is empty")
    if len(front) + len(back) > MAX_CHARS:
        reasons.append(f"it is {len(front) + len(back)} characters; the limit is {MAX_CHARS}")
    if front.count("?") > 1:
        reasons.append("the front asks more than one question; split it into one card each")
    if _broken_formatting(front) or _broken_formatting(back):
        reasons.append("formatting is broken: an unclosed ```, $ or {{ }}")
    return reasons
