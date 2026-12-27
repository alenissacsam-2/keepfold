"""LongMemEval-S, retrieval only: does the shipped search find the session that holds the answer?

The data (xiaowu0162/longmemeval-cleaned, MIT; 500 questions, each with about 50 dated chat
sessions, its "haystack") is read from `--data` and never copied. Per question a throwaway
vault in a temp dir gets its haystack the way a real imported AI chat arrives: each session is
written as a ChatGPT export conversation (`chats._save`, what `keepfold import-chats <export>`
does), every turn stamped with the session's haystack date, and `chat_import.run` (what
`keepfold import-chats --auto` and the app do) turns them into chat pages, so a page holds the
user's turns only, as shipped. The import runs with every sensitive category pinned cloud
and none skipped (`taint.pinned`; the data is public), so no session is written private or
dropped and left out of the index. "Today" (recency, keepfold.query's date words) is the
question_date. Then each question runs through the shipped surfaces, chats=True since a chat is
the only source here:
- search: `semantic.recall` (limit 10, near, as keepfold_recall ranks an unfiltered question);
- recall: `keepfold_recall` over the MCP class (limit 10; its date and order filters apply).
Models are loaded as scripts/bench_search.py loads them (KEEPFOLD_BENCH_MODELS); `bm25` is
recall without an embedder. Every chunk is embedded before the questions (`keepfold model
build`); chunk embeddings are cached in memory by their text across questions, so a session
repeated with the same date is embedded once (a session whose date differs between questions
is a different page).

Scored per session (a hit is a page made from that session, the first page of a session
counting once): R_any@k (an answer session in the top k), R_all@k (all of them),
nDCG@10 (binary), and for the no-answer `_abs` questions Empty (the share with no hits).
Retrieval only, no reader or judge. Results: .bench/results/longmemeval-<stamp>.json and .md.

    uv run python scripts/bench_longmemeval.py --data .bench/longmemeval/longmemeval_s_cleaned.json
        [--models bm25,bge-small,gemma2] [--limit 150 --seed 0] [--types temporal-reasoning,...]
        [--time A|B|C|D] [--noans <dir>/dated_noans.jsonl]

`--noans` runs E-TIME's dated no-answer slice (docs/benchmarks/prereg/E-TIME.md, Data) instead of
the LongMemEval questions: each item asks its month question of its source question's haystack
(`--data` supplies the haystacks), with no gold session. Its score is the abstention row of the
report (the recall surface's Abstain share is the one the prereg reads).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import platform
import random
import re
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_search as bs
import bench_stats

from keepfold import chat_import, chats, semantic, taint
from keepfold.browse import lists
from keepfold.catalog import Catalog
from keepfold.events import EventLog, local_day
from keepfold.index import Index
from keepfold.semantic import keyword_arm
from keepfold.vault import Vault

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / ".bench" / "results"
LIMIT = 10
SOURCE = "chatgpt"  # the export the sessions arrive as (ChatGPT-style chats)
SURFACES = ("search", "recall")
METRICS = ("R_any@5", "R_all@5", "R_any@10", "R_all@10", "nDCG@10")
NOTE = "retrieval only, no reader or judge"
_CID = re.compile(r"[^A-Za-z0-9-]")


def when(s: str) -> datetime:
    """'2023/05/30 (Tue) 23:40' as a local time (a naive datetime is local to keepfold)."""
    return datetime.strptime(s[:10] + s[-5:], "%Y/%m/%d%H:%M")


def half_of(question_id: str) -> str:
    """The E-TIME split (prereg E-TIME.md, Data): "dev" when the digest's first 8 hex digits
    are even."""
    return (
        "dev"
        if int(hashlib.sha256(question_id.encode("utf-8")).hexdigest()[:8], 16) % 2 == 0
        else "held"
    )


def sample(
    questions: list[dict], limit: int, seed: int, types: list[str] | None, abstention: str = "all"
) -> list[dict]:
    """The questions of `types` (all when None) and `abstention` ("all", "only" the 30 `_abs`
    no-answer questions, "none" of them); with `limit`, a fixed stratified sample: each type
    shuffled with `seed`, then taken in turn, type by type, so types count about equally."""
    qs = [
        q
        for q in questions
        if (not types or q["question_type"] in types)
        and (abstention == "all" or q["question_id"].endswith("_abs") == (abstention == "only"))
    ]
    if not limit or limit >= len(qs):
        return qs
    rng = random.Random(seed)
    by: dict[str, list[dict]] = {}
    for q in qs:
        by.setdefault(q["question_type"], []).append(q)
    for t in sorted(by):
        rng.shuffle(by[t])
    out: list[dict] = []
    while len(out) < limit:
        for t in sorted(by):
            if by[t] and len(out) < limit:
                out.append(by[t].pop())
    return out


class Cached:
    """`embed` with a memory of every text it embedded; counts passage hits and misses."""

    def __init__(self, embed):
        self.embed, self.memo, self.hits, self.misses = embed, {}, 0, 0

    def __call__(self, texts):
        texts = list(texts)
        if not texts:
            return self.embed(texts)
        new = [t for t in dict.fromkeys(texts) if t not in self.memo]
        passages = [t for t in texts if not t.startswith(semantic.QUERY_PREFIX)]
        fresh = set(new)
        self.misses += sum(t in fresh for t in passages)
        self.hits += sum(t not in fresh for t in passages)
        if new:
            self.memo.update(zip(new, self.embed(new), strict=True))
        return np.stack([self.memo[t] for t in texts])


@contextlib.contextmanager
def env(**values: str):
    old = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@contextlib.contextmanager
def as_of(name: str | None, day: str, embed, rare: str = "off"):
    """Model `name` as semantic's active one (its FUSION entry), `day` as today, and `embed`
    what the product's own lookup (`load_embedder`) finds; `rare`: E-RARE's arm."""
    old = semantic._model_name, semantic._today, semantic.load_embedder
    semantic._model_name, semantic._today = (lambda: name), (lambda: day)
    semantic.load_embedder = lambda download=False: embed
    try:
        with bs.rare_arm(rare):
            yield
    finally:
        semantic._model_name, semantic._today, semantic.load_embedder = old


def arm_of(key: str) -> str:
    """The E-RARE arm a run key names: `bge-small/rareB` is arm B of bge-small, a bare key "off"."""
    return key.partition("/rare")[2] or "off"


def expand(models: list[tuple[str, str | None, object]], rares: list[str]) -> list[tuple]:
    """Each model once per E-RARE arm (the arm "off" keeps the bare key), sharing its embedder, so
    the arms are compared on the same vaults in one pass."""
    return [(k if r == "off" else f"{k}/rare{r}", n, e) for k, n, e in models for r in rares]


def make_vault(tmp: Path, q: dict) -> tuple[Path, dict[str, str], dict]:
    """The question's haystack imported as real chats into a vault under `tmp`: (its root,
    page id -> session id, chat_import's counts)."""
    root, home = tmp / "vault", tmp / "home"
    root.mkdir(parents=True)
    home.mkdir()
    convs, cids = [], {}
    for sid, day, turns in zip(
        q["haystack_session_ids"], q["haystack_dates"], q["haystack_sessions"], strict=True
    ):
        cid = "lme-" + _CID.sub("-", sid)
        if cids.setdefault(cid, sid) != sid:
            raise SystemExit(f"{sid}: its chat id clashes with {cids[cid]}")
        t = when(day).astimezone()
        convs.append(
            (cid, t.timestamp(), [(x["role"], t.isoformat(), x["content"]) for x in turns])
        )
    # the user's own folders never: the import reads only this question's export
    # every category cloud and none skipped: under the default settings a session the import
    # judges sensitive (health, sexuality) is written private and an adult one is not stored,
    # so neither enters the index; the data is public
    with (
        taint.pinned(
            {"browse": {"cloud_categories": list(lists.CATEGORIES), "skip_categories": []}}
        ),
        env(
            HOME=str(home),
            USERPROFILE=str(home),
            APPDATA=str(home),
            LOCALAPPDATA=str(home),
            CODEX_HOME=str(home),
            GEMINI_CLI_HOME=str(home),
            COPILOT_HOME=str(home),
            KEEPFOLD_CHATS_DIR=str(home / "projects"),
            KEEPFOLD_CHAT_EXPORT_DIR=str(tmp / "exports"),
        ),
    ):
        chats._save(SOURCE, convs)
        v = Vault(root)
        counts = chat_import.run(v)
    pages = {}
    for (src, cid), p in chat_import._ledger(EventLog(v).iter_events()).items():
        if src == SOURCE and (pid := chat_import._pid(p)):
            pages[pid] = cids[cid.rpartition("/")[2]]
    return root, pages, counts


def noans(every: list[dict], path: Path) -> list[dict]:
    """The dated no-answer slice as questions: each item is asked of its source question's
    haystack, dated as that question, with no gold session. The id ends in `_abs`, so the
    report and summarise count it as an abstention."""
    by_id = {q["question_id"]: q for q in every}
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        if (src := by_id.get(item["source_question_id"])) is None:
            raise SystemExit(f"{item['id']}: its source question is not in --data")
        out.append(
            {
                "question_id": f"{item['id']}_abs",
                "question_type": item["type"],
                "question": item["q"],
                "question_date": item["as_of"],
                "answer": "",
                "answer_session_ids": [],
                "haystack_session_ids": src["haystack_session_ids"],
                "haystack_dates": src["haystack_dates"],
                "haystack_sessions": src["haystack_sessions"],
            }
        )
    return out


def sessions(ids: list[str], pages: dict[str, str]) -> list[str]:
    """The ranked page ids as session ids, each session once."""
    return list(dict.fromkeys(pages[i] for i in ids if i in pages))


def scores(
    got: list[str], gold: list[str], abstain: bool, searched: bool = False
) -> dict[str, float]:
    """`searched`: recall's weak-result flag; with no hits it is flagged too (an abstention)."""
    flag = searched or not got
    if abstain:
        return {"Empty": float(not got), "Abstain": float(flag)}
    rel = set(gold)
    top = got[:LIMIT]
    dcg = sum(1 / math.log2(r + 2) for r, s in enumerate(top) if s in rel)
    ideal = sum(1 / math.log2(r + 2) for r in range(min(len(rel), LIMIT)))
    out = {"nDCG@10": dcg / ideal if ideal else 0.0, "Flag": float(flag)}
    for k in (5, 10):
        n = len(rel & set(got[:k]))
        out[f"R_any@{k}"], out[f"R_all@{k}"] = float(n > 0), float(n == len(rel))
    out["R_any@10 eff"] = float(out["R_any@10"] and not flag)
    return out


def run_question(q: dict, models: list[tuple[str, str | None, object]], tmp: Path) -> dict:
    """One question in a vault of its own, through every model and surface: {id, type,
    import_s, counts, runs: {model: {index_s, search, recall: {got, ms}}}}."""
    from keepfold.mcp_server import Keepfold

    t = time.perf_counter()
    root, pages, counts = make_vault(tmp, q)
    out = {
        "id": q["question_id"],
        "type": q["question_type"],
        "pages": len(pages),
        "import_s": time.perf_counter() - t,
        "counts": counts,
        "runs": {},
    }
    now = when(q["question_date"])
    day = local_day(now.astimezone())  # the product's day: it rolls over at 04:00
    for key, name, embed in models:
        run: dict = {}
        with as_of(name, day, embed, arm_of(key)):
            idx = Index(Vault(root), Catalog.load(Vault(root)))
            t = time.perf_counter()
            if embed is not None:  # every chunk, as `keepfold model build`
                semantic.vectors(idx, embed, len(embed(["x"])[0]))
            run["index_s"] = time.perf_counter() - t
            if "rare" not in out:  # E-RARE: the question's rare terms in its own vault
                out["rare"] = keyword_arm.rare_terms(idx, q["question"])
            t = time.perf_counter()
            hits = semantic.recall(idx, q["question"], embed, LIMIT, chats=True, near=True)
            run["search"] = {
                "got": sessions([h["id"] for h in hits], pages),
                "ms": (time.perf_counter() - t) * 1000,
            }
            k = Keepfold(Vault(root))
            k.sessions.clock = lambda: now
            t = time.perf_counter()
            res = k.keepfold_recall(q["question"], limit=LIMIT, chats=True)
            run["recall"] = {
                "got": sessions([h["id"] for h in res["hits"]], pages),
                "searched": "searched" in res,
                "ms": (time.perf_counter() - t) * 1000,
            }
        out["runs"][key] = run
    semantic._MEM.clear()  # this vault's cached rows; the next question has another
    return out


def summarise(rows: list[dict], questions: dict[str, dict], key: str, surface: str) -> dict:
    groups: dict[str, list[dict]] = {}
    for r in rows:
        q = questions[r["id"]]
        abstain = q["question_id"].endswith("_abs")
        run = r["runs"][key][surface]
        s = scores(run["got"], q["answer_session_ids"], abstain, run.get("searched", False))
        for g in (
            "all",
            "abstention (_abs)" if abstain else "answerable",
            f"type {q['question_type']}",
        ):
            groups.setdefault(g, []).append(s)
    out = {}
    for g, v in groups.items():
        out[g] = {"n": len(v)}
        for m in (*METRICS, "Empty", "Abstain", "Flag", "R_any@10 eff"):
            if xs := [x[m] for x in v if m in x]:
                out[g][m] = statistics.fmean(xs)
    ms = sorted(r["runs"][key][surface]["ms"] for r in rows)
    out["latency"] = {
        "p50": statistics.median(ms),
        "p95": ms[min(len(ms) - 1, math.ceil(0.95 * len(ms)) - 1)],
    }
    return out


def report(res: dict) -> str:
    which = f"sample, seed {res['seed']}" if res["sampled"] else "all"
    out = [
        f"# LongMemEval-S retrieval, {res['when']}",
        "",
        f"{NOTE}.",
        "",
        f"{res['n']} questions ({which}"
        f"{', types ' + ','.join(res['types']) if res['types'] else ''}); commit "
        f"{res['commit']}; {res['platform']}, CPU only. Each haystack session is an "
        f"imported {SOURCE} chat page (user turns only, as shipped), chats=True; today = the "
        f"question_date. A hit is a page made from an answer session; R_any@k: one answer "
        f"session in the top k, R_all@k: all of them; Empty: the share of _abs questions "
        f"with no hits; Abstain: the share of _abs questions with no hits or a weak-result flag "
        f"(recall surface only); Flag: the share of answerable questions flagged; "
        f"R_any@10 eff: a gold session in the top 10 and not flagged.",
        "",
        "## Overall (answerable questions)",
        "",
        "| model | surface | "
        + " | ".join(METRICS)
        + " | Empty | Abstain | Flag | p50 ms | p95 ms |",
        "|---|---|" + "---|" * (len(METRICS) + 5),
    ]
    for r in res["results"]:
        s = r["summary"]
        a = s.get("answerable", {})
        out.append(
            f"| {r['model']} | {r['surface']} | "
            + " | ".join(bs._f(a.get(m)) for m in METRICS)
            + f" | {bs._f(s.get('abstention (_abs)', {}).get('Empty'))} | "
            f"{bs._f(s.get('abstention (_abs)', {}).get('Abstain'))} | "
            f"{bs._f(a.get('Flag'))} | "
            f"{s['latency']['p50']:.0f} | {s['latency']['p95']:.0f} |"
        )
    ans = lambda r: r["summary"].get("answerable", {})  # noqa: E731
    out += [
        "",
        "R_any@10 eff (answerable): "
        + ", ".join(
            f"{r['model']} {r['surface']} {bs._f(ans(r).get('R_any@10 eff'))}"
            for r in res["results"]
        ),
    ]
    t = res["timings"]
    out += [
        "",
        f"Timings: {t['total_s']:.0f} s in all, {t['per_question_s']:.1f} s per "
        f"question (import {t['import_s_mean']:.1f} s; embedding every chunk, per model: "
        + ", ".join(f"{k} {v:.1f} s" for k, v in t["index_s_mean"].items())
        + "). Embedding cache (passages): "
        + (
            ", ".join(
                f"{k} {c['hit_rate']:.0%} hits of {c['hits'] + c['misses']}"
                for k, c in res["cache"].items()
            )
            or "none"
        )
        + ".",
        "",
        "Import counts: " + ", ".join(f"{k} {v}" for k, v in sorted(res["counts"].items())) + ".",
        "",
    ]
    for r in res["results"]:
        s = r["summary"]
        out += [
            f"## {r['model']}, {r['surface']}: per slice",
            "",
            "| slice | n | " + " | ".join(METRICS) + " | Empty |",
            "|---|---|" + "---|" * (len(METRICS) + 1),
        ]
        out += [
            f"| {g} | {s[g]['n']} | "
            + " | ".join(bs._f(s[g].get(m)) for m in (*METRICS, "Empty"))
            + " |"
            for g in sorted((g for g in s if g != "latency"), key=lambda g: (g != "all", g))
        ]
        out.append("")
    return "\n".join(out)


def commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=True,
        ).stdout.strip()
    except OSError, subprocess.CalledProcessError:
        return "unknown"


def _parse_args() -> argparse.Namespace:
    """The command line."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--models", default="bm25,bge-small,gemma2")
    ap.add_argument("--limit", type=int, default=0, help="a stratified sample of N (0: all)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--rare", default="off", help="E-RARE arms: off, B, C, comma separated")
    ap.add_argument("--types", default="", help="question types, comma separated (all)")
    ap.add_argument(
        "--time",
        default="A",
        choices=("A", "B", "C", "D"),
        help="E-TIME arm: query.TIME_ARM for the whole run (docs/benchmarks/prereg/E-TIME.md)",
    )
    ap.add_argument(
        "--half",
        choices=("all", "dev", "held"),
        default="all",
        help="E-TIME split: dev if the first 8 hex digits of sha256(question_id) are even, "
        "else held",
    )
    ap.add_argument(
        "--noans",
        type=Path,
        default=None,
        help="E-TIME's dated_noans.jsonl: run that slice (--data supplies its haystacks)",
    )
    ap.add_argument(
        "--abs",
        choices=("all", "only", "none"),
        default="all",
        help="the 30 no-answer `_abs` questions: with the rest, only them, or none",
    )
    return ap.parse_args()


def _run_questions(a: argparse.Namespace, qs: list[dict]):
    """Every question through every model on fresh vaults: (rows, models, seconds in total)."""
    rows: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="keepfold-lme-", ignore_cleanup_errors=True) as tmp:
        # never the real home: no ~/.keepfold read or written, no Hugging Face token
        home = Path(tmp) / "home"
        home.mkdir()
        os.environ.update(
            HOME=str(home),
            USERPROFILE=str(home),
            APPDATA=str(home),
            LOCALAPPDATA=str(home),
            HF_HUB_DISABLE_TELEMETRY="1",
            HF_HOME=str(bs.BENCH / "hf"),
        )
        os.environ.pop("KEEPFOLD_VAULT", None)
        models = []
        for key in a.models.split(","):
            name = bs.MODELS[key]["name"]
            models.append((key, name, Cached(bs.embedder(key)) if name else None))
        models = expand(models, a.rare.split(","))
        t0 = time.perf_counter()  # after the models load
        for n, q in enumerate(qs, 1):
            t = time.perf_counter()
            rows.append(run_question(q, models, Path(tmp) / str(n)))
            print(
                f"{n}/{len(qs)} {q['question_id']} {time.perf_counter() - t:.1f} s",
                file=sys.stderr,
                flush=True,
            )
    return rows, models, time.perf_counter() - t0


def _result(a: argparse.Namespace, qs: list[dict], run: tuple, types: list[str]) -> dict:
    """The raw result of a run: settings, counts, cache and timing figures, every row."""
    rows, models, total = run
    by_id = {q["question_id"]: q for q in qs}
    counts: dict[str, int] = {}
    for r in rows:
        for k, v in r["counts"].items():
            counts[k] = counts.get(k, 0) + v
    return {
        "when": f"{datetime.now():%Y-%m-%d %H:%M}",
        "note": NOTE,
        "commit": commit(),
        "provenance": bench_stats.provenance(
            [a.data, *([a.noans] if a.noans else [])], a.models.split(",")
        ),
        "platform": platform.platform(),
        "data": a.data.name,
        "models": a.models.split(","),
        "n": len(qs),
        "sampled": bool(a.limit),
        "seed": a.seed,
        "types": types,
        "ids": [q["question_id"] for q in qs],
        "counts": counts,
        "cache": {
            k: {"hits": e.hits, "misses": e.misses, "hit_rate": e.hits / max(1, e.hits + e.misses)}
            for k, _, e in models
            if e is not None
        },
        "timings": {
            "total_s": total,
            "per_question_s": total / max(1, len(qs)),
            "import_s_mean": statistics.fmean(r["import_s"] for r in rows),
            "index_s_mean": {
                k: statistics.fmean(r["runs"][k]["index_s"] for r in rows) for k, _, _ in models
            },
        },
        "results": [
            {
                "model": k,
                "name": n or "FTS5 BM25 only",
                "surface": s,
                "summary": summarise(rows, by_id, k, s),
            }
            for k, n, _ in models
            for s in SURFACES
        ],
        "rows": rows,
    }


def main() -> None:
    a = _parse_args()
    types = [t for t in a.types.split(",") if t]
    from keepfold import query  # E-TIME: one arm per run, read once per query by the product

    query.TIME_ARM = a.time
    with a.data.open(encoding="utf-8") as f:
        every = json.load(f)
    if a.noans:
        qs = noans(every, a.noans)
    else:
        if a.half != "all":
            every = [q for q in every if half_of(q["question_id"]) == a.half]
        qs = sample(every, a.limit, a.seed, types, a.abs)
    del every
    res = _result(a, qs, _run_questions(a, qs), types)
    res["time"] = a.time
    RESULTS.mkdir(parents=True, exist_ok=True)
    raw = RESULTS / f"longmemeval-{datetime.now():%Y%m%d-%H%M%S}.json"
    raw.write_text(json.dumps(res), encoding="utf-8")
    md = report(res)
    raw.with_suffix(".md").write_text(md + "\n", encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")  # a Windows console is cp1252
    print(md)
    print(f"\nwritten to {raw.with_suffix('.md')} and .json", file=sys.stderr)


if __name__ == "__main__":
    main()
