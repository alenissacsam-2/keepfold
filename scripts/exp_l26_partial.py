"""L26: does the partial-vector rule (fa38396f2) keep half-filled search at or above keyword-only?

    uv run python scripts/exp_l26_partial.py [--model bge-small] [--fills 0.2,0.5,0.8,1]
    uv run python scripts/exp_l26_partial.py --selfcheck   (fake embedder, 24 questions)

Pre-registration: docs/benchmarks/prereg/L26.md. Arms: A keyword only, B fused at a fill with the
rule ON (as shipped), C the same with the rule OFF (`rank._unread_ids` patched to the empty set,
a test-only patch here), D the fully filled index. Metric: nDCG@10 per question over the
answerable questions, paired bootstrap (10,000 draws, seed 0). Timings are not read.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import random
import statistics
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_search as bs

from keepfold import semantic
from keepfold.semantic import rank

DRAWS, SEED = 10000, 0


@contextlib.contextmanager
def rule_off():
    """The pre-5-Dec behaviour: no page counts as not embedded yet, so it needs the cover floor."""
    old = rank._unread_ids
    rank._unread_ids = lambda *_a, **_k: set()
    try:
        yield
    finally:
        rank._unread_ids = old


def ndcg(rows: list[dict], by_id: dict) -> dict[str, float]:
    """Per-question nDCG@10 for the answerable questions."""
    return {
        r["id"]: bs.scores(r["got"], by_id[r["id"]]["rel"])["nDCG@10"]
        for r in rows
        if by_id[r["id"]]["rel"]
    }


def paired(x: dict[str, float], y: dict[str, float]) -> tuple[float, float, float]:
    """Mean of x-y over shared questions and its paired bootstrap 95% interval."""
    d = [x[i] - y[i] for i in x if i in y]
    rng, n = random.Random(SEED), len(d)
    means = sorted(statistics.fmean(rng.choices(d, k=n)) for _ in range(DRAWS))
    return statistics.fmean(d), means[int(0.025 * DRAWS)], means[int(0.975 * DRAWS) - 1]


def experiment(key: str, fills: list[float], questions: list[dict]) -> dict:
    by_id = {q["id"]: q for q in questions}
    name = bs.MODELS[key]["name"]
    with tempfile.TemporaryDirectory(prefix="keepfold-l26-", ignore_cleanup_errors=True) as tmp:
        idx = bs.make_vault(Path(tmp) / "vault", bs.load("docs.jsonl"))
        embed = bs.embedder(key)
        semantic.vectors(idx, embed, len(embed(["x"])[0]))  # every chunk, once
        out = {}
        with bs.patched(None):
            out["A"] = ndcg(bs.run(idx, questions, None, name=None), by_id)
        for f in fills:
            for arm, ctx in (("B", contextlib.nullcontext()), ("C", rule_off())):
                with ctx, bs.partial(f), bs.patched(name):
                    out[f"{arm}{f:g}"] = ndcg(bs.run(idx, questions, embed, name=name), by_id)
        semantic.release()
    return out


def report(res: dict, fills: list[float]) -> dict:
    a = res["A"]
    table = {"A": statistics.fmean(a.values()), "n": len(a), "fills": {}}
    for f in fills:
        b, c = res[f"B{f:g}"], res[f"C{f:g}"]
        table["fills"][f"{f:g}"] = {
            "B": statistics.fmean(b.values()),
            "C": statistics.fmean(c.values()),
            "B-A": paired(b, a),
            "B-C": paired(b, c),
        }
    return table


def selfcheck() -> None:
    assert abs(paired({"a": 1.0, "b": 1.0}, {"a": 1.0, "b": 1.0})[0]) < 1e-12
    m, lo, hi = paired({str(i): 1.0 for i in range(50)}, {str(i): 0.0 for i in range(50)})
    assert (m, lo, hi) == (1.0, 1.0, 1.0)
    qs = bs.load("questions.jsonl")[:24]
    res = experiment("fake", [1.0], qs)
    assert res["B1"] == res["C1"], "fully filled: the rule changes nothing"
    assert set(res["A"]) == {q["id"] for q in qs if q["rel"]}
    print("selfcheck ok")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", default="bge-small")
    ap.add_argument("--fills", default="0.2,0.5,0.8,1")
    ap.add_argument("--out")
    ap.add_argument("--selfcheck", action="store_true")
    a = ap.parse_args()
    if a.selfcheck:
        selfcheck()
        return
    fills = [float(f) for f in a.fills.split(",")]
    res = experiment(a.model, fills, bs.load("questions.jsonl"))
    table = report(res, fills)
    print(json.dumps(table, indent=1))
    if a.out:
        Path(a.out).write_text(json.dumps({"table": table, "per_question": res}), "utf-8")


if __name__ == "__main__":
    main()
