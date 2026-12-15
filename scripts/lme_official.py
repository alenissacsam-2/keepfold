"""Rescore a bench_longmemeval result the way LongMemEval's own code scores retrieval.

LongMemEval's `src/retrieval/run_retrieval.py` and `eval_utils.py` (xiaowu0162/LongMemEval) differ
from our report in three ways, all applied here:
- they skip the 30 `_abs` questions and every question whose user turns carry no `has_answer`
  label (51 of the 56 single-session-assistant ones in LongMemEval-S), so 419 questions count;
- an answer session is relevant only if one of its user turns has `has_answer` (they rename the
  others `noans` in a session-level run);
- their DCG leaves rank 2 undiscounted: rel[0] + sum(rel[i] / log2(i + 1)) for i >= 1, with the
  ideal DCG over the top k of every relevance sorted.
recall_any@k, recall_all@k and ndcg_any@k are their names. The ranked lists are the `got` session
ids a result JSON keeps per question, model and surface; nothing is rerun.

    uv run python scripts/lme_official.py --data .bench/longmemeval/longmemeval_s_cleaned.json \
        .bench/results/longmemeval-<stamp>.json
"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

KS = (5, 10)


def relevant(q: dict) -> set[str]:
    """Answer sessions with a user turn marked has_answer (LongMemEval's session-level labels)."""
    ans = set(q["answer_session_ids"])
    return {
        sid
        for sid, turns in zip(q["haystack_session_ids"], q["haystack_sessions"], strict=True)
        if sid in ans and any(t["role"] == "user" and t.get("has_answer") for t in turns)
    }


def dcg(rels: list[int]) -> float:
    return sum(r if i == 0 else r / math.log2(i + 1) for i, r in enumerate(rels))


def scores(got: list[str], rel: set[str], k: int) -> tuple[float, float, float]:
    top = got[:k]
    hit = set(top)
    ideal = dcg([1] * min(len(rel), k))
    return (
        float(any(s in hit for s in rel)),
        float(all(s in hit for s in rel)),
        dcg([1 if s in rel else 0 for s in top]) / ideal if ideal else 0.0,
    )


def table(result: dict, data: list[dict]) -> str:
    by_id = {q["question_id"]: q for q in data}
    sums: dict[tuple, list] = defaultdict(list)
    skipped = 0
    for row in result["rows"]:
        q = by_id[row["id"]]
        rel = relevant(q)
        if "_abs" in q["question_id"] or not rel:
            skipped += 1
            continue
        for model, run in row["runs"].items():
            for surface in ("search", "recall"):
                got = run[surface]["got"]
                vals = [v for k in KS for v in scores(got, rel, k)]
                for key in ("all", row["type"]):
                    sums[(model, surface, key)].append(vals)
    heads = [f"{m}@{k}" for k in KS for m in ("recall_any", "recall_all", "ndcg_any")]
    out = [
        f"LongMemEval's own scoring: {skipped} questions skipped (_abs, or no user-turn label).",
        "",
        "| model | surface | slice | n | " + " | ".join(heads) + " |",
        "|---" * (4 + len(heads)) + "|",
    ]
    order = sorted(sums, key=lambda m: (m[0], m[1], m[2] != "all", m[2]))
    for model, surface, key in order:
        rows = sums[(model, surface, key)]
        means = " | ".join(f"{sum(c) / len(rows):.3f}" for c in zip(*rows, strict=True))
        out.append(f"| {model} | {surface} | {key} | {len(rows)} | {means} |")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("result", type=Path)
    a = ap.parse_args()
    with a.data.open(encoding="utf-8") as f:
        data = json.load(f)
    with a.result.open(encoding="utf-8") as f:
        result = json.load(f)
    print(table(result, data))


if __name__ == "__main__":
    main()
