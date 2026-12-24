"""Provenance stamps and bootstrap intervals for the published benchmark numbers.

    uv run python scripts/bench_stats.py ledger-lme RESULT.json DATA.json
    uv run python scripts/bench_stats.py ledger-locomo RESULT.json
    uv run python scripts/bench_stats.py cells

`ledger-*` turns a bench result file into the words-only per-question ledger under
docs/benchmarks/ledger/ (question ids and 0/1 or share scores, no question text). `cells`
prints the README table cells, each number with its 95% bootstrap interval. Seeded, so the same
ledger always gives the same cells; tests/test_bench_stats.py checks README.md against them.
"""

from __future__ import annotations

import hashlib
import json
import platform
import random
import statistics
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "docs" / "benchmarks" / "ledger"
DRAWS, SEED = 10000, 0


def bootstrap_ci(values: list[float], draws: int = DRAWS, seed: int = SEED) -> tuple[float, float]:
    """95% percentile interval of the mean, the questions resampled with replacement."""
    rng, n = random.Random(seed), len(values)
    means = sorted(statistics.fmean(rng.choices(values, k=n)) for _ in range(draws))
    return means[int(0.025 * draws)], means[int(0.975 * draws) - 1]


def cell(values: list[float]) -> str:
    """`0.966 (0.948 to 0.981)`: the mean and its interval, three places."""
    lo, hi = bootstrap_ci(values)
    return f"{statistics.fmean(values):.3f} ({lo:.3f} to {hi:.3f})"


def _git(*args: str) -> str:
    try:
        return subprocess.run(
            ["git", *args], cwd=ROOT, text=True, capture_output=True, check=True
        ).stdout.strip()
    except OSError, subprocess.CalledProcessError:
        return "unknown"


def provenance(files: list[Path], models: list[str]) -> dict:
    """What a result file needs to be reproduced: commit, dirty flag, machine class, date,
    the sha256 of every input file and the model names."""
    return {
        "commit": _git("rev-parse", "--short", "HEAD"),
        "dirty": bool(_git("status", "--porcelain", "--untracked-files=no")),
        "machine": f"{platform.system()} {platform.machine()}, {platform.processor() or '?'}",
        "date": date.today().isoformat(),
        "models": models,
        "fixtures": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()[:16] for p in files},
    }


def lme_ledger(result: dict, data: list[dict]) -> dict:
    """{ids, metric, <model>: [0/1 per answerable question]}: an answer session in the top 10 of
    `keepfold_recall`, the headline of the README's LongMemEval-S row."""
    gold = {q["question_id"]: set(q["answer_session_ids"]) for q in data}
    rows = [r for r in result["rows"] if not r["id"].endswith("_abs")]
    out: dict = {"metric": "R_any@10 (recall)", "ids": [r["id"] for r in rows]}
    for m in result["models"]:
        out[m] = [
            float(bool(gold[r["id"]] & set(r["runs"][m]["recall"]["got"][:10]))) for r in rows
        ]
    return out


def locomo_ledger(result: dict) -> dict:
    """{ids, metric, <model>: {"R@5": [...], "R@10": [...]}} for categories 1 to 4."""
    rows = [
        q for c in result["rows"] for q in c["questions"] if q["cat"] in (1, 2, 3, 4) and q["gold"]
    ]
    out: dict = {"metric": "R@5, R@10 (recall)", "ids": [q["id"] for q in rows]}
    for m in result["models"]:
        out[m] = {}
        for k in (5, 10):
            out[m][f"R@{k}"] = [
                len(set(q["gold"]) & set(q["runs"][m]["recall"]["got"][:k])) / len(set(q["gold"]))
                for q in rows
            ]
    return out


def readme_cells() -> dict[str, str]:
    """The README's LongMemEval-S and LoCoMo cells, from the committed ledgers."""
    lme = json.loads((LEDGER / "longmemeval.json").read_text("utf-8"))
    loc = json.loads((LEDGER / "locomo.json").read_text("utf-8"))
    out = {f"lme {m}": cell(lme[m]) for m in ("bm25", "bge-small")}
    for m in ("bm25", "bge-small"):
        out[f"locomo {m}"] = " / ".join(cell(loc[m][k]) for k in ("R@5", "R@10"))
    return out


def _write(name: str, ledger: dict, prov: dict) -> None:
    LEDGER.mkdir(parents=True, exist_ok=True)
    (LEDGER / name).write_bytes((json.dumps(ledger | {"provenance": prov}) + "\n").encode())


def main() -> None:
    cmd, args = sys.argv[1], [Path(a) for a in sys.argv[2:]]
    if cmd == "cells":
        for k, v in readme_cells().items():
            print(f"{k}: {v}")
        return
    result = json.loads(args[0].read_text("utf-8"))
    if cmd == "ledger-lme":
        data = json.loads(args[1].read_text("utf-8"))
        prov = {"result_commit": result["commit"], "result_file": args[0].name}
        _write(
            "longmemeval.json",
            lme_ledger(result, data),
            prov | provenance(args[1:], result["models"]),
        )
    elif cmd == "ledger-locomo":
        prov = {"result_commit": result["commit"], "result_file": args[0].name}
        _write("locomo.json", locomo_ledger(result), prov | provenance([], result["models"]))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
