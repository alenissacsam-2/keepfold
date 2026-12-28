"""E2.13 score: run the STN date check over tests/fixtures/dates_stn.jsonl and print found/false
against the pre-registered bar (docs/benchmarks/prereg/E2-13.md)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from keepfold.lint_dates import conflicts

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "dates_stn.jsonl"
# `bench_stn.py <path>` scores another fixture (the held-out set) with the same bar.


def score(rows: list[dict]) -> tuple[int, list[list[str]], list[str]]:
    """(planted conflicts found, reported sets that match no group, groups missed)."""
    group = {r["id"]: r["group"] for r in rows}
    found_groups: set[str] = set()
    false: list[list[str]] = []
    for pages in conflicts((r["id"], r["body"]) for r in rows):
        gs = {group[p] for p in pages}
        if len(gs) == 1 and next(iter(gs)).startswith("c"):
            found_groups.add(next(iter(gs)))
        else:
            false.append(pages)
    return len(found_groups), false, sorted({f"c{i:02d}" for i in range(1, 11)} - found_groups)


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else FIXTURE
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    n, false, missed = score(rows)
    sys.stdout.reconfigure(encoding="utf-8")
    print(f"found {n}/10 missed {missed} false {len(false)} {false}")
    print("PASS" if n >= 8 and len(false) <= 2 else "KILL")
