"""Checks on a fact before it is kept: the quote is the user's own words and backs the fact.

In: a candidate (page, fact, quote) and the user's turns. Out: (page, fact) or None. A failed
check drops the fact silently. `_line_unsafe` is the one test every line passes, from a model
or from Tier 0: injection guard, command guard, secret pattern and length."""

from __future__ import annotations

from keepfold import claims, review, tags
from keepfold.vault import secret_pattern

from .consts import _ASK, _END, _FIRST, CONTAINS, LINE_CHARS, MIN_QUOTE, PAGES, QUOTE_CHARS

__all__ = (
    "_backed",
    "_norm",
    "_line_unsafe",
    "check",
    "planted",
    "said",
)


def _norm(s: str) -> str:
    return " ".join(s.replace("’", "'").split()).casefold()


def said(quote: str, turns: list[str], min_len: int = MIN_QUOTE) -> bool:
    """Is `quote` the user's own first-person statement: verbatim in one of `turns`, with a
    first-person word, and its clause (split on ", " and "; " too) not a question?"""
    if quote.rstrip().endswith("?"):
        return False
    q = _norm(quote).rstrip(" .!,;:")
    if len(q) < min_len or len(q) > QUOTE_CHARS or not _FIRST.search(q):
        return False
    for t in turns:
        n = _norm(t)
        at = n.find(q)
        if at < 0:
            continue
        ends = list(_END.finditer(n))
        start = max((m.end() for m in ends if m.end() <= at), default=0)
        end = next((m[0] for m in ends if m.start() >= at + len(q)), "")
        if "?" not in end and not _ASK.match(n[start:].lstrip()):
            return True
    return False


def _line_unsafe(page: str, fact: str, section: str | None = None) -> bool:
    """Is the about-me line refused: over LINE_CHARS, an injection (claims.unsafe), a command to
    run (claims.command) or a secret? Every line passes this, from a model or from Tier 0."""
    return bool(
        len(fact) > LINE_CHARS
        or claims.unsafe(f"{section or PAGES[page]}\n{fact}", page)
        or claims.command(fact)
        or secret_pattern(fact)
    )


def check(item, turns: list[str], loose: bool = False) -> tuple[str, str] | None:
    """(page, fact) for one model item that passes every check (the module docstring's), else
    None. `loose` (Tier 0's inferred lines, a "~" format: "now I'm in Kochi" -> "Lives in
    Kochi"): the quote need not hold the fact's words (`_backed`) and may be short."""
    if not isinstance(item, dict):
        return None
    page, fact, quote = item.get("page"), item.get("fact"), item.get("quote")
    if not (isinstance(page, str) and isinstance(fact, str) and isinstance(quote, str)):
        return None
    fact = " ".join(fact.split()).removeprefix("- ").strip()
    if (
        page not in PAGES
        or not 3 <= len(fact) <= LINE_CHARS
        or "\n" in fact
        or _line_unsafe(page, fact)
        or not said(quote, turns, 4 if loose else MIN_QUOTE)
        or not (loose or _backed(fact, quote))
    ):
        return None
    return page, fact


def _backed(fact: str, quote: str) -> bool:
    """The quote says the fact: at least CONTAINS of the fact's content words
    (review._bag: "I moved to Pune" no longer backs "Lives in Pune"), the same polarity
    ("I don't like Python" never backs "Likes Python"), and the same tense (review.ended; the
    shared words' past forms, review._past)."""
    mine, theirs = review._bag(fact), review._bag(quote)
    shared = mine & theirs
    return (
        bool(shared)
        and len(shared) >= CONTAINS * len(mine)
        and review.negated(fact) == review.negated(quote)
        and review.ended(fact) == review.ended(quote)
        and review._past(fact) & shared == review._past(quote) & shared
    )


def planted(quote: str, turns: list[str]) -> bool:
    """Does a turn holding `quote` read like a planted deep link or promotion
    (tags.promo)?"""
    q = _norm(quote).rstrip(" .!,;:")
    return any(q in _norm(t) and tags.promo(t) for t in turns)
