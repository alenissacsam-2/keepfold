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
    raw_cos, kw, cover = explain["cos"], explain["kw"], explain["cover"]
    ph, ph_cover, fused = explain["ph"], explain["ph_cover"], explain["fused"]
    score, (w_cos, w_kw) = explain["score"], explain["w"]
    w_ph = explain["w_ph"]

    def weight(i: str) -> float:
        return (
            page_weights._weight(
                index,
                i,
                explain["chats"],
                explain["quiet"],
                explain.get("current", False),
                explain.get("older", frozenset()),
            )
            or 0.0
        )

    def parts(i: str, h: dict | None = None) -> dict:
        at = explain["at"].get(i, 0)
        chunk = chunking._chunk_text(index._notes[i], at).split("\n", 1)[-1] if raw_cos else ""
        f = page_weights._factors(
            index,
            i,
            explain["chats"],
            explain["quiet"],
            explain.get("current", False),
            explain.get("older", frozenset()),
        )
        return {
            "id": i,
            "cos": raw_cos.get(i),
            "kw": kw.get(i, 0.0),
            "cover": cover.get(i),
            "ph": ph.get(i, 0.0),
            "ph_cover": ph_cover.get(i),
            "fused": round(fused.get(i, 0.0), 3),
            "weight": weight(i),
            "factors": {k: round(v, 3) for k, v in f.items()},
            "score": h["score"] if h else round(score.get(i, 0.0), 3),
            "at": at,
            "chunk": _one_line(chunk)[:80],
            **({"via": h["via"]} if h and "via" in h else {}),
        }

    def reason(p: dict) -> str:
        if not p["weight"]:
            return "hidden (harvest quiet weight 0)"
        if p["id"] in score:
            return "below limit"
        why = (
            []
            if p["cos"] is None
            else [f"cosine {p['cos']:.3f} < MIN_COS {explain.get('floor', fusion_table.min_cos())}"]
        )
        if p["kw"]:
            why.append(
                f"keyword cover {p['cover'] or 0.0:.2f} < MIN_KW_COVER {fusion_table.MIN_KW_COVER}"
            )
        if p["ph"]:
            why.append(
                f"phonetic cover {p['ph_cover'] or 0.0:.2f} "
                f"< MIN_KW_COVER {fusion_table.MIN_KW_COVER}"
            )
        return ", ".join(why) or "no signal"

    def would(i: str) -> float:  # the fused score without the floors: the order of the misses
        return (
            w_cos * raw_cos.get(i, 0.0) + w_kw * kw.get(i, 0.0) + w_ph * ph.get(i, 0.0)
        ) * weight(i)

    shown = {h["id"] for h in hits}
    cand = sorted(
        (i for i in set(raw_cos) | set(kw) | set(ph) if i in index._notes and i not in shown),
        key=lambda i: (-would(i), i),
    )[:misses]
    return (
        [parts(h["id"], h) for h in hits],
        [{**(p := parts(i)), "reason": reason(p)} for i in cand],
    )
