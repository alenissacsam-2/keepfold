"""Score pages for a query: cosine, keyword and phonetic arms, page weights, graph links.

`recall` is the public entry; `search` wraps it with the downloaded model. `_rank` fuses the
arms, applies `page_weights`, then fills the result slots through the graph."""

from __future__ import annotations

import heapq
import itertools
import math
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import partial
from operator import itemgetter
from typing import NamedTuple

from keepfold import alias_table, ann, cachedir, graph, seams
from keepfold._lazynp import lazy_np
from keepfold.index import Index, fts_excluded
from keepfold.index.scaled_hits import ScaledHits

from . import (
    embedder,
    fusion_table,
    hit_slots,
    keyword_arm,
    page_weights,
    presets,
    vector_cache,
    vector_fill,
)

np = lazy_np(globals())  # numpy loads on first use

__all__ = [
    "MAX_LIMIT",
    "recall",
    "RANK_K",
    "_PRE_KEEP",
    "_PRUNE",
    "RARE_ARM",
    "PAIR_ARM",
    "PAIR_TOP",
    "PAIR_LIFT",
    "_top_ids",
    "_own_pages",
    "_rank",
    "search",
    "prefetch_queries",
]

MAX_LIMIT = 20


def recall(
    index: Index,
    query: str,
    embed=None,
    limit: int = 8,
    hops: int = 1,
    fuse: str = "weighted",
    chats: bool = False,
    quiet: dict[str, float] | None = None,
    explain: dict | None = None,
    save: bool = True,
    near: bool = False,
    keep=None,
    typed: str | None = None,
) -> list[dict]:
    """Hybrid hits (the model's `fusion()`: w_cos x cosine + w_kw x BM25 + W_PHON x w_kw x
    phonetic BM25 (`_phonetic`); keyword only when `embed` is None or the cosine does not
    count for the query (`cosine_counts`); a cosine under the model's floor (with `near`, its
    `low` once some page reaches the floor: keepfold_recall's ranked list, never a pool a date
    filter or sort reads as a set of matches) counts as 0,
    and such a page is a hit only through a keyword match of at least MIN_KW_COVER of the
    query's terms, or phonetic terms; a page with no vector yet, which `fill_later` has not
    reached, ranks as keyword search ranks it), plus graph
    neighbours of the seeds within `hops` (score x0.5 per hop, `via` names the edge). Up to a
    quarter of the `limit` slots go to linked pages. With `near` and `chats`, a question with a
    hit fills its free slots with the best other pages, scored without the floors and listed
    after every hit (match "near"). Returns
    [{id, kind, title, summary, score, match: similar|keyword|linked|near, via?, at?}], best first;
    `at` is the start of the page's best chunk in its filled body (absent for chunk 0).
    A query that names a page by shorthand ("dp", a title's initials, an alias) is ranked with that
    page's title added (`alias_table.expanded`).
    Imported chat pages (`is_chat`) score x the fusion's `chat` after the floors, unless `chats`;
    `quiet` ({id: weight}, harvest.quiet) overrides that weight, and weight 0 drops the page,
    from the graph neighbours too, even with `chats`. A STALE page or an older version of an
    imported file (`older_versions`) scores x STALE_WEIGHT and a
    recent journal or chat page up to x(1 + RECENT_BOOST), or any recent dated page up to
    x(1 + CURRENT_BOOST) for an `is_current` query (`_factors`).
    `explain` (a dict) is filled with the score parts for `explained`. With `save` False (the
    app's dry run) the vector cache is read, never written (`vectors`). With `keep` (page id ->
    bool) only pages it accepts are scored or linked in, so a filter picks from every match,
    not from the top `limit` overall. `typed`: the text the user typed when `query` is a part of it
    (a parsed topic); which key marks its Latin words may meet (`keyword_arm._marks`: Roman Urdu,
    Finglish, Arabizi) is decided from `typed`, else from `query`."""
    limit = max(1, min(MAX_LIMIT, int(limit)))
    hops = max(0, min(2, int(hops)))
    typed = query if typed is None else typed  # the marks read what was typed, not the titles added
    plain, query = query, alias_table.expanded(index, query)
    return _rank(
        index,
        query,
        embed,
        limit,
        hops,
        fuse,
        chats,
        quiet,
        explain,
        save,
        near,
        keep,
        typed,
        plain,
    )


RANK_K = 4  # `_rank` scores this many x limit pages by cosine first, and doubles on a doubt
_PRE_KEEP = True  # a query whose cosine counts drops the pages `keep` refuses before the loops
_PRUNE = True  # the keyword-only `_rank` weighs hits best raw score first and stops once none can
# E-RARE (docs/benchmarks/prereg/E-RARE.md): "off"; "B": the top pages of a rare query term pass the
# cosine floor's cover rule (`keyword_arm.rare_pages`); "C": B and the best of them takes a place in
# the top `limit` (`_reserve_rare`). Only a query whose cosine counts is touched.
RARE_ARM = "off"
# E-S18 (docs/benchmarks/prereg/E-S18.md): the two facts of a multi-hop question each hold only
# some of its terms, so under the cosine floor neither passes the cover rule. "off" (today); "top":
# of the PAIR_TOP best keyword pages, two that jointly hold MIN_KW_COVER of the terms both pass the
# rule; "entity" (the default since E-S18): the same, the partner a page that shares a rare name
# with it
# (`hit_slots._entities`). With PAIR_LIFT such a page's cosine counts as the floor, so it ranks with
# the pages that reach it. Only a query whose cosine counts is touched.
PAIR_ARM = "entity"
PAIR_TOP = 4
PAIR_LIFT = False


def _top_ids(best: np.ndarray, ids: list, k: int) -> set[str]:
    """The k pages of the best cosines, ties by id (what heapq.nsmallest over the dict of
    {id: cosine} with key (-cosine, id) gives, without building the dict)."""
    n = len(best)
    if k >= n:
        return set(ids)
    t = np.partition(best, n - k)[n - k]
    above = np.flatnonzero(best > t).tolist()
    tied = sorted(ids[r] for r in np.flatnonzero(best == t).tolist())[: k - len(above)]
    return {ids[r] for r in above} | set(tied)


def _own_pages(index: Index, query: str) -> set[str]:
    """implicit.own_pages over the vault, for a first-person query: a note about someone else
    ("Arjun lives near Hinjewadi now") never outranks the user's own claim that answers it."""
    from keepfold import implicit

    private = index._private  # own `private: true`, a private parent, what this view withholds
    return {
        i for i in implicit.own_pages(index.vault, query) if i in index._notes and i not in private
    }


class _CosineArm(NamedTuple):
    """The cosine side of one query: its vector, the stored chunk rows, each page's best chunk."""

    query_vec: np.ndarray
    ids: list[str]  # the stack's page list, rows grouped by page
    chunk_matrix: np.ndarray
    best_cos: np.ndarray  # per page, the cosine of its best chunk
    best_start: np.ndarray  # per page, where that chunk starts
    page_pos: dict[str, int]  # page id -> its place in the two arrays above (read only)

    def cosine_of(self, page_id: str) -> float:
        """A page's cosine, 0 for one with no vector."""
        return float(self.best_cos[self.page_pos[page_id]]) if page_id in self.page_pos else 0.0

    def start_of(self, page_id: str) -> int:
        """Where a page's best chunk starts, 0 for one with no vector."""
        return int(self.best_start[self.page_pos[page_id]]) if page_id in self.page_pos else 0


# A query scored by keywords alone: no page has a cosine, so only `page_pos` is ever read.
_NO_ARM = _CosineArm(None, [], None, None, None, {})


class _Arms(NamedTuple):
    """The three scores of the candidate pages after the floors, each page id -> score."""

    cosine: dict[str, float]
    keyword: Mapping[str, float]
    phonetic: dict[str, float]


@dataclass(frozen=True)
class _Scoring:
    """What ranking one query reads. Worked out once; the candidate set may widen, this does not."""

    index: Index
    embed: object
    limit: int
    fuse: str
    chats: bool
    quiet: dict[str, float] | None
    keep: Callable[[str], bool] | None
    floor: float  # a cosine under it counts as 0
    w_cos: float
    w_kw: float
    w_ph: float
    use_cos: bool
    arm: _CosineArm
    keyword_raw: Mapping[str, float]  # BM25 scaled to the best hit, before the floors
    phonetic_raw: dict[str, float]
    cover: dict[str, float]  # page -> share of the query's terms it matches
    phonetic_cover: dict[str, float]
    unread: set[str]  # keyword hits the background fill has not embedded yet
    own_ids: set[str]  # the user's own pages that answer a first-person query
    asks_current: bool
    older_ids: frozenset[str]
    shown: frozenset[str]
    weight_of: Callable[[str], float]
    final_score: Callable[[str, float], float]
    needs_all_cosines: bool  # `explain` and "rrf" read every page's cosine
    can_prune: bool
    rare_pins: dict[str, float] = field(default_factory=dict)  # E-RARE: pinned page -> score
    pair_pins: frozenset[str] = frozenset()  # E-S18: pages that pass the cover rule as a pair
    rare_reserve: bool = False  # E-RARE arm C: the best pinned page keeps a place in the top


class _Scored(NamedTuple):
    """The result of scoring the candidates."""

    score: dict[str, float]  # page id -> final score; the hit slots add to it
    unweighted: Mapping[str, float]  # prune path only: every hit's score before the page weight
    fused: Mapping[str, float]  # the arms' sum after the floors (not the prune path)
    cosine_raw: dict[str, float]  # the candidate set's cosines (every page's with `explain`)
    arms: _Arms


def _rank(
    index: Index,
    query: str,
    embed,
    limit: int,
    hops: int,
    fuse: str,
    chats: bool = False,
    quiet: dict[str, float] | None = None,
    explain: dict | None = None,
    save: bool = True,
    near: bool = False,
    keep=None,
    typed: str | None = None,
    plain: str | None = None,
) -> list[dict]:
    """Score the pages for `query`, give the graph its slots, and return the hit rows.
    `recall` documents the arguments; `plain` is the query before the alias titles were added."""
    if not seams.allowed(index.vault.root, "read"):
        return []
    keep = _excluding_minus_words(index, query, keep)
    scoring = _start_scoring(
        index,
        query,
        embed,
        limit=limit,
        fuse=fuse,
        chats=chats,
        quiet=quiet,
        explain=explain,
        save=save,
        near=near,
        keep=keep,
        marks=keyword_arm._marks(query if typed is None else typed),
        plain=plain,
    )
    scored = _score_candidates(scoring)
    score = scored.score
    if scoring.rare_reserve:
        _reserve_rare(scoring.rare_pins, score, limit)
    if explain is not None:
        _fill_explain(explain, scoring, scored)
    match_of = partial(_match_kind, scoring, scored.arms)
    kept, spare, n_linked = hit_slots._split_slots(score, limit, hops)
    hits = {i: (score[i], match_of(i), None) for i in kept}
    linked = hit_slots._graph_walk(index, kept, hits, hops, score, quiet=quiet, keep=keep)
    bridges = hit_slots._entity_bridges(index, kept, hits, hops, score, quiet=quiet, keep=keep)
    if explain is not None:
        explain["entity"] = {i: (sc, via.split(" ")[0]) for i, (sc, via) in bridges.items()}
    if scoring.can_prune:
        _backfill_pruned(scoring, scored, linked, bridges)
    compete = hit_slots.ENTITY_SLOTS == "compete"
    if not compete:
        hit_slots._merge_reserved(linked, bridges)
    if scoring.use_cos:
        _backfill_cosines(scoring, scored, linked, bridges)
    hit_slots._fill_linked_slots(hits, linked, score, n_linked, match_of)
    if compete:
        hit_slots._fill_bridge_slots(hits, spare, bridges, score, limit, match_of)
    hit_slots._fill_spare(hits, spare, score, limit, match_of)
    if near:
        _add_near_misses(scoring, scored, hits)
    return hit_slots._hit_rows(index, hits, scoring.arm.start_of)


# ---- setting up one query's scoring --------------------------------------------------------


def _excluding_minus_words(index: Index, query: str, keep):
    """`keep`, also refusing every page that holds a `-word` of the query: such a page is gone
    from the graph pages too."""
    if not (match := fts_excluded(query)):
        return keep
    gone = set(index.fts_ids(match))
    return lambda i, k=keep: i not in gone and (k is None or k(i))


def _start_scoring(
    index: Index,
    query: str,
    embed,
    *,
    limit: int,
    fuse: str,
    chats: bool,
    quiet: dict[str, float] | None,
    explain: dict | None,
    save: bool,
    near: bool,
    keep,
    marks: str,
    plain: str | None = None,
) -> _Scoring:
    """Read everything the scoring of `query` needs: the arms, the cosines, the weights."""
    model_fusion = fusion_table.fusion(embed)
    keyword_raw = keyword_arm._keyword(index, query)
    phonetic_raw = keyword_arm._phonetic(index, query, marks)
    use_cos = (
        embed is not None
        and bool((query or "").strip())
        and fusion_table.cosine_counts(query, embed)
    )
    whole = explain is not None or (near and chats)  # these read the arms' every hit
    keyword_raw, phonetic_raw = _kept_arms(keyword_raw, phonetic_raw, keep, use_cos and not whole)
    arm, floor, unread = _NO_ARM, model_fusion.floor, set()
    cover: dict[str, float] = {}
    phonetic_cover: dict[str, float] = {}
    if use_cos:
        arm = _cosine_arm(index, query, embed, save)
        unread = _unread_ids(keyword_raw, phonetic_raw, arm)
        floor = _floor_for(model_fusion, arm, near)
        cover, phonetic_cover = _covers(index, query, keyword_raw, phonetic_raw, marks, plain=plain)
    w_cos, w_kw = (model_fusion.w_cos, model_fusion.w_kw) if use_cos else (0.0, 1.0)
    asks_current, older_ids = page_weights.is_current(query), page_weights.older_versions(index)
    weight_of = _make_weigher(index, chats, quiet, asks_current, older_ids)
    shown = index.memo("shown_ids", lambda: frozenset(index._notes))  # one membership test per page
    final_score = _make_final_score(shown, keep, weight_of)

    def usable(i: str) -> bool:  # a page the filters drop would only take a pin slot
        return final_score(i, 1.0) > 0

    rare, pair = (
        _pins(index, plain or query, keyword_raw, marks, usable) if use_cos else ({}, frozenset())
    )
    return _Scoring(
        index=index,
        embed=embed,
        limit=limit,
        fuse=fuse,
        chats=chats,
        quiet=quiet,
        keep=keep,
        floor=floor,
        w_cos=w_cos,
        w_kw=w_kw,
        w_ph=fusion_table.W_PHON * w_kw,
        use_cos=use_cos,
        arm=arm,
        keyword_raw=keyword_raw,
        phonetic_raw=phonetic_raw,
        cover=cover,
        phonetic_cover=phonetic_cover,
        unread=unread,
        own_ids=_own_pages(index, query),  # the user's own line that answers the question leads
        asks_current=asks_current,
        older_ids=older_ids,
        shown=shown,
        weight_of=weight_of,
        final_score=final_score,
        needs_all_cosines=explain is not None or fuse == "rrf",
        can_prune=_PRUNE and not use_cos and explain is None and fuse != "rrf",
        rare_pins=rare,
        pair_pins=pair,
        rare_reserve=RARE_ARM == "C",
    )


def _kept_arms(keyword_raw, phonetic_raw, keep, wanted: bool):
    """The two arms without the pages `keep` refuses (same order, same scores; new dicts, the
    keyword arm's is shared by the next search of the same terms). A refused page scores 0 in every
    pass below, so it goes before the per-hit loops (covers, unread, pins, floors, fuse, weights),
    not after. Only for a cosine query (`wanted`): `explain` lists every hit and `near` fills from
    the best hits of each arm, refused pages in the pool, so they keep the whole arms."""
    if not (_PRE_KEEP and wanted and keep is not None):
        return keyword_raw, phonetic_raw
    return (
        {i: v for i, v in keyword_raw.items() if keep(i)},
        {i: v for i, v in phonetic_raw.items() if keep(i)},
    )


def _pins(index: Index, query: str, keyword_raw: Mapping[str, float], marks: str, usable):
    """(E-RARE pinned page -> score, E-S18 pair pages) for a query whose cosine counts: the pages
    the cosine floor's cover rule lets by without covering the query. `usable(id)` is False for a
    page the filters (since, until, source, -word, quiet) drop, which would only take a pin slot."""
    rare = (
        keyword_arm.rare_pages(index, query, marks, fusion_table.W_PHON, usable)
        if RARE_ARM in ("B", "C")
        else {}
    )
    pair = _pair_pins(index, query, keyword_raw, usable) if PAIR_ARM != "off" else frozenset()
    return rare, pair


def _pair_pins(
    index: Index, query: str, keyword_raw: Mapping[str, float], usable
) -> frozenset[str]:
    """E-S18: the best PAIR_TOP keyword pages (of those `usable`) that pass the cover rule with a
    partner."""
    top = (i for i, _ in _best_first(keyword_raw) if usable(i))
    best = list(itertools.islice(top, PAIR_TOP))
    partners = None
    if PAIR_ARM == "entity" and best and graph.ready(index):  # keys not filled yet: as "top"
        # one seed at a time: `_entities` never returns another seed of the same call
        partners = {s: [p for p, _ in hit_slots._entities(index, [s])[s]] for s in best}
    pages = keyword_arm.pair_pages(index, query, best, fusion_table.MIN_KW_COVER, partners)
    return frozenset(pages)


def _cosine_arm(index: Index, query: str, embed, save: bool) -> _CosineArm:
    """Embed the query and take each page's best chunk from the stored vectors."""
    query_vec = vector_cache._unit(vector_fill.query_vector(embed, presets.QUERY_PREFIX + query))
    ids, page, start, chunk_matrix = vector_fill.search_vectors(
        index, embed, len(query_vec), save=save
    )
    best_cos, best_start = vector_fill.best_chunks(page, start, chunk_matrix @ query_vec, len(ids))
    return _CosineArm(query_vec, ids, chunk_matrix, best_cos, best_start, vector_cache._row_of(ids))


def _unread_ids(
    keyword_raw: Mapping[str, float], phonetic_raw: dict[str, float], arm: _CosineArm
) -> set[str]:
    """The keyword and phonetic hits with no vector yet.

    A page with no vector yet (an import's first hour: `fill_later` embeds newest first) has
    no cosine, which is not a low one: it ranks as keyword search ranks it, with no cover
    floor and the keyword-only weights. Before, it needed half the query's terms and then
    0.3 of its keyword score had to beat every embedded page's 0.7 x cosine. bench_search
    --fill (5 Dec), nDCG@10 over all 179
    questions at 75% / 50% / 25% filled: bge-small .725/.672/.635 -> .798/.790/.789,
    gemma2 .726/.656/.597 -> .862/.840/.819, words alone .781; fully filled, unchanged.
    Dropping the meaning arm under 95% filled (memhtml's rule) gave .781/.786 throughout."""
    return {i for i in keyword_raw.keys() | phonetic_raw.keys() if i not in arm.page_pos}


def _floor_for(model_fusion: fusion_table.Fusion, arm: _CosineArm, near: bool) -> float:
    """The cosine floor: the model's `low` for a `near` query once some page reaches the floor
    (a floor set under `low` by tests or the bench wins), else the model's floor."""
    floor = model_fusion.floor
    best = arm.best_cos
    if model_fusion.low is not None and near and (float(best.max()) if len(best) else 0.0) >= floor:
        return min(model_fusion.low, floor)
    return floor


def _covers(
    index: Index,
    query: str,
    keyword_raw: Mapping[str, float],
    phonetic_raw: dict[str, float],
    marks: str,
    *,
    plain: str | None = None,
) -> tuple[dict[str, float], dict[str, float]]:
    """The share of the query's terms each page matches, by keyword and by sound (each only
    when its arm found a page). With `plain` (the query before `alias_table.expanded` added
    titles) a page keeps the better of its two shares, so the added titles, which lengthen the
    query, never push a page the plain query matched under MIN_KW_COVER."""

    def share(q: str) -> tuple[dict[str, float], dict[str, float]]:
        kw = keyword_arm._cover(index, q) if keyword_raw else {}
        ph = keyword_arm._cover(index, q, phon=True, marks=marks) if phonetic_raw else {}
        return kw, ph

    cover, phonetic_cover = share(query)
    if plain and plain != query:
        for mine, theirs in zip((cover, phonetic_cover), share(plain), strict=True):
            for i, v in theirs.items():
                mine[i] = max(v, mine.get(i, 0.0))
    return cover, phonetic_cover


def _make_weigher(
    index: Index,
    chats: bool,
    quiet: dict[str, float] | None,
    asks_current: bool,
    older_ids: frozenset[str],
) -> Callable[[str], float]:
    """`weight_of(page_id)`, a page's score weight, remembered for the call: 1.0 for a page
    with no page-borne factor, else the product of its `page_weights._factors`; 0 drops it."""
    weights: dict[str, float] = {}
    plain = index.memo("weigh_plain", dict)  # id -> no page-borne factor (per generation)
    plain_of, weight_of_page = page_weights._plain, page_weights._weight

    def weight_of(page_id: str) -> float:
        if page_id not in weights:
            weights[page_id] = (
                1.0
                if not asks_current
                and page_id not in older_ids
                and (quiet or {}).get(page_id) is None
                and plain_of(index, page_id, plain)
                else weight_of_page(index, page_id, chats, quiet, asks_current, older_ids)
            )
        return weights[page_id]

    return weight_of


def _make_final_score(
    shown: frozenset[str], keep, weight_of: Callable[[str], float]
) -> Callable[[str, float], float]:
    """`final_score(page_id, score)`: the full pass's score of a page, 0.0 when it drops."""

    def final_score(page_id: str, sc: float) -> float:
        return (
            sc * w
            if page_id in shown and (keep is None or keep(page_id)) and (w := weight_of(page_id))
            else 0.0
        )

    return final_score


# ---- scoring the candidate pages -----------------------------------------------------------


def _score_candidates(scoring: _Scoring) -> _Scored:
    """Score the candidate pages. With a cosine arm only the best `RANK_K` x `limit` pages by
    cosine (and every keyword, phonetic and own-line hit) are scored; the set doubles until the
    result is exact: no page outside it could still rank."""
    arms = _Arms({}, scoring.keyword_raw, scoring.phonetic_raw)
    cosine_raw: dict[str, float] = {}
    unweighted: Mapping[str, float] = {}
    fused: Mapping[str, float] = {}  # stays empty on the prune path, which `explain` never takes
    candidate_count = RANK_K * scoring.limit
    while True:
        outside_max = None  # a page outside the candidate set scores at most this (None: none does)
        if scoring.use_cos:
            cosine_raw, outside_max = _candidate_cosines(scoring, candidate_count)
            arms = _floored_arms(scoring, cosine_raw)
        if scoring.can_prune:
            unweighted, score = _pruned_scores(scoring, arms)
        else:
            fused = _fused_scores(scoring, arms)
            # after the floors, so a chat page that is the only match still shows
            score = _weighted(fused, scoring.keep, scoring.weight_of)
        top_score = max(score.values(), default=0.0)
        if outside_max is not None and top_score <= outside_max:  # `top_score` is the whole vault's
            candidate_count *= 2
            continue
        if scoring.own_ids:
            score = _boost_own(score, scoring.own_ids, top_score, scoring.keep, scoring.weight_of)
        # exact only if `limit` candidates beat every page outside the set
        if outside_max is not None and sum(x > outside_max for x in score.values()) < scoring.limit:
            candidate_count *= 2
            continue
        return _Scored(score, unweighted, fused, cosine_raw, arms)


def _candidate_cosines(
    scoring: _Scoring, candidate_count: int
) -> tuple[dict[str, float], float | None]:
    """(the candidate pages' cosines, the most a page outside them can score or None when no
    page is outside). Scores only the top candidates by cosine when the rest cannot reach the
    top."""
    arm = scoring.arm
    n = len(arm.best_cos)
    outside_max = None
    if scoring.needs_all_cosines or candidate_count >= n:
        rows = np.arange(n)
    else:
        db = cachedir.at(
            scoring.index.vault.root,
            presets.store_rel(presets.CACHE, presets.model_of(scoring.embed, len(arm.query_vec))),
        )
        rows, kth_cos = ann.top_rows(
            arm.best_cos,
            candidate_count,
            np.fromiter(
                (
                    arm.page_pos[i]
                    for i in scoring.keyword_raw.keys()
                    | scoring.phonetic_raw.keys()
                    | scoring.own_ids
                    if i in arm.page_pos
                ),
                np.intp,
            ),
            ann.choose(len(arm.chunk_matrix), ann.base(db), ann.stamp_of(arm.chunk_matrix)),
            arm.query_vec,
            arm.page_pos,
        )
        if kth_cos >= scoring.floor:  # under it a page outside scores nothing
            outside_max = max(
                0.0,
                scoring.w_cos
                * float(kth_cos)
                * page_weights._w_max(scoring.quiet, scoring.asks_current)
                * (1 + 1e-9),
            )
    cosine_raw = dict(
        zip((arm.ids[r] for r in rows.tolist()), arm.best_cos[rows].tolist(), strict=True)
    )
    return cosine_raw, outside_max


def _floored_arms(scoring: _Scoring, cosine_raw: dict[str, float]) -> _Arms:
    """The three arms of the candidates after the floors: a cosine under the floor counts as 0,
    and a page under it is a keyword or phonetic hit only through a match of at least
    MIN_KW_COVER of the query's terms (or if its vector is not stored yet)."""
    min_cover = fusion_table.MIN_KW_COVER
    unread, cover, phonetic_cover = scoring.unread, scoring.cover, scoring.phonetic_cover
    # under the floor a page is only a hit through a keyword match of most query terms,
    # so one shared common word ("best") is no hit, while an exact id or title still is
    pins = scoring.rare_pins  # E-RARE: a rare term's pages need no cover (empty unless RARE_ARM)
    pair = scoring.pair_pins  # E-S18: a pair of pages that jointly cover the query (idem PAIR_ARM)
    cosine_kept = {i: c for i, c in cosine_raw.items() if c >= scoring.floor}
    keyword_kept = {
        i: v
        for i, v in scoring.keyword_raw.items()
        if i in cosine_kept
        or i in unread
        or i in pins
        or i in pair
        or cover.get(i, 0.0) >= min_cover
    }
    if PAIR_LIFT:
        for i in pair & keyword_kept.keys():
            cosine_kept[i] = max(cosine_kept.get(i, 0.0), scoring.floor)
    phonetic_kept = {
        i: v
        for i, v in scoring.phonetic_raw.items()
        if i in cosine_kept or i in unread or i in pins or phonetic_cover.get(i, 0.0) >= min_cover
    }
    return _Arms(cosine_kept, keyword_kept, phonetic_kept)


def _reserve_rare(pins: dict[str, float], score: dict[str, float], limit: int) -> None:
    """E-RARE arm C: the best pinned page that scored (`pins` is best first) but is not among the
    best `limit` takes the last of those places, in `score`: its score goes between the `limit`-1th
    and the `limit`th page's, and the `limit`th page drops out."""
    if not (best := next((i for i in pins if score.get(i, 0.0) > 0), None)):
        return
    ranked = heapq.nsmallest(
        limit, (i for i in score if score[i] > 0), key=lambda i: (-score[i], i)
    )
    if best in ranked or len(ranked) < limit:
        return
    low, high = score[ranked[-1]], score[ranked[-2]] if limit > 1 else score[ranked[-1]]
    score[best] = low + (high - low) / 2 if high > low else math.nextafter(low, math.inf)


def _unweighted_scores(scoring: _Scoring, arms: _Arms) -> Mapping[str, float]:
    """Each keyword or phonetic hit's weighted sum of the arms, before the page weights."""
    cosine_kept, keyword_kept, phonetic_kept = arms
    w_cos, w_kw, w_ph = scoring.w_cos, scoring.w_kw, scoring.w_ph
    if not (cosine_kept or phonetic_kept):  # the common case: no union, no zero terms
        if isinstance(keyword_kept, ScaledHits) and w_kw == 1.0:
            return keyword_kept  # 1.0 x v is v: the hits stay unread arrays until the walk asks
        return {i: w_kw * v for i, v in keyword_kept.items()}
    return {
        i: w_cos * cosine_kept.get(i, 0.0)
        + w_kw * keyword_kept.get(i, 0.0)
        + w_ph * phonetic_kept.get(i, 0.0)
        for i in keyword_kept.keys() | phonetic_kept.keys()
    }


def _best_first(unweighted: Mapping[str, float]) -> Iterator[tuple[str, float]]:
    """(id, unweighted score) best first, ties in the mapping's order; a `ScaledHits` is read
    lazily."""
    if isinstance(unweighted, ScaledHits):
        return unweighted.best_first()
    return iter(sorted(unweighted.items(), key=itemgetter(1), reverse=True))


def _keep_best(heap: list[float], size: int, sc: float) -> None:
    """`heap` (a min-heap) holds the `size` best scores seen."""
    if len(heap) < size:
        heapq.heappush(heap, sc)
    elif sc > heap[0]:
        heapq.heapreplace(heap, sc)


def _pruned_scores(scoring: _Scoring, arms: _Arms) -> tuple[Mapping[str, float], dict[str, float]]:
    """(every hit's unweighted score, the final scores) of a keyword-only query. A weight is at
    most `_w_max`, so past the k-th best score no later hit can enter: the hits are weighed best
    unweighted score first and the walk stops there."""
    final_score, own_ids = scoring.final_score, scoring.own_ids
    unweighted = _unweighted_scores(scoring, arms)
    heap_size = scoring.limit + len(own_ids)
    max_weight = page_weights._w_max(scoring.quiet, scoring.asks_current) * (1 + 1e-9)
    top_heap: list[float] = []
    score: dict[str, float] = {}
    # a page `keep` refuses scores 0 whatever its rank, so the walk passes it by (a typed prime
    # search keeps a few kinds of a broad match)
    keep = scoring.keep
    for i, u in _best_first(unweighted):
        if keep is not None and not keep(i):
            continue
        if len(top_heap) >= heap_size and u * max_weight < top_heap[0]:
            break
        if (sc := final_score(i, u)) > 0:
            score[i] = sc
            _keep_best(top_heap, heap_size, sc)
    for i in own_ids - score.keys():  # the boost below needs their score
        if (sc := final_score(i, unweighted.get(i, 0.0))) > 0:
            score[i] = sc
    return unweighted, score


def _fused_scores(scoring: _Scoring, arms: _Arms) -> dict[str, float]:
    """Each candidate's weighted sum of the arms (reciprocal rank fusion with `fuse="rrf"`, for
    evals only), before the page weights. A page with no vector yet scores as keyword search
    scores it."""
    cosine_kept, keyword_kept, phonetic_kept = arms
    w_cos, w_kw, w_ph = scoring.w_cos, scoring.w_kw, scoring.w_ph
    w_phon, unread, shown = fusion_table.W_PHON, scoring.unread, scoring.shown
    score = {
        i: keyword_kept.get(i, 0.0) + w_phon * phonetic_kept.get(i, 0.0)
        if i in unread
        else w_cos * cosine_kept.get(i, 0.0)
        + w_kw * keyword_kept.get(i, 0.0)
        + w_ph * phonetic_kept.get(i, 0.0)
        for i in set(cosine_kept) | set(keyword_kept) | set(phonetic_kept)
        if i in shown
    }
    if scoring.fuse == "rrf":
        score = _rrf_scores(score, arms)
    return score


def _rrf_scores(score: dict[str, float], arms: _Arms) -> dict[str, float]:
    """Reciprocal rank fusion of the three arms' lists over the pages in `score`."""
    rrf_k = fusion_table.RRF_K
    score = dict.fromkeys(score, 0.0)
    for d in arms:
        for r, i in enumerate(sorted(d, key=lambda i: (-d[i], i))):
            if i in score:
                score[i] += 1 / (rrf_k + r + 1)
    return score


def _weighted(fused: dict[str, float], keep, weight_of: Callable[[str], float]) -> dict[str, float]:
    """`fused` times each page's weight, without the pages `keep` refuses or the weight drops."""
    return {
        i: sc * w for i, sc in fused.items() if (keep is None or keep(i)) and (w := weight_of(i))
    }


def _boost_own(
    score: dict[str, float],
    own_ids: set[str],
    top_score: float,
    keep,
    weight_of: Callable[[str], float],
) -> dict[str, float]:
    """The user's own pages lead: each gets `top_score` more, and an own page that scored
    nothing gets `top_score` alone. A model that cannot read the page's script (bge-small,
    Devanagari) matched it by no word, but its own line still answers the question."""
    return {i: sc + top_score if i in own_ids else sc for i, sc in score.items()} | {
        i: top_score or 1.0
        for i in own_ids
        if i not in score and (keep is None or keep(i)) and weight_of(i)
    }


# ---- after the slots are chosen ------------------------------------------------------------


def _fill_explain(explain: dict, scoring: _Scoring, scored: _Scored) -> None:
    """Hand the score parts to the caller's `explain` dict (`explained` reads it)."""
    arm = scoring.arm
    at = dict(zip(arm.ids, arm.best_start.tolist(), strict=True)) if scoring.use_cos else {}
    explain.update(
        cos=scored.cosine_raw,
        kw=scoring.keyword_raw,
        ph=scoring.phonetic_raw,
        cover=scoring.cover,
        ph_cover=scoring.phonetic_cover,
        at=at,
        fused=scored.fused,
        score=scored.score,
        chats=scoring.chats,
        quiet=scoring.quiet,
        current=scoring.asks_current,
        w=(scoring.w_cos, scoring.w_kw),
        w_ph=scoring.w_ph,
        older=scoring.older_ids,
        floor=scoring.floor,
    )


def _match_kind(scoring: _Scoring, arms: _Arms, page_id: str) -> str:
    """ "keyword" when the keyword and phonetic arms outweigh the cosine for this page, else
    "similar"."""
    w_cos, w_kw, w_ph = scoring.w_cos, scoring.w_kw, scoring.w_ph
    cosine_kept, keyword_kept, phonetic_kept = arms
    return (
        "keyword"
        if w_kw * keyword_kept.get(page_id, 0.0) + w_ph * phonetic_kept.get(page_id, 0.0)
        > w_cos * cosine_kept.get(page_id, 0.0)
        else "similar"
    )


def _backfill_pruned(
    scoring: _Scoring,
    scored: _Scored,
    linked: dict[str, tuple[float, str]],
    bridges: dict[str, tuple[float, str]],
) -> None:
    """A linked page the pruned walk dropped: scored as the full pass would."""
    score, unweighted = scored.score, scored.unweighted
    for i in (linked.keys() | bridges.keys()) - score.keys():
        if i in unweighted and (sc := scoring.final_score(i, unweighted[i])) > 0:
            score[i] = sc


def _backfill_cosines(
    scoring: _Scoring,
    scored: _Scored,
    linked: dict[str, tuple[float, str]],
    bridges: dict[str, tuple[float, str]],
) -> None:
    """A linked page outside the candidate set: scored as the full pass would, and its cosine
    added to the kept ones (`match` reads them later)."""
    arm, score = scoring.arm, scored.score
    for i in (linked.keys() | bridges.keys()) - scored.cosine_raw.keys():
        if (
            (r := arm.page_pos.get(i)) is not None
            and (c := float(arm.best_cos[r])) >= scoring.floor
            and (w := scoring.weight_of(i))
        ):
            scored.arms.cosine[i] = c
            score[i] = scoring.w_cos * c * w


def _add_near_misses(scoring: _Scoring, scored: _Scored, hits: dict[str, hit_slots._Hit]) -> None:
    """With `near` and `chats`, a question that has a hit fills its free slots with the best
    other pages, scored without the floors and listed after every hit (match "near"). Over
    chats the answer sits in a long dialog chunk that scores under the floor, so a list would
    otherwise stop at a hit or two; a question with no hit still gets none.
    shortcut: the candidates are each arm's 4 x limit best (a full pass that sums the arms per
    page cost ~20 ms on 5,000 pages); sum over every page if one ever belongs."""
    limit = scoring.limit
    if not (scoring.chats and scoring.use_cos and hits and len(hits) < limit):
        return
    arm, index, keep = scoring.arm, scoring.index, scoring.keep
    keyword_raw, phonetic_raw = scoring.keyword_raw, scoring.phonetic_raw
    w_cos, w_kw, w_ph = scoring.w_cos, scoring.w_kw, scoring.w_ph
    k = 4 * limit + len(hits)
    pool = _top_ids(arm.best_cos, arm.ids, k) | {
        i
        for d in (keyword_raw, phonetic_raw)
        for i in heapq.nsmallest(k, d, key=lambda i: (-d[i], i))
    }  # ties: by id
    rest = {
        i: sc
        for i in pool
        if i not in hits
        and i in index._notes
        and (keep is None or keep(i))
        and (
            sc := (
                w_cos * arm.cosine_of(i)
                + w_kw * keyword_raw.get(i, 0.0)
                + w_ph * phonetic_raw.get(i, 0.0)
            )
            * scoring.weight_of(i)
        )
        > 0
    }
    last, top = min(v[0] for v in hits.values()), max(rest.values(), default=1.0)
    for i in sorted(rest, key=lambda i: (-rest[i], i))[: limit - len(hits)]:
        hits[i] = (last * hit_slots.DECAY * rest[i] / top, "near", None)


def prefetch_queries(index: Index, embed, queries, bare=()) -> None:
    """Embed in one batch the query vectors `recall` of each of `queries` will ask for (the text
    after `alias_table.expanded`, with the query prefix; none for one whose cosine does not count)
    and the `bare` texts the topic hub embeds, so the calls that follow read them from
    `query_vector`'s LRU. A prime's prompt, keyphrase and hub text: one run of the model."""
    if embed is None or not seams.allowed(index.vault.root, "read"):
        return
    texts = []
    for q in queries:
        q = alias_table.expanded(index, q)
        if q.strip() and fusion_table.cosine_counts(q, embed):
            texts.append(presets.QUERY_PREFIX + q)
    vector_fill.query_vectors(embed, [*texts, *bare])


def search(
    index: Index,
    query: str,
    limit: int = 8,
    hops: int = 1,
    chats: bool = False,
    quiet: dict[str, float] | None = None,
    explain: dict | None = None,
    save: bool = True,
    near: bool = False,
    keep=None,
    typed: str | None = None,
) -> tuple[list[dict], str]:
    """`recall` with the downloaded model; without the embedder, keyword + graph and the
    NOT_SET_UP notice (never a download)."""
    embed = embedder.embedder_at(index.vault.root)
    return recall(
        index,
        query,
        embed,
        limit,
        hops,
        chats=chats,
        quiet=quiet,
        explain=explain,
        save=save,
        near=near,
        keep=keep,
        typed=typed,
    ), "" if embed else embedder.NOT_SET_UP
