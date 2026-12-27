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
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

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
HEAD = [
    "| group | n | A | arm | change | 95% interval | up / down / same |",
    "|---|---|---|---|---|---|---|",
]


class Cfg(NamedTuple):
    """The bootstrap's draws and seed."""

    n: int
    seed: int


def worse_p(d: list[float], cfg: Cfg) -> float:
    """One-sided p that the change is a loss: the share of bootstrap means that are >= 0 (1.0 for
    no data or no change at all)."""
    if not d or not any(abs(x) > 1e-9 for x in d):
        return 1.0
    rng = random.Random(cfg.seed)
    return sum(statistics.fmean(rng.choices(d, k=len(d))) >= 0 for _ in range(cfg.n)) / cfg.n


def holm(ps: dict[str, float], alpha: float = 0.05) -> list[str]:
    """The keys Holm-Bonferroni rejects (step down: the k-th smallest p against alpha/(m-k))."""
    out, m = [], len(ps)
    for k, (key, p) in enumerate(sorted(ps.items(), key=lambda kv: kv[1])):
        if p > alpha / (m - k):
            break
        out.append(key)
    return out


def share_ub(xs: list[float], cfg: Cfg) -> float:
    """The 97.5th percentile of the bootstrap mean of a 0/1 list."""
    if not xs:
        return 0.0
    rng = random.Random(cfg.seed)
    means = sorted(statistics.fmean(rng.choices(xs, k=len(xs))) for _ in range(cfg.n))
    return means[int(0.975 * (len(means) - 1))]


def row(name: str, c: dict) -> str:
    return (
        f"| {name} | {c['n']} | {c['old']:.3f} | {c['new']:.3f} | {c['delta']:+.3f} | "
        f"[{c['lo']:+.3f}, {c['hi']:+.3f}] | {c['wins']} / {c['losses']} / {c['ties']} |"
    )


def verdict(name: str, ok: bool, detail: str) -> str:
    return f"- {'PASS' if ok else 'FAIL'}: {name} ({detail})"


def paired(old: dict[str, float], new: dict[str, float], keep: Callable[[str], bool], cfg: Cfg):
    """bench_compare.compare over the questions `keep` accepts."""
    return bc.compare(
        {i: v for i, v in old.items() if keep(i)},
        {i: v for i, v in new.items() if keep(i)},
        cfg.n,
        cfg.seed,
    )


def non_rare_lb(name: str, c: dict) -> str:
    return verdict(
        f"pooled non-rare {name} LB >= -0.005",
        c["lo"] >= NON_RARE_LB,
        f"{c['delta']:+.3f}, LB {c['lo']:+.3f}",
    )


# ---- the bench ----------------------------------------------------------------------------------


class Bench(NamedTuple):
    """What the bench tables read: {(model, label): rows}, judgments, languages, the rare set."""

    runs: dict[tuple[str, str], dict]
    rel: dict[str, dict]
    lang: dict[str, str]
    rare: set[str]


def load_bench(path: Path) -> Bench:
    runs = {
        (r["model"], x["mode"]): {
            "main": x["rows"],
            "held": x["heldout"]["rows"],
            "neg": x["negatives"]["rows"],
        }
        for r in json.loads(path.read_text("utf-8"))
        for x in r["runs"]
    }
    qs = {q["id"]: q for f in ("questions.jsonl", "heldout.jsonl") for q in bs.load(f)}
    tagged = json.loads(SLICE.read_text("utf-8"))["tagged"]
    return Bench(
        runs,
        {i: q["rel"] for i, q in qs.items()},
        {i: q["lang"] for i, q in qs.items()},
        set(tagged["questions"]) | set(tagged["heldout"]),
    )


def bench_rows(run: dict, half: str) -> list[dict]:
    """The result rows of `half`: "even" and "odd" (main ids), "held" (heldout.jsonl), "judge" =
    odd + held (the half read once)."""
    rows = []
    if half in ("even", "odd", "judge"):
        want = 0 if half == "even" else 1
        rows += [r for r in run["main"] if int(r["id"].rsplit("-", 1)[1]) % 2 == want]
    if half in ("held", "judge"):
        rows += run["held"]
    return rows


def ndcg_of(b: Bench, run: dict, half: str) -> dict[str, float]:
    """{question id: nDCG@10} of the answerable questions of `half`."""
    return {
        r["id"]: bs.scores(r["got"], b.rel[r["id"]])["nDCG@10"]
        for r in bench_rows(run, half)
        if b.rel[r["id"]]
    }


def empty_of(b: Bench, run: dict, half: str) -> list[float]:
    """1.0 for each answerable question of `half` that came back with no hit."""
    return [float(not r["got"]) for r in bench_rows(run, half) if b.rel[r["id"]]]


def bench_section(path: Path, cfg: Cfg) -> list[str]:
    b = load_bench(path)
    out = [f"## Bench fixture ({path.name})", ""]
    for model in sorted({m for m, _ in b.runs}):
        if (model, "weighted") in b.runs:
            out += _bench_model(b, model, cfg)
    return out


def _bench_model(b: Bench, model: str, cfg: Cfg) -> list[str]:
    out = [f"### {model}", ""]
    base = ndcg_of(b, b.runs[model, "weighted"], "judge")
    verdicts: dict[str, list[str]] = {a: [] for a in ARMS}
    for arm in ARMS:
        if (model, f"weighted+rare{arm}") in b.runs:
            new = ndcg_of(b, b.runs[model, f"weighted+rare{arm}"], "judge")
            lines, vs = _bench_arm(b, base, new, arm, cfg)
            out += lines
            verdicts[arm] += vs
    out += _floors(b, model)
    lines, fa = _no_hits(b, model, cfg)
    out += lines
    for arm in ARMS:
        title = f"Verdicts, {model}, arm {arm} (bench lines of the kill bar):"
        out += [title, "", *verdicts[arm], *fa[arm], ""]
    return out


def _bench_arm(b: Bench, base, new, arm: str, cfg: Cfg) -> tuple[list[str], list[str]]:
    """The arm's nDCG@10 table over the judged half, and its verdict lines."""
    rare, held = b.rare, bs.HELD
    groups = {
        "rare slice (odd + held-out)": lambda i: i in rare,
        "non-rare (odd + held-out)": lambda i: i not in rare,
        "all (odd + held-out)": lambda i: True,
        "rare slice (held-out only)": lambda i: i in rare and i.startswith(held),
        "rare slice (odd main only)": lambda i: i in rare and not i.startswith(held),
    }
    comp = {g: paired(base, new, f, cfg) for g, f in groups.items()}
    table = (row(g, c) for g, c in comp.items())
    out = [f"Arm {arm}, nDCG@10, shipped floor:", "", *HEAD, *table, ""]
    r = comp["rare slice (odd + held-out)"]
    verdicts = [
        verdict(
            "rare-slice gain point >= +0.02 and LB > 0",
            r["delta"] >= GAIN and r["lo"] > 0,
            f"{r['delta']:+.3f}, LB {r['lo']:+.3f}",
        ),
        non_rare_lb("nDCG@10", comp["non-rare (odd + held-out)"]),
    ]
    for name, keep in (("non-rare", lambda i: i not in rare), ("all", lambda i: True)):
        lines, vs = _by_language(b, (base, new), keep, f"{name}, arm {arm}", cfg)
        out += lines
        verdicts += vs
    return out, verdicts


def _by_language(b: Bench, scores: tuple, keep, name: str, cfg: Cfg) -> tuple[list[str], list[str]]:
    """Per-language point change and Holm for the questions `keep` accepts; `scores` = (A, arm)."""
    base, new = scores
    d: dict[str, list[float]] = {}
    for i in base:
        if keep(i):
            d.setdefault(b.lang[i], []).append(new[i] - base[i])
    ps = {lg: worse_p(x, cfg) for lg, x in d.items()}
    rejected = holm(ps)
    pts = {lg: statistics.fmean(x) for lg, x in d.items()}
    moved = ", ".join(
        f"{lg} {(len(d[lg]), round(p, 4), ps[lg])}" for lg, p in sorted(pts.items()) if p
    )
    worst = min(pts, key=pts.__getitem__) if pts else "-"
    lines = [
        f"Per language, {name}: {len(d)} languages; languages whose mean moved "
        f"(n, change, p worse): {moved or 'none'}",
        "",
    ]
    vs = [
        verdict(
            f"per-language point guard >= -0.005, {name}",
            all(p >= POINT_GUARD for p in pts.values()),
            f"worst {worst} {pts.get(worst, 0.0):+.4f}",
        ),
        verdict(
            f"Holm one-sided 'worse' tests, {name}", not rejected, f"rejected: {rejected or 'none'}"
        ),
    ]
    return lines, vs


def _floors(b: Bench, model: str) -> list[str]:
    """The even-numbered fit half: nDCG@10 of each arm at each floor variant (a rival to the
    pin: does a lower floor alone do the same?), rare / non-rare."""
    out = [
        f"Even-numbered bench questions only, {model}: nDCG@10 by floor and arm (rare / non-rare):",
        "",
    ]
    out += ["| floor | A | B | C |", "|---|---|---|---|"]
    for fl in FLOORS:
        cells = []
        for arm in ("off", *ARMS):
            label = fl if arm == "off" else f"{fl}+rare{arm}"
            if (model, label) not in b.runs:
                cells.append("-")
                continue
            s = ndcg_of(b, b.runs[model, label], "even")
            rare = [v for i, v in s.items() if i in b.rare]
            other = [v for i, v in s.items() if i not in b.rare]
            cells.append(f"{statistics.fmean(rare):.3f} / {statistics.fmean(other):.3f}")
        out.append(f"| {fl} | " + " | ".join(cells) + " |")
    return [*out, ""]


def _no_hits(b: Bench, model: str, cfg: Cfg) -> tuple[list[str], dict[str, list[str]]]:
    """The false-absent budget: answerable questions that come back with no hit."""
    out = [f"No-hit share of answerable questions, {model}, and Empty of the no-answer set:", ""]
    out += [
        "| arm | held-out no-hit | UB | odd + held-out no-hit | no-answer Empty |",
        "|---|---|---|---|---|",
    ]
    verdicts: dict[str, list[str]] = {a: [] for a in ARMS}
    base_fa = 0.0
    for arm in ("off", *ARMS):
        run = b.runs.get((model, "weighted" if arm == "off" else f"weighted+rare{arm}"))
        if run is None:
            continue
        held = empty_of(b, run, "held")
        point, ub = statistics.fmean(held), share_ub(held, cfg)
        neg = [not r["got"] for r in run["neg"]]
        judged = statistics.fmean(empty_of(b, run, "judge"))
        out.append(f"| {arm} | {point:.4f} | {ub:.4f} | {judged:.4f} | {sum(neg)} of {len(neg)} |")
        if arm == "off":
            base_fa = point
            continue
        verdicts[arm].append(
            verdict(
                f"held-out no-hit no higher than arm A's ({model})",
                point <= base_fa,
                f"{base_fa:.4f} -> {point:.4f}",
            )
        )
        if model == "bm25":
            verdicts[arm].append(
                verdict(
                    "false-absent held-out point <= 0.5% and UB <= 1.0% (bm25, absolute)",
                    point <= FA_POINT and ub <= FA_UB,
                    f"{point:.4f}, UB {ub:.4f}; arm A itself: {base_fa:.4f}",
                )
            )
    return [*out, ""], verdicts


# ---- LongMemEval-S and LoCoMo -----------------------------------------------------------------


def lme_section(path: Path, data: Path, cfg: Cfg) -> list[str]:
    res = json.loads(path.read_text("utf-8"))
    gold = {q["question_id"]: q["answer_session_ids"] for q in json.loads(data.read_text("utf-8"))}
    rows = res["rows"]
    n_abs = sum(r["id"].endswith("_abs") for r in rows)
    out = [f"## LongMemEval-S ({path.name}): {len(rows)} questions, {n_abs} `_abs`", ""]
    for model in res["models"]:
        for surface in lme.SURFACES:
            out += [f"### {model}, {surface}", "", *HEAD]
            tail: list[str] = []
            for arm in ARMS:
                if f"{model}/rare{arm}" in rows[0]["runs"]:
                    lines, vs = _lme_arm(rows, gold, (model, surface, arm), cfg)
                    out += lines
                    tail += [f"Verdicts, {model} {surface}, arm {arm}:", "", *vs, ""]
            out += ["", *tail]
    return out


def _lme_arm(rows, gold, cell: tuple[str, str, str], cfg: Cfg) -> tuple[list[str], list[str]]:
    """One (model, surface, arm) of LongMemEval: the paired tables, no-hit and `_abs` Empty."""
    model, surface, arm = cell
    key = f"{model}/rare{arm}"
    ans = [r for r in rows if not r["id"].endswith("_abs")]
    sc = {
        k: {
            r["id"]: lme.scores(r["runs"][k][surface]["got"], gold[r["id"]], False, False)
            for r in ans
        }
        for k in (model, key)
    }
    rare = {r["id"] for r in ans if r["rare"]}
    out, verdicts = [], []
    for metric in ("nDCG@10", "R_any@10"):
        old, new = ({i: v[metric] for i, v in sc[k].items()} for k in (model, key))
        for g, keep in _groups(rare):
            c = paired(old, new, keep, cfg)
            out.append(row(f"arm {arm}, {metric}, {g}", c))
            if metric == "nDCG@10" and g == "non-rare":
                verdicts.append(non_rare_lb(metric, c))
    nohit = {k: sum(not r["runs"][k][surface]["got"] for r in ans) for k in (model, key)}
    absent = [r for r in rows if r["id"].endswith("_abs")]
    empty = {k: sum(not r["runs"][k][surface]["got"] for r in absent) for k in (model, key)}
    out += [
        f"| arm {arm}: answerable no-hit | {len(ans)} | {nohit[model] / len(ans):.4f} "
        f"({nohit[model]}) | {nohit[key] / len(ans):.4f} ({nohit[key]}) | | | |",
        f"| arm {arm}: official-30 `_abs` Empty (count) | {len(absent)} | {empty[model]} | "
        f"{empty[key]} | | | |",
    ]
    verdicts += [
        verdict(
            "answerable no-hit point not up",
            nohit[key] <= nohit[model],
            f"{nohit[model]} -> {nohit[key]} of {len(ans)}",
        ),
        verdict(
            "official-30 _abs Empty down by at most one",
            empty[key] >= empty[model] - 1,
            f"{empty[model]} -> {empty[key]}",
        ),
    ]
    return out, verdicts


def _groups(rare: set[str]) -> list[tuple[str, Callable[[str], bool]]]:
    return [
        ("rare", lambda i: i in rare),
        ("non-rare", lambda i: i not in rare),
        ("all", lambda i: True),
    ]


def locomo_section(path: Path, cfg: Cfg) -> list[str]:
    res = json.loads(path.read_text("utf-8"))
    out = [f"## LoCoMo ({path.name}): {res['questions']} questions", ""]
    headline = (1, 2, 3, 4)  # the 1,536 questions competitors headline; 5 (adversarial) is left out
    qs = [r for c in res["rows"] for r in c["questions"] if r["gold"] and r["cat"] in headline]
    for model in res["models"]:
        for surface in lme.SURFACES:
            out += [f"### {model}, {surface}", "", *HEAD]
            tail: list[str] = []
            for arm in ARMS:
                if f"{model}/rare{arm}" in qs[0]["runs"]:
                    lines, vs = _locomo_arm(qs, (model, surface, arm), cfg)
                    out += lines
                    tail += [f"Verdicts, {model} {surface}, arm {arm}:", "", *vs, ""]
            out += ["", *tail]
    return out


def _locomo_arm(qs, cell: tuple[str, str, str], cfg: Cfg) -> tuple[list[str], list[str]]:
    model, surface, arm = cell
    key = f"{model}/rare{arm}"
    rare = {r["id"] for r in qs if r["rare"]}
    out, verdicts = [], []
    for metric in ("R@10", "R_all@10", "R@5"):
        old, new = (
            {r["id"]: loc.scores(r["runs"][k][surface]["got"], r["gold"])[metric] for r in qs}
            for k in (model, key)
        )
        for g, keep in _groups(rare):
            c = paired(old, new, keep, cfg)
            out.append(row(f"arm {arm}, {metric}, {g}", c))
            if metric == "R@10" and g == "non-rare":
                verdicts.append(non_rare_lb(metric, c))
    return out, verdicts


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--bench", type=Path)
    ap.add_argument("--lme", type=Path)
    ap.add_argument("--data", type=Path, help="longmemeval_s_cleaned.json (the gold sessions)")
    ap.add_argument("--locomo", type=Path)
    ap.add_argument("--n", type=int, default=10000)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    cfg = Cfg(a.n, a.seed)
    out = [f"# E-RARE results, {a.n} paired bootstrap draws, seed {a.seed}", ""]
    if a.bench:
        out += bench_section(a.bench, cfg)
    if a.lme:
        out += lme_section(a.lme, a.data, cfg)
    if a.locomo:
        out += locomo_section(a.locomo, cfg)
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n".join(out))


if __name__ == "__main__":
    main()
