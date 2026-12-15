"""Is a change in the search benchmark more than noise?

    uv run python scripts/bench_compare.py OLD.json NEW.json [--metric ndcg] [--split all|heldout]
                                           [--n 10000] [--seed 0]

OLD and NEW are .bench/results/search-<stamp>.json files from bench_search.py. For every model
and surface (search alone, and with --paths: recall, prime, chat) found in both, one row: the
mean of the metric in each, the difference, a 95% paired bootstrap interval of the difference
(the questions are resampled with replacement, the same draw for old and new) and the questions
that went up, down or stayed. A row marked * has an interval that excludes 0. Questions that
went down are listed after the table. Same files and seed, same output.

shortcut: the scores are recomputed from each row's ranked ids and the fixture's judgments, the
files keep no per-question scores; a fixture that changed since the run gives different scores.
"""

import argparse
import importlib.util
import json
import random
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
METRICS = {"ndcg": "nDCG@10", "mrr": "MRR@10", "r5": "R@5", "r10": "R@10", "gold": "Gold"}


def _bench():
    spec = importlib.util.spec_from_file_location("bench_search", HERE / "bench_search.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def surfaces(results: list[dict], split: str, held: str) -> dict[tuple[str, str], list[dict]]:
    """{(model, surface): rows of the split}; held is the held-out questions' id prefix."""
    out = {}
    for r in results:
        for x in r["runs"]:
            # a result file before 0.9.0 also names its reranker ("none": the product's)
            tag = "/".join(
                t for t in (x.get("rerank", "none"), x["mode"]) if t not in ("none", "weighted")
            )
            label = f"search {tag}" if tag else "search"
            out[r["model"], label] = x["rows"] if split == "all" else x["heldout"]["rows"]
        for x in r["paths"]:
            out[r["model"], x["path"]] = [
                row for row in x["rows"] if row["id"].startswith(held) == (split == "heldout")
            ]
    return out


def per_question(rows: list[dict], rel: dict[str, dict], metric: str, scores) -> dict[str, float]:
    out = {}
    for r in rows:
        if (s := scores(r["got"], rel[r["id"]])).get(metric) is not None:
            out[r["id"]] = s[metric]
    return out


def compare(old: dict[str, float], new: dict[str, float], n: int, seed: int) -> dict:
    """The paired comparison of two {question: score} maps over the questions both have."""
    ids = sorted(old.keys() & new.keys())
    d = [new[i] - old[i] for i in ids]
    rng = random.Random(seed)
    means = sorted(statistics.fmean(rng.choices(d, k=len(d))) for _ in range(n)) if d else [0.0]
    eps = 1e-9
    return {
        "old": statistics.fmean(old[i] for i in ids) if ids else 0.0,
        "new": statistics.fmean(new[i] for i in ids) if ids else 0.0,
        "delta": statistics.fmean(d) if d else 0.0,
        "lo": means[int(0.025 * (len(means) - 1))],
        "hi": means[int(0.975 * (len(means) - 1))],
        "wins": sum(x > eps for x in d),
        "losses": sum(x < -eps for x in d),
        "ties": sum(abs(x) <= eps for x in d),
        "n": len(d),
        "down": [(i, old[i], new[i]) for i in ids if new[i] < old[i] - eps],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("old", type=Path)
    ap.add_argument("new", type=Path)
    ap.add_argument("--metric", choices=METRICS, default="ndcg")
    ap.add_argument("--split", choices=("all", "heldout"), default="all")
    ap.add_argument("--n", type=int, default=10000, help="bootstrap draws")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args(argv)
    b = _bench()
    rel = {q["id"]: q["rel"] for f in ("questions.jsonl", "heldout.jsonl") for q in b.load(f)}
    old, new = (surfaces(json.loads(p.read_text("utf-8")), a.split, b.HELD) for p in (a.old, a.new))
    metric = METRICS[a.metric]
    rows = sorted(
        (
            (
                key,
                compare(
                    per_question(old[key], rel, metric, b.scores),
                    per_question(new[key], rel, metric, b.scores),
                    a.n,
                    a.seed,
                ),
            )
            for key in old.keys() & new.keys()
        ),
        key=lambda r: r[0],
    )
    print(
        f"{metric}, {a.split} questions, {a.n} paired bootstrap draws, seed {a.seed}; "
        "* = the 95% interval excludes 0\n"
    )
    print(
        f"{'model':<10} {'surface':<10} {'old':>6} {'new':>6} {'delta':>7}  "
        f"{'95% interval':<17} {'win/loss/tie':<13} n"
    )
    for (model, surface), c in rows:
        mark = "*" if c["lo"] > 0 or c["hi"] < 0 else " "
        print(
            f"{model:<10} {surface:<10} {c['old']:6.3f} {c['new']:6.3f} {c['delta']:+7.3f}{mark} "
            f"[{c['lo']:+.3f}, {c['hi']:+.3f}] "
            f"{c['wins']}/{c['losses']}/{c['ties']:<9} {c['n']}"
        )
    for (model, surface), c in rows:
        if c["down"]:
            print(f"\nwent down, {model} {surface}:")
            for i, o, n in c["down"]:
                print(f"  {i}  {o:.3f} -> {n:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
