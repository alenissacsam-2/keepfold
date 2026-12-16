"""Tier 0: facts from a chat's user turns with no model.

In: the user's turns of one chat. Out: at most PER_CHAT checked (page, fact, held) lines, where
`held` means the turn reads like a promotion and the line waits in the Review."""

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

__all__ = (
    "_template_line",
    "_from_templates",
    "_read_clause",
    "_add_new",
    "_clauses",
    "_read_sentence",
    "tier0",
)


def _template_line(got: tuple[str, str], page: str, asked: bool, turns: list[str]):
    """The checked line a template's fact gives, as a list of 0 or 1. "Please make it shorter, I
    prefer concise" states no standing taste: after an order, a bare Prefers/Likes is dropped."""
    fact = got[0].removeprefix("~")
    words = fact.split()
    if asked and len(words) <= 2 and words[0] in ("Prefers", "Likes", "Loves"):
        return []
    checked = check(
        {"page": _route(page, fact), "fact": fact, "quote": got[1]},
        turns,
        loose=got[0].startswith("~"),
    )
    return [checked] if checked else []


def _from_templates(clause: str, asked: bool, turns: list[str]) -> list[tuple[str, str]]:
    """The line the first template that reads `clause` gives; none when its object is no object."""
    for rx, page, fmt in _TEMPLATES:
        if (m := rx.match(clause)) and (got := _fact(m, fmt)):
            return _template_line(got, page, asked, turns)
    return []


def _read_clause(
    clause: str, asked: bool, turns: list[str], proposals: list | None
) -> list[tuple[str, str]]:
    """The checked lines one clause states: a style order, else a code-mixed statement, else a
    template's. A clause that gave none but reads as a decision or a project is a proposal."""
    if style := _style(clause):
        return [style]
    if _META.search(clause) or _ASK.match(clause.casefold()):
        return []
    found = _mixed(clause) or _from_templates(clause, asked, turns)
    if (
        not found
        and proposals is not None
        and len(proposals) < PER_CHAT
        and (p := _proposal(clause))
    ):
        proposals.append(p)
    return found


def _add_new(out: list, found: list[tuple[str, str]], promo: bool) -> None:
    """Add each line the turn has not already given (the same fact in any case)."""
    for ok in found:
        if ok[1].casefold() not in {f.casefold() for _, f, _ in out}:
            out.append((*ok, promo))


def _clauses(sentence: str):
    return (c for part in _CLAUSE.split(sentence.strip()) for c in _AND.split(part))


def _read_sentence(
    sentence: str, turns: list[str], proposals: list | None, promo: bool, out: list
) -> bool:
    """Add what one sentence states to `out`; True once `out` holds PER_CHAT lines."""
    if _IF.search(sentence) or _NOW.search(sentence) or _JOKE.search(sentence):
        return False
    if quit_ := _quit(sentence, turns):
        _add_new(out, quit_, promo)
        return False
    asked = False  # an order to the assistant came earlier in this sentence
    for clause in _clauses(sentence):
        if "?" in clause or _OTHER.match(clause):
            continue
        request = bool(_META.search(clause) or _IMPER.match(clause.strip()))
        _add_new(out, _read_clause(clause, asked, turns, proposals), promo)
        asked = asked or request
        if len(out) >= PER_CHAT:
            return True
    return False


def tier0(turns: list[str], proposals: list | None = None) -> list[tuple[str, str, bool]]:
    """At most PER_CHAT checked (page, fact, review) from `turns` with no model (the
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
            if _read_sentence(sentence, turns, proposals, promo, out):
                return out[:PER_CHAT]
    return out
