"""A page's links and plain-name mentions, both ways (`linked`).

Besides explicit edges, a page counts as linked when its text says another page's name, or the
other way round. Chat uses it to pull in related pages."""

from __future__ import annotations

import re
from collections.abc import Sequence

from keepfold import seams
from keepfold.index import Index, aliases
from keepfold.textnorm import MARKS, WORD_RE, normalize_for_search
from keepfold.topics import is_hub

__all__ = [
    "_neighbours",
    "MENTIONED_BY",
    "_WORD",
    "_names",
    "_holds",
    "_says",
    "linked",
]


def _neighbours(index: Index, id: str):
    return index.edges_of(id)


MENTIONED_BY = 8  # the pages saying a page's name that count as linked, best BM25 first
# a hyphenated id is one word ("dec-x" is not in "dec-x-v2"); Indic marks stay inside a word
_WORD = re.compile(rf"[\w{MARKS}-]+")


def _names(id: str, title: str, also: Sequence[str] = ()) -> list[tuple[str, ...]]:
    """The words a page is named by in other pages' text: its title without a trailing
    "(…)" ("Paper (PDF)" is said "Paper") and an id with a hyphen and a letter; a one-word
    name only of 5+ characters. A plain-name mention counts as a link: `also` (its `aliases:`) are
    names too, of 2+ characters
    (an owner chose them: "DSA" names the page), matched as whole words like the rest."""
    out = []
    for name in (
        re.sub(r"\s*\([^)]*\)\s*$", "", title),
        id if "-" in id and re.search(r"[^\W\d_]", id) else "",
    ):
        w = tuple(_WORD.findall(name.lower()))
        if (len(w) > 1 or (w and len(w[0]) >= 5)) and w not in out:
            out.append(w)
    for name in also:
        w = tuple(_WORD.findall(name.lower()))
        if len("".join(w)) >= 2 and w not in out:
            out.append(w)
    return out


def _holds(words: list[str], name: tuple[str, ...]) -> bool:
    return any(tuple(words[k : k + len(name)]) == name for k, w in enumerate(words) if w == name[0])


def _says(index: Index, name: tuple[str, ...]) -> list[str]:
    """The MENTIONED_BY pages whose body says `name` most (an FTS phrase, BM25 order)."""
    # word characters only: no FTS syntax
    phrase = " ".join(WORD_RE.findall(normalize_for_search(" ".join(name))))
    return [] if not phrase else index.fts_best(f'body : "{phrase}"', MENTIONED_BY)


def linked(
    index: Index,
    ids: list[str],
    quiet: dict[str, float] | None = None,
    rank: dict[str, float] | None = None,
) -> list[str]:
    """The pages linked with those in `ids` (both ways, for Chat) by the most kinds of link
    (summed over `ids`), then by `rank` (higher first: how well each answers the question), then
    in the order of `ids`. The kinds: an edge either way (wiki links, front-matter keys), the page
    saying another's name (`_names`) and another saying the page's name (`_says`). `ids`,
    quiet pages (weight 0), pages the index lacks and the pages Keepfold builds over many
    others (rollups, topic hubs: they link everything) are left out."""
    if not seams.allowed(index.vault.root, "read"):
        return []
    count: dict[str, list] = {}  # id -> [links, first seed]
    for s, seed in enumerate(ids):
        if seed not in index._notes:
            continue
        got = _link_kinds(index, seed)
        for i in set().union(*got):
            if _countable(index, i, ids, quiet):
                c = count.setdefault(i, [0, s])
                c[0] += sum(i in g for g in got)
    return sorted(count, key=lambda i: (-count[i][0], -(rank or {}).get(i, 0.0), count[i][1], i))


def _page_words(index: Index, page_id: str) -> list[str]:
    return _WORD.findall(index._notes[page_id]["body"].lower())


def _page_names(index: Index, page_id: str) -> list[tuple[str, ...]]:
    page = index._notes[page_id]
    return _names(page_id, page["title"], aliases(page["fields"]))


def _first_word(text: str) -> str | None:
    return (m := _WORD.search(text.lower())) and m[0]


def _link_kinds(index: Index, seed: str) -> list[set[str]]:
    """The pages linked with `seed`, one set per kind of link: an edge either way, a page whose
    name `seed` says, and a page that says `seed`'s name."""
    first = _first_word
    w = _page_words(index, seed)
    have = set(w)  # a name's first word must be here: skips _names for most pages
    return [
        {n for n, _ in _neighbours(index, seed)},
        {
            i
            for i, n in index._notes.items()
            if (
                i in have
                or first(n["title"]) in have
                or any(first(a) in have for a in aliases(n["fields"]))
            )
            and any(_holds(w, name) for name in _page_names(index, i))
        },
        {
            i
            for name in _page_names(index, seed)
            for i in _says(index, name)
            if i in index._notes and _holds(_page_words(index, i), name)
        },
    ]


def _countable(index: Index, page_id: str, ids: list[str], quiet: dict[str, float] | None) -> bool:
    """Whether a linked page counts: not one of `ids`, a quiet one, a page the index lacks, or a
    page built over many others (rollups, topic hubs: they link everything)."""
    return (
        page_id not in ids
        and page_id in index._notes
        and (quiet or {}).get(page_id) != 0
        and index._notes[page_id]["kind"] != "rollup"
        and not is_hub(index._notes[page_id])
    )
