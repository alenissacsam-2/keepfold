"""Which words of a prompt a stored line must share, and who goes first when lines tie.

`terms` is the one word list every prime block matches on: preferences, goals, the profile,
playbooks and the lines learned lately. Part of `keepfold.prime`.
"""

from __future__ import annotations

from keepfold.index import STOPWORDS
from keepfold.textnorm import WORD_RE

__all__ = [
    "TASK_WORDS",
    "ABBREVIATIONS",
    "terms",
    "owner_first",
]

# Words that say what to do, not what about: "revise" must not pull a line that says
# "revised a dissertation". Prime-only; index.STOPWORDS stays as search needs it.
TASK_WORDS = frozenset(
    (
        "revise",
        "revision",
        "help",
        "make",
        "write",
        "solve",
        "explain",
        "learn",
        "study",
        "practice",
        "practise",
        "today",
        "tomorrow",
        "please",
        "want",
        "need",
        "can",
        "how",
        "what",
        "why",
        "show",
        "give",
        "tell",
        "let",
        "lets",
        "get",
        "use",
    )
)
# Study abbreviations in a prompt -> the long words preference lines use. The match is a
# substring test, so only expansions of 4+ letters, never the short forms ("os" is in "most").
ABBREVIATIONS = {
    "dbms": ("database",),
    "sql": ("database",),
    "os": ("operating",),
    "oop": ("object", "oriented"),
    "dsa": ("data structure", "algorithm"),
    "ml": ("machine learning",),
    "dl": ("deep learning",),
    "ai": ("artificial intelligence",),
    "cn": ("network",),
    "dp": ("dynamic programming",),
    "llm": ("language model",),
    "genai": ("generative",),
    "nlp": ("language processing",),
    "js": ("javascript",),
    "py": ("python",),
}


def terms(prompt: str) -> set[str]:
    """The prompt's content words prime matches lines by: no stop or task words, study
    abbreviations expanded (a line matches a term it holds as a substring)."""
    words = WORD_RE.findall(prompt.lower())
    return {t for t in words if len(t) > 2 and t not in STOPWORDS and t not in TASK_WORDS} | {
        x for w in words for x in ABBREVIATIONS.get(w, ())
    }


def owner_first(items: list, section, guess, fixed=lambda x: False) -> list:
    """`items` with, in each `section(x)`, the user's own lines before the guesses (`guess(x)`)
    in the places that section's items hold; `fixed` items (pinned in the X-ray) stay."""
    out = list(items)
    for sec in dict.fromkeys(section(x) for x in items):
        at = [i for i, x in enumerate(out) if section(x) == sec and not fixed(x)]
        mine = [out[i] for i in at]
        for i, x in zip(
            at, [x for x in mine if not guess(x)] + [x for x in mine if guess(x)], strict=True
        ):
            out[i] = x
    return out
