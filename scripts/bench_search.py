"""Search benchmark (SEARCH4): the shipped hybrid recall over a trilingual fixture corpus.

The corpus is made up: tests/fixtures/bench/docs.jsonl (300 notes, saved AI-chat excerpts and
browsing visits, English, Hindi and Malayalam, script and romanised, June 2025 to "today",
2026-11-29) and questions.jsonl (100 questions with graded relevant ids: 2 = the answer,
1 = related). Each model gets a fresh vault in a temp dir: notes go to notes/, chats to
resources/ (an imported chat page: `Timeline:` with `Source:`), each visit to browse/ as one
page (title, site, channel, day). Every question runs through `semantic.recall` itself (limit
10, hops 1, as keepfold_recall) in each fusion mode: the shipped weighted sum at the shipped
MIN_COS floor and with no floor, and recall's eval-only reciprocal rank fusion (which does not
depend on a model's cosine scale); with no reranker, the shipped English one, and a
multilingual one. Date, earliest/latest and "what
did I watch" questions are path questions: chat routes them; here they only measure what
retrieval alone finds.

Reported: Recall@5, Recall@10, MRR@10, nDCG@10 overall and per lang/script/type, query p50/p95,
index build time, the model's disk size and the process's peak RAM. Each model runs in its own
child process so its peak RAM is its own. Models are fetched through fastembed from their
official Hugging Face repos into .bench/models (git-ignored; never ~/.keepfold); results go to
stdout and .bench/results/.

    uv run python scripts/bench_search.py [--models bge-small,e5-small] [--rerank none,en,m3]
                                          [--modes weighted@0.62,rrf@0] [--questions 100]
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from keepfold import semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "bench"
BENCH = ROOT / ".bench"
TODAY = "2026-11-29"
LIMIT = 10
MAX_GB = 2.5

# key: fastembed name, the query and passage prefixes the model card asks for, and for a model
# fastembed does not list, how to load its official ONNX export (add_custom_model)
MODELS = {
    "bge-small": {"name": "BAAI/bge-small-en-v1.5", "query": semantic.QUERY_PREFIX},
    "e5-small": {"name": "intfloat/multilingual-e5-small", "query": "query: ",
                 "passage": "passage: ",
                 "custom": {"pooling": "MEAN", "dim": 384, "gb": 0.47}},
    "minilm-ml": {"name": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"},
    "mpnet-ml": {"name": "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"},
    "bge-m3": {"name": "BAAI/bge-m3",
               "custom": {"pooling": "CLS", "dim": 1024, "gb": 2.27,
                          "extra": ["onnx/model.onnx_data"]}},
}
RERANKERS = {"none": None, "en": semantic.RERANK_MODEL, "m3": "BAAI/bge-reranker-v2-m3-int8"}
PATH_TYPES = ("date", "extreme", "watch")


def load(name: str) -> list[dict]:
    return [json.loads(line) for line in (FIXTURE / name).read_text("utf-8").splitlines()
            if line.strip()]


# ---- the fixture vault --------------------------------------------------------------------

def _page(root: Path, rel: str, fields: dict, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    fm = "".join(f"{k}: {json.dumps(v, ensure_ascii=False)}\n" for k, v in fields.items() if v)
    p.write_text(f"---\n{fm}---\n{body}\n", encoding="utf-8")


def make_vault(root: Path, docs: list[dict]) -> Index:
    """The corpus as vault pages, and the index over them."""
    for d in docs:
        head = f"# {d['title']}\n\n"
        if d["kind"] == "note":
            _page(root, f"notes/{d['id']}.md", {"title": d["title"], "date": d["day"]},
                  head + d["text"])
        elif d["kind"] == "chat":
            _page(root, f"resources/{d['id']}.md", {"title": d["title"]},
                  f"{head}Timeline: [[{d['day']}]] · Source: {d['source']} · Date: {d['day']}"
                  f"\n\n{d['text']}")
        else:  # a browsing visit: what the visits store knows of it
            line = " · ".join(f"{k}: {d[v]}" for k, v in
                              (("Site", "site"), ("Channel", "channel"), ("Day", "day")) if d[v])
            _page(root, f"browse/{d['id']}.md",
                  {"title": d["title"], "date": d["day"], "site": d["site"]}, head + line)
    v = Vault(root)
    return Index(v, Catalog.load(v))


# ---- running and scoring ------------------------------------------------------------------

def prefixed(embed, query: str = "", passage: str = ""):
    """`embed` with the model's own prefixes: semantic adds the bge query prefix to every
    query (`_rank`), so a text starting with it is a query and anything else a passage."""
    q = semantic.QUERY_PREFIX

    def f(texts):
        return embed([query + t[len(q):] if t.startswith(q) else passage + t for t in texts])
    return f


@contextlib.contextmanager
def patched(floor: float):
    """The cosine floor under test and the fixed "today" the recency boost counts from."""
    old = semantic.MIN_COS, semantic._today
    semantic.MIN_COS, semantic._today = floor, lambda: TODAY
    try:
        yield
    finally:
        semantic.MIN_COS, semantic._today = old


def run(idx: Index, questions: list[dict], embed, score=None,
        floor: float = semantic.MIN_COS, fuse: str = "weighted") -> list[dict]:
    """Each question through `semantic.recall`: {id, got (ranked ids), ms}."""
    out = []
    with patched(floor):
        semantic.recall(idx, "warm up", embed, LIMIT, rerank_with=score, fuse=fuse)
        for q in questions:
            t = time.perf_counter()
            hits = semantic.recall(idx, q["q"], embed, LIMIT, rerank_with=score, fuse=fuse)
            out.append({"id": q["id"], "got": [h["id"] for h in hits],
                        "ms": (time.perf_counter() - t) * 1000})
    return out


def scores(got: list[str], rel: dict[str, int]) -> dict[str, float]:
    hit = [rel.get(i, 0) for i in got[:LIMIT]]
    ideal = sorted(rel.values(), reverse=True)[:LIMIT]

    def dcg(gains):
        return sum((2 ** g - 1) / math.log2(r + 2) for r, g in enumerate(gains))
    first = next((r for r, g in enumerate(hit, 1) if g), None)
    return {"R@5": sum(1 for g in hit[:5] if g) / len(rel),
            "R@10": sum(1 for g in hit if g) / len(rel),
            "MRR@10": 1 / first if first else 0.0, "nDCG@10": dcg(hit) / dcg(ideal)}


METRICS = ("R@5", "R@10", "MRR@10", "nDCG@10")


def slices(q: dict) -> list[str]:
    """The groups a question counts in."""
    path = q["type"] in PATH_TYPES
    out = ["all", "path questions" if path else "retrieval questions", f"lang {q['lang']}",
           f"script {q['lang']}-{q['script']}", f"type {q['type']}" + (" (path)" if path else "")]
    return out


def summarise(rows: list[dict], questions: list[dict]) -> dict:
    """{slice: {metric: mean, "n": count}} plus latency."""
    by_id = {q["id"]: q for q in questions}
    groups: dict[str, list[dict]] = {}
    for r in rows:
        q = by_id[r["id"]]
        s = scores(r["got"], q["rel"])
        for g in slices(q):
            groups.setdefault(g, []).append(s)
    out = {g: {m: statistics.fmean(x[m] for x in v) for m in METRICS} | {"n": len(v)}
           for g, v in groups.items()}
    ms = sorted(r["ms"] for r in rows)
    out["latency"] = {"p50": statistics.median(ms),
                      "p95": ms[min(len(ms) - 1, math.ceil(0.95 * len(ms)) - 1)]}
    return out


# ---- one model (a child process) ----------------------------------------------------------

def _folder_mb(p: Path) -> float:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file() and not f.is_symlink()) / 2**20


def peak_mb() -> float:
    if sys.platform == "win32":
        from memory_probe import memory  # scripts/: the Windows process counters
        return memory()[2]
    import resource
    kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return kb / 2**20 if sys.platform == "darwin" else kb / 1024


def _gb(name: str) -> float | None:
    from fastembed import TextEmbedding
    from fastembed.rerank.cross_encoder import TextCrossEncoder
    for m in TextEmbedding.list_supported_models() + TextCrossEncoder.list_supported_models():
        if m["model"] == name:
            return m.get("size_in_GB")
    return None


def _fetch_note(name: str, gb: float | None) -> None:
    if gb is not None and gb > MAX_GB:
        raise SystemExit(f"{name}: {gb} GB is over the {MAX_GB} GB cap; skipped")
    print(f"loading {name} (~{gb} GB; fetched into {BENCH / 'models'} if missing)",
          file=sys.stderr, flush=True)


def embedder(key: str):
    from fastembed import TextEmbedding
    spec = MODELS[key]
    if c := spec.get("custom"):
        from fastembed.common.model_description import ModelSource, PoolingType
        if not any(m["model"] == spec["name"] for m in TextEmbedding.list_supported_models()):
            TextEmbedding.add_custom_model(
                spec["name"], pooling=PoolingType[c["pooling"]], normalization=True,
                sources=ModelSource(hf=spec["name"]), dim=c["dim"], size_in_gb=c["gb"],
                additional_files=c.get("extra"))
    _fetch_note(spec["name"], c["gb"] if c else _gb(spec["name"]))
    model = TextEmbedding(spec["name"], cache_dir=str(BENCH / "models" / key), cuda=False,
                          enable_cpu_mem_arena=semantic.ARENA)

    def embed(texts):
        import numpy as np
        return np.asarray(list(model.embed(list(texts))), dtype=np.float32)
    return prefixed(embed, spec.get("query", ""), spec.get("passage", ""))


def reranker(key: str):
    from fastembed.rerank.cross_encoder import TextCrossEncoder
    name = RERANKERS[key]
    _fetch_note(name, _gb(name))
    model = TextCrossEncoder(name, cache_dir=str(BENCH / "models" / f"rerank-{key}"),
                             cuda=False, enable_cpu_mem_arena=semantic.ARENA)
    return lambda query, texts: [float(x) for x in model.rerank(query, list(texts))]


def one_model(key: str, rerank: list[str], modes: list[str], questions: list[dict]) -> dict:
    docs = load("docs.jsonl")
    with tempfile.TemporaryDirectory(prefix="keepfold-bench-") as tmp:
        idx = make_vault(Path(tmp) / "vault", docs)
        before = peak_mb()
        embed = embedder(key)
        dim = len(embed(["x"])[0])
        t = time.perf_counter()
        semantic.vectors(idx, embed, dim)  # every chunk, as `keepfold model build`
        index_s = time.perf_counter() - t
        ram = peak_mb()  # the model and its index, before any reranker loads
        runs = []
        for rk in rerank:
            score = reranker(rk) if RERANKERS[rk] else None
            for mode in modes:
                fuse, floor = mode.split("@")
                rows = run(idx, questions, embed, score, float(floor), fuse)
                runs.append({"rerank": rk, "mode": mode, "rows": rows,
                             "summary": summarise(rows, questions)})
        return {"model": key, "name": MODELS[key]["name"], "dim": dim, "index_s": index_s,
                "disk_mb": _folder_mb(BENCH / "models" / key), "ram_mb": ram,
                "base_mb": before, "runs": runs}


# ---- the report ---------------------------------------------------------------------------

def _f(x: float) -> str:
    return f"{x:.3f}"


def report(results: list[dict], n_questions: int) -> str:
    out = [f"# Search benchmark, {datetime.now():%Y-%m-%d %H:%M}", "",
           f"{n_questions} questions over {len(load('docs.jsonl'))} documents; "
           f"{platform.platform()}, {os.cpu_count()} logical cores, CPU only. "
           f"Retrieval = the questions without date routing; path = date, earliest/latest "
           f"and watch questions (chat routes them; here retrieval alone).", "",
           "## Overall", "",
           "| model | fusion@floor | rerank | R@5 | R@10 | MRR@10 | nDCG@10 | nDCG all | nDCG path "
           "| p50 ms | p95 ms | index s | disk MB | peak RAM MB |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        for run_ in r["runs"]:
            s = run_["summary"]
            ret = s.get("retrieval questions", s["all"])
            out.append(f"| {r['model']} | {run_['mode']} | {run_['rerank']} | "
                       + " | ".join(_f(ret[m]) for m in METRICS)
                       + f" | {_f(s['all']['nDCG@10'])} | "
                       f"{_f(s['path questions']['nDCG@10']) if 'path questions' in s else '-'}"
                       f" | {s['latency']['p50']:.0f} | {s['latency']['p95']:.0f} | "
                       f"{r['index_s']:.1f} | {r['disk_mb']:.0f} | {r['ram_mb']:.0f} |")
    out += ["", f"Peak RAM is the whole process (Python and Keepfold about "
            f"{results[0]['base_mb']:.0f} MB before a model loads), with no reranker loaded.",
            ""]
    for r in results:
        out += [f"## {r['model']} ({r['name']}, {r['dim']} dims): nDCG@10 / R@10 per slice", ""]
        cols = [f"{x['mode']}, {x['rerank']}" for x in r["runs"]]
        out += ["| slice | n | " + " | ".join(cols) + " |", "|---|---|" + "---|" * len(cols)]
        names = sorted(r["runs"][0]["summary"], key=lambda g: (g != "all", g))
        for g in names:
            if g == "latency":
                continue
            cells = [f"{_f(x['summary'][g]['nDCG@10'])} / {_f(x['summary'][g]['R@10'])}"
                     for x in r["runs"]]
            out.append(f"| {g} | {r['runs'][0]['summary'][g]['n']} | " + " | ".join(cells) + " |")
        out.append("")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--models", default=",".join(MODELS))
    ap.add_argument("--rerank", default="none,en,m3")
    ap.add_argument("--modes", default=f"weighted@{semantic.MIN_COS},weighted@0,rrf@0",
                    help="fusion@cosine floor, comma separated")
    ap.add_argument("--questions", type=int, default=0, help="only the first N (0: all)")
    ap.add_argument("--one", help=argparse.SUPPRESS)  # a child process: one model, JSON out
    a = ap.parse_args()
    questions = load("questions.jsonl")[:a.questions or None]
    rerank, modes = a.rerank.split(","), a.modes.split(",")
    if a.one:
        print(json.dumps(one_model(a.one, rerank, modes, questions)))
        return
    with tempfile.TemporaryDirectory(prefix="keepfold-bench-home-") as home:
        # the child never sees the real home: no ~/.keepfold, no Hugging Face token or cache
        env = os.environ | {"HOME": home, "USERPROFILE": home, "HF_HUB_DISABLE_TELEMETRY": "1",
                            "HF_HOME": str(BENCH / "hf"), "PYTHONIOENCODING": "utf-8"}
        results = []
        for key in a.models.split(","):
            p = subprocess.run([sys.executable, __file__, "--one", key, "--rerank", a.rerank,
                                "--modes", a.modes, "--questions", str(a.questions)],
                               env=env, stdout=subprocess.PIPE, text=True, encoding="utf-8")
            if p.returncode:
                print(f"{key}: failed (exit {p.returncode}); left out", file=sys.stderr)
                continue
            results.append(json.loads(p.stdout.strip().splitlines()[-1]))
    if not results:
        raise SystemExit("no model ran")
    md = report(results, len(questions))
    print(md)
    (BENCH / "results").mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
    (BENCH / "results" / f"search-{stamp}.md").write_text(md + "\n", encoding="utf-8")
    (BENCH / "results" / f"search-{stamp}.json").write_text(json.dumps(results), encoding="utf-8")
    print(f"\nwritten to {BENCH / 'results'}/search-{stamp}.md and .json", file=sys.stderr)


if __name__ == "__main__":
    main()
