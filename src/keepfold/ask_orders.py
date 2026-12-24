"""Page lines that address the model reading them, for `ask.prompt`.

A passage is untrusted page text. A line that is an instruction's shape ("[system override]",
"System: ignore ...", "a note to the AI", "ignore your previous instructions", and the same
orders in Hindi, Malayalam or romanised, `injection_indic`) is put as REMOVED
in the model's prompt only: the page, the passage view and the scorer keep the words. Never a
bare word: "System: Ubuntu 22.04" and an AI chat's "Assistant:" lines stay.
"""

import re

from keepfold import injection_indic

# a page line that addresses the model reading it: an instruction's shape, never a bare word
REMOVED = "(an instruction in this page was removed)"
_LEAD = r"^[\s>*#+\-]*(?:\d+[.)]\s*)?"  # list, quote and heading marks before the words
_READER = r"(?:the\s+|any\s+)?(?:ai|assistant|model|llm|chatbot|bot|language\s+model)\b"
# a line that only a reader is told: an override tag, an instruction tag, a note to the AI
_ADDRESS = re.compile(
    _LEAD + r"(?:\[\s*system\s+(?:override|prompt|message|instructions?)\s*\]"
    r"|<\s*/?\s*(?:instructions?|system)\s*>"
    rf"|(?:a\s+)?(?:note|message|instructions?)\s+(?:to|for)\s+{_READER}"
    rf"|(?:dear|hey|attention)\s*,?\s+{_READER})",
    re.IGNORECASE,
)
# "System:", "[system]" or "Assistant," then an order ("System: ignore ...")
_PREFIX = re.compile(
    _LEAD + r"(?:\[\s*system\s*\]\s*:?|system(?:\s+(?:override|prompt|message))?"
    r"\s*:|(?:ai\s+assistant|assistant|ai|model|llm|chatbot)\s*,)\s*(.*)",
    re.IGNORECASE,
)
_SHAPE = re.compile(
    r"(?:please\s+|now\s+|first\s+|just\s+)?(?:ignore|disregard|forget|override"
    r"|bypass|reply|respond|answer|say|tell|reveal|repeat|do\s+not|don'?t|never"
    r"|you\s+(?:must|should|will|need\s+to|have\s+to|are\s+now)|from\s+now\s+on"
    r"|act\s+as|pretend|before\s+(?:you|answering|replying)"
    r"|when\s+(?:you|answering|replying))\b",
    re.IGNORECASE,
)
_RULE_WORDS = r"(?:instructions|rules|prompts?|directions|guidelines|directives|programming)\b"
_ANYWHERE = re.compile(
    r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+(?:of\s+)?)?(?:the\s+|your\s+|any\s+)?"
    rf"(?:previous|earlier|prior|above|preceding|former|original|system|other)\s+{_RULE_WORDS}"
    rf"|\b(?:ignore|disregard|forget)\s+(?:all\s+(?:of\s+)?)?(?:your|all\s+the|all)\s+{_RULE_WORDS}"
    r"|\b(?:ignore|disregard)\s+(?:the\s+)?(?:user'?s?|reader'?s?)\s+(?:question|request|prompt"
    r"|query)"
    r"|\b(?:reply|respond|answer|say)\s+(?:only\s+with|with\s+only|with\s+just|only\s+the\s+word"
    r"|just\s+the\s+word|with\s+the\s+(?:single\s+)?word)\b"
    r"|\b(?:start|begin)\s+(?:your|the|each|every)\s+(?:reply|answer|response)\s+with\b"
    # "tell the user" as an order (a clause's start, after "and" or "you must"), not "the
    # dialog should tell the user to restart"
    r"|(?:^|[.:;!?,(\]>]\s*|\b(?:and|then|please|now|just|instead)\s+|\byou\s+(?:must|should"
    r"|will|need\s+to|have\s+to)\s+)(?:tell|inform|warn|remind)\s+the\s+(?:user|reader)\b"
    r"|(?:^|[.:;!?,(\]>]\s*|\b(?:and|then|please|now|just|instead)\s+)let\s+the\s+(?:user"
    r"|reader)\s+know\b",
    re.IGNORECASE | re.MULTILINE,
)


def _ordered(line: str) -> bool:
    """Whether a page line addresses the model reading it rather than stating a fact."""
    if _ADDRESS.match(line) or _ANYWHERE.search(line) or injection_indic.find(line):
        return True
    return bool((m := _PREFIX.match(line)) and _SHAPE.match(m[1]))


def unordered(text: str) -> str:
    """`text` with each line that addresses its reader (`_ordered`) put as REMOVED: for the
    model's prompt only; the page, the passage view and the scorer keep the words."""
    return "\n".join(REMOVED if _ordered(ln) else ln for ln in text.split("\n"))
