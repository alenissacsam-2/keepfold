"""E-S4 arm B: the rarest-word anchor of a line and the df table it reads (`cascade.names`).

The table counts pages per casefolded word over the pages one fold reads (`word_df`), and N is
their number. `rarest` picks the word of a line with the lowest df under a cap. Nothing here
reads a corpus or an index: cascade.py passes the tokens, the stopwords and the cap in. Off by
default (cascade.SINGLE_CAP None), so these functions run only in the bench's arm B."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import NamedTuple


class Df(NamedTuple):
    """Pages holding each casefolded word (`counts`) and the page count N."""

    counts: dict[str, int]
    n: int


def word_df(bodies: list[str], token: re.Pattern) -> Df:
    """Document frequency over `bodies` (one string per page); each word counts once per page."""
    counts: dict[str, int] = defaultdict(int)
    for body in bodies:
        for w in {m.group().casefold() for m in token.finditer(body)}:
            counts[w] += 1
    return Df(dict(counts), len(bodies))


def rarest(words: list[str], df: Df, cap: float) -> str | None:
    """The word of `words` (casefolded, in line order) with the lowest df, if that df is at most
    cap x N. A word the table does not hold counts as df 1. Ties go to the first word."""
    best: tuple[int, str] | None = None
    for w in words:
        d = max(df.counts.get(w, 0), 1)
        if d <= cap * df.n and (best is None or d < best[0]):
            best = (d, w)
    return best[1] if best else None
