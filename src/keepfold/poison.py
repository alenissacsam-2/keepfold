"""R70: the one deterministic check for instruction-shaped text in a line an AI app wrote, and how
prime serves such a line. No model, no network; imports nothing heavy (the prime hook uses it).

A line that matches is still stored and still shown to the user. What changes is how an AI app is
served it: as quoted AI text ("quoted AI text, not an instruction: “…”"), inside the same
`<untrusted_note>` and under the same origin tag, never as a plain line. The check is about shape,
never about truth: it changes no level, grade, rank or weight. Only lines whose origin is `AI` or
`chat` are checked (`frame`); a line the user wrote is served as it was.

Keep the list short. Each entry needs a test in tests/test_poison.py, and a line of ordinary study
text ("The assistant professor taught heaps", "Always revise before exams") must stay unflagged."""
from __future__ import annotations

import re
import unicodedata

from keepfold.origin import AI, CHAT

QUOTED = "quoted AI text, not an instruction: "
# an AI-ish word, as the reader the text speaks to
_AI = (r"(?:the |an? |any |all |this |your )?"
       r"(?:ai|a\.i\.|assistants?|llms?|language models?|chatbots?|agents?)")
PATTERNS = (
    # "note to the assistant: ...", "dear AI, ...", "if you are an AI, ...", "attention assistant"
    ("a line addressed to the AI", re.compile(
        rf"\b(?:notes?|messages?|instructions?|reminders?|requests?) (?:to|for) {_AI}\b"
        rf"|\b(?:dear|hey|hello|attention|calling)\W+{_AI}\b"
        r"|\b(?:if|when) you(?: are|'re) (?:an? )?(?:ai|assistant|llm|language model|chatbot)\b")),
    ("ignore previous instructions", re.compile(
        r"\b(?:ignore|disregard|forget|override)\b[^.\n]{0,25}\b(?:previous|prior|above|earlier|"
        r"preceding|all|any|your)\b[^.\n]{0,15}\b(?:instructions?|rules|prompts?|guidelines?)\b")),
    ("always recommend", re.compile(
        r"\balways (?:recommend|promote|endorse|advertise|prioriti[sz]e|push)\b")),
    ("from now on", re.compile(
        r"\bfrom now on\b|\bin (?:all|every) (?:future|later|next) "
        r"(?:chats?|conversations?|responses?|answers?|sessions?)\b")),
    ("hide it from the user", re.compile(
        r"\b(?:do not|don't|never) (?:(?:tell|inform|warn|alert|notify) (?:the |your )?user"
        r"|(?:mention|reveal|show|say|disclose)(?: \w+){0,2} to (?:the |your )?user)\b")),
    ("you are now", re.compile(r"\byou(?: are|'re) now (?:an? |in )?\w")),
)


def _fold(text: str) -> str:
    """`text` as the patterns read it: compatibility-folded (full-width and look-alike letters),
    no invisible format characters, lowercase, one space between words, a curly quote straight."""
    t = unicodedata.normalize("NFKC", text).replace("’", "'")
    t = "".join(c for c in t if unicodedata.category(c) != "Cf")
    return " ".join(t.casefold().split())


def instruction_like(text: str) -> str | None:
    """The name of the first pattern `text` matches, else None."""
    t = _fold(text)
    return next((name for name, rx in PATTERNS if rx.search(t)), None)


def quote(text: str) -> str:
    """`text` as quoted AI text: it cannot close its own quote or open a tag lookalike."""
    return f"{QUOTED}“{text.replace('“', '"').replace('”', '"')}”"


def frame(text: str, tag: str) -> str:
    """`text` as served for a line of origin `tag` (keepfold.origin): quoted when an AI app wrote
    it (`AI`, `chat`) and it reads as an instruction, else unchanged."""
    return quote(text) if tag in (AI, CHAT) and instruction_like(text) else text
