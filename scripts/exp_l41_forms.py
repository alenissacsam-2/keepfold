"""L41 (X3.4): per-form MemLife scores with world-cluster intervals, and the pinned-date drift test.

Arm A is a MemLife run on the real wall clock, arm B the same run with `--pin-wall`. Rules and the
decisive line: docs/benchmarks/prereg/L41.md.

    uv run python scripts/exp_l41_forms.py A.jsonl B.jsonl [--data memlife/data/v5/dev]
"""

from __future__ import annotations

import argparse
from pathlib import Path

from memlife.report import _ci, _form_groups, world_bootstrap
from memlife.score import FORMS, SystemScores, load_dataset, load_thresholds, read_results

ROOT = Path(__file__).resolve().parent.parent


def load(path: str, qs: dict) -> SystemScores:
    recs, support = read_results([path])
    system = recs[0]["system"]
    thr = (
        load_thresholds(None).get(system) or {}
    )  # the frozen abstain threshold, as the report reads it
    return SystemScores(system, recs, qs, support[system], thr.get("threshold"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--data", default=str(ROOT / "memlife" / "data" / "v5" / "dev"))
    args = ap.parse_args()
    qs, _ = load_dataset(Path(args.data))
    a, b = load(args.a, qs), load(args.b, qs)
    ids = set(a.qscore) & set(b.qscore)
    print("| form | A unpinned | B pinned | B minus A | A half-width | drift |")
    print("|---|---|---|---|---|---|")
    for f in [*FORMS, None]:
        ga = {
            k: {w: {i: v for i, v in d.items() if i in ids} for w, d in ws.items()}
            for k, ws in _form_groups(a, f).items()
        }
        gb = {
            k: {w: {i: v for i, v in d.items() if i in ids} for w, d in ws.items()}
            for k, ws in _form_groups(b, f).items()
        }
        ra, rb = world_bootstrap(ga), world_bootstrap(gb)
        if ra is None:  # a form this run did not cover
            continue
        rd = world_bootstrap(gb, ga)
        half = (ra[2] - ra[1]) / 2
        drift = rd[1] > 0 or rd[2] < 0 or abs(rd[0]) > half
        print(
            f"| {f or 'all forms'} | {_ci(ra)} | {_ci(rb)} | {_ci(rd)} | "
            f"{100 * half:.1f} | {'DRIFT' if drift else 'none'} |"
        )
    moved = [(i, a.qscore[i], b.qscore[i]) for i in sorted(ids) if a.qscore[i] != b.qscore[i]]
    print(f"\nquestions with a different pass^5: {len(moved)} of {len(ids)}")
    for i, x, y in moved:
        print(f"- {i} ({qs[i]['stratum']}): A {x:.3f}, B {y:.3f}")


if __name__ == "__main__":
    main()
