"""X3.2: repeat the tier-3 verdict (bench_abstain.llm_yes) on the stored top-3 chunks of lme.jsonl
and score the abstention ceiling. Prereg: docs/benchmarks/prereg/X3.2.md.

    uv run python scripts/exp_t3abstain.py ROWS.jsonl --llm MODEL --llm-url URL [--repeats 20]

Repeat 1 is the verdict bench_abstain.py already stored (`llm_yes`); repeats 2.. are asked here.
Verdicts are cached in ROWS.t3.json (resumable). Prints a JSON summary.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_abstain as ba


def verdicts(rows, runner, repeats, cache_path):
    """{id: [verdict x repeats]} (True yes, False no, None none), asked only where missing."""
    cache = json.loads(cache_path.read_text("utf-8")) if cache_path.exists() else {}
    for n, r in enumerate(rows, 1):
        v = cache.setdefault(r["id"], [r["llm_yes"]])
        while len(v) < repeats:
            v.append(ba.llm_yes(runner, r["q"], r["top3"]))
        if n % 20 == 0:
            cache_path.write_text(json.dumps(cache), "utf-8")
            print(f"{n}/{len(rows)}", file=sys.stderr, flush=True)
    cache_path.write_text(json.dumps(cache), "utf-8")
    return cache


def boot(x, draws=10_000, seed=0):
    """Mean and 95% CI of per-question rates x, bootstrapped over questions."""
    rng = np.random.default_rng(seed)
    x = np.asarray(x, float)
    m = x[rng.integers(0, len(x), (draws, len(x)))].mean(1)
    return float(x.mean()), float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def summary(rows, cache, repeats):
    no = lambda i: np.array([v is False for v in cache[i][:repeats]], float)  # noqa: E731
    ab = [r for r in rows if r["abs"]]
    ans = [r for r in rows if not r["abs"]]
    hit = lambda r: float(r["gold_rank"] is not None and r["gold_rank"] <= 10)  # noqa: E731
    none = np.mean([v is None for r in rows for v in cache[r["id"]][:repeats]])
    out = {"repeats": repeats, "n_abs": len(ab), "n_answerable": len(ans), "none_rate": none}
    for name, grp in (("abs_abstain", ab), ("ans_cost_R_any10", ans)):
        if not grp:
            continue
        w = np.array([1.0 if name == "abs_abstain" else hit(r) for r in grp])[:, None]
        per = np.array([no(r["id"]) for r in grp]) * w  # questions x repeats; cost = hit and no
        out[name] = dict(zip(("mean", "lo", "hi"), boot(per.mean(1)), strict=True))
        out[name]["per_repeat"] = [round(float(per[:, k].mean()), 4) for k in range(repeats)]
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("rows", type=Path)
    ap.add_argument("--llm", required=True)
    ap.add_argument("--llm-url", required=True)
    ap.add_argument("--repeats", type=int, default=20)
    ap.add_argument("--only-abs", action="store_true", help="skip the answerable questions")
    ap.add_argument("--ans-ids", type=Path, help="keep only the answerable ids listed in FILE")
    a = ap.parse_args()
    rows = [json.loads(x) for x in a.rows.read_text("utf-8").splitlines() if x]
    rows = [
        r for r in rows if r["mode"] == "bge-small" and r["kind"] == "q" and (r["top3"] or r["abs"])
    ]
    if a.ans_ids:
        keep = set(a.ans_ids.read_text("utf-8").split())
        rows = [r for r in rows if r["abs"] or r["id"] in keep]
    if a.only_abs:
        rows = [r for r in rows if r["abs"]]
    cache = verdicts(rows, ba.ollama(a.llm, a.llm_url), a.repeats, a.rows.with_suffix(".t3.json"))
    print(json.dumps(summary(rows, cache, a.repeats), indent=1))
