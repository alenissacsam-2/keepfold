"""Search benchmark: the shipped hybrid recall over a trilingual fixture corpus.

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
a model's cosine scale). The `bm25` "model" is recall without
an embedder: the FTS5/BM25 side alone. Date, earliest/latest and "what did I watch" questions
are path questions: chat routes them; here they only measure what retrieval alone finds.

`--paths` adds the end-to-end table: every question as an AI app and Chat get it, with the
shipped fusion (the product's default), the bench model found by the product's
own lookup (`semantic.load_embedder`): keepfold_recall over MCP (limit 10; keepfold.query's date,
earliest/latest and service filter), keepfold_prime's Related slice (the pages it served, at
most 3: Gold says whether an answer page made it) and Chat with no local model (`chat.reply`:
its routes, else the passages its date range and query reading keep: the search results it
shows, 10 as recall lists (chat.RESULTS; a local model reads 5 by default)). Chat needs the
search model, so bm25 has no Chat column. Its watch list and first-time answers read the
browsing store, which `make_vault` fills with the same visits; the watch list cites whole day
pages, so a question it routes there scores the videos its answer names, in its order.

The held-out split (heldout.jsonl, 38 questions over the same documents, written after 0.8.0's
tuning by an AI agent; see the fixture's README) runs every time and is reported in its own
section, never mixed into the questions above. So does the no-answer set (negatives-5dec.jsonl:
32 near-miss questions, 8 each in English, Hindi, Malayalam and Chinese, that no document
answers), scored only in Empty.

Reported per slice (lang, script, type): Recall@5, Recall@10, MRR@10, nDCG@10 and, for the
zero-hit questions, Empty (the share answered with no hits); per model: download size, peak
RAM, index time per 1,000 documents, query p50/p95. Each model runs in its own child process so
its peak RAM is its own. Models are fetched through fastembed from Hugging Face into
.bench/models (git-ignored; never ~/.keepfold), or from the folder KEEPFOLD_BENCH_MODELS names
(the meaning-check workflow points it at the models `keepfold model download` fetched);
results go to stdout and .bench/results/.

    uv run python scripts/bench_search.py [--models bm25,bge-small,e5-small]
                                          [--modes weighted,rrf@0] [--questions 110]
                                          [--paths] [--fill 1,0.5,0.1] [--dump FILE]

`--dump FILE` also writes the rank dump that guards search ranking: one JSON line per
question, mode and model, {mode, model, question, ids[:50], scores[:50]}, ids best first (a
tie by page id), scores unrounded. The search runs go through semantic._rank at limit 50 (hops
1, near, as `run`), each --paths surface through its own list (at most 10; prime has no scores).
`--models fake` is a deterministic hash embedder (no model download), so a rank dump of it can
be committed: docs/benchmarks/ranks/."""

from __future__ import annotations

import argparse
import atexit
import contextlib
import json
import math
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import zlib
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from keepfold import graph, semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

sys.path.insert(0, str(Path(__file__).resolve().parent))  # the sibling script's table
import s18_consts

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "bench"
BENCH = ROOT / ".bench"
TODAY = "2026-11-29"
NOW = datetime(2026, 11, 29, 6, 30, tzinfo=UTC)  # TODAY at noon in India: the MCP server's clock
LIMIT = 10
MAX_GB = 2.5
# A rank dump must be byte-stable: a threaded BLAS adds in a different order from run to run, and
# a score then differs in its last bits. --dump pins every BLAS to one thread in the children.
BLAS_THREADS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")
# The name keys and the chunk vectors fill on a thread when many pages are pending, and a query
# then ranks over whatever rows the thread has written so far (a score in the dump moved by one
# float32 step, or a page by a place, from run to run). The bench fills inline, so a rank is a
# function of the corpus alone.
graph.FILL_LATER = False
semantic.FILL_LATER = False

# key: the Hugging Face repo, the query and passage prefixes the model card asks for, and for a
# model fastembed does not list, how to load its ONNX export (add_custom_model); `mrl` keeps
# only the leading dimensions (Matryoshka). name None: no embedder, keyword search only.
MODELS = {
    "bm25": {"name": None},
    "fake": {"name": "fake-hash"},  # embedder() below: a word-hash bag, no download
    "bge-small": {"name": "BAAI/bge-small-en-v1.5", "query": semantic.QUERY_PREFIX},
    "e5-small": {
        "name": "intfloat/multilingual-e5-small",
        "query": "query: ",
        "passage": "passage: ",
        "custom": {"pooling": "MEAN", "dim": 384, "gb": 0.47},
    },
    "potion-ml": {"name": "minishlab/potion-multilingual-128M"},
    # E-FAST: a model2vec static model, read by static_embedder() below (no fastembed)
    "blink-ml": {"name": "minishlab/blink-multilingual-64M", "static": True, "gb": 0.27},
    "bekko-a8m": {
        "name": "hotchpotch/bekko-embedding-v1-a8m",
        "custom": {"pooling": "MEAN", "dim": 384, "gb": 0.13, "max_len": 512},
    },
    "arctic-m2": {
        "name": "Snowflake/snowflake-arctic-embed-m-v2.0",
        "query": "query: ",
        "custom": {"pooling": "CLS", "dim": 768, "gb": 0.31, "file": "onnx/model_int8.onnx"},
    },
    "gemma2": {
        "name": "onnx-community/embeddinggemma-2-ONNX",
        "query": "task: search result | query: ",
        "passage": "title: none | text: ",
        "custom": {
            "pooling": "DISABLED",
            "dim": 768,
            "gb": 0.17,
            "file": "onnx/model_q4.onnx",
            "extra": ["onnx/model_q4.onnx_data"],
            "output": "sentence_embedding",
            "max_len": 2048,
            "empty": ["image_features", "video_features", "audio_features"],
        },
    },
    "bge-m3": {
        "name": "BAAI/bge-m3",
        "custom": {
            "pooling": "DISABLED",
            "dim": 1024,
            "gb": 2.27,
            "extra": ["onnx/model.onnx_data"],
            "output": "sentence_embedding",
        },
    },
    # measured once (no Malayalam in their card); kept so the numbers can be redone
    "minilm-ml": {"name": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"},
    "mpnet-ml": {"name": "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"},
}
MODELS["gemma2-256"] = MODELS["gemma2"] | {"mrl": 256}
DEFAULT_MODELS = "bm25,bge-small,e5-small,potion-ml,arctic-m2,gemma2,gemma2-256,bge-m3"
PATH_TYPES = ("date", "extreme", "watch")
METRICS = ("R@5", "R@10", "MRR@10", "nDCG@10")
PATHS = ("recall", "prime", "chat")  # --paths: keepfold_recall, prime's Related, Chat
HELD = "h-"  # the held-out questions' ids (heldout.jsonl)
NEG = "neg-"  # the no-answer questions' ids (negatives-5dec.jsonl): scored only in Empty


def load(name: str) -> list[dict]:
    return [
        json.loads(line)
        for line in (FIXTURE / name).read_text("utf-8").splitlines()
        if line.strip()
    ]


# ---- the fixture vault --------------------------------------------------------------------


def _page(root: Path, rel: str, fields: dict, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    fm = "".join(f"{k}: {json.dumps(v, ensure_ascii=False)}\n" for k, v in fields.items() if v)
    p.write_text(f"---\n{fm}---\n{body}\n", encoding="utf-8", newline="\n")  # LF on every OS


def _qphrase() -> dict[str, str]:
    """X2.8 arm: KEEPFOLD_QPHRASE names the 2B's phrasings (scripts/exp_qphrase.py gen): {id: the
    questions, one line}, appended to that page's body in this bench vault only."""
    if not (f := os.environ.get("KEEPFOLD_QPHRASE")):
        return {}
    rows = [json.loads(x) for x in Path(f).read_text("utf-8").splitlines() if x.strip()]
    return {r["id"]: " ".join(q for qs in r["q"].values() for q in qs) for r in rows}


def make_vault(root: Path, docs: list[dict]) -> Index:
    """The corpus as vault pages, and the index over them."""
    extra = _qphrase()
    for d in docs:
        head = f"# {d['title']}\n\n"
        if d["id"] in extra:
            d = {**d, "text": f"{d['text']}\n\nQuestions: {extra[d['id']]}"}
        if d["kind"] == "note":
            _page(
                root,
                f"notes/{d['id']}.md",
                {"title": d["title"], "date": d["day"]},
                head + d["text"],
            )
        elif d["kind"] == "chat":
            _page(
                root,
                f"resources/{d['id']}.md",
                {"title": d["title"]},
                f"{head}Timeline: [[{d['day']}]] · Source: {d['source']} · Date: {d['day']}"
                f"\n\n{d['text']}",
            )
        else:  # a browsing visit: what the visits store knows of it
            line = " · ".join(
                f"{k}: {d[v]}"
                for k, v in (("Site", "site"), ("Channel", "channel"), ("Day", "day"))
                if d[v]
            )
            _page(
                root,
                f"browse/{d['id']}.md",
                {"title": d["title"], "date": d["day"], "site": d["site"]},
                head + line,
            )
    v = Vault(root)
    _store(v, [d for d in docs if d["kind"] == "visit"])
    return Index(v, Catalog.load(v))


def _store(v: Vault, visits: list[dict]) -> None:
    """The visits in the browsing store too (as tests/test_chat_watch.py's put_visits): a YouTube
    video by its id, another site's visit by its own page, at noon UTC on its day in fixture
    order, every title vetted ordinary so it shows under Chat's browsing switch."""
    from keepfold.browse import privacy, store

    cols = ", ".join(store._COLS)
    with store.connect(v) as con:
        for n, d in enumerate(visits):
            yt = d["site"] == "youtube.com"
            url = (
                f"https://www.youtube.com/watch?v={d['id']}"
                if yt
                else f"https://www.{d['site']}/in/shows/{d['id']}/watch"
            )
            ts = datetime.fromisoformat(d["day"]).replace(hour=12, tzinfo=UTC).timestamp() + n
            con.execute(
                f"INSERT INTO visits({cols}) VALUES ({', '.join('?' * len(store._COLS))})",
                (
                    "chrome/Default",
                    d["id"],
                    ts,
                    d["day"],
                    url,
                    d["title"],
                    f"www.{d['site']}",
                    d["site"],
                    None,
                    0,
                    None,
                    None,
                    d["id"] if yt else None,
                    d["channel"] or "",
                    "",
                    0,
                    None,
                ),
            )
        store.put_verdicts(con, {privacy.text_key(d["title"]): "ordinary" for d in visits})
    con.close()


def _listed(said: str, titles: dict[str, list[str]]) -> list[str]:
    """The ids an answer made by code names, in its order: each **title** of a watch list and
    each "title" of a first-time answer (as Chat cleans it), an id once."""
    out: list[str] = []
    for bold, quoted in re.findall(r"\*\*(.+?)\*\*|\"(.+?)\"", said):
        out += [i for i in titles.get(bold or quoted, []) if i not in out][:1]
    return out


# ---- running and scoring ------------------------------------------------------------------


def prefixed(embed, query: str = "", passage: str = "", mrl: int = 0):
    """`embed` with the model's own prefixes: semantic adds the bge query prefix to every
    query (`_rank`), so a text starting with it is a query and anything else a passage. With
    `mrl`, only the leading dimensions (semantic normalises the rows again)."""
    q = semantic.QUERY_PREFIX

    def f(texts):
        v = embed([query + t[len(q) :] if t.startswith(q) else passage + t for t in texts])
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


@contextlib.contextmanager
def rare_arm(arm: str):
    """E-RARE's arm ("off", "B", "C") or an E-S18 arm (scripts/s18_consts.py), for the queries."""
    from keepfold.semantic import rank

    if arm in s18_consts.ARMS:
        with s18_consts.applied(arm):
            yield
        return
    old, rank.RARE_ARM = rank.RARE_ARM, arm
    try:
        yield
    finally:
        rank.RARE_ARM = old


def arm_label(mode: str, arm: str) -> str:
    """A run's label: the mode, plus `+rareB` (E-RARE) or `+pair4l` (E-S18); "off" is unmarked."""
    if arm in s18_consts.ARMS:
        return mode if arm == "default" else f"{mode}+{arm}"
    return mode if arm == "off" else f"{mode}+rare{arm}"


@contextlib.contextmanager
def partial(fill: float):
    """Search as if only the share `fill` of the chunk vectors were stored yet (--fill), the
    ones `semantic.fill_later` embeds first: every page's chunk 0 newest page first, then the
    other chunks page by page. The full stack is built; `search_vectors` hands out its rows."""
    full, memo = semantic.search_vectors, {}

    def cut(index, embed, dim, save=True):
        stack = full(index, embed, dim, save)
        if memo.get("of") is stack:  # the same stack as the last search: the same cut
            return memo["cut"]
        ids, page, start, m = stack
        pages, first = semantic._pages(index), np.searchsorted(page, np.arange(len(ids) + 1))
        span = {i: range(first[k], first[k + 1]) for k, i in enumerate(ids)}  # chunk 0 first
        heads = sorted(
            (i for i in pages if i in span),
            key=lambda i: semantic._newest(index, pages, i),
            reverse=True,
        )
        rows = [span[i][0] for i in heads] + [r for i in pages if i in span for r in span[i][1:]]
        keep = np.zeros(len(page), bool)
        keep[rows[: round(fill * len(rows))]] = True
        has = np.zeros(len(ids), bool)
        has[page[keep]] = True
        new = (np.cumsum(has) - 1).astype(np.int32)
        memo.update(
            of=stack,
            cut=(
                [i for i, h in zip(ids, has, strict=True) if h],
                new[page[keep]],
                start[keep],
                m[keep],
            ),
        )
        return memo["cut"]

    semantic.search_vectors = cut if fill < 1 else full
    try:
        yield
    finally:
        semantic.search_vectors = full


def _clean(folder: str) -> None:
    from keepfold import index_store

    index_store.release_root(Path(folder))
    shutil.rmtree(folder, ignore_errors=True)


def dump_line(
    out, key: str, mode: str, q: dict, hits: list[dict], *, explain: dict | None = None
) -> None:
    """One rank-dump line (--dump): the top 50 ids and scores of `hits`; a score of `explain`
    (recall's unrounded fused-and-weighted scores) wins over the hit's rounded one."""
    if out is None:
        return
    s = (explain or {}).get("score", {})
    hits = hits[:50]
    out.write(
        json.dumps(
            {
                "mode": mode,
                "model": key,
                "question": q["id"],
                "ids": [h["id"] for h in hits],
                "scores": [s.get(h["id"], h.get("score")) for h in hits],
            }
        )
        + "\n"
    )


def run(
    idx: Index,
    questions: list[dict],
    embed,
    *,
    floor: float | None = None,
    fuse: str = "weighted",
    chats: bool = False,
    name: str | None = None,
    dump=None,
    key: str = "",
    mode: str = "",
) -> list[dict]:
    """Each question through `semantic.recall` as keepfold_recall ranks an unfiltered question
    (`near`): {id, got (ranked ids), ms}. With `dump` (a file), each also goes through
    `semantic._rank` at limit 50 (untimed) into the rank dump."""
    out = []
    with patched(name, floor):
        semantic.recall(idx, "warm up", embed, LIMIT, fuse=fuse, chats=chats)
        for q in questions:
            t = time.perf_counter()
            hits = semantic.recall(idx, q["q"], embed, LIMIT, fuse=fuse, chats=chats, near=True)
            out.append(
                {
                    "id": q["id"],
                    "got": [h["id"] for h in hits],
                    "ms": (time.perf_counter() - t) * 1000,
                }
            )
            if dump is not None:
                ex: dict = {}
                deep = semantic._rank(idx, q["q"], embed, 50, 1, fuse, chats, explain=ex, near=True)
                dump_line(dump, key, mode, q, deep, explain=ex)
    return out


def _title_index() -> dict[str, list[str]]:
    """A title as Chat's answers show it -> the ids of the docs that carry it."""
    from keepfold import chat, chat_study

    titles: dict[str, list[str]] = {}
    for d in load("docs.jsonl"):
        for t in {d["title"], " ".join(chat_study._title(chat._TAIL.sub("", d["title"])).split())}:
            titles.setdefault(t, []).append(d["id"])
    return titles


def _chat_row(root: Path, q: dict, titles: dict, settings: dict, today: date) -> dict:
    """The question through Chat: {id, got, ms, watch}; a code-made answer is scored by the
    items it names, since the watch list cites whole day pages and a first-time answer none."""
    from keepfold import chat

    ev: list[dict] = []
    t = time.perf_counter()
    chat.reply(Vault(root), None, q["q"], None, ev.append, None, settings, today)
    ms = (time.perf_counter() - t) * 1000
    src = next((e for e in ev if e["t"] == "src"), {})
    got = [Path(s["path"]).stem for s in src.get("sources") or src.get("searched") or []]
    watch = chat.asks_watch(q["q"], today) is not None
    if watch or any(e["t"] == "facts" for e in ev):
        said = ""
        for e in ev:
            if e["t"] in ("tok", "text"):
                said = (said if e["t"] == "tok" else "") + e["s"]
        got = _listed(said, titles) or got
    return {"id": q["id"], "got": got, "ms": ms, "watch": watch}


def run_paths(
    root: Path, questions: list[dict], embed, name: str | None = None, *, dump=None, key: str = ""
) -> dict[str, list[dict]]:
    """Each question through the product's own paths over the vault at `root` (--paths; see
    the module's docstring): {"recall"|"prime"|"chat": rows as `run`'s}, a Chat row with
    "watch" when Chat routes it to its watch list. No Chat rows without an embedder."""
    from keepfold import chat
    from keepfold.mcp_server import Keepfold

    today = date.fromisoformat(TODAY)
    titles = _title_index()
    out: dict[str, list[dict]] = {p: [] for p in PATHS}
    old = semantic.load_embedder
    semantic.load_embedder = lambda download=False: embed  # the product looks the model up
    try:
        with patched(name):
            k = Keepfold(Vault(root))
            k.sessions.clock = lambda: NOW
            settings = {**chat.get_settings({}), "history": False}  # Chat's defaults, unsaved
            for q in questions:
                t = time.perf_counter()
                hits = k.keepfold_recall(q["q"], limit=LIMIT)["hits"]
                out["recall"].append(
                    {
                        "id": q["id"],
                        "got": [h["id"] for h in hits],
                        "ms": (time.perf_counter() - t) * 1000,
                        "outside": [h["id"] for h in hits if h.get("outside")],
                    }
                )
                dump_line(dump, key, "paths:recall", q, hits)
                t = time.perf_counter()
                xr = k._prime_select(q["q"], save=False)[1]  # keepfold_prime's selection
                out["prime"].append(
                    {
                        "id": q["id"],
                        "got": xr["served"].get("related", []),
                        "ms": (time.perf_counter() - t) * 1000,
                    }
                )
                dump_line(
                    dump,
                    key,
                    "paths:prime",
                    q,
                    [{"id": i} for i in xr["served"].get("related", [])],
                )
                if embed is None:  # Chat answers "download the search model"
                    continue
                row = _chat_row(root, q, titles, settings, today)
                out["chat"].append(row)
                dump_line(dump, key, "paths:chat", q, [{"id": i} for i in row["got"]])
    finally:
        semantic.load_embedder = old
    return {p: rows for p, rows in out.items() if rows}


def scores(got: list[str], rel: dict[str, int]) -> dict[str, float]:
    """The ranking metrics; a zero-hit question (no relevant id) scores only Empty."""
    if not rel:
        return {"Empty": float(not got)}
    hit = [rel.get(i, 0) for i in got[:LIMIT]]
    ideal = sorted(rel.values(), reverse=True)[:LIMIT]

    def dcg(gains):
        return sum((2**g - 1) / math.log2(r + 2) for r, g in enumerate(gains))

    first = next((r for r, g in enumerate(hit, 1) if g), None)
    return {
        "R@5": sum(1 for g in hit[:5] if g) / len(rel),
        "R@10": sum(1 for g in hit if g) / len(rel),
        "MRR@10": 1 / first if first else 0.0,
        "nDCG@10": dcg(hit) / dcg(ideal),
        "Gold": float(2 in hit),
    }  # an answer page is in the list (prime's slice: made it)


def slices(q: dict) -> list[str]:
    """The groups a question counts in; even-numbered ids fit the fusion (semantic.FUSION),
    odd ones are held out (the held-out split's and the no-answer set's have no such half)."""
    path = q["type"] in PATH_TYPES
    out = [
        "all",
        "path questions" if path else "retrieval questions",
        f"lang {q['lang']}",
        f"script {q['lang']}-{q['script']}",
        f"type {q['type']}" + (" (path)" if path else ""),
    ]
    if not q["id"].startswith((HELD, NEG)):
        half = "fit (even ids)" if int(q["id"].rsplit("-", 1)[1]) % 2 == 0 else "held out (odd ids)"
        out += [half, f"{half}, lang {q['lang']}"]
    return out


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
        for m in (*METRICS, "Gold", "Empty"):
            if xs := [x[m] for x in v if m in x]:
                out[g][m] = statistics.fmean(xs)
    ms = sorted(r["ms"] for r in rows)
    out["latency"] = {
        "p50": statistics.median(ms),
        "p95": ms[min(len(ms) - 1, math.ceil(0.95 * len(ms)) - 1)],
    }
    return out


# ---- one model (a child process) ----------------------------------------------------------


def _cache(name: str) -> Path:
    if shared := os.environ.get("KEEPFOLD_BENCH_MODELS"):  # filled by `keepfold model download`
        return Path(shared)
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

    for m in TextEmbedding.list_supported_models():
        if m["model"] == name:
            return m.get("size_in_GB")
    return None


def _fetch_note(name: str, gb: float | None) -> None:
    if gb is not None and gb > MAX_GB:
        raise SystemExit(f"{name}: {gb} GB is over the {MAX_GB} GB cap; skipped")
    print(
        f"loading {name} (~{gb} GB; fetched into {_cache(name)} if missing)",
        file=sys.stderr,
        flush=True,
    )


def fake_embed(texts):
    """A deterministic stand-in for a model (--models fake): a 64-dim bag of the words' crc32
    buckets, unit length, so a page and a question that share words are close. Stable across
    runs and machines (crc32, not hash())."""
    out = np.zeros((len(texts), 64), np.float32)
    for k, t in enumerate(texts):
        for w in re.findall(r"\w+", t.lower()):
            out[k, zlib.crc32(w.encode()) % 64] += 1
        out[k] /= max(float(np.linalg.norm(out[k])), 1e-9)
    return out


def static_embedder(name: str):
    """A model2vec static model needing only numpy and `tokenizers`: the safetensors header and
    one float32 matrix, the tokenizer's ids without special tokens, mean-pooled, unit length.
    shortcut: float32 `embeddings` only, no `weights` or `mapping` tensors; raises on others."""
    import struct

    from tokenizers import Tokenizer

    (root,) = _cache(name).glob(f"{semantic._folder(name)}/snapshots/*")
    with open(root / "model.safetensors", "rb") as f:
        head = json.loads(f.read(struct.unpack("<Q", f.read(8))[0]))
        base = f.tell()
    if set(head) - {"__metadata__"} != {"embeddings"} or head["embeddings"]["dtype"] != "F32":
        raise SystemExit(f"{name}: not a plain float32 embeddings file: {sorted(head)}")
    rows, dim = head["embeddings"]["shape"]
    table = np.memmap(root / "model.safetensors", np.float32, "r", base, (rows, dim))
    tok = Tokenizer.from_file(str(root / "tokenizer.json"))
    tok.no_truncation()
    tok.no_padding()

    def embed(texts):
        out = np.zeros((len(texts), dim), np.float32)
        for k, enc in enumerate(tok.encode_batch(list(texts), add_special_tokens=False)):
            if enc.ids:
                out[k] = table[enc.ids].mean(0)
        return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)

    return embed


def embedder(key: str):
    if key == "fake":
        return fake_embed
    if MODELS[key].get("static"):
        _fetch_note(MODELS[key]["name"], MODELS[key]["gb"])
        return prefixed(static_embedder(MODELS[key]["name"]))
    return _fastembed_embedder(key)


def _fastembed_embedder(key: str):
    from fastembed import TextEmbedding

    spec = MODELS[key]
    if c := spec.get("custom"):
        from fastembed.common.model_description import ModelSource, PoolingType

        if not any(m["model"] == spec["name"] for m in TextEmbedding.list_supported_models()):
            TextEmbedding.add_custom_model(
                spec["name"],
                pooling=PoolingType[c["pooling"]],
                normalization=True,
                sources=ModelSource(hf=spec["name"]),
                dim=c["dim"],
                model_file=c.get("file", "onnx/model.onnx"),
                size_in_gb=c["gb"],
                additional_files=c.get("extra"),
                output_name=c.get("output"),
            )
    _fetch_note(spec["name"], c["gb"] if c else _gb(spec["name"]))

    def load_model():
        return TextEmbedding(
            spec["name"],
            cache_dir=str(_cache(spec["name"])),
            cuda=False,
            enable_cpu_mem_arena=semantic.ARENA,
        )

    try:
        model = load_model()
    except ValueError:
        if not (c and c.get("max_len")):
            raise
        # the export's tokenizer_config.json names no model_max_length, which fastembed needs
        # only this model's folder: the shared KEEPFOLD_BENCH_MODELS holds every model, and
        # bge-small at 2048 tokens crashes on long chunks (3 Dec)
        for p in _cache(spec["name"]).glob(
            f"{semantic._folder(spec['name'])}/snapshots/*/tokenizer_config.json"
        ):
            p.write_text(
                json.dumps(json.loads(p.read_text("utf-8")) | {"model_max_length": c["max_len"]}),
                encoding="utf-8",
            )
        model = load_model()
    import numpy as np

    if c and c.get("empty"):  # a multimodal graph: text only, so no image, video or audio rows
        inner = model.model
        pre = inner._preprocess_onnx_input
        inner._preprocess_onnx_input = lambda feed, **kw: (
            pre(feed, **kw) | {n: np.zeros((0, 512), np.float32) for n in c["empty"]}
        )

    def embed(texts):
        return np.asarray(list(model.embed(list(texts))), dtype=np.float32)

    return prefixed(embed, spec.get("query", ""), spec.get("passage", ""), spec.get("mrl", 0))


def _mode_run(
    idx: Index, embed, sets: tuple, mode: str, fill: float, *, key: str, name: str | None,
    chats: bool, dump, rare: str = "off",
) -> dict:  # fmt: skip
    """One fusion mode at one fill (and E-RARE arm): the questions, the held-out set and the
    no-answer set."""
    questions, held, negs = sets
    fuse, _, floor = mode.partition("@")
    label = arm_label(mode if fill >= 1 else f"{mode} fill {fill:g}", rare)
    with partial(fill), rare_arm(rare):
        kw = {
            "floor": float(floor) if floor else None,
            "fuse": fuse,
            "chats": chats,
            "name": name,
            "dump": dump,
            "key": key,
            "mode": label,
        }
        rows = run(idx, questions, embed, **kw)
        h = run(idx, held, embed, **kw)
        n = run(idx, negs, embed, **kw)
    return {
        "mode": label,
        "rows": rows,
        "summary": summarise(rows, questions),
        "heldout": {"rows": h, "summary": summarise(h, held)},
        "negatives": {"rows": n, "summary": summarise(n, negs)},
    }


def _path_summaries(
    root: Path, embed, sets: tuple, *, key: str, name: str | None, enabled: bool, dump
) -> list[dict]:
    """The product's own paths (--paths), scored after every search-only run: they write events
    into the vault."""
    if not enabled:
        return []
    questions, held = sets
    ends = []
    for p, rows in run_paths(root, questions + held, embed, name, dump=dump, key=key).items():
        main = [r for r in rows if not r["id"].startswith(HELD)]
        ends.append(
            {
                "path": p,
                "rows": rows,
                "summary": summarise(main, questions),
                "heldout": summarise([r for r in rows if r["id"].startswith(HELD)], held),
                "watch": sum(r.get("watch", False) for r in main),
            }
        )
    return ends


def one_model(
    key: str,
    modes: list[str],
    questions: list[dict],
    *,
    chats: bool = False,
    paths: bool = False,
    fills: tuple = (1.0,),
    dump=None,
    rares: tuple = ("off",),
) -> dict:
    docs, held, negs = load("docs.jsonl"), load("heldout.jsonl"), load("negatives-5dec.jsonl")
    name = MODELS[key]["name"]
    # an open search index file keeps its folder on Windows: close it before the folder goes
    with tempfile.TemporaryDirectory(prefix="keepfold-bench-", ignore_cleanup_errors=True) as tmp:
        atexit.register(_clean, tmp)
        idx = make_vault(Path(tmp) / "vault", docs)
        extra = {"chats": chats, "dump": dump}
        before = peak_mb()
        embed, dim, chunks, index_s = None, 0, 0, 0.0
        if name:
            embed = embedder(key)
            dim = len(embed(["x"])[0])
            t = time.perf_counter()
            chunks = len(semantic.vectors(idx, embed, dim)[1])  # every chunk, as `model build`
            index_s = time.perf_counter() - t
        else:  # one mode is enough: with no embedder the floor and the fusion change nothing
            modes, fills = modes[:1], (1.0,)
        ram = peak_mb()  # the model and its index
        runs = [
            _mode_run(
                idx,
                embed,
                (questions, held, negs),
                mode,
                fill,
                key=key,
                name=name,
                rare=arm,
                **extra,
            )
            for fill in fills
            for mode in modes
            for arm in rares
        ]
        ends = _path_summaries(
            Path(tmp) / "vault",
            embed,
            (questions, held),
            key=key,
            name=name,
            enabled=paths,
            dump=dump,
        )
        semantic.release()  # the mapped vector file: Windows cannot delete the folder under it
        return {
            "model": key,
            "name": name or "FTS5 BM25 only",
            "dim": dim,
            "chats": chats,
            "index_s": index_s,
            "per_1k_s": index_s * 1000 / len(docs),
            "chunks": chunks,
            "disk_mb": _folder_mb(_cache(name)) if name else 0.0,
            "ram_mb": ram,
            "base_mb": before,
            "runs": runs,
            "paths": ends,
        }


# ---- the report ---------------------------------------------------------------------------


def _f(x: float | None) -> str:
    return "-" if x is None else f"{x:.3f}"


def _slices(s: dict) -> list[str]:
    return sorted((g for g in s if g != "latency"), key=lambda g: (g != "all", g))


def _overall_lines(results: list[dict], n_questions: int) -> list[str]:
    """The title, the corpus note, the overall table and the note on RAM and index time."""
    out = [
        f"# Search benchmark, {datetime.now():%Y-%m-%d %H:%M}",
        "",
        f"{n_questions} questions over {len(load('docs.jsonl'))} documents; "
        f"{platform.platform()}, {os.cpu_count()} logical cores, CPU only. "
        f"Retrieval = the questions without date routing; path = date, earliest/latest "
        f"and watch questions (chat routes them; here retrieval alone). Empty = the share of "
        f"zero-hit questions answered with no hits. Imported chat pages: "
        + (
            "lifted (recall chats=True)."
            if results[0].get("chats")
            else "x each model's FUSION chat weight, as shipped (recall chats=False)."
        ),
        "",
        "## Overall (retrieval questions)",
        "",
        "| model | fusion@floor | R@5 | R@10 | MRR@10 | nDCG@10 | nDCG all "
        "| nDCG path | Empty | p50 ms | p95 ms | index s/1k docs | download MB | peak RAM MB |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        for x in r["runs"]:
            s = x["summary"]
            ret = s.get("retrieval questions", {})
            out.append(
                f"| {r['model']} | {x['mode']} | "
                + " | ".join(_f(ret.get(m)) for m in METRICS)
                + f" | {_f(s['all'].get('nDCG@10'))} | "
                f"{_f(s.get('path questions', {}).get('nDCG@10'))} | "
                f"{_f(s['all'].get('Empty'))} | "
                f"{s['latency']['p50']:.0f} | {s['latency']['p95']:.0f} | "
                f"{r['per_1k_s']:.1f} | {r['disk_mb']:.0f} | {r['ram_mb']:.0f} |"
            )
    chunks = max((r["chunks"] for r in results), default=0)
    out += [
        "",
        f"Peak RAM is the whole process (Python and Keepfold about "
        f"{results[0]['base_mb']:.0f} MB before a model loads). "
        f"Index time embeds every chunk ({chunks} for the corpus).",
        "",
    ]
    return out


def _slice_tables(results: list[dict], modes: list[str]) -> list[str]:
    """One nDCG@10-per-slice table for each fusion mode."""
    out: list[str] = []
    for mode in modes:
        have = [(r, x) for r in results for x in r["runs"] if x["mode"] == mode]
        out += [
            f"## nDCG@10 per slice: {mode}",
            "",
            "| slice | n | " + " | ".join(r["model"] for r, _ in have) + " |",
            "|---|---|" + "---|" * len(have),
        ]
        for g in _slices(have[0][1]["summary"]):
            cells = [
                _f(x["summary"][g].get("nDCG@10", x["summary"][g].get("Empty"))) for _, x in have
            ]
            out.append(f"| {g} | {have[0][1]['summary'][g]['n']} | " + " | ".join(cells) + " |")
        out.append("")
    return out


def _split_tables(results: list[dict], modes: list[str]) -> list[str]:
    """The held-out and no-answer tables, never mixed into the questions above."""
    out: list[str] = []
    for mode in modes:  # the held-out split, never mixed into the questions above
        have = [
            (r["model"], x["heldout"]["summary"])
            for r in results
            for x in r["runs"]
            if x["mode"] == mode and "heldout" in x
        ]
        if have:
            out += _table(
                f"Held-out split ({have[0][1]['all']['n']} questions): nDCG@10 per slice, {mode}",
                have,
            )
    for mode in modes:  # near-miss questions no page answers: the share answered empty
        have = [
            (r["model"], x["negatives"]["summary"])
            for r in results
            for x in r["runs"]
            if x["mode"] == mode and "negatives" in x
        ]
        if have:
            out += _table(
                f"No-answer set ({have[0][1]['all']['n']} questions): Empty per slice, {mode}",
                have,
                "Empty",
            )
    return out


def _per_model_lines(results: list[dict]) -> list[str]:
    """Every metric per slice, for each model and mode."""
    out: list[str] = []
    for r in results:
        out += [f"## {r['model']} ({r['name']}, {r['dim']} dims): every metric per slice", ""]
        for x in r["runs"]:
            s = x["summary"]
            out += [
                f"{x['mode']}:",
                "",
                "| slice | n | R@5 | R@10 | MRR@10 | nDCG@10 | Empty |",
                "|---|---|---|---|---|---|---|",
            ]
            out += [
                f"| {g} | {s[g]['n']} | "
                + " | ".join(_f(s[g].get(m)) for m in (*METRICS, "Empty"))
                + " |"
                for g in _slices(s)
            ]
            out.append("")
    return out


def report(results: list[dict], n_questions: int) -> str:
    """The markdown report of the results of every model."""
    out = _overall_lines(results, n_questions)
    modes = list(dict.fromkeys(x["mode"] for r in results for x in r["runs"]))
    out += _slice_tables(results, modes)
    out += _ends(results)
    out += _split_tables(results, modes)
    out += _per_model_lines(results)
    return "\n".join(out)


def _table(title: str, cols: list[tuple[str, dict]], metric: str = "nDCG@10") -> list[str]:
    """A slice-by-column table of `metric` (Empty for the zero-hit slice) under `title`."""
    out = [
        f"## {title}",
        "",
        "| slice | n | " + " | ".join(c for c, _ in cols) + " |",
        "|---|---|" + "---|" * len(cols),
    ]
    for g in _slices(cols[0][1]):
        cells = [_f(s.get(g, {}).get(metric, s.get(g, {}).get("Empty"))) for _, s in cols]
        out.append(f"| {g} | {cols[0][1][g]['n']} | " + " | ".join(cells) + " |")
    return out + [""]


def _ends(results: list[dict]) -> list[str]:
    """The --paths tables: each model's search-only run (shipped fusion) beside
    its end-to-end paths, on the questions and on the held-out split."""
    have = [r for r in results if r.get("paths")]
    if not have:
        return []

    def search(r: dict) -> dict:
        return next((x for x in r["runs"] if x["mode"] == "weighted"), r["runs"][0])

    cols = [
        (f"{r['model']} {c}", s, h)
        for r in have
        for c, s, h in [
            ("search", search(r)["summary"], search(r).get("heldout", {}).get("summary", {}))
        ]
        + [(e["path"], e["summary"], e["heldout"]) for e in r["paths"]]
    ]
    watch = {r["model"]: e["watch"] for r in have for e in r["paths"] if e["path"] == "chat"}
    note = [
        "End to end: search = semantic.recall alone (the tables above); recall = "
        "keepfold_recall over MCP (limit 10, with keepfold.query's date, order and service "
        "filter); prime = keepfold_prime's Related slice (at most 3 pages); chat = Chat with "
        "no local model (its routes, else the search results it shows: 10, as recall "
        "lists; a local model reads 5). Shipped fusion. Gold = the share of "
        "questions with an answer page in the list. Chat needs the search model "
        "(no bm25 column)"
        + (
            "; its watch list reads only the browsing store, which the fixture has none "
            "of, so the questions it routes there score 0 ("
            + ", ".join(f"{m}: {n}" for m, n in watch.items())
            + ")."
            if watch
            else "."
        ),
        "",
    ]
    return (
        _table("End to end: nDCG@10 per slice", [c[:2] for c in cols])
        + note
        + _table("End to end: Gold per slice", [c[:2] for c in cols], "Gold")
        + _table("End to end, held-out split: nDCG@10 per slice", [(c, h) for c, _, h in cols])
    )


def _parse_args() -> argparse.Namespace:
    """The command line."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--models", default=DEFAULT_MODELS)
    ap.add_argument(
        "--modes",
        default="weighted,rrf@0",
        help="fusion[@cosine floor], comma separated (no floor: the model's own)",
    )
    ap.add_argument("--questions", type=int, default=0, help="only the first N (0: all)")
    ap.add_argument(
        "--chats",
        action="store_true",
        help="recall with chats=True (no chat weight on imported chat pages)",
    )
    ap.add_argument(
        "--paths",
        action="store_true",
        help="also score keepfold_recall, prime's Related slice and Chat (end to end)",
    )
    ap.add_argument(
        "--fill",
        default="1",
        help="shares of the chunk vectors stored, comma separated: search as right "
        "after an import, the rest not embedded yet (fill_later's order)",
    )
    ap.add_argument(
        "--rare",
        default="off",
        help="E-RARE arms (semantic.rank.RARE_ARM), comma separated: off, B, C; each is one run "
        "per mode, labelled mode+rareB",
    )
    ap.add_argument("--dump", help="also write the rank dump (JSON lines) to this file")
    ap.add_argument("--one", help=argparse.SUPPRESS)  # a child process: one model, JSON out
    return ap.parse_args()


def _run_child(a: argparse.Namespace, questions: list[dict]) -> None:
    """The --one child: one model, its JSON on stdout."""
    modes, fills = a.modes.split(","), tuple(float(f) for f in a.fill.split(","))
    if a.dump and any(os.environ.get(v) != "1" for v in BLAS_THREADS):
        raise SystemExit(
            f"--dump needs {', '.join(BLAS_THREADS)} = 1 before numpy loads; "
            "run without --one, which sets them"
        )
    with contextlib.ExitStack() as st:
        f = st.enter_context(open(a.dump, "a", encoding="utf-8", newline="\n")) if a.dump else None
        print(
            json.dumps(
                one_model(
                    a.one,
                    modes,
                    questions,
                    chats=a.chats,
                    paths=a.paths,
                    fills=fills,
                    dump=f,
                    rares=tuple(a.rare.split(",")),
                )
            )
        )


def _run_models(a: argparse.Namespace, raw: Path) -> list[dict]:
    """Every model in its own child process, with a home that is not the real one."""
    with tempfile.TemporaryDirectory(prefix="keepfold-bench-home-") as home:
        # the child never sees the real home: no ~/.keepfold, no Hugging Face token or cache
        env = os.environ | {
            "HOME": home,
            "USERPROFILE": home,
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "HF_HOME": str(BENCH / "hf"),
            "PYTHONIOENCODING": "utf-8",
        }
        if a.dump:
            env |= dict.fromkeys(BLAS_THREADS, "1")
        results = []
        for key in a.models.split(","):
            p = subprocess.run(
                [
                    sys.executable,
                    __file__,
                    "--one",
                    key,
                    "--modes",
                    a.modes,
                    "--questions",
                    str(a.questions),
                    "--fill",
                    a.fill,
                    "--rare",
                    a.rare,
                    *(["--chats"] if a.chats else []),
                    *(["--dump", a.dump] if a.dump else []),
                    *(["--paths"] if a.paths else []),
                ],
                env=env,
                stdout=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
            if p.returncode:
                print(f"{key}: failed (exit {p.returncode}); left out", file=sys.stderr)
                continue
            results.append(json.loads(p.stdout.strip().splitlines()[-1]))
            raw.write_text(json.dumps(results), encoding="utf-8")  # a late failure keeps these
    return results


def main() -> None:
    a = _parse_args()
    questions = load("questions.jsonl")[: a.questions or None]
    if a.one:
        _run_child(a, questions)
        return
    (BENCH / "results").mkdir(parents=True, exist_ok=True)
    if a.dump:
        Path(a.dump).write_text("", encoding="utf-8")  # the children append, model after model
    stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
    raw = BENCH / "results" / f"search-{stamp}.json"
    results = _run_models(a, raw)
    if not results:
        raise SystemExit("no model ran")
    md = report(results, len(questions))
    sys.stdout.reconfigure(encoding="utf-8")  # a Windows console is cp1252
    print(md)
    raw.with_suffix(".md").write_text(md + "\n", encoding="utf-8")
    import bench_stats  # beside this script; run as a script it is on the path

    prov = bench_stats.provenance(sorted(FIXTURE.glob("*.jsonl")), [r["model"] for r in results])
    raw.with_suffix(".provenance.json").write_bytes(json.dumps(prov).encode())
    print(f"\nwritten to {raw.with_suffix('.md')} and .json", file=sys.stderr)


if __name__ == "__main__":
    main()
