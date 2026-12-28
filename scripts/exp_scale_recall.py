"""X2.15 / L11: does recall collapse as the vault grows? The 312-doc bench fixture is planted in a
vault of 2k, 5k and 10k pages (the rest seeded distractor notes), then the dev questions and the
no-answer set run through the shipped recall. Synthetic data only.

    uv run python scripts/exp_scale_recall.py --models bm25,bge-small --arms salad,zipf --out FILE

Pre-registration: docs/benchmarks/prereg/X2.15.md."""

from __future__ import annotations

import argparse
import json
import random
import tempfile
from pathlib import Path

import bench_scale_vault as sv
import bench_search as bs

from keepfold import semantic

SIZES = (2000, 5000, 10000)
WORDS = 40


def distractors(docs: list[dict], n: int, arm: str, seed: int = 0) -> list[dict]:
    rng = random.Random(seed)
    pool: dict[str, list[str]] = {}
    for d in docs:
        pool.setdefault(d["id"].split("-")[1], []).extend((d.get("text") or d["title"]).split())
    langs = sorted(pool)
    days = sorted({d["day"] for d in docs})
    out = []
    for i in range(n):
        lang = rng.choice(langs)
        if arm == "salad":
            words = [rng.choice(pool[lang]) for _ in range(WORDS)]
        else:
            words = [rng.choice(sv.VOCAB.tolist()) for _ in range(WORDS)]
        out.append(
            {
                "id": f"dst-{i}",
                "kind": "note",
                "day": rng.choice(days),
                "title": " ".join(words[:4]),
                "text": " ".join(words),
            }
        )
    return out


def measure(key: str, arm: str, size: int, *, docs, qs, negs) -> dict:
    name = bs.MODELS[key]["name"]
    with tempfile.TemporaryDirectory(prefix="keepfold-x215-", ignore_cleanup_errors=True) as tmp:
        idx = bs.make_vault(Path(tmp) / "v", docs + distractors(docs, size - len(docs), arm))
        embed = None
        if name:
            embed = bs.embedder(key)
            semantic.vectors(idx, embed, len(embed(["x"])[0]))
        kw = {"floor": None, "fuse": "weighted", "chats": False, "name": name}
        rows = bs.run(idx, qs, embed, **kw)
        neg = bs.run(idx, negs, embed, **kw)
        semantic.release()
    sc = [(bs.scores(r["got"], q["rel"]), r, q) for r, q in zip(rows, qs, strict=True)]
    n = len(sc)
    return {
        "model": key,
        "arm": arm,
        "size": size,
        "n": n,
        "hit@5": sum(any(i in q["rel"] for i in r["got"][:5]) for _, r, q in sc) / n,
        "Gold@1": sum(bool(r["got"]) and r["got"][0] in q["rel"] for _, r, q in sc) / n,
        "nDCG@10": sum(s["nDCG@10"] for s, _, _ in sc) / n,
        "Empty": sum(not r["got"] for r in neg) / len(neg),
        "ms_p50": sorted(r["ms"] for r in rows)[n // 2],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="bm25,bge-small")
    ap.add_argument("--arms", default="salad,zipf")
    ap.add_argument("--sizes", default=",".join(map(str, SIZES)))
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    docs, qs, negs = (
        bs.load("docs.jsonl"),
        bs.load("questions.jsonl"),
        bs.load("negatives-5dec.jsonl"),
    )
    qs = [q for q in qs if q["rel"]]
    out = Path(a.out)
    for key in a.models.split(","):
        for arm in a.arms.split(","):
            for size in map(int, a.sizes.split(",")):
                r = measure(key, arm, size, docs=docs, qs=qs, negs=negs)
                print(json.dumps(r), flush=True)
                with out.open("a", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    main()
