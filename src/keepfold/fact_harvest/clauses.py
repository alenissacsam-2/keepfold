"""Read one clause: build a fact from a template match, a style order, a quit phrase or a plan."""

from __future__ import annotations

import re

from keepfold import chat_import, claims, loops
from keepfold.vault import secret_pattern

from .checks import check
from .consts import _FIRST, LINE_CHARS, PAGES
from .patterns import (
    _BLOCKQUOTE,
    _CLOSED_V,
    _CODE,
    _CUT,
    _DECIDE_MORE,
    _DEICTIC,
    _HABIT,
    _HAVE_BAD,
    _LIFE,
    _MYK,
    _MYX,
    _NEGS,
    _ONE_OFF,
    _ONE_TH,
    _POINT,
    _PROJECT,
    _QUIT,
    _QUOTED,
    _REACTION,
    _ROUTE,
    _STOPV,
    _STOPV_NEG,
    _STYLE,
    _TASKN,
    _THAT,
    _TRAIL,
    _VAGUE,
    _VERBS,
    _WE,
    MAX_WORDS,
    PROJECT_WORDS,
    STYLE,
)

__all__ = (
    "_clean",
    "_fact",
    "_gerund",
    "_object",
    "_proposal",
    "_quit",
    "_route",
    "_style",
    "_third",
    "_vet",
)


def _object(raw: str, most: int = MAX_WORDS) -> str | None:
    """A template's object, cut and trimmed, or None when it is not one (`_DEICTIC`, too long,
    an "or", a reaction to the chat: `_POINT`, `_REACTION`)."""
    end = " .!,;:-…'\""
    x = _TRAIL.sub("", _CUT.sub("", raw).rstrip(end)).rstrip(end)
    words = x.split()
    if (
        not words
        or len(words) > most
        or words[0].casefold() in _DEICTIC
        or " or " in f" {x.casefold()} "
        or not any(c.isalnum() for c in x)
        or _POINT & set(re.findall(r"[\w']+", x.casefold()))
        or _REACTION.search(x)
    ):
        return None
    return x


def _third(v: str) -> str:
    """The third person of a template verb (eat -> eats, watch -> watches, study -> studies)."""
    if v.endswith(("ch", "sh", "x", "o", "s", "z")):
        return v + "es"
    return v[:-1] + "ies" if v.endswith("y") and v[-2:-1] not in "aeiou" else v + "s"


def _fact(m: re.Match, fmt: str) -> tuple[str, str] | None:
    """(fact, quote) from a template match, or None when an object is not one."""
    g = {k: v for k, v in m.groupdict().items() if v is not None}
    for k in ("t", "x"):
        if k in g:
            g[k] = _object(g[k])
            if g[k] is None:
                return None
    n = g.get("n", "").casefold().replace("’", "'")
    third = False
    if o := g.pop("ov", "").casefold():  # L8: an open verb (`_LIFE`, a habit word, `_STOPV`)
        if (
            o in (_STOPV_NEG if n else _STOPV | _CLOSED_V)
            or o.endswith(("ed", "ing"))
            or _TASKN.search(g["x"])
            or (not n and o not in _LIFE and not _HABIT.search(m.string))
        ):
            return None
        g["v"], third = o, not n or n == "no longer"
    if "mk" in g:  # L8: "my <noun> is ..."
        g["k"] = g["mk"]
        words = {w.casefold() for w in re.findall(r"[\w-]+", g["k"])}
        if (
            words & _MYK
            or g["x"].split()[0].casefold() in _MYX
            or _TASKN.search(g["x"])
            or _VAGUE.match(g["x"])
        ):
            return None
    if n and g.get("v", "").casefold() == "have" and _HAVE_BAD.match(g["x"]):
        return None
    if g.get("x") and _VAGUE.match(g["x"]) and (n or "s" in g or third or "mk" in g):
        return None
    v = g.get("v", "").casefold()
    fill = {
        **g,
        "a": g.get("a", "").casefold(),
        "p": g.get("p", "").casefold(),
        "v": v,
        "V": (_third(v) if third or v in _VERBS.split("|") else v).capitalize(),
        "N": _NEGS.get(n, "Never"),
        "K": g.get("k", "").capitalize(),
    }
    if n in ("never", "no longer"):
        fill["v"] = _third(v)
    fact = fmt.format(**fill)
    end = m.end("y") if "y" in g else m.start("x") + len(g["x"]) if "x" in g else m.end("v")
    return fact[0].upper() + fact[1:], m.string[m.start("q") : end]


def _route(page: str, fact: str) -> str:
    """The page `_ROUTE` gives a fact, else the template's own."""
    return next((p for rx, p in _ROUTE if rx.match(fact)), page)


def _gerund(v: str) -> str:
    """smoke -> smoking, run -> running, drink -> drinking."""
    if v.endswith("e") and not v.endswith("ee"):
        return v[:-1] + "ing"
    short = len(v) <= 4 and re.search(r"[^aeiou][aeiou][^aeiouwxy]$", v)
    return v + (v[-1] if short else "") + "ing"


def _quit(sentence: str, turns: list[str]) -> list[tuple[str, str]]:
    """The checked [("profile", "Quit smoking two years ago")] a `_QUIT` sentence states."""
    m = _QUIT.fullmatch(sentence.strip())
    if (
        not m
        or m["v"].casefold() in ("be", "have", "do")
        or (m["o"] and (o := _object(m["o"], 4)) is None)
    ):
        return []
    parts = ["Quit", _gerund(m["v"].casefold()), o if m["o"] else "", m["t"] or ""]
    fact = " ".join(w for w in parts if w)
    got = check({"page": "profile", "fact": fact, "quote": m[0]}, turns, loose=True)
    return [got] if got else []


def _clean(turn: str) -> str:
    """A turn without thinking traces, code, blockquotes and double-quoted text."""
    t = chat_import.strip_thinking(turn).replace("’", "'")
    return _QUOTED.sub(" ", _BLOCKQUOTE.sub("", _CODE.sub(" ", t)))


def _style(clause: str) -> tuple[str, str] | None:
    """L5: ("preferences", line) for a standing style order (`_STYLE`), as said, or None. It has
    no first-person word, so `check`'s `said` cannot pass it: the line gets the same
    claims.unsafe, claims.command, secret and length checks here."""
    m = _STYLE.fullmatch(clause.strip())
    if not m or _ONE_OFF & set(re.findall(r"[\w']+", m["x"].casefold())) or _ONE_TH.search(m["x"]):
        return None
    fact = " ".join(m["x"].split())
    return _vet("preferences", fact[0].upper() + fact[1:], STYLE)


def _vet(page: str, fact: str, section: str | None = None) -> tuple[str, str] | None:
    """(page, fact) when a line Tier 0 built without `check` passes what `check` asks of a
    model's fact: claims.unsafe, claims.command, secret_pattern and LINE_CHARS."""
    if (
        len(fact) > LINE_CHARS
        or claims.unsafe(f"{section or PAGES[page]}\n{fact}", page)
        or claims.command(fact)
        or secret_pattern(fact)
    ):
        return None
    return page, fact


def _proposal(clause: str) -> tuple[str, str, str] | None:
    """L2: (kind, signal word, clause) for an owner's decision (more_sources.decision_word, or
    "going with", "let's use") or project ("I'm building …") phrase, else None."""
    from keepfold.more_sources import decision_word  # heavy imports: only when asked for

    if not (_FIRST.search(clause.casefold()) or _WE.search(clause)):
        return None
    if w := decision_word(clause) or ((m := _DECIDE_MORE.search(clause)) and m[1].lower()):
        return "decision", w, clause
    if (m := _PROJECT.match(clause)) and (x := _object(_THAT.sub("", m["x"]), PROJECT_WORDS)):
        if loops.PLAN_TITLE.search(x) or loops.exam_title(x):
            return None  # a sprint, study plan, test or interview is no project (3 Dec)
        return "project", m["w"].lower(), clause
    return None
