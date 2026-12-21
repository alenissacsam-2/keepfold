"""Where a new concept is filed: which area a chat's concepts and a new name point to.

Pure helpers for `safety_net.Linker.area`; the embedder part stays there. A concept the chat
named near the new one in time counts for more, and an area is taken only when the new name is
close to it, so one concept learned next to another is not pulled into an unrelated area.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from keepfold.catalog import Catalog, _contains_all
from keepfold.planner import path_concepts

HALF_LIFE_HOURS = 3.0  # a matched concept counts half as much for each 3 hours from the name


def weighted_area(catalog: Catalog, hide: set[str], ids, hours: dict[str, float]) -> str | None:
    """The area most of the concepts `ids` share, each weighed by 0.5 ** (its distance in
    hours / HALF_LIFE_HOURS) from the new name (`hours`: id -> hours; no entry: no decay)."""
    votes: Counter = Counter()
    for c in ids:
        e = catalog.entries.get(c)
        if e and e.kind == "concept" and c not in hide and e.parent and e.parent not in hide:
            votes[e.parent] += 0.5 ** (hours.get(c, 0.0) / HALF_LIFE_HOURS)
    return votes.most_common(1)[0][0] if votes else None


def close_to_area(catalog: Catalog, name: str, aid: str) -> bool:
    """Does `name` share a whole-word stem, or all its words, with the area's or its domain's
    title or aliases? shortcut: names only; the area centroid is the caller's second check."""
    area = catalog.entries[aid]
    owners = (area, catalog.entries.get(area.domain))
    names = [n for e in owners if e for n in (e.title, *e.aliases)]
    if path_concepts._stems(name) & path_concepts._stems(" ".join(names)):
        return True
    return any(_contains_all(name, n) or _contains_all(n, name) for n in names)


def fullest_area(catalog: Catalog, hide: set[str], name: str) -> str | None:
    """The area with most concepts in the one domain `name` clearly belongs to (the stem and
    whole-word domain match of a track's subject), or None."""
    domains = [d for d in path_concepts._stem_domains(catalog, name) if d not in hide]
    areas = [
        e.id
        for e in catalog.entries.values()
        if e.kind == "area" and e.parent in domains and e.id not in hide
    ]
    return max(areas, key=lambda a: (len(catalog.children(a)), a), default=None)


def turn_hours(
    turns: list[str], at: list[datetime], name: str, names_of: dict[str, list[str]]
) -> dict[str, float]:
    """Hours between the chat turn that says `name` and the first turn that says each id's
    names (`names_of`: id -> titles and aliases). `at`: the turn times, aligned with `turns`;
    none (or no turn that says `name`) gives {}."""
    mine = _turn_of(turns, [name, *_long_words(name)]) if len(at) == len(turns) else None
    if mine is None:
        return {}
    out = {}
    for c, names in names_of.items():
        if (j := _turn_of(turns, names)) is not None:
            out[c] = abs((at[j] - at[mine]).total_seconds()) / 3600
    return out


def _turn_of(turns: list[str], names: list[str]) -> int | None:
    """The index of the first turn that holds one of `names`, folded to lower case."""
    low = [t.casefold() for t in turns]
    for n in (n.casefold() for n in names if n):
        for i, t in enumerate(low):
            if n in t:
                return i
    return None


def _long_words(name: str) -> list[str]:
    return sorted((w for w in name.split() if len(w) >= 4), key=len, reverse=True)
