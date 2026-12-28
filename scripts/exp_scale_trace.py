"""SCALE2 step 3: trace why a question that bm25 answers at 2k pages loses at 10k. Builds the 2k and
10k flores-arm vaults, takes the questions whose gold page was the top hit at 2k but is not at 10k,
and for a spread of them writes the outranking page, the query terms each page holds, both lengths
and both raw BM25 scores. Synthetic data only; needs the FLORES files (see exp_scale_recall.py).

    uv run python scripts/exp_scale_trace.py --flores DIR --out FILE"""

from __future__ import annotations

import argparse
import json
import statistics
import tempfile
from pathlib import Path

import bench_search as bs
import exp_scale_recall as er

from keepfold import semantic
from keepfold.semantic import query_words


def ranked(idx, qs: list[dict]) -> dict[str, list[str]]:
    kw = {"fuse": "weighted", "chats": False, "near": True}
    return {
        q["id"]: [h["id"] for h in semantic.recall(idx, q["q"], None, bs.LIMIT, **kw)] for q in qs
    }


def body(page: dict) -> str:
    return page.get("text") or page["title"]  # a browsing visit has no text


def held(page: dict, terms: list[str]) -> list[str]:
    """The query terms the page holds; the FTS terms are quoted prefixes ("word"*)."""
    words = (page["title"] + " " + body(page)).lower().split()
    return [t for t in terms if any(w.startswith(t.strip('"*').lower()) for w in words)]


def explain(page: dict, terms: list[str], raw: dict[str, float]) -> dict:
    return {
        "id": page["id"],
        "words": len(body(page).split()),
        "held": held(page, terms),
        "bm25": round(raw.get(page["id"], 0.0), 2),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--flores", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument(
        "--sizes", default="2000,10000", help="small,big (a tiny pair tests the script)"
    )
    a = ap.parse_args()
    lo, hi = map(int, a.sizes.split(","))
    docs = bs.load("docs.jsonl")
    qs = [q for q in bs.load("questions.jsonl") if q["rel"]]
    extra = er.distractors(docs, hi - len(docs), "flores", flores=a.flores)
    page = {d["id"]: d for d in docs + extra}
    with bs.patched(None):
        with tempfile.TemporaryDirectory(
            prefix="keepfold-scale2-", ignore_cleanup_errors=True
        ) as t:
            small = ranked(bs.make_vault(Path(t) / "v", docs + extra[: lo - len(docs)]), qs)
            semantic.release()
        with tempfile.TemporaryDirectory(
            prefix="keepfold-scale2-", ignore_cleanup_errors=True
        ) as t:
            idx = bs.make_vault(Path(t) / "v", docs + extra)
            big = ranked(idx, qs)
            lost = [
                q
                for q in qs
                if small[q["id"]][:1] and small[q["id"]][0] in q["rel"]
                and not (big[q["id"]][:1] and big[q["id"]][0] in q["rel"])
            ]  # fmt: skip
            rows = []
            for q in lost:
                terms = query_words._terms(q["q"])
                raw = {i: -b for i, b in idx.fts_scores(f"({' OR '.join(terms)})")}
                gold, win = small[q["id"]][0], big[q["id"]][0]
                rows.append(
                    {
                        "q": q["q"],
                        "terms": terms,
                        "gold": explain(page[gold], terms, raw),
                        "gold_rank_at_10k": (big[q["id"]].index(gold) + 1)
                        if gold in big[q["id"]]
                        else None,
                        "winner": explain(page[win], terms, raw),
                        "winner_is_distractor": win.startswith("dst-"),
                        "winner_text": body(page[win])[:160],
                    }
                )
            semantic.release()
    w = [r["winner"] for r in rows]
    g = [r["gold"] for r in rows]
    out = {
        "n_questions": len(qs),
        "n_lost": len(lost),
        "winner_is_distractor": sum(r["winner_is_distractor"] for r in rows),
        "median_words_gold": statistics.median(x["words"] for x in g) if g else None,
        "median_words_winner": statistics.median(x["words"] for x in w) if w else None,
        "median_terms_held_gold": statistics.median(len(x["held"]) for x in g) if g else None,
        "median_terms_held_winner": statistics.median(len(x["held"]) for x in w) if w else None,
        "gold_still_top3": sum(
            r["gold_rank_at_10k"] is not None and r["gold_rank_at_10k"] <= 3 for r in rows
        ),
        "sample": rows[:: max(1, len(rows) // a.n)][: a.n],
    }
    a.out.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
