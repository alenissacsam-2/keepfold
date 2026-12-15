"""Turn the dict `recall(explain=...)` fills into readable per-hit score parts.

Read only: shows why each hit scored what it did and why the best near misses missed."""

from __future__ import annotations

from keepfold import seams
from keepfold.index import Index, _one_line

from . import chunking, fusion_table, page_weights

__all__ = [
    "explained",
]


def explained(
    index: Index, explain: dict, hits: list[dict], misses: int = 0
) -> tuple[list[dict], list[dict]]:
    """The score parts of each hit, and of the `misses` best pages that missed the cut, from a
    `recall(explain=...)` dict: {id, cos (raw best-chunk cosine, None without the model), kw
    (BM25 scaled to the best hit), cover (share of query terms), ph and ph_cover (the same
    for the phonetic arm, `_phonetic`), fused (the arms' weighted sum after the floors),
    weight, factors (`_factors`, whose product is the weight), score, at,
    chunk (its text without the title line), via?, reason (misses only)}. Read-only."""
    if not seams.allowed(index.vault.root, "read"):  # its recall returned before `explain`
        return [], []
    shown = {h["id"] for h in hits}
    return (
        [_score_parts(index, explain, h["id"], h) for h in hits],
        [
            {**(p := _score_parts(index, explain, i)), "reason": _miss_reason(p, explain)}
            for i in _best_misses(index, explain, shown, misses)
        ],
    )


def _page_weight(index: Index, explain: dict, page_id: str) -> float:
    """The page's weight as `recall` applied it (0 when it hides the page)."""
    return (
        page_weights._weight(
            index,
            page_id,
            explain["chats"],
            explain["quiet"],
            explain.get("current", False),
            explain.get("older", frozenset()),
        )
        or 0.0
    )


def _score_parts(index: Index, explain: dict, page_id: str, hit: dict | None = None) -> dict:
    """The score parts of one page: of the hit row `hit`, or of a near miss (no row)."""
    raw_cos, kw, cover = explain["cos"], explain["kw"], explain["cover"]
    ph, ph_cover, fused = explain["ph"], explain["ph_cover"], explain["fused"]
    at = explain["at"].get(page_id, 0)
    chunk = chunking._chunk_text(index._notes[page_id], at).split("\n", 1)[-1] if raw_cos else ""
    f = page_weights._factors(
        index,
        page_id,
        explain["chats"],
        explain["quiet"],
        explain.get("current", False),
        explain.get("older", frozenset()),
    )
    return {
        "id": page_id,
        "cos": raw_cos.get(page_id),
        "kw": kw.get(page_id, 0.0),
        "cover": cover.get(page_id),
        "ph": ph.get(page_id, 0.0),
        "ph_cover": ph_cover.get(page_id),
        "fused": round(fused.get(page_id, 0.0), 3),
        "weight": _page_weight(index, explain, page_id),
        "factors": {k: round(v, 3) for k, v in f.items()},
        "score": hit["score"] if hit else round(explain["score"].get(page_id, 0.0), 3),
        "at": at,
        "chunk": _one_line(chunk)[:80],
        **({"via": hit["via"]} if hit and "via" in hit else {}),
    }


def _miss_reason(parts: dict, explain: dict) -> str:
    """Why a near miss missed: no weight, or the floors its arms fell under."""
    if not parts["weight"]:
        return "hidden (harvest quiet weight 0)"
    if parts["id"] in explain["score"]:
        return "below limit"
    why = (
        []
        if parts["cos"] is None
        else [f"cosine {parts['cos']:.3f} < MIN_COS {explain.get('floor', fusion_table.min_cos())}"]
    )
    if parts["kw"]:
        why.append(
            f"keyword cover {parts['cover'] or 0.0:.2f} < MIN_KW_COVER {fusion_table.MIN_KW_COVER}"
        )
    if parts["ph"]:
        why.append(
            f"phonetic cover {parts['ph_cover'] or 0.0:.2f} "
            f"< MIN_KW_COVER {fusion_table.MIN_KW_COVER}"
        )
    return ", ".join(why) or "no signal"


def _best_misses(index: Index, explain: dict, shown: set[str], misses: int) -> list[str]:
    """The `misses` pages that missed the cut but would score best without the floors, best
    first, ties by id."""
    raw_cos, kw, ph = explain["cos"], explain["kw"], explain["ph"]
    w_cos, w_kw = explain["w"]
    w_ph = explain["w_ph"]

    def would(i: str) -> float:  # the fused score without the floors: the order of the misses
        weight = _page_weight(index, explain, i)
        return (
            w_cos * raw_cos.get(i, 0.0) + w_kw * kw.get(i, 0.0) + w_ph * ph.get(i, 0.0)
        ) * weight

    return sorted(
        (i for i in set(raw_cos) | set(kw) | set(ph) if i in index._notes and i not in shown),
        key=lambda i: (-would(i), i),
    )[:misses]
