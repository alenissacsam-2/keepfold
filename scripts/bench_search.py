"""Search benchmark (SEARCH4): the shipped hybrid recall over a trilingual fixture corpus.

The corpus is made up: tests/fixtures/bench/docs.jsonl (312 notes, saved AI-chat excerpts and
browsing visits, English, Hindi and Malayalam, script and romanised, two in Arabic, June 2025 to
"today", 2026-11-29) and questions.jsonl (116 questions with graded relevant ids: 2 = the answer,
1 = related; an adversarial slice includes zero-hit questions with no relevant id at all).
Each model gets a fresh vault in a temp dir: notes go to notes/, chats to resources/ (an
imported chat page: `Timeline:` with `Source:`), each visit to browse/ as one page (title, site,
channel, day). Every question runs through `semantic.recall` itself (limit 10, hops 1, as
keepfold_recall) in each fusion mode, the model being semantic's active one (its FUSION entry):
the shipped weighted sum with the model's own floor and weights (`weighted`), with another floor
(`weighted@0`), or recall's eval-only reciprocal rank fusion (`rrf@0`, which does not depend on
a model's cosine scale); with no reranker, the
shipped English one (`en`) or a multilingual one (`m3`). The `bm25` "model" is recall without
an embedder: the FTS5/BM25 side alone. Date, earliest/latest and "what did I watch" questions
are path questions: chat routes them; here they only measure what retrieval alone finds.

Reported per slice (lang, script, type): Recall@5, Recall@10, MRR@10, nDCG@10 and, for the
zero-hit questions, Empty (the share answered with no hits); per model: download size, peak
RAM, index time per 1,000 documents, query p50/p95. Each model runs in its own child process so
its peak RAM is its own. Models are fetched through fastembed from Hugging Face into
.bench/models (git-ignored; never ~/.keepfold); results go to stdout and .bench/results/.

    uv run python scripts/bench_search.py [--models bm25,bge-small,e5-small] [--rerank none,en]
                                          [--modes weighted,rrf@0] [--questions 110]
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

# key: the Hugging Face repo, the query and passage prefixes the model card asks for, and for a
# model fastembed does not list, how to load its ONNX export (add_custom_model); `mrl` keeps
# only the leading dimensions (Matryoshka). name None: no embedder, keyword search only.
MODELS = {
    "bm25": {"name": None},
    "bge-small": {"name": "BAAI/bge-small-en-v1.5", "query": semantic.QUERY_PREFIX},
    "e5-small": {"name": "intfloat/multilingual-e5-small", "query": "query: ",
                 "passage": "passage: ",
                 "custom": {"pooling": "MEAN", "dim": 384, "gb": 0.47}},
    "potion-ml": {"name": "minishlab/potion-multilingual-128M"},
    "arctic-m2": {"name": "Snowflake/snowflake-arctic-embed-m-v2.0", "query": "query: ",
                  "custom": {"pooling": "CLS", "dim": 768, "gb": 0.31,
                             "file": "onnx/model_int8.onnx"}},
    "gemma2": {"name": "onnx-community/embeddinggemma-2-ONNX",
               "query": "task: search result | query: ", "passage": "title: none | text: ",
               "custom": {"pooling": "DISABLED", "dim": 768, "gb": 0.17,
                          "file": "onnx/model_q4.onnx", "extra": ["onnx/model_q4.onnx_data"],
                          "output": "sentence_embedding", "max_len": 2048,
                          "empty": ["image_features", "video_features", "audio_features"]}},
    "bge-m3": {"name": "BAAI/bge-m3",
               "custom": {"pooling": "DISABLED", "dim": 1024, "gb": 2.27,
                          "extra": ["onnx/model.onnx_data"], "output": "sentence_embedding"}},
    # measured once (no Malayalam in their card); kept so the numbers can be redone
    "minilm-ml": {"name": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"},
    "mpnet-ml": {"name": "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"},
}
MODELS["gemma2-256"] = MODELS["gemma2"] | {"mrl": 256}
DEFAULT_MODELS = "bm25,bge-small,e5-small,potion-ml,arctic-m2,gemma2,gemma2-256,bge-m3"
RERANKERS = {"none": None, "en": semantic.RERANK_MODEL, "m3": "BAAI/bge-reranker-v2-m3-int8"}
PATH_TYPES = ("date", "extreme", "watch")
METRICS = ("R@5", "R@10", "MRR@10", "nDCG@10")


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

def prefixed(embed, query: str = "", passage: str = "", mrl: int = 0):
    """`embed` with the model's own prefixes: semantic adds the bge query prefix to every
    query (`_rank`), so a text starting with it is a query and anything else a passage. With
    `mrl`, only the leading dimensions (semantic normalises the rows again)."""
    q = semantic.QUERY_PREFIX

    def f(texts):
        v = embed([query + t[len(q):] if t.startswith(q) else passage + t for t in texts])
        return v[:, :mrl] if mrl else v
    return f


@contextlib.contextmanager
def patched(name: str | None, floor: float | None = None):
    """Model `name` as semantic's active model (its FUSION entry; None: no embedder), with
    `floor` as its cosine floor (None: its own), and the fixed "today" recency counts from."""
    old = semantic._model_name, semantic._today, dict(semantic.FUSION)
    semantic._model_name, semantic._today = (lambda: name), (lambda: TODAY)
    if floor is not None:
        semantic.FUSION[name] = semantic.fusion()._replace(floor=floor)
    try:
        yield
    finally:
        semantic._model_name, semantic._today = old[:2]
        semantic.FUSION.clear()
        semantic.FUSION.update(old[2])


def run(idx: Index, questions: list[dict], embed, score=None,
        floor: float | None = None, fuse: str = "weighted",
        chats: bool = False, name: str | None = None) -> list[dict]:
    """Each question through `semantic.recall`: {id, got (ranked ids), ms}."""
    out = []
    with patched(name, floor):
        semantic.recall(idx, "warm up", embed, LIMIT, rerank_with=score, fuse=fuse, chats=chats)
        for q in questions:
            t = time.perf_counter()
            hits = semantic.recall(idx, q["q"], embed, LIMIT, rerank_with=score, fuse=fuse,
                                   chats=chats)
            out.append({"id": q["id"], "got": [h["id"] for h in hits],
                        "ms": (time.perf_counter() - t) * 1000})
    return out


def scores(got: list[str], rel: dict[str, int]) -> dict[str, float]:
    """The ranking metrics; a zero-hit question (no relevant id) scores only Empty."""
    if not rel:
        return {"Empty": float(not got)}
    hit = [rel.get(i, 0) for i in got[:LIMIT]]
    ideal = sorted(rel.values(), reverse=True)[:LIMIT]

    def dcg(gains):
        return sum((2 ** g - 1) / math.log2(r + 2) for r, g in enumerate(gains))
    first = next((r for r, g in enumerate(hit, 1) if g), None)
    return {"R@5": sum(1 for g in hit[:5] if g) / len(rel),
            "R@10": sum(1 for g in hit if g) / len(rel),
            "MRR@10": 1 / first if first else 0.0, "nDCG@10": dcg(hit) / dcg(ideal)}


def slices(q: dict) -> list[str]:
    """The groups a question counts in; even-numbered ids fit the fusion (semantic.FUSION),
    odd ones are held out."""
    path = q["type"] in PATH_TYPES
    half = "fit (even ids)" if int(q["id"].rsplit("-", 1)[1]) % 2 == 0 else "held out (odd ids)"
    return ["all", half, "path questions" if path else "retrieval questions",
            f"lang {q['lang']}", f"{half}, lang {q['lang']}",
            f"script {q['lang']}-{q['script']}", f"type {q['type']}" + (" (path)" if path else "")]


def summarise(rows: list[dict], questions: list[dict]) -> dict:
    """{slice: {metric: mean over the questions that have it, "n": count}} plus latency."""
    by_id = {q["id"]: q for q in questions}
    groups: dict[str, list[dict]] = {}
    for r in rows:
        q = by_id[r["id"]]
        s = scores(r["got"], q["rel"])
        for g in slices(q):
            groups.setdefault(g, []).append(s)
    out = {}
    for g, v in groups.items():
        out[g] = {"n": len(v)}
        for m in (*METRICS, "Empty"):
            if xs := [x[m] for x in v if m in x]:
                out[g][m] = statistics.fmean(xs)
    ms = sorted(r["ms"] for r in rows)
    out["latency"] = {"p50": statistics.median(ms),
                      "p95": ms[min(len(ms) - 1, math.ceil(0.95 * len(ms)) - 1)]}
    return out


# ---- one model (a child process) ----------------------------------------------------------

def _cache(name: str) -> Path:
    return BENCH / "models" / name.replace("/", "--")


def _folder_mb(p: Path) -> float:
    """The model's files once: Hugging Face's cache can hold a file twice (a blob and a
    snapshot copy where Windows has no symlinks).
    shortcut: files over 1 MB of equal size count once; exact enough for model weights."""
    sizes = [f.stat().st_size for f in p.rglob("*") if f.is_file() and not f.is_symlink()]
    return (sum(s for s in sizes if s <= 2**20) + sum({s for s in sizes if s > 2**20})) / 2**20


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
    print(f"loading {name} (~{gb} GB; fetched into {_cache(name)} if missing)",
          file=sys.stderr, flush=True)


def embedder(key: str):
    from fastembed import TextEmbedding
    spec = MODELS[key]
    if c := spec.get("custom"):
        from fastembed.common.model_description import ModelSource, PoolingType
        if not any(m["model"] == spec["name"] for m in TextEmbedding.list_supported_models()):
            TextEmbedding.add_custom_model(
                spec["name"], pooling=PoolingType[c["pooling"]], normalization=True,
                sources=ModelSource(hf=spec["name"]), dim=c["dim"],
                model_file=c.get("file", "onnx/model.onnx"), size_in_gb=c["gb"],
                additional_files=c.get("extra"), output_name=c.get("output"))
    _fetch_note(spec["name"], c["gb"] if c else _gb(spec["name"]))
    def load_model():
        return TextEmbedding(spec["name"], cache_dir=str(_cache(spec["name"])), cuda=False,
                             enable_cpu_mem_arena=semantic.ARENA)
    try:
        model = load_model()
    except ValueError:
        if not (c and c.get("max_len")):
            raise
        # the export's tokenizer_config.json names no model_max_length, which fastembed needs
        for p in _cache(spec["name"]).glob("models--*/snapshots/*/tokenizer_config.json"):
            p.write_text(json.dumps(json.loads(p.read_text("utf-8"))
                                    | {"model_max_length": c["max_len"]}), encoding="utf-8")
        model = load_model()
    import numpy as np
    if c and c.get("empty"):  # a multimodal graph: text only, so no image, video or audio rows
        inner = model.model
        pre = inner._preprocess_onnx_input
        inner._preprocess_onnx_input = lambda feed, **kw: pre(feed, **kw) | {
            n: np.zeros((0, 512), np.float32) for n in c["empty"]}

    def embed(texts):
        return np.asarray(list(model.embed(list(texts))), dtype=np.float32)
    return prefixed(embed, spec.get("query", ""), spec.get("passage", ""), spec.get("mrl", 0))


def reranker(key: str):
    from fastembed.rerank.cross_encoder import TextCrossEncoder
    name = RERANKERS[key]
    _fetch_note(name, _gb(name))
    model = TextCrossEncoder(name, cache_dir=str(_cache(name)), cuda=False,
                             enable_cpu_mem_arena=semantic.ARENA)
    return lambda query, texts: [float(x) for x in model.rerank(query, list(texts))]


def one_model(key: str, rerank: list[str], modes: list[str], questions: list[dict],
              chats: bool = False) -> dict:
    docs = load("docs.jsonl")
    name = MODELS[key]["name"]
    with tempfile.TemporaryDirectory(prefix="keepfold-bench-") as tmp:
        idx = make_vault(Path(tmp) / "vault", docs)
        before = peak_mb()
        embed, dim, chunks, index_s = None, 0, 0, 0.0
        if name:
            embed = embedder(key)
            dim = len(embed(["x"])[0])
            t = time.perf_counter()
            chunks = len(semantic.vectors(idx, embed, dim)[1])  # every chunk, as `model build`
            index_s = time.perf_counter() - t
        else:  # one mode is enough: with no embedder the floor and the fusion change nothing
            modes = modes[:1]
        ram = peak_mb()  # the model and its index, before any reranker loads
        runs = []
        for rk in rerank:
            score = reranker(rk) if RERANKERS[rk] else None
            for mode in modes:
                fuse, _, floor = mode.partition("@")
                rows = run(idx, questions, embed, score, float(floor) if floor else None, fuse,
                           chats, name)
                runs.append({"rerank": rk, "mode": mode, "rows": rows,
                             "summary": summarise(rows, questions)})
        return {"model": key, "name": name or "FTS5 BM25 only", "dim": dim, "chats": chats,
                "index_s": index_s, "per_1k_s": index_s * 1000 / len(docs), "chunks": chunks,
                "disk_mb": _folder_mb(_cache(name)) if name else 0.0, "ram_mb": ram,
                "base_mb": before, "runs": runs}


# ---- the report ---------------------------------------------------------------------------

def _f(x: float | None) -> str:
    return "-" if x is None else f"{x:.3f}"


def _slices(s: dict) -> list[str]:
    return sorted((g for g in s if g != "latency"), key=lambda g: (g != "all", g))


def report(results: list[dict], n_questions: int) -> str:
    out = [f"# Search benchmark, {datetime.now():%Y-%m-%d %H:%M}", "",
           f"{n_questions} questions over {len(load('docs.jsonl'))} documents; "
           f"{platform.platform()}, {os.cpu_count()} logical cores, CPU only. "
           f"Retrieval = the questions without date routing; path = date, earliest/latest "
           f"and watch questions (chat routes them; here retrieval alone). Empty = the share of "
           f"zero-hit questions answered with no hits. Imported chat pages: "
           + ("lifted (recall chats=True)." if results[0].get("chats") else
              "x each model's FUSION chat weight, as shipped (recall chats=False)."), "",
           "## Overall (retrieval questions)", "",
           "| model | fusion@floor | rerank | R@5 | R@10 | MRR@10 | nDCG@10 | nDCG all "
           "| nDCG path | Empty | p50 ms | p95 ms | index s/1k docs | download MB | peak RAM MB |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        for x in r["runs"]:
            s = x["summary"]
            ret = s.get("retrieval questions", {})
            out.append(f"| {r['model']} | {x['mode']} | {x['rerank']} | "
                       + " | ".join(_f(ret.get(m)) for m in METRICS)
                       + f" | {_f(s['all'].get('nDCG@10'))} | "
                       f"{_f(s.get('path questions', {}).get('nDCG@10'))} | "
                       f"{_f(s['all'].get('Empty'))} | "
                       f"{s['latency']['p50']:.0f} | {s['latency']['p95']:.0f} | "
                       f"{r['per_1k_s']:.1f} | {r['disk_mb']:.0f} | {r['ram_mb']:.0f} |")
    chunks = max((r["chunks"] for r in results), default=0)
    out += ["", f"Peak RAM is the whole process (Python and Keepfold about "
            f"{results[0]['base_mb']:.0f} MB before a model loads), with no reranker loaded. "
            f"Index time embeds every chunk ({chunks} for the corpus).", ""]
    configs = list(dict.fromkeys((x["mode"], x["rerank"]) for r in results for x in r["runs"]))
    for mode, rk in configs:
        have = [(r, x) for r in results for x in r["runs"]
                if (x["mode"], x["rerank"]) == (mode, rk)]
        out += [f"## nDCG@10 per slice: {mode}, rerank {rk}", "",
                "| slice | n | " + " | ".join(r["model"] for r, _ in have) + " |",
                "|---|---|" + "---|" * len(have)]
        for g in _slices(have[0][1]["summary"]):
            cells = [_f(x["summary"][g].get("nDCG@10", x["summary"][g].get("Empty")))
                     for _, x in have]
            out.append(f"| {g} | {have[0][1]['summary'][g]['n']} | " + " | ".join(cells) + " |")
        out.append("")
    for r in results:
        out += [f"## {r['model']} ({r['name']}, {r['dim']} dims): every metric per slice", ""]
        for x in r["runs"]:
            s = x["summary"]
            out += [f"{x['mode']}, rerank {x['rerank']}:", "",
                    "| slice | n | R@5 | R@10 | MRR@10 | nDCG@10 | Empty |",
                    "|---|---|---|---|---|---|---|"]
            out += [f"| {g} | {s[g]['n']} | "
                    + " | ".join(_f(s[g].get(m)) for m in (*METRICS, "Empty")) + " |"
                    for g in _slices(s)]
            out.append("")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--models", default=DEFAULT_MODELS)
    ap.add_argument("--rerank", default="none,en")
    ap.add_argument("--modes", default="weighted,rrf@0",
                    help="fusion[@cosine floor], comma separated (no floor: the model's own)")
    ap.add_argument("--questions", type=int, default=0, help="only the first N (0: all)")
    ap.add_argument("--chats", action="store_true",
                    help="recall with chats=True (no chat weight on imported chat pages)")
    ap.add_argument("--one", help=argparse.SUPPRESS)  # a child process: one model, JSON out
    a = ap.parse_args()
    questions = load("questions.jsonl")[:a.questions or None]
    rerank, modes = a.rerank.split(","), a.modes.split(",")
    if a.one:
        print(json.dumps(one_model(a.one, rerank, modes, questions, a.chats)))
        return
    (BENCH / "results").mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
    raw = BENCH / "results" / f"search-{stamp}.json"
    with tempfile.TemporaryDirectory(prefix="keepfold-bench-home-") as home:
        # the child never sees the real home: no ~/.keepfold, no Hugging Face token or cache
        env = os.environ | {"HOME": home, "USERPROFILE": home, "HF_HUB_DISABLE_TELEMETRY": "1",
                            "HF_HOME": str(BENCH / "hf"), "PYTHONIOENCODING": "utf-8"}
        results = []
        for key in a.models.split(","):
            p = subprocess.run([sys.executable, __file__, "--one", key, "--rerank", a.rerank,
                                "--modes", a.modes, "--questions", str(a.questions),
                                *(["--chats"] if a.chats else [])],
                               env=env, stdout=subprocess.PIPE, text=True, encoding="utf-8")
            if p.returncode:
                print(f"{key}: failed (exit {p.returncode}); left out", file=sys.stderr)
                continue
            results.append(json.loads(p.stdout.strip().splitlines()[-1]))
            raw.write_text(json.dumps(results), encoding="utf-8")  # a late failure keeps these
    if not results:
        raise SystemExit("no model ran")
    md = report(results, len(questions))
    print(md)
    raw.with_suffix(".md").write_text(md + "\n", encoding="utf-8")
    print(f"\nwritten to {raw.with_suffix('.md')} and .json", file=sys.stderr)


if __name__ == "__main__":
    main()
