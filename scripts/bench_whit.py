"""E-WHIT bench: first-difference whitening and all-but-the-top on the Fast embedder.

Prereg: docs/benchmarks/prereg/E-WHIT.md. Corpus, questions, held-out set and no-answer set are
those of scripts/bench_search.py (tests/fixtures/bench). Each arm wraps the embedder's output, so
the index, the questions and the no-answer set all see the transformed vectors.

Usage (repo root, with the Fast model in .bench/models or KEEPFOLD_BENCH_MODELS):
    uv run python scripts/bench_whit.py --out <json>
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bench_search as bs  # noqa: E402  (the search bench: sets, embedder, scoring)

from keepfold import semantic  # noqa: E402

RANKS = (16, 32)
RIDGES = (0.05, 0.1, 0.2)
ABTT_K = 2
BOOT_DRAWS = 10_000
KEY = "bge-small"


def l2(x: np.ndarray) -> np.ndarray:
    return x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-9)


def fit_fd(x: np.ndarray, rank: int, ridge: float):
    """First-difference local whitening: the covariance of adjacent differences, top `rank`
    directions, ridge relative to the top eigenvalue (see the prereg)."""
    mu = x.mean(axis=0)
    d = np.diff(x, axis=0)
    cov = d.T @ d / max(len(d) - 1, 1)
    lam, vec = np.linalg.eigh(cov)
    lam, vec = lam[::-1], vec[:, ::-1]
    w = vec[:, :rank] / np.sqrt(np.maximum(lam[:rank] + ridge * lam[0], 1e-12))
    return lambda v: l2((v - mu) @ w)


def fit_abtt(x: np.ndarray, k: int = ABTT_K):
    """All-but-the-top: centre, then remove the top k principal components of the corpus."""
    mu = x.mean(axis=0)
    _, _, vt = np.linalg.svd(x - mu, full_matrices=False)
    basis = vt[:k].T

    def apply(v: np.ndarray) -> np.ndarray:
        c = v - mu
        return l2(c - (c @ basis) @ basis.T)

    return apply


def arms() -> list[tuple[str, object]]:
    """(name, fit) for each arm; fit(corpus) returns the function that transforms vectors."""
    out: list[tuple[str, object]] = [("raw", lambda x: l2)]
    for r in RANKS:
        for g in RIDGES:
            out.append((f"fd-r{r}-g{g}", lambda x, r=r, g=g: fit_fd(x, r, g)))
    out.append((f"abtt-k{ABTT_K}", fit_abtt))
    return out


def top1(idx, questions: list[dict], embed) -> dict[str, float]:
    """The top-1 recall score per question (the no-answer AUC's input)."""
    out = {}
    for q in questions:
        hits = semantic.recall(idx, q["q"], embed, bs.LIMIT, fuse="weighted", near=True)
        out[q["id"]] = float(hits[0]["score"]) if hits else 0.0
    return out


def auc(pos: np.ndarray, neg: np.ndarray) -> float:
    """Mann-Whitney AUC: P(pos > neg) with ties counted half."""
    if not len(pos) or not len(neg):
        return float("nan")
    gt = (pos[:, None] > neg[None, :]).sum()
    eq = (pos[:, None] == neg[None, :]).sum()
    return float((gt + 0.5 * eq) / (len(pos) * len(neg)))


def bootstrap_mean_diff(diffs: np.ndarray) -> tuple[float, float]:
    """Mean and 2.5th percentile of the paired-bootstrap mean (10,000 draws, seed 0)."""
    rng = random.Random(0)
    n = len(diffs)
    means = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(BOOT_DRAWS))
    return float(diffs.mean()), float(means[int(0.025 * BOOT_DRAWS)])


def bootstrap_auc_diff(pos_a, neg_a, pos_b, neg_b) -> tuple[float, float]:
    """Mean and 2.5th percentile of the AUC difference (arm B minus arm A), resampling both the
    positives and the negatives in each draw, seed 0."""
    rng = random.Random(0)
    diffs = []
    for _ in range(BOOT_DRAWS):
        pi = np.array([rng.randrange(len(pos_a)) for _ in range(len(pos_a))])
        ni = np.array([rng.randrange(len(neg_a)) for _ in range(len(neg_a))])
        diffs.append(auc(pos_b[pi], neg_b[ni]) - auc(pos_a[pi], neg_a[ni]))
    d = np.array(diffs)
    return float(d.mean()), float(np.percentile(d, 2.5))


def _answerable(per_q: dict, metric: str) -> list[float]:
    """The metric over answerable questions; zero-hit ones score only Empty, so they are skipped."""
    return [per_q[q][metric] for q in per_q if metric in per_q[q]]


def run_arm(name: str, apply_fn, *, docs, dev, held, negs, raw_embed) -> dict:
    """One arm: index the corpus with the transformed vectors, then score the three sets."""

    def embed(texts):
        return apply_fn(raw_embed(texts))

    dim = len(embed(["x"])[0])  # the store's width is the transform's output (rank for fd arms)

    with tempfile.TemporaryDirectory(prefix="keepfold-whit-", ignore_cleanup_errors=True) as tmp:
        idx = bs.make_vault(Path(tmp) / "vault", docs)
        semantic.vectors(idx, embed, dim)
        out = {"arm": name}
        for key, qs in (("dev", dev), ("held", held)):
            rows = bs.run(idx, qs, embed)
            out[key] = {
                r["id"]: bs.scores(r["got"], q["rel"]) for r, q in zip(rows, qs, strict=True)
            }
        out["held_top1"] = top1(idx, held, embed)
        out["neg_top1"] = top1(idx, negs, embed)
        semantic.release()
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)

    docs = bs.load("docs.jsonl")
    dev = bs.load("questions.jsonl")
    held = bs.load("heldout.jsonl")
    negs = bs.load("negatives-5dec.jsonl")
    raw_embed = bs.embedder(KEY)
    texts = [f"{d.get('title', '')}\n{d.get('text', '')}" for d in docs]
    raw_embed.corpus = np.asarray(raw_embed(texts), dtype=np.float32)  # the fit's data
    results = {}
    for name, fit in arms():
        apply_fn = fit(raw_embed.corpus)  # the fit sees the raw corpus only
        sets = {"docs": docs, "dev": dev, "held": held, "negs": negs, "raw_embed": raw_embed}
        results[name] = run_arm(name, apply_fn, **sets)
        print(f"{name}: done", flush=True)

    # checkpoint the raw per-arm scores: a failure in the summary must not lose a long run
    args.out.with_suffix(".arms.json").write_text(json.dumps(results, indent=1), encoding="utf-8")

    summary = {}
    # selection on dev: the fd config with the best dev mean nDCG@10
    fd = [n for n in results if n.startswith("fd-")]
    dev_ndcg = {n: statistics.fmean(_answerable(results[n]["dev"], "nDCG@10")) for n in fd}
    chosen = max(fd, key=lambda n: dev_ndcg[n])
    base = results["raw"]
    qids = sorted(q for q in base["held"] if "nDCG@10" in base["held"][q])  # answerable only
    base_nd = np.array([base["held"][q]["nDCG@10"] for q in qids])
    base_r10 = np.array([base["held"][q]["R@10"] for q in qids])
    pos_a = np.array([base["held_top1"][q] for q in qids])
    neg_a = np.array([base["neg_top1"][q] for q in sorted(base["neg_top1"])])
    for name in [chosen, f"abtt-k{ABTT_K}"]:
        r = results[name]
        nd = np.array([r["held"][q]["nDCG@10"] for q in qids])
        r10 = np.array([r["held"][q]["R@10"] for q in qids])
        pos_b = np.array([r["held_top1"][q] for q in qids])
        neg_b = np.array([r["neg_top1"][q] for q in sorted(r["neg_top1"])])
        nd_mean, nd_lb = bootstrap_mean_diff(nd - base_nd)
        r10_mean, r10_lb = bootstrap_mean_diff(r10 - base_r10)
        auc_mean, auc_lb = bootstrap_auc_diff(pos_a, neg_a, pos_b, neg_b)
        summary[name] = {
            "held_ndcg10": float(nd.mean()),
            "ndcg_diff": nd_mean,
            "ndcg_lb": nd_lb,
            "r10_diff": r10_mean,
            "r10_lb": r10_lb,
            "auc_raw": auc(pos_a, neg_a),
            "auc": auc(pos_b, neg_b),
            "auc_diff": auc_mean,
            "auc_lb": auc_lb,
            "clears_bar": bool(nd_lb >= 0.015 or (auc_lb >= 0.04 and r10_lb >= -0.005)),
        }
    out = {
        "chosen_fd": chosen,
        "dev_ndcg10": dev_ndcg,
        "summary": summary,
        "raw_held_ndcg10": float(base_nd.mean()),
        "n_held": len(qids),
        "n_negatives": len(neg_a),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
