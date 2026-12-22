"""Feeling of knowing (K1b): when a recall found nothing good, does the brain still probably hold
something? The answer is `none`, `weak` or `likely`, with clues from page metadata only (the days,
the apps and the topic hubs of the pages that share a rare word with the question, and those
words), like the first letter and the season of a word on the tip of the tongue. No note text.
The pages are the ones `index` shows, so a page the caller may not see leaves no clue."""

from __future__ import annotations

from collections import Counter

from keepfold.index import Index

RARE = 40  # a word that more pages hold than this says little about what the question is about
CLUES = 3  # apps and hubs named, at most
PAGES = 20  # the pages with the most of the question's words that the clues come from
WORDS = 5  # words named, at most


def _clues(index: Index, pages: list[str], held: dict[str, set[str]]) -> dict:
    """{when, app, hub, words} of `pages`, keys with nothing to say left out."""
    from keepfold.topics import page_date, page_source
    from keepfold.topics.hub_tree import is_hub, page_hubs

    notes = index._notes
    days = sorted(d for i in pages if (d := page_date(i, notes[i]["fields"], notes[i]["body"])[:7]))
    apps = Counter(s for i in pages if (s := page_source(notes[i]["body"])))
    hubs = {i for i, n in notes.items() if is_hub(n)}
    hub = Counter(h for i in pages for h in page_hubs(notes[i], hubs))
    words = [w for w in held if held[w] & set(pages)][:WORDS]
    when = days[0] if len(set(days)) == 1 else f"{days[0]} to {days[-1]}" if days else ""
    return {
        k: v
        for k, v in {
            "when": when,
            "app": [a for a, _ in apps.most_common(CLUES)],
            "hub": [h for h, _ in hub.most_common(CLUES)],
            "words": words,
        }.items()
        if v
    }


def of(index: Index, query: str) -> dict:
    """`{level, clues}` for `query`: `likely` when a page holds two or more of its rare words,
    `weak` for one, `none` when no page holds any."""
    from .weak_check import _candidate_words, _frame, _PagesHolding

    has = _PagesHolding(index)
    words = (w for w in _candidate_words(query)[1] if not _frame(w))
    held = {
        w: p for w in words if (p := {i for i in has[w] if i in index._notes}) and len(p) <= RARE
    }
    if not held:
        return {"level": "none", "clues": {}}
    per_page = Counter(i for pages in held.values() for i in pages)
    best = per_page.most_common(1)[0][1]
    pages = [i for i, n in per_page.most_common(PAGES) if n == best]
    return {"level": "likely" if best >= 2 else "weak", "clues": _clues(index, pages, held)}
