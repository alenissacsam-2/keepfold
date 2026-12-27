"""E-RARE's tables and verdicts from the bench result files (docs/benchmarks/prereg/E-RARE.md).

    uv run python scripts/bench_rare.py [--bench search-*.json]
        [--lme longmemeval-*.json --data longmemeval_s_cleaned.json] [--locomo locomo-*.json]
        [--n 10000] [--seed 0]

--bench is a bench_search.py run with `--rare off,B,C` (and the floor variants as modes), --lme and
--locomo are runs of their scripts with `--rare off,B,C`. Per model and surface, arms B and C are
compared with A (off) by the paired bootstrap of scripts/bench_compare.py (10,000 draws, seed 0,
the same resample for both arms); a language's one-sided "got worse" p-value (the share of draws
whose mean change is >= 0) goes to Holm-Bonferroni at a family-wise 0.05. Questions are tagged
by the pre-registered rule: the bench by docs/benchmarks/prereg/E-RARE-slice.json, the other two
by the `rare` terms each row recorded. The kill-bar lines are printed as PASS or FAIL, never
decided by hand.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_compare as bc
import bench_locomo as loc
import bench_longmemeval as lme
import bench_search as bs

SLICE = bs.ROOT / "docs" / "benchmarks" / "prereg" / "E-RARE-slice.json"
ARMS = ("B", "C")
GAIN, NON_RARE_LB, POINT_GUARD = 0.02, -0.005, -0.005
FA_POINT, FA_UB = 0.005, 0.010
FLOORS = ("weighted", "weighted@0.15", "weighted@0.25", "weighted@0.35")


def worse_p(d: list[float], n: int, seed: int) -> float:
    """One-sided p that the change is a loss: the share of bootstrap means that are >= 0 (1.0 for
    no data or no change at all)."""
    if not d or not any(abs(x) > 1e-9 for x in d):
        return 1.0
    rng = random.Random(seed)
    return sum(statistics.fmean(rng.choices(d, k=len(d))) >= 0 for _ in range(n)) / n


def holm(ps: dict[str, float], alpha: float = 0.05) -> list[str]:
    """The keys Holm-Bonferroni rejects (step down: the k-th smallest p against alpha/(m-k))."""
    out, m = [], len(ps)
    for k, (key, p) in enumerate(sorted(ps.items(), key=lambda kv: kv[1])):
        if p > alpha / (m - k):
            break
        out.append(key)
    return out


def share_ub(xs: list[float], n: int, seed: int) -> float:
    """The 97.5th percentile of the bootstrap mean of a 0/1 list."""
    if not xs:
        return 0.0
    rng = random.Random(seed)
    means = sorted(statistics.fmean(rng.choices(xs, k=len(xs))) for _ in range(n))
    return means[int(0.975 * (len(means) - 1))]


def row(name: str, c: dict) -> str:
    return (
        f"| {name} | {c['n']} | {c['old']:.3f} | {c['new']:.3f} | {c['delta']:+.3f} | "
        f"[{c['lo']:+.3f}, {c['hi']:+.3f}] | {c['wins']} / {c['losses']} / {c['ties']} |"
    )


HEAD = [
    "| group | n | A | arm | change | 95% interval | up / down / same |",
    "|---|---|---|---|---|---|---|",
]


def verdict(name: str, ok: bool, detail: str) -> str:
    return f"- {'PASS' if ok else 'FAIL'}: {name} ({detail})"


# ---- the bench ----------------------------------------------------------------------------------


def bench_runs(results: list[dict]) -> dict[tuple[str, str], dict]:
    """{(model, label): {"main": rows, "held": rows, "neg": rows}} (rows: [{id, got}])."""
    return {
        (r["model"], x["mode"]): {
            "main": x["rows"],
            "held": x["heldout"]["rows"],
            "neg": x["negatives"]["rows"],
        }
        for r in results
        for x in r["runs"]
    }


def bench_scores(run: dict, rel: dict, lang: dict, half: str) -> dict[str, dict]:
    """{question id: {"ndcg", "empty"}} of the answerable questions of `half`: "even" and "odd"
    (main ids), "held" (heldout.jsonl), "judge" = odd + held (read once)."""
    rows = []
    if half in ("even", "odd", "judge"):
        want = {"even": 0, "odd": 1, "judge": 1}[half]
        rows += [r for r in run["main"] if int(r["id"].rsplit("-", 1)[1]) % 2 == want]
    if half in ("held", "judge"):
        rows += run["held"]
    return {
        r["id"]: {
            "ndcg": bs.scores(r["got"], rel[r["id"]])["nDCG@10"],
            "empty": float(not r["got"]),
            "lang": lang[r["id"]],
        }
        for r in rows
        if rel[r["id"]]
    }


def bench_section(path: Path, n: int, seed: int) -> list[str]:
    results = json.loads(path.read_text("utf-8"))
    runs = bench_runs(results)
    qs = {q["id"]: q for f in ("questions.jsonl", "heldout.jsonl") for q in bs.load(f)}
    rel = {i: q["rel"] for i, q in qs.items()}
    lang = {i: q["lang"] for i, q in qs.items()}
    tagged = json.loads(SLICE.read_text("utf-8"))["tagged"]
    rare = set(tagged["questions"]) | set(tagged["heldout"])
    out = [f"## Bench fixture ({path.name})", ""]
    for model in sorted({m for m, _ in runs}):
        if (model, "weighted") not in runs:
            continue
        out += [f"### {model}", ""]
        base = bench_scores(runs[model, "weighted"], rel, lang, "judge")
        verdicts = {a: [] for a in ARMS}
        for arm in ARMS:
            got = runs.get((model, f"weighted+rare{arm}"))
            if not got:
                continue
            new = bench_scores(got, rel, lang, "judge")
            groups = {
                "rare slice (odd + held-out)": lambda i: i in rare,
                "non-rare (odd + held-out)": lambda i: i not in rare,
                "all (odd + held-out)": lambda i: True,
            }
            comp = {
                g: bc.compare(
                    {i: v["ndcg"] for i, v in base.items() if f(i)},
                    {i: v["ndcg"] for i, v in new.items() if f(i)},
                    n,
                    seed,
                )
                for g, f in groups.items()
            }
            out += [f"Arm {arm}, nDCG@10, shipped floor:", "", *HEAD]
            out += [row(g, c) for g, c in comp.items()]
            held = {
                "rare slice (held-out only)": lambda i: i in rare and i.startswith(bs.HELD),
                "rare slice (odd main only)": lambda i: i in rare and not i.startswith(bs.HELD),
            }
            out += [
                row(
                    g,
                    bc.compare(
                        {i: v["ndcg"] for i, v in base.items() if f(i)},
                        {i: v["ndcg"] for i, v in new.items() if f(i)},
                        n,
                        seed,
                    ),
                )
                for g, f in held.items()
            ]
            out.append("")
            r, nr = comp["rare slice (odd + held-out)"], comp["non-rare (odd + held-out)"]
            verdicts[arm].append(
                verdict(
                    "rare-slice gain point >= +0.02 and LB > 0",
                    r["delta"] >= GAIN and r["lo"] > 0,
                    f"{r['delta']:+.3f}, LB {r['lo']:+.3f}",
                )
            )
            verdicts[arm].append(
                verdict(
                    "pooled non-rare LB >= -0.005",
                    nr["lo"] >= NON_RARE_LB,
                    f"{nr['delta']:+.3f}, LB {nr['lo']:+.3f}",
                )
            )
            out += _by_language(base, new, rare, arm, verdicts[arm], n, seed)
        out += _floors(runs, model, rel, lang, rare)
        out += _no_hits(runs, model, rel, lang, n, seed, verdicts)
        for arm, vs in verdicts.items():
            out += [f"Verdicts, {model}, arm {arm} (bench lines of the kill bar):", "", *vs, ""]
    return out


def _by_language(base, new, rare, arm, verdicts, n, seed) -> list[str]:
    """Per-language point change and Holm, for the non-rare group and for all questions."""
    out = []
    for name, keep in (("non-rare", lambda i: i not in rare), ("all", lambda i: True)):
        langs = sorted({v["lang"] for i, v in base.items() if keep(i)})
        d = {
            lg: [
                new[i]["ndcg"] - base[i]["ndcg"] for i in base if keep(i) and base[i]["lang"] == lg
            ]
            for lg in langs
        }
        ps = {lg: worse_p(x, n, seed) for lg, x in d.items()}
        rej = holm(ps)
        pts = {lg: statistics.fmean(x) for lg, x in d.items()}
        low = {lg: p for lg, p in pts.items() if p < POINT_GUARD}
        changed = {lg: (len(x), round(pts[lg], 4), ps[lg]) for lg, x in d.items() if pts[lg]}
        out += [
            f"Per language, {name} questions, arm {arm}: {len(langs)} languages; "
            f"languages whose mean moved (n, change, p worse): "
            + (", ".join(f"{lg} {v}" for lg, v in sorted(changed.items())) or "none"),
            "",
        ]
        verdicts.append(
            verdict(
                f"per-language point guard >= -0.005, {name}",
                not low,
                "worst " + (f"{min(pts, key=pts.get)} {min(pts.values()):+.4f}" if pts else "-"),
            )
        )
        verdicts.append(
            verdict(f"Holm one-sided 'worse' tests, {name}", not rej, f"rejected: {rej or 'none'}")
        )
    return out


def _floors(runs, model, rel, lang, rare) -> list[str]:
    """The even-numbered fit half: nDCG@10 of each arm at each floor variant (a rival to the
    pin: does a lower floor alone do the same?)."""
    out = [
        f"Even-numbered bench questions only, {model}: nDCG@10 by floor and arm (rare / non-rare):",
        "",
    ]
    out += ["| floor | A | B | C |", "|---|---|---|---|"]
    for fl in FLOORS:
        cells = []
        for arm in ("off", *ARMS):
            label = fl if arm == "off" else f"{fl}+rare{arm}"
            if (model, label) not in runs:
                cells.append("-")
                continue
            s = bench_scores(runs[model, label], rel, lang, "even")
            r = [v["ndcg"] for i, v in s.items() if i in rare]
            o = [v["ndcg"] for i, v in s.items() if i not in rare]
            cells.append(f"{statistics.fmean(r):.3f} / {statistics.fmean(o):.3f}")
        out.append(f"| {fl} | " + " | ".join(cells) + " |")
    return out + [""]


def _no_hits(runs, model, rel, lang, n, seed, verdicts) -> list[str]:
    """The false-absent budget: answerable questions that come back with no hit."""
    out = [
        f"No-hit share of answerable questions, {model}, and Empty of the no-answer set:",
        "",
    ]
    out += [
        "| arm | held-out no-hit | UB | odd + held-out no-hit | no-answer Empty |",
        "|---|---|---|---|---|",
    ]
    for arm in ("off", *ARMS):
        label = "weighted" if arm == "off" else f"weighted+rare{arm}"
        if (model, label) not in runs:
            continue
        held = list(bench_scores(runs[model, label], rel, lang, "held").values())
        judge = list(bench_scores(runs[model, label], rel, lang, "judge").values())
        h = [v["empty"] for v in held]
        neg = [not r["got"] for r in runs[model, label]["neg"]]
        ub = share_ub(h, n, seed)
        out.append(
            f"| {arm} | {statistics.fmean(h):.4f} | {ub:.4f} | "
            f"{statistics.fmean(v['empty'] for v in judge):.4f} | {sum(neg)} of {len(neg)} |"
        )
        if arm == "off":
            base_fa = statistics.fmean(h)
        elif model == "bm25":
            verdicts[arm].append(
                verdict(
                    "false-absent held-out point <= 0.5% and UB <= 1.0% (bm25, absolute)",
                    statistics.fmean(h) <= FA_POINT and ub <= FA_UB,
                    f"{statistics.fmean(h):.4f}, UB {ub:.4f}; arm A itself: {base_fa:.4f}",
                )
            )
        if arm != "off":
            verdicts[arm].append(
                verdict(
                    f"held-out no-hit no higher than arm A's ({model})",
                    statistics.fmean(h) <= base_fa,
                    f"{base_fa:.4f} -> {statistics.fmean(h):.4f}",
                )
            )
    return out + [""]


# ---- LongMemEval-S and LoCoMo -----------------------------------------------------------------


def lme_section(path: Path, data: Path, n: int, seed: int) -> list[str]:
    res = json.loads(path.read_text("utf-8"))
    rows = res["rows"]
    abs_ids = {r["id"] for r in rows if r["id"].endswith("_abs")}
    gold = {q["question_id"]: q["answer_session_ids"] for q in json.loads(data.read_text("utf-8"))}
    out = [f"## LongMemEval-S ({path.name}): {len(rows)} questions, {len(abs_ids)} `_abs`", ""]
    models = list(res["models"])
    for model in models:
        for surface in lme.SURFACES:
            out += [f"### {model}, {surface}", "", *HEAD]
            verdicts = {a: [] for a in ARMS}
            for arm in ARMS:
                key = f"{model}/rare{arm}"
                if key not in rows[0]["runs"]:
                    continue
                sc = {}
                for r in rows:
                    if r["id"] in abs_ids:
                        continue
                    for k in (model, key):
                        run = r["runs"][k][surface]
                        sc[r["id"], k] = lme.scores(run["got"], gold[r["id"]], False, False)
                for metric in ("nDCG@10", "R_any@10"):
                    for g in ("rare", "non-rare", "all"):
                        ids = [
                            r["id"]
                            for r in rows
                            if r["id"] not in abs_ids
                            and (g == "all" or bool(r["rare"]) == (g == "rare"))
                        ]
                        c = bc.compare(
                            {i: sc[i, model][metric] for i in ids},
                            {i: sc[i, key][metric] for i in ids},
                            n,
                            seed,
                        )
                        out.append(row(f"arm {arm}, {metric}, {g}", c))
                        if metric == "nDCG@10" and g == "non-rare":
                            verdicts[arm].append(
                                verdict(
                                    "non-rare nDCG@10 LB >= -0.005",
                                    c["lo"] >= NON_RARE_LB,
                                    f"{c['delta']:+.3f}, LB {c['lo']:+.3f}",
                                )
                            )
                ans = [r for r in rows if r["id"] not in abs_ids]
                nohit = {
                    k: sum(not r["runs"][k][surface]["got"] for r in ans) for k in (model, key)
                }
                empty = {
                    k: sum(not r["runs"][k][surface]["got"] for r in rows if r["id"] in abs_ids)
                    for k in (model, key)
                }
                out.append(
                    f"| arm {arm}: answerable no-hit | {len(ans)} | {nohit[model] / len(ans):.4f} "
                    f"({nohit[model]}) | {nohit[key] / len(ans):.4f} ({nohit[key]}) | | | |"
                )
                out.append(
                    f"| arm {arm}: official-30 `_abs` Empty (count) | {len(abs_ids)} | "
                    f"{empty[model]} | {empty[key]} | | | |"
                )
                verdicts[arm].append(
                    verdict(
                        "answerable no-hit point not up",
                        nohit[key] <= nohit[model],
                        f"{nohit[model]} -> {nohit[key]} of {len(ans)}",
                    )
                )
                verdicts[arm].append(
                    verdict(
                        "official-30 _abs Empty down by at most one",
                        empty[key] >= empty[model] - 1,
                        f"{empty[model]} -> {empty[key]}",
                    )
                )
            out.append("")
            for arm, vs in verdicts.items():
                out += [f"Verdicts, {model} {surface}, arm {arm}:", "", *vs, ""]
    return out


def locomo_section(path: Path, n: int, seed: int) -> list[str]:
    res = json.loads(path.read_text("utf-8"))
    out = [f"## LoCoMo ({path.name}): {res['questions']} questions", ""]
    for model in res["models"]:
        for surface in lme.SURFACES:
            out += [f"### {model}, {surface}", "", *HEAD]
            verdicts = {a: [] for a in ARMS}
            for arm in ARMS:
                key = f"{model}/rare{arm}"
                for metric in ("R@10", "R_all@10", "R@5"):
                    for g in ("rare", "non-rare", "all"):
                        old, new = {}, {}
                        for c in res["rows"]:
                            for r in c["questions"]:
                                if not r["gold"] or key not in r["runs"]:
                                    continue
                                if g != "all" and bool(r["rare"]) != (g == "rare"):
                                    continue
                                uid = r["id"]
                                old[uid] = loc.scores(r["runs"][model][surface]["got"], r["gold"])[
                                    metric
                                ]
                                new[uid] = loc.scores(r["runs"][key][surface]["got"], r["gold"])[
                                    metric
                                ]
                        if not old:
                            continue
                        comp = bc.compare(old, new, n, seed)
                        out.append(row(f"arm {arm}, {metric}, {g}", comp))
                        if metric == "R@10" and g == "non-rare":
                            verdicts[arm].append(
                                verdict(
                                    "non-rare R@10 LB >= -0.005",
                                    comp["lo"] >= NON_RARE_LB,
                                    f"{comp['delta']:+.3f}, LB {comp['lo']:+.3f}",
                                )
                            )
            out.append("")
            for arm, vs in verdicts.items():
                out += [f"Verdicts, {model} {surface}, arm {arm}:", "", *vs, ""]
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--bench", type=Path)
    ap.add_argument("--lme", type=Path)
    ap.add_argument("--data", type=Path, help="longmemeval_s_cleaned.json (the gold sessions)")
    ap.add_argument("--locomo", type=Path)
    ap.add_argument("--n", type=int, default=10000)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    out = [f"# E-RARE results, {a.n} paired bootstrap draws, seed {a.seed}", ""]
    if a.bench:
        out += bench_section(a.bench, a.n, a.seed)
    if a.lme:
        out += lme_section(a.lme, a.data, a.n, a.seed)
    if a.locomo:
        out += locomo_section(a.locomo, a.n, a.seed)
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n".join(out))


if __name__ == "__main__":
    main()
