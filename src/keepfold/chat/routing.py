"""Where a question goes: `Route`, the intent of the question, and answering it by code or
by meaning before any model runs."""

from __future__ import annotations

import builtins
import json
import re
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import NamedTuple

from keepfold import ask, chat_facts, chat_pages, chat_study, semantic
from keepfold import query as qparse
from keepfold.textnorm import WORD_RE
from keepfold.vault import Vault

from . import (
    day_digest,
    evidence,
    follow_ups,
    liked_answers,
    site_lists,
    turn_context,
    watch_answers,
)

__all__ = [
    "FRONT_MAX",
    "Route",
    "_FALLS_THROUGH",
    "_BY_CODE",
    "_picked_named",
    "_leads",
    "_best_page",
    "_code_pages",
    "INTENTS",
    "INTENT_BARS",
    "INTENT_BAR",
    "_INTENT_MEMO",
    "intent",
    "_by_meaning",
    "scaffold_route",
    "_route",
    "_by_code",
    "_SPLIT",
    "_WH",
    "_AUX",
    "_NO_SPLIT",
    "HALF_WORDS",
    "_asks",
    "halves",
]

FRONT_MAX = 2000  # characters of a routed half's data answer (a site list) the model gets


class Route(NamedTuple):
    """A question Keepfold answers from its own data: the step line, and either `data` (its
    words, no model) or `fq` (a chat_facts query: counted by code, a model may word it), with
    its `facts` when routing already read them (`_route`)."""

    step: str
    data: Callable[[], str] | None = None
    fq: dict | None = None
    facts: dict | None = None
    pages: list | None = None  # the pages `data` cites [n] (a watch list's days), filled by it


# these answers, when empty, fall through to the passage search ("what book did I
# choose for ...?" with no decision page); the others' "nothing" is itself the answer
_FALLS_THROUGH = ("decisions", "between")

# these are written by Keepfold (`chat_facts.say`, an about's lead lines), no model
_BY_CODE = (*chat_facts.PAGE_KINDS, "about")


def _picked_named(text: str, item: str | None) -> str:
    """`text` with the item its pick phrase ("the second one") picks named after it:
    "... the second one (TinySQL (14 commits))?"; unchanged with no pick phrase."""
    m = follow_ups._PICK.search(text) if item else None
    if not m:
        return text
    end = m.end() + len(o[0] if (o := re.match(r"\s+ones?\b", text[m.end() :])) else "")
    return f"{text[:end]} ({item}){text[end:]}"


def _leads(found: list[dict], first: int = 1) -> str:
    """A line per passage, its first 1 or 2 sentences (`chat_pages.lead`, page text as
    plain text), cited by its number (from `first`)."""
    out = []
    for n, p in enumerate(found, first):
        first, _, rest = p["text"].partition("\n")  # a page's passage opens with its title
        if s := chat_pages.lead(
            rest if first.strip() == p["title"].strip() else p["text"], 2, 2 * chat_pages.LEAD_MAX
        ):
            out.append(f"- *{chat_study._title(p['title']) or p['path']}*: {s} [{n}]")
    return "\n".join(out)


def _best_page(vault: Vault, q: str, got, sources: dict, today: date) -> list[dict]:
    """SQ4: the page that best answers `q` (a split question's other half no model reads), as
    a passage: the passage search's top one with the search model; else words only, the
    index's keyword hits (BM25) and, under `private`, the private pages, by how many of `q`'s
    words each holds. Under Chat's switches (`_may_read`)."""
    if semantic.embedder_at(vault.root) is not None:
        past = got and got[0] <= today
        return ask._passages(
            vault,
            q,
            1,
            sources=sources,
            between=(got[0].isoformat(), min(got[1], today).isoformat()) if past else None,
            topic=follow_ups.topic(q, got[2]) if got else "",
        )
    # shortcut: words only ignores the half's dates; filter by ask._note_day if one misleads
    words = {w for w in WORD_RE.findall(q.lower()) if len(w) > 2 and w not in semantic.STOPWORDS}
    with day_digest._INDEX_LOCK:
        idx = day_digest._index(vault)
        paths = {i: p for p, i in idx._ids.items()}
        pages = {
            h["id"]: idx._notes.get(h["id"]) for h in semantic.search(idx, q, 8, save=False)[0]
        }
        if sources.get("private"):  # the shared index holds no private page
            pages |= {i: n for i, (_, n) in ask.private_pages(vault, idx).items()}
        ok = [i for i, n in pages.items() if n and evidence._may_read(idx, i, paths, sources)]

    def held(i: str) -> int:
        have = set(WORD_RE.findall(f"{pages[i]['title']}\n{pages[i]['body']}".lower()))
        return len(words & have)

    best = sorted(ok, key=held, reverse=True)[:1]  # stable: BM25's order breaks a tie
    return evidence._page_passages(vault, [i for i in best if held(i)])


def _code_pages(vault: Vault, fq: dict, facts: dict, sources: dict, stats: dict) -> list[dict]:
    """The passages a code-written answer (`_BY_CODE`) is about: a page answer's pages (and the
    decisions that replaced them), at most PAGES_READ; an about's topic page, then the passage
    search's 4 (with the search model), the period its facts cover (a subject's page, undated,
    only with no period)."""
    if fq["kind"] != "about":
        return evidence._page_passages(
            vault,
            [*dict.fromkeys(i for r in facts["rows"] for i in (r["id"], r.get("by")) if i)][
                : evidence.PAGES_READ
            ],
        )
    page = facts.get("page")
    found = evidence._page_passages(
        vault,
        [page["id"]] if page and (page.get("day") or fq["lo"] == chat_facts.FIRST_DAY) else [],
    )
    if semantic.embedder_at(vault.root) is not None:
        seen = {p["path"] for p in found}
        found += [
            p
            for p in ask._passages(
                vault,
                fq["term"],
                4,
                sources=sources,
                stats=stats,
                between=None if fq["lo"] == chat_facts.FIRST_DAY else (fq["lo"], fq["hi"]),
                topic=fq["term"],
            )
            if p["path"] not in seen
        ]
    return found


INTENTS = (
    Path(__file__).parent.parent / "assets" / "chat_intents.json"
)  # example questions per intent

# (floor, margin) of `intent` per search model: the best intent's closest example must score the
# floor and beat the next intent's by the margin. Picked on the 68 `paraphrases` of
# tests/fixtures/chat_personal.json (33 routable, 35 that must not route), 3 Dec 2026: bge-small
# 0.87/0.05 routes 20 of 33 with 0 wrong (0.85/0.05: 22, 1 wrong); EmbeddingGemma 0.88/0.05
# routes 22 with 0 wrong (0.87/0.05: 22, 1 wrong). The highest-routing zero-wrong pair with a
# margin of 0.05 or more; a model not listed (a later preset, a test's fake) gets INTENT_BAR.
# Re-checked 24 Dec 2026 with the `paths` intent added, on 82 paraphrases (41 routable, 41 that
# must not route): bge-small 0.87/0.05 routes 26 with 0 wrong (0.86/0.05: 27, 1 wrong);
# EmbeddingGemma 0.88/0.05 routes 25 with 0 wrong (0.87/0.05: 25, 1 wrong). The bars stand.
INTENT_BARS = {
    "BAAI/bge-small-en-v1.5": (0.87, 0.05),
    "onnx-community/embeddinggemma-2-ONNX": (0.88, 0.05),
}

INTENT_BAR = (0.90, 0.05)

_INTENT_MEMO: builtins.list = [None, [], None]  # [embed, labels, the examples' vectors]


def intent(vault: Vault, text: str) -> str | None:
    """What `text` asks by meaning, when no rule did: the INTENTS label (digest, range, paths,
    watch, sites, likes; "none" is no route) whose closest example clears INTENT_BARS. Only with the
    search model already set up (`semantic.embedder_at`); None without it, for a question its
    cosine means nothing for (`semantic.cosine_counts`), or under the floor or margin."""
    embed = semantic.embedder_at(vault.root)
    if embed is None or not text.strip() or not semantic.cosine_counts(text, embed):
        return None
    memo = _INTENT_MEMO
    if memo[0] is not embed:  # the examples are embedded once per model
        spec = json.loads(INTENTS.read_text(encoding="utf-8"))
        labels = [k for k, xs in spec.items() for _ in xs]
        memo = [embed, labels, semantic._embed(embed, [x for xs in spec.values() for x in xs])]
        _INTENT_MEMO[:] = memo
    sims = memo[2] @ semantic._embed(embed, [" ".join(text.split())])[0]
    best: dict = {}
    for label, v in zip(memo[1], sims.tolist(), strict=True):
        best[label] = max(best.get(label, -1.0), v)
    (top, a), (_, b) = sorted(best.items(), key=lambda kv: -kv[1])[:2]
    floor, margin = INTENT_BARS.get(getattr(embed, "model", None), INTENT_BAR)
    return top if top != "none" and a >= floor and a - b >= margin else None


def _span_phrase(own, today: date) -> str:
    """ " from <the dates>" for the question's own date phrase `own`, else nothing."""
    return f" from {turn_context._span(own[0], own[1], today)}" if own else ""


def _sites_route(vault: Vault, text: str, own, today: date, s: dict, *, force: bool = False):
    more = {"force": True} if force else {}  # a patched site_list may take no keyword
    return Route(
        "Counting the sites you visited" + _span_phrase(own, today),
        lambda: site_lists.site_list(vault, text, own, s["sources"], today, **more),
    )


def _watch_route(vault: Vault, text: str, own, today: date, s: dict, *, q: dict | None = None):
    cite: list = []
    more = {} if q is None else {"q": q}
    return Route(
        "Listing what you watched" + _span_phrase(own, today),
        lambda: watch_answers.watch_list(vault, text, own, s["sources"], today, cite=cite, **more),
        pages=cite,
    )


def _liked_route(vault: Vault, text: str, s: dict) -> Route:
    liked: list = []
    return Route(
        "Reading your liked songs",
        lambda: liked_answers.liked_songs(vault, text, s["sources"], liked),
        pages=liked,
    )


def _digest_route(
    vault: Vault, s: dict, today: date, lo: date, hi: date, *, heading: str, unit=None
) -> Route:
    """A day's, week's or range's digest; `heading` finishes "Putting together your"."""
    listed: list = []
    more = {} if unit is None else {"unit": unit}
    return Route(
        "Putting together your " + heading,
        lambda: day_digest.digest(vault, lo, hi, s["sources"], today, cite=listed, **more),
        pages=listed,
    )


def _watch_question(text: str) -> dict:
    """The watch question for `text` when only the services it names are known (the shape
    `asks_watch` gives): any date, no language, every video."""
    named = [(n, ss) for rx, n, ss in watch_answers.SERVICES if re.search(rx, text, re.IGNORECASE)]
    return {
        "sites": {x for _, ss in named for x in ss} or None,
        "names": [n for n, _ in named],
        "langs": [],
        "old": False,
        "one": False,
        "count": False,
    }


def _by_meaning(vault: Vault, text: str, own, today: date, s: dict) -> Route | None:
    """`_route`'s last step: the answer `intent` names. A day's digest or study needs the
    question's own past dates within the last year; the rest read all days without them. Only
    for a question about the asker ("I", "my", "maine", "njan"): every intent is about their
    own record, and any other question never wakes the search model here."""
    if (
        not (watch_answers._WATCH_ME.search(text) or qparse.ME_IN.search(text))
        or (want := intent(vault, text)) is None
    ):
        return None
    if want in ("digest", "range") and not (
        own and today - timedelta(366) <= own[1] and own[0] <= today
    ):
        return None
    return _intent_route(want, vault, text, own, today, s=s)


def scaffold_route(vault: Vault, text: str, today: date, *, s: dict) -> Route | None:
    """The answer to a question of only scaffold words about the asker ("what did I do
    lately?": no topic, no date, no service), or None. There is nothing to search for: Keepfold
    says so and offers the closest study answer, where the search would list pages that hold
    "start" or "recently" and nothing else."""
    if not (watch_answers._WATCH_ME.search(text) or qparse.ME_IN.search(text)):
        return None
    q = qparse.parse(text, today)
    if not q.bare or q.between or q.sites or q.sort not in (None, "new"):
        return None
    private = bool(s["sources"].get("private"))
    return Route(
        chat_study.STEP["paths"],
        lambda: (
            chat_study.closest_answer(vault, today, private)
            if s["sources"].get("notes")
            else site_lists.NOTES_OFF
        ),
    )


def _intent_route(want: str, vault: Vault, text: str, own, today: date, *, s: dict) -> Route:
    """The Route that answers intent `want`: digest, range, paths, watch, sites, else liked
    songs."""
    if want == "digest":
        lo, hi = own[0], min(own[1], today)
        days = "day" if lo == hi == today else _days_heading("days", lo, hi, today)
        return _digest_route(vault, s, today, lo, hi, heading=days)
    if want == "range":
        return Route(
            chat_study.STEP["range"] + _span_phrase(own, today),
            lambda: (
                chat_study.answer(vault, "range", own, today, bool(s["sources"].get("private")))
                if s["sources"].get("notes")
                else site_lists.NOTES_OFF
            ),
        )
    if want == "paths":  # the paths started or going; its own dates, else the last 30 days
        return Route(
            chat_study.STEP["paths"],
            lambda: (
                chat_study.answer(
                    vault, "paths", own, today, bool(s["sources"].get("private")), text=text
                )
                if s["sources"].get("notes")
                else site_lists.NOTES_OFF
            ),
        )
    if want == "watch":
        return _watch_route(vault, text, own, today, s, q=_watch_question(text))
    if want == "sites":
        return _sites_route(vault, text, own, today, s, force=True)
    return _liked_route(vault, text, s)


def _days_heading(unit: str, lo: date, hi: date, today: date) -> str:
    """ "days on <day>" or "week from <the range>": a digest's heading after a unit word."""
    return f"{unit} {'on' if lo == hi else 'from'} {turn_context._span(lo, hi, today)}"


def _route(vault: Vault, text: str, own, today: date, first: bool, *, s: dict, leans: bool = False):
    """The data answer for `text`, or None (the passages answer it): a site list, a watch list,
    liked songs, a digest, a study answer, then chat_facts' typed answers, then by meaning
    (`_by_meaning`; neither for a follow-up). `own`: chat._when of `text`'s own date phrase;
    `first`: the chat's first question."""
    if site_lists.asks_sites(text, today):
        return _sites_route(vault, text, own, today, s)
    if watch_answers.asks_watch(text, today):
        return _watch_route(vault, text, own, today, s)
    if liked_answers.asks_likes(text):
        return _liked_route(vault, text, s)
    # "when did I start Rust?" is a topic, not one of the learner's paths: no study answer
    asked = chat_study.kind(text, own, today, first) or chat_study.path_kind(
        vault, text, own, today
    )
    if asked is not None:
        return _study_route(vault, text, own, today, first, s=s, asked=asked)
    return _facts_route(vault, text, own, today, s, leans=leans)


def _study_route(
    vault: Vault, text: str, own, today: date, first: bool, *, s: dict, asked: str
) -> Route:
    """A digest, or a study answer (what was studied, learned, weak and so on), by code."""
    if asked == "digest":
        lo, hi, unit = chat_study.digest_days(text, own, today)
        heading = "day" if (unit, lo) == ("day", today) else _days_heading(unit, lo, hi, today)
        return _digest_route(vault, s, today, lo, hi, heading=heading, unit=unit)
    return Route(
        chat_study.STEP[asked] + (_span_phrase(own, today) if asked == "range" else ""),
        lambda: (
            chat_study.study_answer(
                vault, text, own, today, first, bool(s["sources"].get("private"))
            )
            if s["sources"].get("notes")
            else site_lists.NOTES_OFF
        ),
    )


def _facts_route(
    vault: Vault, text: str, own, today: date, s: dict, *, leans: bool
) -> Route | None:
    """chat_facts' typed answer (a count, first, last, timeline, compare ...), else the answer
    by meaning; neither for a follow-up (`leans`)."""
    if leans:
        return None
    if (fq := chat_facts.route(text, own, today)) is not None:
        if fq["kind"] not in _FALLS_THROUGH and not fq.get("named"):
            return Route(chat_facts.step(fq, today), fq=fq)  # a model, if any, only words it
        facts = chat_facts.facts(vault, fq, s["sources"])
        if not chat_facts.empty(facts):
            return Route(chat_facts.step(fq, today), fq=fq, facts=facts)
    return _by_meaning(vault, text, own, today, s)


def _by_code(vault: Vault, r: Route, sources: dict, today: date) -> str:
    """Route `r`'s answer in Keepfold's own words, no model."""
    return (
        r.data()
        if r.data
        else chat_facts.say(r.facts or chat_facts.facts(vault, r.fq, sources), today)
    )


_SPLIT = re.compile(r",?\s+and\s+|\s*;\s+", re.IGNORECASE)

_WH = re.compile(r"\b(?:what|which|who|whom|whose|when|where|why|how)\b", re.IGNORECASE)

_AUX = re.compile(
    r"\s*(?:is|are|was|were|do|does|did|can|could|should|would|will|have|has"
    r"|had)\b",
    re.IGNORECASE,
)

# "..., and did I reverse it later?" asks about the first half's own answer
_NO_SPLIT = re.compile(
    r"^\s*compare\b|\bvs\.?(?!\w)|\bversus\b"
    r"|\band did i (?:reverse|change|undo|switch) (?:it|that)\b",
    re.IGNORECASE,
)

HALF_WORDS = 3  # "where and when ...?" is one question


def _asks(half: str) -> bool:
    return len(re.findall(r"[\w'.-]+", half)) >= HALF_WORDS and bool(
        _WH.search(half) or _AUX.match(half)
    )


def halves(text: str, routes) -> list[str]:
    """`text` as its two questions ("what does X use and how many times did I visit Y?"), split
    at the first " and " or "; " where both halves read as questions (a question word, or the
    second half `routes`), else []. "compare X and Y", "X vs Y" and an "and" inside one noun
    phrase ("the pros and cons of B-trees") are never split."""
    if _NO_SPLIT.search(text):
        return []
    for m in _SPLIT.finditer(text):
        a, b = text[: m.start()].strip(" ,"), text[m.end() :].strip()
        if _asks(a) and (_asks(b) or routes(b)):
            return [a, b]
    return []
