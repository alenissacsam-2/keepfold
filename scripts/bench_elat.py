"""E-LAT (docs/benchmarks/prereg/E-LAT.md): keepfold_prime warm latency at 50,000 pages, A/B.

    uv run python scripts/bench_elat.py gen   --vault V [--pages 50000]
    uv run python scripts/bench_elat.py build --vault V --home H     (index, name keys, hot entries)
    uv run python scripts/bench_elat.py run   --vault V --home H --out F.json [--set val|prof|all]
                                              [--stages] [--exact] [--fast]

`PYTHONPATH=<tree>/src` picks the tree under test (the A side is a `git archive` of origin/main).
Synthetic data only (`bench_scale_vault`); the HOME is a throwaway folder, never the real one.
`run` times `keepfold_prime` warm over the 50 profiling or the 50 validation queries and, with
`--exact`, writes the ranked ids and scores of `recall` and of the FTS5 read for the equality check.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _home(h: Path) -> None:
    h.mkdir(parents=True, exist_ok=True)
    for var in ("HOME", "USERPROFILE"):
        os.environ[var] = str(h)
    for var in ("APPDATA", "LOCALAPPDATA"):
        os.environ[var] = str(h / var)
    Path.home = classmethod(lambda cls: h)  # type: ignore[method-assign]


def queries(which: str) -> list[str]:
    from bench_scale_vault import _queries

    qs = _queries(100)
    return {"prof": qs[:50], "val": qs[50:], "all": qs}[which]


def _core(vault: Path):
    from keepfold.mcp_server import Keepfold
    from keepfold.vault import Vault

    return Keepfold(Vault(vault))


def gen(vault: Path, pages: int) -> None:
    from bench_scale_vault import scale_vault

    if vault.exists():
        shutil.rmtree(vault)
    vault.mkdir(parents=True)
    scale_vault(vault, pages)


def build(vault: Path) -> None:
    """Index, name keys, then hot entries to a fixed point (the scan thread's step, in line)."""
    from keepfold import graph, hot

    core = _core(vault)
    core.keepfold_find(queries("all")[0])
    graph.fill(core.index._store)
    if (th := graph._FILLS.get(id(core.index._store))) is not None:
        th.join()
    store = core.index._store
    stop = threading.Event()
    for rnd in range(6):
        for q in queries("all"):
            core.keepfold_prime(f"what do I know about {q}?")
        steps = 0
        while store.hot.step(stop) and steps < 500:
            steps += 1
        print(f"round {rnd}: {steps} hot steps, want={len(store.hot._want)}", flush=True)
        if not store.hot._want and steps == 0:
            break
    with store.lock:
        n, size = store.db.execute(
            "SELECT count(*), coalesce(sum(length(r) + length(f)), 0) FROM hot"
        ).fetchone()
    print(json.dumps({"hot_entries": n, "hot_bytes": size, "hot_df": hot.hot_df(50000)}))


def _stage_timers(core) -> dict:
    """Wrap the stages' functions; the per-call seconds add up in the dict."""
    from keepfold import hot as hotmod
    from keepfold.index import Index
    from keepfold.semantic import keyword_arm, rank

    acc: dict[str, float] = defaultdict(float)

    def wrap(obj, name, label):
        fn = getattr(obj, name)

        def timed(*a, **k):
            t = time.perf_counter()
            try:
                return fn(*a, **k)
            finally:
                acc[label] += time.perf_counter() - t

        setattr(obj, name, timed)

    wrap(Index, "fts_scores", "fts_scores")
    wrap(hotmod.Hot, "scores", "hot.scores")
    wrap(keyword_arm, "_scaled", "kw_scaled")
    wrap(keyword_arm, "_phonetic", "phonetic")
    wrap(rank, "_start_scoring", "start_scoring")
    wrap(rank, "_score_candidates", "score_candidates")
    wrap(rank, "_rank", "rank")
    return acc


def run(vault: Path, which: str, stages: bool, exact: bool, fast: bool) -> dict:
    from keepfold import logwriter

    core = _core(vault)
    qs = queries(which)
    if fast:
        from bench_scale_env import DIM, FastEmbed

        from keepfold import semantic

        semantic._embedder = embed = FastEmbed()
        t = time.perf_counter()
        semantic.vectors(core.index, embed, DIM)  # the vector store built once (random vectors)
        print(f"vectors {time.perf_counter() - t:.1f} s", flush=True)
    acc = _stage_timers(core) if stages else None
    core.keepfold_find(qs[0])
    core.keepfold_prime(f"what do I know about {qs[0]}?")
    logwriter.flush()
    times, per_stage, ctx = [], [], hashlib.sha256()
    for q in qs:
        if acc is not None:
            acc.clear()
        t = time.perf_counter()
        out = core.keepfold_prime(f"what do I know about {q}?")
        times.append((time.perf_counter() - t) * 1000)
        ctx.update(out["context"].encode())
        if acc is not None:
            per_stage.append({k: v * 1000 for k, v in acc.items()})
        logwriter.flush()
    res: dict = {"ms": times, "ctx_sha": ctx.hexdigest()}
    if stages:
        res["stages"] = per_stage
    if exact:
        res["exact"] = _exact(core, qs)
    return res


def _exact(core, qs: list[str]) -> dict:
    """Per query: the FTS5 read of the keyword arm (ids and scores, as `_keyword` gets them) and
    the ids and scores of `recall`'s top 8."""
    from keepfold.semantic import keyword_arm, query_words

    out = {}
    for q in qs:
        terms = query_words._terms(f"what do I know about {q}?")
        got = core.index.fts_scores(f"({' OR '.join(terms)})") if terms else []
        got.sort(key=lambda x: (x[1], x[0]))
        top = got[:40]
        from keepfold.index import BM25

        with core.index._store.lock:
            sql_top = core.index._store.db.execute(
                f"SELECT id, {BM25} FROM fts WHERE fts MATCH ? ORDER BY {BM25}, id LIMIT 40",
                (f"({' OR '.join(terms)})",),
            ).fetchall()
        kw = keyword_arm._keyword(core.index, f"what do I know about {q}?")
        hits = core.keepfold_recall(f"what do I know about {q}?", limit=8).get("hits", [])
        out[q] = {
            "bm25_top": top,
            "sql_top": sql_top,
            "n": len(got),
            "kw_sample": sorted(kw.items(), key=lambda x: (-x[1], x[0]))[:40],
            "recall": [(h.get("id"), h.get("score")) for h in hits],
        }
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=("gen", "build", "run"))
    ap.add_argument("--vault", type=Path, required=True)
    ap.add_argument("--home", type=Path)
    ap.add_argument("--pages", type=int, default=50000)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--set", default="val", choices=("val", "prof", "all"))
    ap.add_argument("--stages", action="store_true")
    ap.add_argument("--exact", action="store_true")
    ap.add_argument("--fast", action="store_true")
    a = ap.parse_args()
    if a.what == "gen":
        gen(a.vault, a.pages)
        return
    _home(a.home)
    import keepfold

    print("tree", Path(keepfold.__file__).parent, flush=True)
    if a.what == "build":
        build(a.vault)
        return
    res = run(a.vault, a.set, a.stages, a.exact, a.fast)
    a.out.write_text(json.dumps(res), encoding="utf-8")
    ms = sorted(res["ms"])
    print(f"p50 {ms[len(ms) // 2]:.1f}  p95 {ms[int(len(ms) * 0.95) - 1]:.1f}  max {ms[-1]:.1f}")


if __name__ == "__main__":
    main()
