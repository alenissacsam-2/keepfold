"""Tier 0: facts from a chat's user turns with no model."""

from __future__ import annotations

from keepfold import tags

from .checks import check
from .clauses import _clean, _fact, _proposal, _quit, _route, _style
from .consts import _ASK, PER_CHAT
from .mixed import _mixed
from .patterns import (
    _AND,
    _CLAUSE,
    _HYPO,
    _IF,
    _IMPER,
    _JOKE,
    _META,
    _NOW,
    _OTHER,
    _ROLE,
    _SENTENCE,
    _TEMPLATES,
)

__all__ = ("tier0",)


def tier0(turns: list[str], proposals: list | None = None) -> list[tuple[str, str, bool]]:
    """R6a: at most PER_CHAT checked (page, fact, review) from `turns` with no model (the
    module docstring's rules); `review`: its turn reads like a promotion (`planted`). Every
    statement of a clause counts (`_AND`); a style order (`_style`) is a preferences line.
    `proposals`, when given, gets at most PER_CHAT (kind, word, clause) for the clauses that
    gave no line but read as a decision or a project (`_proposal`), for a later pass."""
    out: list[tuple[str, str, bool]] = []
    for turn in turns:
        text = _clean(turn)
        if _ROLE.search(text) or _HYPO.search(text):
            continue
        promo = tags.promo(turn)
        for sentence in _SENTENCE.split(text):
            if _IF.search(sentence) or _NOW.search(sentence) or _JOKE.search(sentence):
                continue
            if quit_ := _quit(sentence, turns):
                out.extend(
                    (*q, promo)
                    for q in quit_
                    if q[1].casefold() not in {f.casefold() for _, f, _ in out}
                )
                continue
            asked = False  # an order to the assistant came earlier in this sentence
            for clause in (c for part in _CLAUSE.split(sentence.strip()) for c in _AND.split(part)):
                if "?" in clause or _OTHER.match(clause):
                    continue
                request = bool(_META.search(clause) or _IMPER.match(clause.strip()))
                found = [r] if (r := _style(clause)) else []
                if not found and not (_META.search(clause) or _ASK.match(clause.casefold())):
                    found = _mixed(clause)
                    for rx, page, fmt in () if found else _TEMPLATES:
                        if (m := rx.match(clause)) and (got := _fact(m, fmt)):
                            fact = got[0].removeprefix("~")
                            words = fact.split()
                            # "Please make it shorter, I prefer concise" states no standing taste
                            if not (
                                asked
                                and len(words) <= 2
                                and words[0] in ("Prefers", "Likes", "Loves")
                            ):
                                found = (
                                    [r]
                                    if (
                                        r := check(
                                            {
                                                "page": _route(page, fact),
                                                "fact": fact,
                                                "quote": got[1],
                                            },
                                            turns,
                                            loose=got[0].startswith("~"),
                                        )
                                    )
                                    else []
                                )
                            break
                    if (
                        not found
                        and proposals is not None
                        and len(proposals) < PER_CHAT
                        and (p := _proposal(clause))
                    ):
                        proposals.append(p)
                asked = asked or request
                for ok in found:
                    if ok[1].casefold() not in {f.casefold() for _, f, _ in out}:
                        out.append((*ok, promo))
                if len(out) >= PER_CHAT:
                    return out[:PER_CHAT]
    return out
