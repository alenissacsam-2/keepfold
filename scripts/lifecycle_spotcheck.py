"""L56: a hand-labelled spot check of the lifecycle bench's deterministic scorer.

    uv run python scripts/lifecycle_spotcheck.py sample            -> the 100 item ids (stdout)
    uv run python scripts/lifecycle_spotcheck.py capture OUT_DIR   -> served.json (what the server
        served, no verdict) and scorer.json (the scorer's verdict), for the sampled items, bm25
    uv run python scripts/lifecycle_spotcheck.py compare LABELS.csv SCORER.json

The hand labeller reads served.json and the fixture, never scorer.json, until the CSV is final.
Pre-registration: docs/benchmarks/prereg/L56.md.
"""

from __future__ import annotations

import csv
import json
import math
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_lifecycle as bl

SEED, N = 56, 100


def population() -> list[dict]:
    """Every question of the worlds that run here (the team world needs keepfold_business)."""
    ws = [w for w in bl.load() if not w.get("team") or bl.team_available()]
    return [q | {"world": w["world"]} for w in ws for q in w["questions"]]


def sample() -> list[str]:
    """Proportional by stratum (largest remainder), a seeded draw inside each, ids sorted."""
    by: dict[str, list[str]] = {}
    for q in population():
        by.setdefault(q["stratum"], []).append(q["id"])
    total = sum(map(len, by.values()))
    quota = {s: N * len(v) / total for s, v in by.items()}
    take = {s: math.floor(x) for s, x in quota.items()}
    for s in sorted(by, key=lambda s: (take[s] - quota[s], s))[: N - sum(take.values())]:
        take[s] += 1
    rng = random.Random(SEED)
    return sorted(i for s in sorted(by) for i in rng.sample(sorted(by[s]), take[s]))


def capture(out: Path) -> None:
    """Run the sampled items' worlds once (bm25) and keep the served output of each ask."""
    ids = set(sample())
    served: dict[str, dict] = {}
    asks = bl.Live.ask
    scan = bl.scan

    def rec_ask(self, q):
        o = asks(self, q)
        served.setdefault(q["id"], []).append(o)  # the pre-probe, then the one run
        return o

    def rec_scan(live, canaries, gone, **kw):
        w = scan(live, canaries, gone, **kw)
        served.setdefault("_scan", []).append({"canaries": canaries, "where": w})
        return w

    bl.Live.ask, bl.scan = rec_ask, rec_scan
    rows, scans = [], {}
    for w in bl.load():
        if w.get("team") and not bl.team_available():
            continue
        only = ids & {q["id"] for q in w["questions"]}
        if not only:
            continue
        served.pop("_scan", None)
        with tempfile.TemporaryDirectory(prefix="kf-l56-", ignore_cleanup_errors=True) as d:
            rows += bl.run_world(w, "bm25", None, Path(d), runs=1, only=only)
        scans[w["world"]] = served.pop("_scan", [])
    qs = {q["id"]: q for q in population()}
    items = {
        i: {"q": qs[i], "served": served.get(i, [])} for i in sorted(ids)
    }  # [pre-probe, run] for a question with `pre`, else [run]
    out.mkdir(parents=True, exist_ok=True)
    (out / "served.json").write_text(
        json.dumps({"items": items, "scans": scans}, ensure_ascii=False, indent=1), "utf-8"
    )
    verdict = {r["id"]: {"pass": r["passes"] == 1, "pre": r["pre"], "why": r["why"]} for r in rows}
    (out / "scorer.json").write_text(json.dumps(verdict, ensure_ascii=False, indent=1), "utf-8")


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return c - h, c + h


def compare(labels: Path, scorer: Path) -> None:
    lab = {r["id"]: r for r in csv.DictReader(labels.open(encoding="utf-8", newline=""))}
    sc = json.loads(scorer.read_text("utf-8"))
    assert set(lab) == set(sc) and len(lab) == N, (len(lab), len(sc))
    bad = [i for i in sorted(lab) if (lab[i]["label"] == "pass") != sc[i]["pass"]]
    k = N - len(bad)
    lo, hi = wilson(k, N)
    print(f"agreement {k}/{N} = {k / N:.1%}, Wilson 95% CI {lo:.1%} to {hi:.1%}")
    for i in bad:
        print(i, "label", lab[i]["label"], "| scorer", sc[i]["pass"], sc[i]["pre"] or sc[i]["why"])


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "sample":
        print("\n".join(sample()))
    elif cmd == "capture":
        capture(Path(sys.argv[2]))
    else:
        compare(Path(sys.argv[2]), Path(sys.argv[3]))
