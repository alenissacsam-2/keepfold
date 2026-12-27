"""LoCoMo, retrieval only: does the shipped search find the sessions holding the evidence?

LoCoMo (snap-research/locomo, locomo10.json, CC BY-NC 4.0): 10 long two-person conversations,
19 to 32 dated sessions each, about 2,000 questions whose `evidence` names the dialogue turns
(a session number and a turn number) that hold the answer. The data is read from `--dir` (default
.bench/locomo, git-ignored) and fetched there only with `--download`; it is never committed.

Per conversation one throwaway vault gets every session the way bench_longmemeval.py imports a
haystack (its `make_vault`: a ChatGPT export conversation per session, stamped with the session's
date, then `chat_import.run`). Both speakers are people and a chat page keeps the user's turns
only, so every turn goes in as the user's, prefixed with its speaker's name; a shared photo adds
its caption. The import runs with every sensitive category pinned cloud (`taint.pinned`; the
data is public), so no session is written private and left out of the index. "Today" is noon
the day after the last session. Each question then runs through
the same two surfaces as bench_longmemeval.py (chats=True):
- search: `semantic.recall` (limit 10, near);
- recall: `keepfold_recall` over the MCP class (limit 10).
The questions of a conversation share its vault: ranking reads no recall history (recall_log is
telemetry only), so their order does not matter.

Scored per session, since a page is made from a session and turn-level ranks do not exist:
R@k is the share of a question's evidence sessions in the top k pages' sessions, R_all@k 1 when
all are. Reported per category (the ints in the data: 1 multi-hop, 2 temporal, 3 open-domain,
4 single-hop, 5 adversarial) and over 1-4, the set competitors headline. Retrieval only: no
reader, no judge, so no answer accuracy is measured or claimed.

    uv run python scripts/bench_locomo.py [--download] [--dir .bench/locomo]
        [--models bm25,bge-small] [--limit N]

Models load as in bench_search.py, from KEEPFOLD_BENCH_MODELS or .bench/models, with Hugging
Face offline: a model that is not already there is skipped with a message, never fetched.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import re
import statistics
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_longmemeval as lme
import bench_search as bs
import bench_stats

from keepfold import semantic, taint
from keepfold.browse import lists
from keepfold.catalog import Catalog
from keepfold.events import local_day
from keepfold.index import Index
from keepfold.semantic import keyword_arm
from keepfold.vault import Vault

URL = "https://raw.githubusercontent.com/snap-research/locomo/main/data/locomo10.json"
DIR = lme.ROOT / ".bench" / "locomo"  # git-ignored, as the other bench data
LIMIT = 10
CATEGORIES = {1: "multi-hop", 2: "temporal", 3: "open-domain", 4: "single-hop", 5: "adversarial"}
HEADLINE = "categories 1-4"
METRICS = ("R@5", "R@10", "R_all@5", "R_all@10")
NOTE = "retrieval only (session-level evidence recall), no reader or judge"
_EVIDENCE = re.compile(r"D(\d+):\d+")
_SESSION = re.compile(r"session_(\d+)")


def sessions_of(conv: dict) -> list[tuple[int, datetime, list[dict]]]:
    """(number, start, turns) of each non-empty session, in order."""
    c = conv["conversation"]
    out = []
    for key, turns in c.items():
        if (m := _SESSION.fullmatch(key)) and turns:
            t = datetime.strptime(c[f"{key}_date_time"], "%I:%M %p on %d %B, %Y")
            out.append((int(m[1]), t, turns))
    return sorted(out, key=lambda s: s[0])


def said(turn: dict) -> str:
    text = f"{turn['speaker']}: {turn.get('text', '')}"
    return text + (f" (shares a photo: {turn['blip_caption']})" if turn.get("blip_caption") else "")


def haystack(conv: dict) -> dict:
    """The conversation as bench_longmemeval.py's question shape, a session a chat."""
    sid, ss = conv["sample_id"], sessions_of(conv)
    return {
        "haystack_session_ids": [f"{sid}_s{n}" for n, _, _ in ss],
        # lme.when reads the first 10 and the last 5 characters
        "haystack_dates": [f"{t:%Y/%m/%d} (-) {t:%H:%M}" for _, t, _ in ss],
        "haystack_sessions": [
            [{"role": "user", "content": said(x)} for x in turns] for _, _, turns in ss
        ],
    }


def gold(conv: dict, qa: dict, known: set[str]) -> list[str]:
    """The question's evidence sessions that exist (a few evidence strings are malformed)."""
    found = (
        f"{conv['sample_id']}_s{m[1]}"
        for e in qa.get("evidence") or []
        for m in _EVIDENCE.finditer(e)
    )
    return [s for s in dict.fromkeys(found) if s in known]


def run_conversation(
    conv: dict, models: list[tuple[str, str | None, object]], tmp: Path, limit: int = 0
) -> dict:
    """One conversation in a vault of its own, every question through every model and surface:
    {id, sessions, pages, import_s, counts, index_s: {model: s}, questions: [{id, cat, gold,
    runs: {model: {surface: {got, ms}}}}]}."""
    from keepfold.mcp_server import Keepfold

    t = time.perf_counter()
    hay = haystack(conv)
    # every category cloud: under the default settings a session the import judges sensitive
    # (health, sexuality: 35 of the 272) is written private and left out of the index, so 273
    # of the 1,536 headline questions had evidence no search could return (4 Dec)
    with taint.pinned({"browse": {"cloud_categories": list(lists.CATEGORIES)}}):
        root, pages, counts = lme.make_vault(tmp, hay)
    known = set(hay["haystack_session_ids"])
    qas = conv["qa"][:limit] if limit else conv["qa"]
    rows = [
        {
            "id": f"{conv['sample_id']}#{i}",
            "cat": qa.get("category"),
            "gold": gold(conv, qa, known),
            "runs": {},
        }
        for i, qa in enumerate(qas)
    ]
    out = {
        "id": conv["sample_id"],
        "sessions": len(known),
        "pages": len(pages),
        "import_s": time.perf_counter() - t,
        "counts": counts,
        "index_s": {},
        "questions": rows,
    }
    now = max(s[1] for s in sessions_of(conv)).replace(hour=12, minute=0) + timedelta(days=1)
    day = local_day(now.astimezone())
    for key, name, embed in models:
        with lme.as_of(name, day, embed, lme.arm_of(key)):
            idx = Index(Vault(root), Catalog.load(Vault(root)))
            t = time.perf_counter()
            if embed is not None:  # every chunk, as `keepfold model build`
                semantic.vectors(idx, embed, len(embed(["x"])[0]))
            out["index_s"][key] = time.perf_counter() - t
            k = Keepfold(Vault(root))
            k.sessions.clock = lambda: now
            for row, qa in zip(rows, qas, strict=True):
                q = str(qa["question"])
                if "rare" not in row:  # E-RARE: the question's rare terms in its own vault
                    row["rare"] = keyword_arm.rare_terms(idx, q)
                t = time.perf_counter()
                hits = semantic.recall(idx, q, embed, LIMIT, chats=True, near=True)
                search = {
                    "got": lme.sessions([h["id"] for h in hits], pages),
                    "ms": (time.perf_counter() - t) * 1000,
                }
                t = time.perf_counter()
                hits = k.keepfold_recall(q, limit=LIMIT, chats=True)["hits"]
                row["runs"][key] = {
                    "search": search,
                    "recall": {
                        "got": lme.sessions([h["id"] for h in hits], pages),
                        "ms": (time.perf_counter() - t) * 1000,
                    },
                }
    semantic._MEM.clear()  # this vault's cached rows; the next conversation has another
    return out


def scores(got: list[str], gold: list[str]) -> dict[str, float]:
    rel, out = set(gold), {}
    for k in (5, 10):
        n = len(rel & set(got[:k]))
        out[f"R@{k}"], out[f"R_all@{k}"] = n / len(rel), float(n == len(rel))
    return out


def summarise(convs: list[dict], key: str, surface: str) -> dict:
    """{slice: {n, metric: mean}} for the headline, every category and all, plus latency and
    the count of questions with no usable evidence (left out of every slice)."""
    groups: dict[str, list[dict]] = {}
    skipped, ms = 0, []
    for c in convs:
        for r in c["questions"]:
            run = r["runs"][key][surface]
            ms.append(run["ms"])
            if not r["gold"]:
                skipped += 1
                continue
            s = scores(run["got"], r["gold"])
            name = f"{r['cat']} {CATEGORIES.get(r['cat'], '?')}"
            for g in ("all", name, *([HEADLINE] if r["cat"] in (1, 2, 3, 4) else [])):
                groups.setdefault(g, []).append(s)
    out: dict = {
        g: {"n": len(v), **{m: statistics.fmean(x[m] for x in v) for m in METRICS}}
        for g, v in groups.items()
    }
    ms.sort()
    out["no_evidence"] = skipped
    out["latency"] = {
        "p50": statistics.median(ms) if ms else 0.0,
        "p95": ms[min(len(ms) - 1, math.ceil(0.95 * len(ms)) - 1)] if ms else 0.0,
    }
    return out


def report(res: dict) -> str:
    out = [
        f"# LoCoMo retrieval, {res['when']}",
        "",
        f"{NOTE}.",
        "",
        f"{res['conversations']} conversations, {res['questions']} questions; commit "
        f"{res['commit']}; {res['platform']}, CPU only. Each session is an imported chat "
        f"page (both speakers' turns, as the user's, name-prefixed), chats=True; today = the "
        f"day after the last session. R@k: the share of a question's evidence sessions in "
        f"the sessions of the top k pages; R_all@k: all of them.",
        "",
        f"## Overall ({HEADLINE}, the set competitors headline)",
        "",
        "| model | surface | n | " + " | ".join(METRICS) + " | p50 ms | p95 ms |",
        "|---|---|---|" + "---|" * (len(METRICS) + 2),
    ]
    for r in res["results"]:
        s = r["summary"]
        h = s.get(HEADLINE, {})
        out.append(
            f"| {r['model']} | {r['surface']} | {h.get('n', 0)} | "
            + " | ".join(bs._f(h.get(m)) for m in METRICS)
            + f" | {s['latency']['p50']:.0f} | {s['latency']['p95']:.0f} |"
        )
    t = res["timings"]
    out += [
        "",
        f"Timings: {t['total_s']:.0f} s in all (import {t['import_s']:.0f} s; "
        "embedding every chunk: "
        + (", ".join(f"{k} {v:.0f} s" for k, v in t["index_s"].items()) or "none")
        + f"). Questions with no usable evidence, left out: "
        f"{res['results'][0]['summary']['no_evidence'] if res['results'] else 0}.",
        "",
    ]
    for r in res["results"]:
        s = r["summary"]
        out += [
            f"## {r['model']}, {r['surface']}: per category",
            "",
            "| slice | n | " + " | ".join(METRICS) + " |",
            "|---|---|" + "---|" * len(METRICS),
        ]
        out += [
            f"| {g} | {s[g]['n']} | " + " | ".join(bs._f(s[g][m]) for m in METRICS) + " |"
            for g in sorted(
                (g for g in s if g not in ("latency", "no_evidence")),
                key=lambda g: (g[0].isdigit(), g),
            )
        ]
        out.append("")
    return "\n".join(out)


def models_present(keys: list[str]) -> list[tuple[str, str | None, object]]:
    """(key, name, cached embedder) of each model already on disk; others are skipped, said so."""
    out = []
    for key in keys:
        name = bs.MODELS[key]["name"]
        if name is None:
            out.append((key, None, None))
        elif any(bs._cache(name).glob("**/snapshots/*/*.onnx")):
            out.append((key, name, lme.Cached(bs.embedder(key))))
        else:
            print(
                f"{key}: {name} is not in {bs._cache(name)}; skipped (never downloaded here; "
                "`keepfold model download` fetches it)",
                file=sys.stderr,
            )
    return out


def _result(data: Path, rows: list[dict], models: list[tuple], t0: float) -> dict:
    """The raw result of a run: settings, timings, every row and the per-model summaries."""
    return {
        "when": f"{datetime.now():%Y-%m-%d %H:%M}",
        "note": NOTE,
        "commit": lme.commit(),
        "provenance": bench_stats.provenance([data], [k for k, _, _ in models]),
        "platform": platform.platform(),
        "data": str(data),
        "models": [k for k, _, _ in models],
        "conversations": len(rows),
        "questions": sum(len(c["questions"]) for c in rows),
        "timings": {
            "total_s": time.perf_counter() - t0,
            "import_s": sum(c["import_s"] for c in rows),
            "index_s": {
                k: sum(c["index_s"][k] for c in rows) for k, _, e in models if e is not None
            },
        },
        "results": [
            {
                "model": k,
                "name": n or "FTS5 BM25 only",
                "surface": s,
                "summary": summarise(rows, k, s),
            }
            for k, n, _ in models
            for s in lme.SURFACES
        ],
        "rows": rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dir", type=Path, default=DIR)
    ap.add_argument("--download", action="store_true", help=f"fetch {URL} into --dir first")
    ap.add_argument("--models", default="bm25,bge-small")
    ap.add_argument("--limit", type=int, default=0, help="the first N questions per conversation")
    ap.add_argument("--rare", default="off", help="E-RARE arms: off, B, C, comma separated")
    ap.add_argument("--out", type=Path, help="where the result files go (default: DIR/results)")
    a = ap.parse_args()
    data = a.dir / "locomo10.json"
    if a.download:
        a.dir.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(URL, timeout=60) as r:
            data.write_bytes(r.read())
        print(f"downloaded {data} ({data.stat().st_size:,} bytes)", file=sys.stderr)
    if not data.is_file():
        raise SystemExit(f"{data} is missing; run with --download")
    convs = json.loads(data.read_text("utf-8"))
    rows: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="keepfold-locomo-", ignore_cleanup_errors=True) as tmp:
        # never the real home: no ~/.keepfold read or written; never a model download
        home = Path(tmp) / "home"
        home.mkdir()
        os.environ.update(
            HOME=str(home),
            USERPROFILE=str(home),
            APPDATA=str(home),
            LOCALAPPDATA=str(home),
            HF_HUB_DISABLE_TELEMETRY="1",
            HF_HUB_OFFLINE="1",
            HF_HOME=str(bs.BENCH / "hf"),
        )
        os.environ.pop("KEEPFOLD_VAULT", None)
        models = lme.expand(models_present(a.models.split(",")), a.rare.split(","))
        t0 = time.perf_counter()
        for n, conv in enumerate(convs, 1):
            t = time.perf_counter()
            rows.append(run_conversation(conv, models, Path(tmp) / str(n), a.limit))
            print(
                f"{n}/{len(convs)} {conv['sample_id']}: {len(rows[-1]['questions'])} "
                f"questions, {time.perf_counter() - t:.1f} s",
                file=sys.stderr,
                flush=True,
            )
    res = _result(data, rows, models, t0)
    out = a.out or a.dir / "results"
    out.mkdir(parents=True, exist_ok=True)
    raw = out / f"locomo-{datetime.now():%Y%m%d-%H%M%S}.json"
    raw.write_text(json.dumps(res), encoding="utf-8")
    md = report(res)
    raw.with_suffix(".md").write_text(md + "\n", encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")  # a Windows console is cp1252
    print(md)
    print(f"\nwritten to {raw.with_suffix('.md')} and .json", file=sys.stderr)


if __name__ == "__main__":
    main()
