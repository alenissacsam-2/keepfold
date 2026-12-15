"""R58 T4u: the gates of the USearch tier (plan 5.2 and 2.3), on synthetic and planted data only.

    uv run --extra ann python scripts/bench_ann.py synthetic --rows 2000000 [--out DIR]
    uv run --extra ann python scripts/bench_ann.py planted --pages 50000 --tmp <temp dir>
        [--out DIR]    (KEEPFOLD_BENCH_MODELS=.bench/models)

synthetic  clustered unit vectors (384 dimensions, one chunk row = one page) go into an index
           built with the tier's own parameters; prints build time, index bytes, search ms and the
           candidate recall@50 against an exact float32 scan (gate 1 at the row count).
planted    a rich vault of --pages pages with the bench_search corpus planted in it, embedded with
           bge-small from .bench/models (no download), the tier built from vectors.db through
           `ann_usearch.build`; then the gates: candidate recall@50 against exact over the fixture
           questions and 1,000 synthetic queries (1), nDCG@10 and recall@50 of the whole ranking
           through the tier against exact (2 and 3), and a rebuild that gives the same ranking.

Every line is timed on a loaded machine unless the caller says otherwise: note the load.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))


def _out(d: Path | None, name: str, row: dict) -> None:
    print(json.dumps(row))
    if d:
        d.mkdir(parents=True, exist_ok=True)
        with open(d / name, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row) + "\n")


def _pct(xs, p):
    return float(np.percentile(xs, p))


def _synthetic_index(rows: int, dim: int, tmp: Path, rng: np.random.Generator):
    """Fill a memory-mapped matrix with clustered unit vectors and build the index over it.

    Returns (matrix file, matrix, index, seconds spent adding to the index)."""
    from usearch.index import Index

    from keepfold import ann_usearch as au

    tmp.mkdir(parents=True, exist_ok=True)
    f = tmp / f"synthetic-{rows}.npy"
    centers = rng.normal(size=(max(100, rows // 1000), dim)).astype(np.float32)
    centers /= np.linalg.norm(centers, axis=1, keepdims=True)
    mat = np.lib.format.open_memmap(f, mode="w+", dtype=np.float32, shape=(rows, dim))
    index = Index(
        ndim=dim,
        metric="cos",
        dtype="i8",
        connectivity=au.CONNECTIVITY,
        expansion_add=au.EXPANSION_ADD,
        expansion_search=au.EXPANSION_SEARCH,
    )
    build = 0.0
    for a in range(0, rows, au.BLOCK):
        b = min(rows, a + au.BLOCK)
        c = centers[rng.integers(0, len(centers), b - a)]
        v = c + 0.45 * rng.normal(size=(b - a, dim)).astype(np.float32) / np.sqrt(dim)
        mat[a:b] = v / np.linalg.norm(v, axis=1, keepdims=True)
        t = time.perf_counter()
        index.add(np.arange(a, b, dtype=np.uint64), mat[a:b])
        build += time.perf_counter() - t
    mat.flush()
    return f, mat, index, build


def _exact_top(qs: np.ndarray, mat, rows: int, k: int) -> tuple[np.ndarray, np.ndarray]:
    """One blocked pass: the exact top k ids and scores of every query."""
    top = np.zeros((len(qs), k), np.int64)
    best = np.full((len(qs), k), -2.0, np.float32)
    for a in range(0, rows, 100_000):
        blk = qs @ np.asarray(mat[a : a + 100_000]).T
        cand = np.concatenate([best, blk], axis=1)
        ids = np.concatenate(
            [top, np.broadcast_to(np.arange(a, a + blk.shape[1]), blk.shape)], axis=1
        )
        o = np.argpartition(-cand, k - 1, axis=1)[:, :k]
        best, top = np.take_along_axis(cand, o, 1), np.take_along_axis(ids, o, 1)
    return top, best


def synthetic(
    rows: int,
    out: Path | None,
    *,
    dim: int = 384,
    queries: int = 200,
    k: int = 50,
    tmp: Path = Path("ann-bench"),
) -> None:
    """The matrix lives in a memory-mapped file under `tmp` (3 GB at 2M rows), so the run needs
    little RAM beyond the index (0.8 GB at 2M rows); the exact top k is one blocked pass."""
    from keepfold import ann_usearch as au

    rng = np.random.default_rng(7)
    f, mat, index, build = _synthetic_index(rows, dim, tmp, rng)
    qi = rng.integers(0, rows, queries)
    qs = mat[qi] + 0.2 * rng.normal(size=(queries, dim)).astype(np.float32) / np.sqrt(dim)
    qs /= np.linalg.norm(qs, axis=1, keepdims=True)
    k2 = 40  # what `_rank` asks at limit 10: RANK_K x limit pages
    top, best = _exact_top(qs, mat, rows, k)
    ms, rec, rec_k = [], [], []
    for n, q in enumerate(qs):
        t = time.perf_counter()
        got = set(index.search(q, au.CHUNKS_PER_PAGE * k).keys.tolist())
        ms.append((time.perf_counter() - t) * 1000)
        rec.append(len(got & set(top[n].tolist())) / k)
        got = set(index.search(q, au.CHUNKS_PER_PAGE * k2).keys.tolist())
        near = top[n][np.argsort(-best[n])[:k2]] if k2 <= k else top[n]
        rec_k.append(len(got & set(near.tolist())) / k2)
    mb = index.memory_usage / 1e6
    del mat
    f.unlink(missing_ok=True)
    _out(
        out,
        "synthetic.jsonl",
        {
            "mode": "synthetic",
            "rows": rows,
            "dim": dim,
            "build_s": round(build, 1),
            "index_mb": round(mb, 1),
            "search_ms_p50": round(_pct(ms, 50), 2),
            "search_ms_p95": round(_pct(ms, 95), 2),
            "recall@50": round(statistics.mean(rec), 4),
            "recall@40_at_limit10": round(statistics.mean(rec_k), 4),
            "queries": queries,
            "load": os.environ.get("BENCH_LOAD", "unrecorded"),
        },
    )


def _cand_recall(mx, tier, vecs: list, k: int) -> tuple[float, float, float]:
    """Share of the exact top k the tier's candidates hold, and the candidate p50 and p95 in ms."""
    out_, ms = [], []
    for q in vecs:
        want = {p for p, _, _ in mx.score(q, k)}
        tt = time.perf_counter()
        got = set(tier.candidates(q, k))
        ms.append((time.perf_counter() - tt) * 1000)
        out_.append(len(got & want) / len(want))
    return statistics.mean(out_), _pct(ms, 50), _pct(ms, 95)


def _query_vectors(mx, embed, qs: list[dict], dim: int) -> tuple[list, list]:
    """Unit query vectors: 1000 jittered copies of stored vectors, and the questions embedded."""
    live = np.flatnonzero(np.repeat(mx._st.alive, mx._st.n))
    rng = np.random.default_rng(3)
    synth = []
    for r in rng.choice(live, 1000, replace=False):
        q = np.asarray(mx._st.arr[r]) + 0.1 * rng.normal(size=dim).astype(np.float32) / np.sqrt(dim)
        synth.append(q / np.linalg.norm(q))
    real = []
    for q in qs:
        e = np.asarray(embed([q["q"]])[0], np.float32)
        real.append(e / np.linalg.norm(e))
    return synth, real


def _ranking(bs, semantic, idx, embed, *, name: str, qs: list[dict]):
    """(mean recall@50, mean nDCG@10, the top-50 ids per question) of the current tier."""
    r50, nd, tops = [], [], []
    with bs.patched(name):
        semantic.recall(idx, "warm up", embed, 50, near=True)
        for q in qs:
            got = [h["id"] for h in semantic.recall(idx, q["q"], embed, 50, near=True)]
            tops.append(got)
            r50.append(sum(1 for i in q["rel"] if i in got[:50]) / len(q["rel"]))
            nd.append(bs.scores(got, q["rel"])["nDCG@10"])
    return statistics.mean(r50), statistics.mean(nd), tops


def planted(pages: int, tmp: Path, out: Path | None) -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    import bench_scale as bsc
    import bench_search as bs

    from keepfold import ann, ann_usearch, semantic, vecmap
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.vault import Vault

    tmp.mkdir(parents=True, exist_ok=True)
    bsc._home(tmp)
    root = bsc._vault(tmp)
    bsc.RICH["on"], bsc.RICH["plant"] = True, bsc.RICH["plant"] or bs.FIXTURE
    bsc._fill(root, pages)
    embed = bs.embedder("bge-small")
    name = bs.MODELS["bge-small"]["name"]
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    dim = len(embed(["x"])[0])
    t = time.perf_counter()
    semantic.vectors(idx, embed, dim)
    embed_s = time.perf_counter() - t
    (db,) = [p for p in semantic.stores(root)]
    mx = vecmap.Matrix.open(db, dim)
    mx.sync()
    rows_n = mx.rows
    t = time.perf_counter()
    ann_usearch.build(db, dim)
    build_s = time.perf_counter() - t
    path = ann._file(ann.base(db))
    qs = [q for q in bs.load("questions.jsonl") + bs.load("heldout.jsonl") if q["rel"]]
    tier = ann_usearch.TIER
    stamp = mx._need(fresh=True).stamp()
    assert tier.ready(path, stamp)
    synth, real = _query_vectors(mx, embed, qs, dim)
    g1_real, p50, p95 = _cand_recall(mx, tier, real, 50)
    g1_synth, _, _ = _cand_recall(mx, tier, synth, 50)
    g1_all = (g1_real * len(real) + g1_synth * len(synth)) / (len(real) + len(synth))

    ann._TIERS.clear()
    old = ann.EXACT_LIMIT_ROWS
    ann.EXACT_LIMIT_ROWS = 10**9
    ex50, exnd, extops = _ranking(bs, semantic, idx, embed, name=name, qs=qs)
    ann.EXACT_LIMIT_ROWS = 0
    ann.register(ann.APPROX, tier)
    a50, annd, atops = _ranking(bs, semantic, idx, embed, name=name, qs=qs)
    same_rank = sum(a[:10] == b[:10] for a, b in zip(atops, extops, strict=True))
    ann_usearch.build(db, dim)  # rebuild from vectors.db
    r50, rnd, rtops = _ranking(bs, semantic, idx, embed, name=name, qs=qs)
    same_rebuild = sum(a[:10] == b[:10] for a, b in zip(atops, rtops, strict=True))
    ann.EXACT_LIMIT_ROWS = old
    _out(
        out,
        "planted.jsonl",
        {
            "mode": "planted",
            "pages": pages,
            "chunk_rows": rows_n,
            "questions": len(qs),
            "embed_s": round(embed_s, 1),
            "build_s": round(build_s, 1),
            "index_mb": round(path.stat().st_size / 1e6, 1),
            "gate1_recall@50_real": round(g1_real, 4),
            "gate1_recall@50_synthetic": round(g1_synth, 4),
            "gate1_recall@50_all": round(g1_all, 4),
            "cand_ms_p50": round(p50, 2),
            "cand_ms_p95": round(p95, 2),
            "exact_recall@50": round(ex50, 4),
            "tier_recall@50": round(a50, 4),
            "exact_ndcg10": round(exnd, 4),
            "tier_ndcg10": round(annd, 4),
            "gate2_ndcg_drop": round(exnd - annd, 4),
            "top10_same_as_exact": f"{same_rank}/{len(qs)}",
            "rebuild_top10_same": f"{same_rebuild}/{len(qs)}",
            "rebuild_ndcg10": round(rnd, 4),
            "load": os.environ.get("BENCH_LOAD", "unrecorded"),
        },
    )
    semantic.release()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mode", choices=("synthetic", "planted"))
    ap.add_argument("--rows", type=int, default=2_000_000)
    ap.add_argument("--pages", type=int, default=50_000)
    ap.add_argument(
        "--tmp", type=Path, default=Path(os.environ.get("KEEPFOLD_BENCH_TMP", "") or "ann-bench")
    )
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    if a.mode == "synthetic":
        synthetic(a.rows, a.out, tmp=a.tmp)
    else:
        planted(a.pages, a.tmp / f"planted-{a.pages}-{os.getpid()}", a.out)


if __name__ == "__main__":
    main()
