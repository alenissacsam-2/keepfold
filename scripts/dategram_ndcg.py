"""DATEGRAM bar 3: nDCG@10 of the 692 questions through the end-to-end paths, base against build,
per slice (those of scripts/bench_search.py), the question pairs resampled 10,000 times, seed 0.
Run: uv run python scripts/dategram_ndcg.py BASE_DUMP NEW_DUMP   (dumps of `bench_search.py --paths
--dump FILE`). A slice where no question moved is identical by construction and not resampled."""

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

import bench_search
import bench_stats

QUESTIONS = Path(bench_search.FIXTURE) / "questions.jsonl"


def per_question(dump: Path, rel: dict) -> dict:
    """{(model, mode, question id): nDCG@10} of the answerable questions in `dump`."""
    out = {}
    for line in dump.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r["mode"].startswith("paths:") and r["question"] in rel and rel[r["question"]]:
            out[r["model"], r["mode"], r["question"]] = bench_search.scores(
                r["ids"], rel[r["question"]]
            )["nDCG@10"]
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    qs = {q["id"]: q for q in map(json.loads, QUESTIONS.read_text(encoding="utf-8").splitlines())}
    rel = {i: q["rel"] for i, q in qs.items()}
    base, new = per_question(Path(sys.argv[1]), rel), per_question(Path(sys.argv[2]), rel)
    assert base.keys() == new.keys(), "the two dumps hold different questions"
    groups = defaultdict(list)
    for (model, mode, qid), v in base.items():
        for s in bench_search.slices(qs[qid]):
            groups[model, mode, s].append(new[model, mode, qid] - v)
    worst, moved = 0.0, 0
    for (model, mode, s), diffs in sorted(groups.items()):
        if not any(diffs):
            continue
        lo, _ = bench_stats.bootstrap_ci(diffs)
        moved += 1
        worst = min(worst, lo)
        print(
            f"{model:10} {mode:13} {s:40} n={len(diffs):3} "
            f"mean {statistics.fmean(diffs):+.4f} LB {lo:+.4f}"
        )
    print(f"slices {len(groups)}; moved {moved}; worst LB {worst:+.4f} (bar >= -0.005)")


if __name__ == "__main__":
    main()
