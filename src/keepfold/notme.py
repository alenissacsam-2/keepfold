"""A looser "Not me" match for lines a model inferred or a harvest proposed: the user
rejected a guess once, so the same guess in other words must not come back. `claims.norm`
(exact, lowercase) still decides everything the user's own words touch."""

from __future__ import annotations

import re
import unicodedata

from keepfold import claims
from keepfold.textnorm import WORD_RE

JACCARD = 0.85
CONTAINED_MIN = 4  # a shorter line inside a longer one counts from this many words
_CITE = re.compile(r"\(from \[\[[^\]]*\]\]\)")  # a harvest line's chat citation
_NEGATION = {"no", "not", "never", "without", "dont", "doesnt", "isnt", "cant", "wont", "none"}


def _tokens(text: str) -> frozenset[str]:
    """The words of a claim line: width and case folded, diacritics and apostrophes gone."""
    folded = unicodedata.normalize(
        "NFKD", _CITE.sub("", claims.norm(text)).replace("'", "").replace("\u2019", "")
    )
    return frozenset(WORD_RE.findall("".join(c for c in folded if not unicodedata.combining(c))))


def same_claim(a: str, b: str) -> bool:
    """Whether two claim lines say the same: equal word sets, or the shorter one (4 or more
    words) inside the longer, or Jaccard 0.85; never when only one of them negates."""
    x, y = _tokens(a), _tokens(b)
    if not x or not y or bool(x & _NEGATION) != bool(y & _NEGATION):
        return False
    short, long = sorted((x, y), key=len)
    return (
        x == y
        or (len(short) >= CONTAINED_MIN and short <= long)
        or len(x & y) / len(x | y) >= JACCARD
    )


def is_not_me(page: str, text: str, claim: str) -> bool:
    """`claims.is_not_me`, loosely: `claim` matches a `## Not me` line of the page text."""
    return any(
        same_claim(r["text"], claim) for r in claims.parse(page, text) if r["status"] == "not_me"
    )
