"""E-S18 scoring of the arm files of `scripts/s18_arms.py` (docs/benchmarks/prereg/E-S18.md).

`fit`: per model and arm, pass percent per stratum on the fit worlds, the guard (no stratum but
the multi-hop one drops more than 1 point against `default`) and the variant each family keeps.
`held`: on the held-out worlds (a dev part and a generated part, pooled by question with the split
in the world id), per arm the multi-hop pass with its interval, the paired gain over `default`
(world-cluster bootstrap within each form, 10,000 draws, seed 0) and every other stratum's change.

uv run python scripts/s18_score.py fit  <dir> --models bge-small,gemma2
uv run python scripts/s18_score.py held <dir> --models bge-small,gemma2
uv run python scripts/s18_score.py bench <search-*.json> --models bm25,bge-small
`bench`: a bench_search.py run with `--rare default,<arms> --modes weighted`; each arm's nDCG@10
against `default` over every question, paired bootstrap as scripts/bench_compare.py.
Files of `fit` and `held` are `<dir>/<model>-<arm>-<split>.jsonl`, the split `dev` or `heldout`.
"""

from __future__ import annotations

import argparse
import random
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from s18_consts import ARMS  # noqa: E402

from memlife.score import (  # noqa: E402
    STRATA_ALL,
    SystemScores,
    load_dataset,
    load_thresholds,
    read_results,
)

DATA = ROOT / "memlife" / "data" / "v5"
FAMILIES = {
    "A": ["cov34", "cov40"],
    "B": ["pair2", "pair4", "pair2l", "pair4l"],
    "C": ["ent4", "ent4l"],
}
HOP = "S18"  # the multi-hop stratum
DRAWS, SEED = 10_000, 0
Row = tuple[str, str, str, str, float]  # (pooled world id, form, stratum, question id, pass)


def rows(path: Path, split: str) -> list[Row]:
    """The per-question pass of one arm file, over the questions its worlds hold."""
    qs, _ = load_dataset(DATA / split)
    recs, sup = read_results([str(path)])
    thr = (load_thresholds(None).get("keepfold") or {}).get("threshold")
    sc = SystemScores("keepfold", recs, qs, sup["keepfold"], thr)
    return [
        (f"{split}:{q['world_id']}", q["form"], q["stratum"], i, sc.qscore[i])
        for i, q in sc.qs.items()
        if i in sc.qscore
    ]


def load(d: Path, model: str, arm: str, splits: tuple[str, ...]) -> list[Row]:
    return [r for s in splits for r in rows(d / f"{model}-{arm}-{s}.jsonl", s)]


def pct(rs: list[Row], stratum: str) -> tuple[float, int]:
    v = [r[4] for r in rs if r[2] == stratum]
    return (100 * sum(v) / len(v), len(v)) if v else (float("nan"), 0)


def gain(base: list[Row], arm: list[Row], stratum: str) -> tuple[float, float, float]:
    """Paired mean difference (arm minus base) over `stratum` questions, with the 2.5 and 97.5
    percentiles of a world-cluster bootstrap that resamples worlds within each form."""
    b = {(r[0], r[3]): r for r in base if r[2] == stratum}
    per: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0])
    for r in arm:
        if (r[0], r[3]) in b:
            c = per[(r[1], r[0])]
            c[0] += r[4] - b[(r[0], r[3])][4]
            c[1] += 1
    forms: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for k in sorted(per):
        forms[k[0]].append(k)
    point = sum(c[0] for c in per.values()) / sum(c[1] for c in per.values())
    rng, est = random.Random(SEED), []
    for _ in range(DRAWS):
        tot = n = 0.0
        for ks in forms.values():
            for _ in ks:
                c = per[ks[rng.randrange(len(ks))]]
                tot, n = tot + c[0], n + c[1]
        est.append(tot / n)
    est.sort()
    return point, est[int(0.025 * DRAWS)], est[int(0.975 * DRAWS) - 1]


def drops(base: list[Row], arm: list[Row]) -> dict[str, float]:
    """Every stratum but the multi-hop one: arm minus base pass, in points."""
    return {s: pct(arm, s)[0] - pct(base, s)[0] for s in STRATA_ALL if s != HOP and pct(base, s)[1]}


def fit(d: Path, models: list[str], arms: list[str]) -> None:
    data = {m: {a: load(d, m, a, ("dev",)) for a in arms} for m in models}
    for m in models:
        print(f"## {m}: pass % per stratum, fit worlds (n S18 = {pct(data[m]['default'], HOP)[1]})")
        print("| arm | " + " | ".join(STRATA_ALL) + " | worst other |")
        for a in arms:
            cells = [
                f"{pct(data[m][a], s)[0]:.1f}" if pct(data[m][a], s)[1] else "-" for s in STRATA_ALL
            ]
            worst = min(drops(data[m]["default"], data[m][a]).values())
            print(f"| {a} | " + " | ".join(cells) + f" | {worst:+.1f} |")
    print("\n## family choice (guard: no other stratum down > 1 point, both models)")
    for fam, variants in FAMILIES.items():
        ok = [
            v
            for v in variants
            if all(min(drops(data[m]["default"], data[m][v]).values()) >= -1.0 for m in models)
        ]
        score = {
            v: sum(pct(data[m][v], HOP)[0] * pct(data[m][v], HOP)[1] / 100 for m in models)
            for v in ok
        }
        best = max(ok, key=lambda v: (score[v], -variants.index(v)), default=None)
        print(f"family {fam}: passing {ok}, S18 passes summed {score}, chosen {best}")


def held(d: Path, models: list[str], arms: list[str]) -> None:
    for m in models:
        data = {a: load(d, m, a, ("dev", "heldout")) for a in arms}
        base = data["default"]
        print(f"## {m}: held-out, 36 worlds (S18 n = {pct(base, HOP)[1]})")
        print(
            "| arm | S18 pass | gain vs default [95% interval] | worst other (point) | down > 1 |"
        )
        for a in arms:
            g = gain(base, data[a], HOP)
            dr = drops(base, data[a])
            worst = min(dr, key=dr.get)
            bad = ", ".join(f"{s} {v:+.1f}" for s, v in dr.items() if v < -1.0) or "none"
            interval = f"{100 * g[0]:+.1f} [{100 * g[1]:+.1f}, {100 * g[2]:+.1f}]"
            top = f"{pct(data[a], HOP)[0]:.1f}"
            print(f"| {a} | {top} | {interval} | {worst} {dr[worst]:+.1f} | {bad} |")
        print("\n| arm | " + " | ".join(STRATA_ALL) + " |")
        for a in arms:
            cells = [f"{pct(data[a], s)[0]:.1f}" if pct(data[a], s)[1] else "-" for s in STRATA_ALL]
            print(f"| {a} | " + " | ".join(cells) + " |")


def bench(path: Path, models: list[str], arms: list[str]) -> None:
    import json

    import bench_compare as bc

    b = bc._bench()
    rel = {q["id"]: q["rel"] for f in ("questions.jsonl", "heldout.jsonl") for q in b.load(f)}
    res = bc.surfaces(json.loads(path.read_text("utf-8")), "all", b.HELD)
    print("| model | arm | default | arm | change [95% interval] | up / down |")
    for m in models:
        per = {s: bc.per_question(res[m, s], rel, "nDCG@10", b.scores) for mm, s in res if mm == m}
        for s in per:
            if s != "search":
                c = bc.compare(per["search"], per[s], DRAWS, SEED)
                arm, change = s.removeprefix("search weighted+"), f"{c['delta']:+.4f}"
                print(
                    f"| {m} | {arm} | {c['old']:.4f} | {c['new']:.4f} "
                    f"| {change} [{c['lo']:+.4f}, {c['hi']:+.4f}] | {c['wins']} / {c['losses']} |"
                )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="s18_score")
    ap.add_argument("mode", choices=("fit", "held", "bench"))
    ap.add_argument("dir", type=Path, help="the arm files' folder, or the bench result file")
    ap.add_argument("--models", default="bge-small,gemma2")
    ap.add_argument("--arms", default=",".join(ARMS), help="the arm files present")
    a = ap.parse_args(argv)
    {"fit": fit, "held": held, "bench": bench}[a.mode](
        a.dir, a.models.split(","), a.arms.split(",")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
