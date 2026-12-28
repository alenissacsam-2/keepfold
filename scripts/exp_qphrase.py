"""X2.8 experiment: the local 2B writes question phrasings per page (dry run on the bench fixture).

    uv run python scripts/exp_qphrase.py gen OUT.jsonl [--port 1235] [--model qphrase] [--limit N]
    uv run python scripts/exp_qphrase.py judge OUT.jsonl JUDGED.jsonl   # answerable from the page?
    uv run python scripts/exp_qphrase.py score BASE.dump ARM.dump [--model bge-small] [--mode M]

`gen` and `judge` talk to an LM Studio server with the 2B loaded (one model at a time); `score` is
the paired bootstrap (10,000 draws, seed 0) over two `bench_search.py --dump` files. The phrasings
are made up for the bench vault only: `bench_search.py` appends them when KEEPFOLD_QPHRASE names
the OUT file."""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "bench"
PREFIXES = ("n-en", "n-hi", "n-ml", "c-en", "c-hi", "c-ml")
LANGS = {"en": "English", "hi": "Hindi (Devanagari script)", "ml": "Malayalam (Malayalam script)"}


def chat(port: int, model: str, system: str, user: str, max_tokens: int = 200) -> str:
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
            {"role": "assistant", "content": "<think>\n\n</think>\n\n"},  # thinking off
        ],
        "temperature": 0,
        "seed": 0,
        "max_tokens": max_tokens,
    }
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/chat/completions",
        json.dumps(body).encode(),
        {"Content-Type": "application/json"},
    )
    out = json.load(urllib.request.urlopen(req, timeout=300))
    return re.sub(
        r"<think>.*?</think>", "", out["choices"][0]["message"]["content"], flags=re.DOTALL
    )


def docs() -> list[dict]:
    rows = [json.loads(x) for x in (FIXTURE / "docs.jsonl").read_text("utf-8").splitlines() if x]
    return [d for d in rows if d["id"].startswith(PREFIXES)]


def gen(a: argparse.Namespace) -> None:
    out = Path(a.out)
    done = (
        {json.loads(x)["id"] for x in out.read_text("utf-8").splitlines()}
        if out.exists()
        else set()
    )
    todo = [d for d in docs() if d["id"] not in done][: a.limit or None]
    for d in todo:
        t = time.perf_counter()
        qs: dict[str, list[str]] = {}
        for code, name in LANGS.items():
            ask = (
                f"Page title: {d['title']}\nPage text: {d['text'][:1500]}\n\nWrite 2 different "
                f"short questions a student might type to find this page, in {name}. One per "
                "line, no numbering, no other text."
            )
            raw = chat(a.port, a.model, "You write search questions.", ask)
            qs[code] = [x.strip(" -*\t") for x in raw.splitlines() if x.strip()][:2]
        row = {"id": d["id"], "q": qs, "s": round(time.perf_counter() - t, 2)}
        with out.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def judge(a: argparse.Namespace) -> None:
    by_id = {d["id"]: d for d in docs()}
    out = Path(a.judged)
    for line in Path(a.out).read_text("utf-8").splitlines():
        r = json.loads(line)
        d = by_id[r["id"]]
        for code, qs in r["q"].items():
            for q in qs:
                ask = (
                    f"Page:\n{d['title']}\n{d['text'][:1500]}\n\nQuestion: {q}\n\nCan this page "
                    "answer the question? Reply with one word: yes or no."
                )
                v = chat(a.port, a.model, "You judge search questions.", ask, 5).strip().lower()
                with out.open("a", encoding="utf-8", newline="\n") as f:
                    f.write(
                        json.dumps(
                            {"id": r["id"], "lang": code, "q": q, "yes": v.startswith("yes")},
                            ensure_ascii=False,
                        )
                        + "\n"
                    )


def _scores(dump: str, model: str, mode: str) -> dict[str, dict[str, float]]:
    import bench_search as b

    qs = {q["id"]: q for q in b.load("questions.jsonl") + b.load("heldout.jsonl")}
    out = {}
    for line in Path(dump).read_text("utf-8").splitlines():
        r = json.loads(line)
        if r["model"] == model and r["mode"] == mode and r["question"] in qs:
            q = qs[r["question"]]
            if q["rel"]:
                out[q["id"]] = b.scores(r["ids"], q["rel"])
    return out


def boot(delta: np.ndarray) -> tuple[float, float, float]:
    rng = np.random.default_rng(0)
    m = [delta[rng.integers(0, len(delta), len(delta))].mean() for _ in range(10_000)]
    return float(delta.mean()), float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def _groups(b, q: dict) -> list[str]:
    """bench_search's slices, plus hi+ml and cross by dev (even id) or held (odd id) half."""
    out = b.slices(q)
    if q["id"].startswith(b.HELD):
        return out
    half = "held" if int(q["id"].rsplit("-", 1)[1]) % 2 else "dev"
    return out + [
        f"{n} {half}"
        for n, ok in (("hi+ml", q["lang"] in ("hi", "ml")), ("cross", q["type"] == "cross"))
        if ok
    ]


def score(a: argparse.Namespace) -> None:
    import bench_search as b

    qs = {q["id"]: q for q in b.load("questions.jsonl") + b.load("heldout.jsonl")}
    base, arm = _scores(a.base, a.model, a.mode), _scores(a.arm, a.model, a.mode)
    groups: dict[str, list[float]] = {}
    for i in base.keys() & arm.keys():
        d = arm[i]["nDCG@10"] - base[i]["nDCG@10"]
        for g in _groups(b, qs[i]):
            groups.setdefault(g, []).append(d)
    for g in sorted(groups):
        m, lo, hi = boot(np.array(groups[g]))
        print(f"{g:40s} n={len(groups[g]):4d} d={m:+.4f} [{lo:+.4f}, {hi:+.4f}]")
    for i in ("q-ml-07", "q-hi-09", "q-hi-10", "q-ml-24"):
        print(i, f"{base[i]['nDCG@10']:.3f} -> {arm[i]['nDCG@10']:.3f}")
    print(
        "median gen s",
        statistics.median([json.loads(x)["s"] for x in Path(a.gen).read_text("utf-8").splitlines()])
        if a.gen
        else "",
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("gen", "judge"):
        p = sub.add_parser(n)
        p.add_argument("out")
        if n == "judge":
            p.add_argument("judged")
        p.add_argument("--port", type=int, default=1235)
        p.add_argument("--model", default="qphrase")
        p.add_argument("--limit", type=int, default=0)
    p = sub.add_parser("score")
    p.add_argument("base")
    p.add_argument("arm")
    p.add_argument("--model", default="bge-small")
    p.add_argument("--mode", default="weighted+off")
    p.add_argument("--gen", default="")
    a = ap.parse_args()
    {"gen": gen, "judge": judge, "score": score}[a.cmd](a)
