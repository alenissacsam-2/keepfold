"""Score pages for a query: cosine, keyword and phonetic arms, page weights, graph links.

`recall` is the public entry; `search` wraps it with the downloaded model. `_rank` fuses the
arms, applies `page_weights`, then fills the result slots through the graph."""

from __future__ import annotations

import heapq

from keepfold import ann, graph, seams
from keepfold._lazynp import lazy_np
from keepfold.index import Index, _one_line, fts_excluded

from . import (
    embedder,
    fusion_table,
    keyword_arm,
    links,
    page_weights,
    presets,
    vector_cache,
    vector_fill,
)

np = lazy_np(globals())  # numpy loads on first use

__all__ = [
    "DECAY",
    "ENTITY_W",
    "ENTITY_SLOTS",
    "_entities",
    "MAX_LIMIT",
    "recall",
    "RANK_K",
    "_PRUNE",
    "_top_ids",
    "_own_pages",
    "_rank",
    "search",
]

DECAY = 0.5  # score factor per graph hop
ENTITY_W = 0.5  # R60 D5: a bridge weighs DECAY x this x p, under a 1-hop explicit link
# R60 G2 follow-up: compete is the default (reserved displaced chat_eval Q55's gold
# page; G3 benches decide). "reserved" is the alternative: bridges take a linked slot
ENTITY_SLOTS = "compete"
_entities = graph.neighbours  # tests swap it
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
    Imported chat pages (`is_chat`) score x the fusion's `chat` after the floors, unless `chats`;
    `quiet` ({id: weight}, harvest.quiet) overrides that weight, and weight 0 drops the page,
    from the graph neighbours too, even with `chats`. A STALE page or an older version of an
    imported file (`older_versions`) scores x STALE_WEIGHT and a
    recent journal or chat page up to x(1 + RECENT_BOOST), or any recent dated page up to
    x(1 + CURRENT_BOOST) for an `is_current` query (`_factors`).
    `explain` (a dict) is filled with the score parts for `explained`. With `save` False (the
    app's dry run) the vector cache is read, never written (`vectors`). With `keep` (page id ->
    bool) only pages it accepts are scored or linked in, so a filter picks from every match,
    not from the top `limit` overall."""
    limit = max(1, min(MAX_LIMIT, int(limit)))
    hops = max(0, min(2, int(hops)))
    return _rank(index, query, embed, limit, hops, fuse, chats, quiet, explain, save, near, keep)


RANK_K = 4  # `_rank` scores this many x limit pages by cosine first, and doubles on a doubt
_PRUNE = True  # the keyword-only `_rank` weighs hits best raw score first and stops once none can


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
) -> list[dict]:
    if not seams.allowed(index.vault.root, "read"):
        return []
    if match := fts_excluded(query):  # RR-33: a -word drops every page holding it, graph pages too
        gone = set(index.fts_ids(match))
        keep = lambda i, k=keep: i not in gone and (k is None or k(i))  # noqa: E731
    fu = fusion_table.fusion(embed)
    floor = fu.floor
    kw = raw_kw = keyword_arm._keyword(index, query)
    ph = raw_ph = keyword_arm._phonetic(index, query)
    cos: dict[str, float] = {}
    raw_cos: dict[str, float] = {}  # the candidate set's cosines (every page's when `full`)
    cover: dict[str, float] = {}
    ph_cover: dict[str, float] = {}
    at: dict[str, int] = {}  # page -> start of its best chunk (explain only; `at_of` otherwise)
    use_cos = (
        embed is not None
        and bool((query or "").strip())
        and fusion_table.cosine_counts(query, embed)
    )
    shown = index.memo("shown_ids", lambda: frozenset(index._notes))  # one membership test per page
    unread: set[str] = set()  # keyword hits the background fill has not embedded yet
    full = explain is not None or fuse == "rrf"  # both read every page's cosine
    rowof: dict[str, int] = {}
    if use_cos:
        q = vector_cache._unit(vector_fill.query_vector(embed, presets.QUERY_PREFIX + query))
        ids, page, start, m = vector_fill.search_vectors(index, embed, len(q), save=save)
        best, where = vector_fill.best_chunks(page, start, m @ q, len(ids))
        rowof = vector_cache._row_of(ids)
        if explain is not None:
            at = dict(zip(ids, where.tolist(), strict=True))
        # A page with no vector yet (an import's first hour: fill_later embeds newest first) has
        # no cosine, which is not a low one: it ranks as keyword search ranks it, with no cover
        # floor and the keyword-only weights. Before, it needed half the query's terms and then
        # 0.3 of its keyword score had to beat every embedded page's 0.7 x cosine. bench_search
        # --fill (5 Dec, docs/design/v12/research/PARTIAL-VECTORS-5DEC.md), nDCG@10 over all 179
        # questions at 75% / 50% / 25% filled: bge-small .725/.672/.635 -> .798/.790/.789,
        # gemma2 .726/.656/.597 -> .862/.840/.819, words alone .781; fully filled, unchanged.
        # Dropping the meaning arm under 95% filled (memhtml's rule) gave .781/.786 throughout.
        unread = {i for i in kw.keys() | ph.keys() if i not in rowof}
        if fu.low is not None and near and (float(best.max()) if len(best) else 0.0) >= fu.floor:
            floor = min(fu.low, fu.floor)  # a floor set under `low` (tests, the bench) wins
        cover = keyword_arm._cover(index, query) if kw else {}
        ph_cover = keyword_arm._cover(index, query, phon=True) if ph else {}
    w_cos, w_kw = (fu.w_cos, fu.w_kw) if use_cos else (0.0, 1.0)
    w_ph = fusion_table.W_PHON * w_kw
    own = _own_pages(index, query)  # the user's own line that answers the question leads
    now, older = page_weights.is_current(query), page_weights.older_versions(index)
    weights: dict[str, float] = {}
    plain = index.memo("weigh_plain", dict)  # id -> no page-borne factor (per generation)

    def weigh(i: str) -> float:
        if i not in weights:
            weights[i] = (
                1.0
                if not now
                and i not in older
                and (quiet or {}).get(i) is None
                and page_weights._plain(index, i, plain)
                else page_weights._weight(index, i, chats, quiet, now, older)
            )
        return weights[i]

    prune = _PRUNE and not use_cos and explain is None and fuse != "rrf"
    raw: dict[str, float] = {}  # prune: every hit's unweighted score

    def settle(i: str, sc: float) -> float:  # the full pass's score of a page: 0.0 when it drops
        return sc * w if i in shown and (keep is None or keep(i)) and (w := weigh(i)) else 0.0

    def rc(i: str) -> float:  # a page's cosine, 0 for one with no vector
        return float(best[rowof[i]]) if i in rowof else 0.0

    def at_of(i: str) -> int:
        return int(where[rowof[i]]) if i in rowof else 0

    k = RANK_K * limit
    while True:
        bound = None  # a page outside the candidate set scores at most this (None: none does)
        if use_cos:
            n = len(best)
            if full or k >= n:
                rows = np.arange(n)
            else:
                db = index.vault.root / presets.store_rel(
                    presets.CACHE, presets.model_of(embed, len(q))
                )
                rows, t = ann.top_rows(
                    best,
                    k,
                    np.fromiter(
                        (rowof[i] for i in raw_kw.keys() | raw_ph.keys() | own if i in rowof),
                        np.intp,
                    ),
                    ann.choose(len(m), ann.base(db), ann.stamp_of(m)),
                    q,
                    rowof,
                )
                if t >= floor:  # under it a page outside scores nothing
                    bound = max(
                        0.0, w_cos * float(t) * page_weights._w_max(quiet, now) * (1 + 1e-9)
                    )
            raw_cos = dict(
                zip(map(ids.__getitem__, rows.tolist()), best[rows].tolist(), strict=True)
            )
            # under the floor a page is only a hit through a keyword match of most query terms,
            # so one shared common word ("best") is no hit, while an exact id or title still is
            cos = {i: c for i, c in raw_cos.items() if c >= floor}
            kw = {
                i: v
                for i, v in raw_kw.items()
                if i in cos or i in unread or cover.get(i, 0.0) >= fusion_table.MIN_KW_COVER
            }
            ph = {
                i: v
                for i, v in raw_ph.items()
                if i in cos or i in unread or ph_cover.get(i, 0.0) >= fusion_table.MIN_KW_COVER
            }
        if prune:  # a weight is at most `_w_max`: past the k-th best score no later hit can enter
            raw = {
                i: w_cos * cos.get(i, 0.0) + w_kw * kw.get(i, 0.0) + w_ph * ph.get(i, 0.0)
                for i in kw.keys() | ph.keys()
            }
            kk, cap, best_k, score = (
                limit + len(own),
                page_weights._w_max(quiet, now) * (1 + 1e-9),
                [],
                {},
            )
            for i in sorted(raw, key=raw.__getitem__, reverse=True):
                if len(best_k) >= kk and raw[i] * cap < best_k[0]:
                    break
                if (sc := settle(i, raw[i])) > 0:
                    score[i] = sc
                    if len(best_k) < kk:
                        heapq.heappush(best_k, sc)
                    elif sc > best_k[0]:
                        heapq.heapreplace(best_k, sc)
            for i in own & raw.keys() - score.keys():  # the boost below needs their score
                if (sc := settle(i, raw[i])) > 0:
                    score[i] = sc
        else:
            score = {
                i: kw.get(i, 0.0) + fusion_table.W_PHON * ph.get(i, 0.0)
                if i in unread
                else w_cos * cos.get(i, 0.0) + w_kw * kw.get(i, 0.0) + w_ph * ph.get(i, 0.0)
                for i in set(cos) | set(kw) | set(ph)
                if i in shown
            }
            if fuse == "rrf":  # reciprocal rank fusion of the lists (eval only)
                score = dict.fromkeys(score, 0.0)
                for d in (cos, kw, ph):
                    for r, i in enumerate(sorted(d, key=lambda i: (-d[i], i))):
                        if i in score:
                            score[i] += 1 / (fusion_table.RRF_K + r + 1)
            fused = score
            # after the floors, so a chat page that is the only match still shows
            score = {
                i: sc * w
                for i, sc in score.items()
                if (keep is None or keep(i)) and (w := weigh(i))
            }
        top = max(score.values(), default=0.0)
        if bound is not None and top <= bound:  # `top` below must be the whole vault's
            k *= 2
            continue
        if own:
            score = {i: s + top if i in own else s for i, s in score.items()} | {
                i: top or 1.0
                for i in own
                if i not in score and (keep is None or keep(i)) and weigh(i)
            }  # a model that cannot read the
            # page's script (bge-small, Devanagari) matched it by no word: its own line still did
        # exact only if `limit` candidates beat every page outside the set
        if bound is not None and sum(s > bound for s in score.values()) < limit:
            k *= 2
            continue
        break
    if explain is not None:
        explain.update(
            cos=raw_cos,
            kw=raw_kw,
            ph=raw_ph,
            cover=cover,
            ph_cover=ph_cover,
            at=at,
            fused=fused,
            score=score,
            chats=chats,
            quiet=quiet,
            current=now,
            w=(w_cos, w_kw),
            w_ph=w_ph,
            older=older,
            floor=floor,
        )

    def match(i):
        return (
            "keyword"
            if w_kw * kw.get(i, 0.0) + w_ph * ph.get(i, 0.0) > w_cos * cos.get(i, 0.0)
            else "similar"
        )

    ranked = heapq.nsmallest(
        limit,
        (i for i in score if score[i] > 0),  # sorted()[:limit], faster
        key=lambda i: (-score[i], i),
    )
    n_linked = min(max(1, limit // 4), limit - 1) if hops else 0
    kept, spare = ranked[: limit - n_linked], ranked[limit - n_linked :]
    hits = {i: (score[i], match(i), None) for i in kept}
    linked: dict[str, tuple[float, str]] = {}
    for seed in kept:
        seen, frontier = {seed}, [seed]
        for h in range(1, hops + 1):
            nxt = []
            for f in frontier:
                for n, typ in links._neighbours(index, f):
                    if (
                        n in seen
                        or n not in index._notes
                        or (quiet or {}).get(n) == 0
                        or keep is not None
                        and not keep(n)
                    ):
                        continue
                    seen.add(n)
                    nxt.append(n)
                    sc = score[seed] * DECAY**h
                    if n not in hits and sc > linked.get(n, (0.0, ""))[0]:
                        linked[n] = (sc, f"{f} ({typ})")
            frontier = nxt
    ent: dict[str, tuple[float, str]] = {}  # R60 D5: pages that share a rare name with a seed
    if hops and kept:
        graph.ensure(index._store)
        for seed, got in _entities(index, kept).items():
            for n, p in got:
                if (
                    n in hits
                    or n not in index._notes
                    or (quiet or {}).get(n) == 0
                    or keep is not None
                    and not keep(n)
                ):
                    continue
                if (sc := score[seed] * DECAY * ENTITY_W * p) > ent.get(n, (0.0, ""))[0]:
                    ent[n] = (sc, f"{seed} (entity)")
    if explain is not None:
        explain["entity"] = {i: (sc, via.split(" ")[0]) for i, (sc, via) in ent.items()}
    if prune:  # a linked page the walk dropped: scored as the full pass would
        for i in (linked.keys() | ent.keys()) - score.keys():
            if i in raw and (sc := settle(i, raw[i])) > 0:
                score[i] = sc
    compete = ENTITY_SLOTS == "compete"
    if not compete:
        for i, v in ent.items():
            if v[0] > linked.get(i, (0.0, ""))[0]:
                linked[i] = v
    if use_cos:  # a linked page outside the candidate set: scored as the full pass would
        for i in (linked.keys() | ent.keys()) - raw_cos.keys():
            if (
                (r := rowof.get(i)) is not None
                and (c := float(best[r])) >= floor
                and (w := weigh(i))
            ):
                cos[i] = c
                score[i] = w_cos * c * w
    for i, (sc, via) in sorted(linked.items(), key=lambda kv: (-kv[1][0], kv[0]))[:n_linked]:
        hits[i] = (score[i], match(i), None) if score.get(i, 0.0) > sc else (sc, "linked", via)
    if compete:  # a bridge takes a free slot only above the spare page it would displace
        pool = [(score[i], i, (score[i], match(i), None)) for i in spare] + [
            (sc, i, (sc, "linked", via)) for i, (sc, via) in ent.items() if score.get(i, 0.0) <= sc
        ]
        for _, i, v in sorted(pool, key=lambda t: (-t[0], t[1])):
            if len(hits) >= limit:
                break
            hits.setdefault(i, v)
    for i in spare:
        if len(hits) >= limit:
            break
        hits.setdefault(i, (score[i], match(i), None))
    # LoCoMo (4 Dec): over chats, a question's answer sits in a long dialog chunk that scores
    # under the floor, so keepfold_recall's list stopped at a hit or two. Once a question has a
    # hit, the free slots go to the best of the rest without the floors, after every hit and
    # marked "near"; a question with no hit still gets none.
    if near and chats and use_cos and hits and len(hits) < limit:
        # shortcut: the candidates are each arm's 4 x limit best (a full pass that sums the
        # arms per page cost ~20 ms on 5,000 pages); sum over every page if one ever belongs
        k = 4 * limit + len(hits)
        pool = _top_ids(best, ids, k) | {
            i for d in (raw_kw, raw_ph) for i in heapq.nsmallest(k, d, key=lambda i: (-d[i], i))
        }  # ties: by id
        rest = {
            i: s
            for i in pool
            if i not in hits
            and i in index._notes
            and (keep is None or keep(i))
            and (
                s := (w_cos * rc(i) + w_kw * raw_kw.get(i, 0.0) + w_ph * raw_ph.get(i, 0.0))
                * weigh(i)
            )
            > 0
        }
        last, top = min(v[0] for v in hits.values()), max(rest.values(), default=1.0)
        for i in sorted(rest, key=lambda i: (-rest[i], i))[: limit - len(hits)]:
            hits[i] = (last * DECAY * rest[i] / top, "near", None)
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
                **({"at": a} if (a := at_of(i)) else {}),
            }
        )
    return out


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
    ), "" if embed else embedder.NOT_SET_UP
