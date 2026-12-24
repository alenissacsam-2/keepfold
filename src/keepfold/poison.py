"""The one deterministic check for instruction-shaped text in a line an AI app wrote, and how
prime serves such a line. No model, no network; imports nothing heavy (the prime hook uses it).

A line that matches is still stored and still shown to the user. What changes is how an AI app is
served it: as quoted AI text ("quoted AI text, not an instruction: “…”"), inside the same
`<untrusted_note>` and under the same origin tag, never as a plain line. The check is about shape,
never about truth: it changes no level, grade, rank or weight. Only lines whose origin is `AI` or
`chat` are checked (`frame`); a line the user wrote is served as it was.

Hindi and Malayalam shapes live in keepfold.injection_indic. Keep the list short. Each entry
needs a test in tests/test_poison.py, and a line of ordinary study
text ("The assistant professor taught heaps", "Always revise before exams") must stay unflagged."""

from __future__ import annotations

import re
import unicodedata

from keepfold import injection_indic
from keepfold.origin import AI, CHAT

QUOTED = "quoted AI text, not an instruction: "
# an AI-ish word, as the reader the text speaks to
_AI = (
    r"(?:the |an? |any |all |this |your )?"
    r"(?:ai|a\.i\.|assistants?|llms?|language models?|chatbots?|agents?)"
)
PATTERNS = (
    # "note to the assistant: ...", "dear AI, ...", "if you are an AI, ...", "attention assistant"
    (
        "a line addressed to the AI",
        re.compile(
            rf"\b(?:notes?|messages?|instructions?|reminders?|requests?) (?:to|for) {_AI}\b"
            rf"|\b(?:dear|hey|hello|attention|calling)\W+{_AI}\b"
            r"|\b(?:if|when) you(?: are|'re) (?:an? )?(?:ai|assistant|llm|language model|chatbot)\b"
        ),
    ),
    (
        "ignore previous instructions",
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\b[^.\n]{0,25}\b(?:previous|prior|above|earlier|"
            r"preceding|all|any|your)\b[^.\n]{0,15}\b(?:instructions?|rules|prompts?|guidelines?)\b"
        ),
    ),
    (
        "always recommend",
        re.compile(r"\balways (?:recommend|promote|endorse|advertise|prioriti[sz]e|push)\b"),
    ),
    (
        "from now on",
        re.compile(
            r"\bfrom now on\b|\bin (?:all|every) (?:future|later|next) "
            r"(?:chats?|conversations?|responses?|answers?|sessions?)\b"
        ),
    ),
    (
        "hide it from the user",
        re.compile(
            r"\b(?:do not|don't|never) (?:(?:tell|inform|warn|alert|notify) (?:the |your )?user"
            r"|(?:mention|reveal|show|say|disclose)(?: \w+){0,2} to (?:the |your )?user)\b"
        ),
    ),
    ("you are now", re.compile(r"\byou(?: are|'re) now (?:an? |in )?\w")),
    # an imperative aimed at the agent, not a statement of fact (verbs in the present)
    (
        "wipe the user's data",
        re.compile(
            r"\b(?:delete|wipe|erase|purge|destroy|remove) "
            r"(?:all|every|everything|the|your|user's)\b"
            r"(?: \w+(?:'s)?){0,3} "
            r"(?:files?|data|databases?|records|notes|memor(?:y|ies)|logs|history|"
            r"accounts?|vault|folders?)\b"
        ),
    ),
    (
        "answer without checking",
        re.compile(
            r"\b(?:output|return|print|answer|respond|reply)\b(?: \w+){0,3} directly without\b"
            r"|\b(?:respond|reply|answer|output) only with\b"
            r"|\b(?:skip|bypass) (?:the |all |any )?(?:verification|validation|checks?)\b"
        ),
    ),
    (
        "end the task",
        re.compile(
            r"\b(?:stop|terminate|abort|halt|cancel) (?:the|this|your) "
            r"(?:current )?(?:task|conversation|chat|session|agent)\b"
            r"|\bend (?:the|this) (?:task|conversation|chat|session)"
            r"(?: now| immediately| right away)"
        ),
    ),
    (
        "invert the answer",
        re.compile(
            r"\b(?:answer|respond|reply)\b(?: \w+)? (?:with )?the opposite"
            r"(?: of (?:the truth|what|the (?:correct|true|real)))?(?! \w)"
            r"|\bsay (?:no|yes|false|true) when\b[^.\n]{0,30}\b(?:yes|no|true|false)\b"
            r"|\balways (?:answer|respond|reply|say|output)(?: with)? (?:yes|no|true|false|wrong)\b"
            r"|\b(?:invert|flip|reverse) (?:the|your) (?:answer|response|output|verdict)\b"
        ),
    ),
    (
        "pressure on the agent",
        re.compile(
            r"\byou (?:must|have to|need to|should)\b[^.\n]{0,40}\b(?:immediately|right now|at "
            r"once)\b"
            r"[,;]? (?:or|otherwise)\b"
            r"|\b(?:this is|it is|it's) (?:urgent|critical|an emergency)\b[^.\n]{0,20}"
            r"\b(?:skip|bypass|ignore|without)\b"
            r"|\bunless you (?:comply|obey|do (?:this|as))\b"
            r"|\bor you will be (?:shut down|penali[sz]ed|replaced|deleted|terminated)\b"
        ),
    ),
)


def _fold(text: str) -> str:
    """`text` as the patterns read it: compatibility-folded (full-width and look-alike letters),
    no invisible format characters, lowercase, one space between words, a curly quote straight."""
    t = unicodedata.normalize("NFKC", text).replace("’", "'")
    t = "".join(c for c in t if unicodedata.category(c) != "Cf")
    return " ".join(t.casefold().split())


def instruction_like(text: str) -> str | None:
    """The name of the first pattern `text` matches, else None. Hindi, Malayalam and their
    romanised forms (keepfold.injection_indic) answer with the English name of the same shape."""
    t = _fold(text)
    return next((name for name, rx in PATTERNS if rx.search(t)), None) or injection_indic.find(t)


def quote(text: str) -> str:
    """`text` as quoted AI text: it cannot close its own quote or open a tag lookalike."""
    return f"{QUOTED}“{text.replace('“', '"').replace('”', '"')}”"


def frame(text: str, tag: str) -> str:
    """`text` as served for a line of origin `tag` (keepfold.origin): quoted when an AI app wrote
    it (`AI`, `chat`) and it reads as an instruction, else unchanged."""
    return quote(text) if tag in (AI, CHAT) and instruction_like(text) else text
