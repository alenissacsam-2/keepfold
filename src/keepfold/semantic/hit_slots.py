"""Give scored pages their result slots: graph neighbours, entity bridges and the best of the rest.

`rank` scores the pages and picks the top ones (the seeds). This module walks the graph from the
seeds, finds pages that share a rare name with one, and fills the slots a `limit` leaves. It
takes plain values, never `rank`'s own types, because `rank` imports this module."""

from __future__ import annotations

import heapq
import math
from collections.abc import Callable

from keepfold import graph
from keepfold.index import Index, _one_line

from . import links

__all__ = [
    "DECAY",
    "ENTITY_W",
    "ENTITY_SLOTS",
    "_entities",
    "_split_slots",
    "_graph_walk",
    "_entity_bridges",
    "_merge_reserved",
    "_fill_linked_slots",
    "_fill_bridge_slots",
    "_fill_spare",
    "_hit_rows",
]

DECAY = 0.5  # score factor per graph hop
HEAT_T: float | None = None  # E1.2: diffusion time of the heat-kernel weights (None: DECAY per hop)
ENTITY_W = 0.5  # entity bridges: a bridge weighs DECAY x this x p, under a 1-hop explicit link
# "compete" (the default): a bridge takes a free slot only above the spare page it would
# displace. "reserved" is the alternative: bridges take a linked slot. Reserved displaced the
# gold page of a chat_eval question, so compete won.
ENTITY_SLOTS = "compete"
_entities = graph.neighbours  # tests swap it

# What a hit is before it is a row: (score, how it matched, the edge it came through or None).
_Hit = tuple[float, str, str | None]
# A page reached through the graph: (score, "<seed> (<edge type>)").
_Reached = tuple[float, str]


def _split_slots(
    score: dict[str, float], limit: int, hops: int
) -> tuple[list[str], list[str], int]:
    """(the seeds, the spare pages, the slots reserved for linked pages): the best pages of
    `score`, best first and ties by id, with up to a quarter of `limit` kept for the graph."""
    ranked = heapq.nsmallest(
        limit,
        (i for i in score if score[i] > 0),  # sorted()[:limit], faster
        key=lambda i: (-score[i], i),
    )
    n_linked = min(max(1, limit // 4), limit - 1) if hops else 0
    return ranked[: limit - n_linked], ranked[limit - n_linked :], n_linked


def _graph_walk(
    index: Index,
    kept: list[str],
    hits: dict[str, _Hit],
    hops: int,
    score: dict[str, float],
    *,
    quiet: dict[str, float] | None,
    keep: Callable[[str], bool] | None,
) -> dict[str, _Reached]:
    """The pages within `hops` of the seeds `kept`, each with its best score (the seed's x DECAY
    per hop) and the edge it came through. Pages already in `hits`, quiet pages and pages `keep`
    refuses are left out."""
    linked: dict[str, _Reached] = {}
    for seed in kept:
        _walk_from(index, seed, score[seed], hops, hits, linked, quiet=quiet, keep=keep)
    return linked


def _walk_from(
    index: Index,
    seed: str,
    seed_score: float,
    hops: int,
    hits: dict[str, _Hit],
    linked: dict[str, _Reached],
    *,
    quiet: dict[str, float] | None,
    keep: Callable[[str], bool] | None,
) -> None:
    """Breadth first from one seed: add each page reached to `linked` when its score (the seed's
    x DECAY per hop) beats the one it has."""
    if HEAT_T is not None:
        _heat_into(
            linked, hits, seed_score, _heat_weights(index, seed, hops, quiet=quiet, keep=keep)
        )
        return
    decay = DECAY
    seen, frontier = {seed}, [seed]
    for h in range(1, hops + 1):
        nxt = []
        for f in frontier:
            for n, typ in _unseen_neighbours(index, f, seen, quiet, keep):
                nxt.append(n)
                sc = seed_score * decay**h
                if n not in hits and sc > linked.get(n, (0.0, ""))[0]:
                    linked[n] = (sc, f"{f} ({typ})")
        frontier = nxt


def _heat_weights(
    index: Index,
    seed: str,
    hops: int,
    *,
    quiet: dict[str, float] | None,
    keep: Callable[[str], bool] | None,
) -> dict[str, tuple[float, str]]:
    """E1.2: {page: (weight, "<parent> (<edge type>)")} for the pages walks of 1..hops steps from
    `seed` reach: the sum over h of t^h / h! x the random walk's probability of reaching the page in
    h steps (each edge of a page 1 / degree). That is the heat kernel exp(-t (I - P)) over its
    seed-retention factor exp(-t). The degree counts every edge, whether or not its far end is
    dropped (`quiet`, `keep`). Exact for the two hops `recall` allows."""
    mass, total, via = {seed: 1.0}, {}, {}
    for h in range(1, hops + 1):
        nxt: dict[str, float] = {}
        for f, m in mass.items():
            edges = dict(links._neighbours(index, f))
            for n, typ in edges.items():
                if n != seed and _shown(index, n, quiet, keep):
                    nxt[n] = nxt.get(n, 0.0) + m / len(edges)
                    via.setdefault(n, f"{f} ({typ})")
        for n, m in nxt.items():
            total[n] = total.get(n, 0.0) + HEAT_T**h / math.factorial(h) * m
        mass = nxt
    return {n: (w, via[n]) for n, w in total.items()}


def _heat_into(
    linked: dict[str, _Reached],
    hits: dict[str, _Hit],
    seed_score: float,
    weights: dict[str, tuple[float, str]],
) -> None:
    """Add each page of `weights` to `linked` when the seed's score x its weight beats the one it
    has and it is not a hit."""
    for n, (w, via) in weights.items():
        if n not in hits and (sc := seed_score * w) > linked.get(n, (0.0, ""))[0]:
            linked[n] = (sc, via)


def _shown(index: Index, page_id: str, quiet, keep) -> bool:
    """Whether a walk may reach the page: the index has it, it is not quiet, `keep` accepts it."""
    return (
        page_id in index._notes
        and (quiet or {}).get(page_id) != 0
        and (keep is None or keep(page_id))
    )


def _unseen_neighbours(
    index: Index,
    page_id: str,
    seen: set[str],
    quiet: dict[str, float] | None,
    keep: Callable[[str], bool] | None,
) -> list[tuple[str, str]]:
    """The (page, edge type) pairs of `page_id`'s edges to pages not in `seen`, adding each to
    `seen`: not a page the index lacks, a quiet one or one `keep` refuses. One call per frontier
    page, not per edge: the test stays inline because a hub has hundreds of edges."""
    neighbours = links._neighbours
    found = []
    for n, typ in neighbours(index, page_id):
        if (
            n in seen
            or n not in index._notes
            or (quiet or {}).get(n) == 0
            or keep is not None
            and not keep(n)
        ):
            continue
        seen.add(n)
        found.append((n, typ))
    return found


def _entity_bridges(
    index: Index,
    kept: list[str],
    hits: dict[str, _Hit],
    hops: int,
    score: dict[str, float],
    *,
    quiet: dict[str, float] | None,
    keep: Callable[[str], bool] | None,
) -> dict[str, _Reached]:
    """Entity bridges: pages that share a rare name with a seed, each with its best score
    (the seed's x DECAY x ENTITY_W x the name's weight) and "<seed> (entity)"."""
    bridges: dict[str, _Reached] = {}
    if hops and kept:
        graph.ensure(index._store)
        for seed, got in _entities(index, kept).items():
            _bridge_from(index, seed, got, score, hits, bridges, quiet=quiet, keep=keep)
    return bridges


def _bridge_from(
    index: Index,
    seed: str,
    got: list[tuple[str, float]],
    score: dict[str, float],
    hits: dict[str, _Hit],
    bridges: dict[str, _Reached],
    *,
    quiet: dict[str, float] | None,
    keep: Callable[[str], bool] | None,
) -> None:
    """Add the pages `got` (page, name weight) that share a rare name with `seed` to `bridges`,
    unless they are hits, quiet, missing or refused by `keep`."""
    for n, p in got:
        if (
            n in hits
            or n not in index._notes
            or (quiet or {}).get(n) == 0
            or keep is not None
            and not keep(n)
        ):
            continue
        if (sc := score[seed] * DECAY * ENTITY_W * p) > bridges.get(n, (0.0, ""))[0]:
            bridges[n] = (sc, f"{seed} (entity)")


def _merge_reserved(linked: dict[str, _Reached], bridges: dict[str, _Reached]) -> None:
    """With ENTITY_SLOTS "reserved", a bridge replaces a worse link to the same page."""
    for i, v in bridges.items():
        if v[0] > linked.get(i, (0.0, ""))[0]:
            linked[i] = v


def _fill_linked_slots(
    hits: dict[str, _Hit],
    linked: dict[str, _Reached],
    score: dict[str, float],
    n_linked: int,
    match_of: Callable[[str], str],
) -> None:
    """The best `n_linked` linked pages take the slots reserved for them; a linked page that is
    also a scored hit keeps its own score and match."""
    for i, (sc, via) in sorted(linked.items(), key=lambda kv: (-kv[1][0], kv[0]))[:n_linked]:
        hits[i] = (score[i], match_of(i), None) if score.get(i, 0.0) > sc else (sc, "linked", via)


def _fill_bridge_slots(
    hits: dict[str, _Hit],
    spare: list[str],
    bridges: dict[str, _Reached],
    score: dict[str, float],
    limit: int,
    match_of: Callable[[str], str],
) -> None:
    """A bridge takes a free slot only above the spare page it would displace."""
    pool = [(score[i], i, (score[i], match_of(i), None)) for i in spare] + [
        (sc, i, (sc, "linked", via)) for i, (sc, via) in bridges.items() if score.get(i, 0.0) <= sc
    ]
    for _, i, v in sorted(pool, key=lambda t: (-t[0], t[1])):
        if len(hits) >= limit:
            break
        hits.setdefault(i, v)


def _fill_spare(
    hits: dict[str, _Hit],
    spare: list[str],
    score: dict[str, float],
    limit: int,
    match_of: Callable[[str], str],
) -> None:
    """The spare pages fill what is left of the `limit` slots."""
    for i in spare:
        if len(hits) >= limit:
            break
        hits.setdefault(i, (score[i], match_of(i), None))


def _hit_rows(index: Index, hits: dict[str, _Hit], start_of: Callable[[str], int]) -> list[dict]:
    """The rows `recall` returns, best first, ties by id. `at` is where the page's best chunk
    starts, left out for chunk 0."""
    out = []
    for i, (sc, how, via) in sorted(hits.items(), key=lambda kv: (-kv[1][0], kv[0])):
        n = index._notes[i]
        summary = n["fields"].get("summary")
        out.append(
            {
                "id": i,
                "kind": n["kind"],
                "title": n["title"],
                "summary": _one_line(str(summary)) if summary else "",
                "score": round(sc, 3),
                "match": how,
                **({"via": via} if via else {}),
                **({"at": a} if (a := start_of(i)) else {}),
            }
        )
    return out
