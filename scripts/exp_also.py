"""L17 experiment: recall with the caller's `also` phrasing (hand-written English rewrites).

    uv run python scripts/exp_also.py [--model bge-small]

Prints nDCG@10 of arm A (query alone), M (best score over query and `also`) and C (one joined
query) on the hi+ml retrieval questions, with the paired bootstrap (10,000 draws, seed 0)."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_search as b

from keepfold import semantic


def merged(lists: list[list[dict]]) -> list[str]:
    """Arm M: a page keeps its best score over the lists; ties by the first list's order."""
    best: dict[str, tuple[float, int]] = {}
    for hits in lists:
        for r, h in enumerate(hits):
            if h["id"] not in best or h["score"] > best[h["id"]][0]:
                best[h["id"]] = (h["score"], r)
    return [i for i, _ in sorted(best.items(), key=lambda kv: (-kv[1][0], kv[1][1]))][: b.LIMIT]


def boot(d: np.ndarray) -> str:
    rng = np.random.default_rng(0)
    m = [d[rng.integers(0, len(d), len(d))].mean() for _ in range(10_000)]
    return f"{d.mean():+.4f} [{np.percentile(m, 2.5):+.4f}, {np.percentile(m, 97.5):+.4f}]"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="bge-small")
    a = ap.parse_args()
    also = {r["id"]: r["also"] for r in b.load("also.jsonl")}
    qs = [
        q
        for q in b.load("questions.jsonl") + b.load("heldout.jsonl")
        if q["id"] in also and q["type"] not in b.PATH_TYPES and q["rel"]
    ]
    name = b.MODELS[a.model]["name"]
    with tempfile.TemporaryDirectory(prefix="keepfold-also-", ignore_cleanup_errors=True) as tmp:
        idx = b.make_vault(Path(tmp) / "vault", b.load("docs.jsonl"))
        embed = b.embedder(a.model)
        semantic.vectors(idx, embed, len(embed(["x"])[0]))
        rows: list[dict] = []
        with b.patched(name, None):

            def rec(text: str, limit: int) -> list[dict]:
                return semantic.recall(idx, text, embed, limit, fuse="weighted", near=True)

            rec("warm up", b.LIMIT)
            for q in qs:
                ph = also[q["id"]]
                base = [h["id"] for h in rec(q["q"], b.LIMIT)]
                m = merged([rec(q["q"], 20)] + [rec(p, 20) for p in ph])
                c = [h["id"] for h in rec(" ".join([q["q"], *ph]), b.LIMIT)]
                rows.append(
                    {
                        "id": q["id"],
                        "A": b.scores(base, q["rel"])["nDCG@10"],
                        "M": b.scores(m, q["rel"])["nDCG@10"],
                        "C": b.scores(c, q["rel"])["nDCG@10"],
                    }
                )
        semantic.release()

    def grp(pred):
        return [r for r in rows if pred(r["id"])]

    for label, pred in (
        ("hi+ml all", lambda i: True),
        (
            "hi+ml dev (even ids)",
            lambda i: i.startswith("q-") and int(i.rsplit("-", 1)[1]) % 2 == 0,
        ),
        (
            "hi+ml judge (odd + heldout)",
            lambda i: i.startswith("h-") or int(i.rsplit("-", 1)[1]) % 2,
        ),
        ("hi", lambda i: "-hi-" in i or i in {f"h-{n}" for n in range(20, 30)}),
        ("ml", lambda i: "-ml-" in i or i in {f"h-{n}" for n in range(30, 39)}),
    ):
        g = grp(pred)
        if not g:
            continue
        mean = {k: np.mean([r[k] for r in g]) for k in "AMC"}
        print(
            f"{a.model} {label:28s} n={len(g):3d} A={mean['A']:.4f} M={mean['M']:.4f} "
            f"C={mean['C']:.4f}  M-A {boot(np.array([r['M'] - r['A'] for r in g]))}"
            f"  C-A {boot(np.array([r['C'] - r['A'] for r in g]))}"
        )
    print(json.dumps(rows, ensure_ascii=False))


if __name__ == "__main__":
    main()
