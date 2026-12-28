"""E1.8b: paired bootstrap (10,000 draws, seed 0) of two `keepfold chat eval` runs=3 summaries
(model questions only; clusters = the questions).
uv run python scripts/e18b_chat_stats.py off.json on.json"""

import json
import random
import statistics
import sys
from pathlib import Path


def boot(d: list[float], n: int = 10000) -> tuple[float, float, float]:
    rng = random.Random(0)
    m = sorted(statistics.fmean(rng.choices(d, k=len(d))) for _ in range(n))
    return statistics.fmean(d), m[int(0.025 * n)], m[int(0.975 * n)]


def main() -> None:
    off, on = (json.loads(Path(p).read_text(encoding="utf-8")) for p in sys.argv[1:3])
    a, b = {r["id"]: r for r in off["rows"]}, {r["id"]: r for r in on["rows"]}
    ids = sorted(a)
    out = {}
    for key in ("pass_all", "wrong_cite"):
        out[key] = {
            "off": sum(a[i][key] for i in ids),
            "on": sum(b[i][key] for i in ids),
            "diff_rate": boot([float(b[i][key]) - float(a[i][key]) for i in ids]),
        }
    out["totals"] = {"off": off["totals"], "on": on["totals"]}
    out["median_secs"] = {"off": off["median_secs"], "on": on["median_secs"]}
    out["n_model_questions"] = len(ids)
    out["flips"] = {
        "fixed": [i for i in ids if b[i]["pass_all"] and not a[i]["pass_all"]],
        "broke": [i for i in ids if a[i]["pass_all"] and not b[i]["pass_all"]],
    }
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
