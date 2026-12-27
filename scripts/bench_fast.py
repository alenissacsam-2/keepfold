"""E-FAST analysis: fit one cosine floor per model on dev, then read the held-out sets once.

    uv run python scripts/bench_fast.py bge-small=A.json blink-ml=B.json ... [--base bge-small]

Each argument is a bench_search.py result file (`--models <key> --modes weighted@F,...`) for one
model. The pre-registration is docs/benchmarks/prereg/E-FAST.md: dev = even-suffixed question
and negative ids; the floor is the grid value that maximises (dev nDCG@10 + dev Empty) / 2; the
baseline model runs at its own shipped floor (mode `weighted`). The held-out read is odd ids +
heldout.jsonl; paired bootstrap 10,000 draws, seed 0. Prints markdown tables; changes nothing.
"""

import argparse
import importlib.util
import json
import random
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
DRAWS = 10_000
TARGET_SCRIPTS = {
    *(
        "deva",
        "mlym",
        "beng",
        "gujr",
        "knda",
        "taml",
        "telu",
        "orya",
        "guru",
        "sinh",
        "mtei",
        "olck",
    )
}


def _bench():
    spec = importlib.util.spec_from_file_location("bench_search", HERE / "bench_search.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def is_dev(qid: str) -> bool:
    return int(qid.rsplit("-", 1)[1]) % 2 == 0


def boot(d: list[float]) -> list[float]:
    rng = random.Random(0)
    return sorted(statistics.fmean(rng.choices(d, k=len(d))) for _ in range(DRAWS))


def lower(means: list[float]) -> float:
    return means[int(0.025 * (len(means) - 1))]


def fit_floor(b, result: dict, rel: dict, base: bool, only: str = "") -> dict:
    """The run (mode) of `result` chosen on dev only: J = (nDCG + Empty) / 2."""
    best = None
    for run in result["runs"]:
        if (base and run["mode"] != "weighted") or (only and not base and run["mode"] != only):
            continue
        nd = [
            b.scores(r["got"], rel[r["id"]])["nDCG@10"]
            for r in run["rows"]
            if is_dev(r["id"]) and rel[r["id"]]
        ]
        em = [float(not r["got"]) for r in run["negatives"]["rows"] if is_dev(r["id"])]
        j = (statistics.fmean(nd) + statistics.fmean(em)) / 2
        if best is None or j > best["j"] + 1e-12:  # ties keep the lower floor (grid order)
            best = {
                "mode": run["mode"],
                "j": j,
                "ndcg": statistics.fmean(nd),
                "empty": statistics.fmean(em),
                "run": run,
            }
    return best


def held_scores(b, run: dict, rel: dict) -> dict[str, float]:
    """nDCG@10 per answerable question of the read-once sets (odd ids + held-out)."""
    rows = [r for r in run["rows"] if not is_dev(r["id"])] + run["heldout"]["rows"]
    return {r["id"]: b.scores(r["got"], rel[r["id"]])["nDCG@10"] for r in rows if rel[r["id"]]}


def holm_fails(pvals: dict[str, float], alpha: float = 0.05) -> list[str]:
    """Languages rejected by Holm-Bonferroni (harm is significant)."""
    out = []
    ordered = sorted(pvals.items(), key=lambda kv: kv[1])
    for k, (lang, p) in enumerate(ordered):
        if p > alpha / (len(ordered) - k):
            break
        out.append(lang)
    return out


BARS = {"TARGET": 0.08, "NON-TARGET": -0.005, "EN": -0.01}


def timing_table(b, fits: dict, results: dict) -> None:
    print("| model | floor mode | dev nDCG | dev Empty | RAM MB | p50 ms | p95 ms | 5k build min |")
    print("|---|---|---|---|---|---|---|---|")
    pages = len(b.load("docs.jsonl"))
    for k, f in fits.items():
        s, r = f["run"]["summary"]["latency"], results[k]
        print(
            f"| {k} | {f['mode']} | {f['ndcg']:.3f} | {f['empty']:.3f} | {r['ram_mb']:.0f} "
            f"| {s['p50']:.1f} | {s['p95']:.1f} | {r['index_s'] / pages * 5000 / 60:.1f} |"
        )


def group_rows(k: str, groups: dict, base: dict, new: dict) -> None:
    for g, gi in groups.items():
        d = [new[i] - base[i] for i in gi]
        lb = lower(boot(d))
        print(
            f"| {k} | {g} | {len(gi)} | {statistics.fmean(base[i] for i in gi):.3f} "
            f"| {statistics.fmean(new[i] for i in gi):.3f} | {statistics.fmean(d):+.3f} "
            f"| {lb:+.3f} | {'ok' if lb >= BARS[g] else 'FAIL'} (bar {BARS[g]:+.3f}) |"
        )


def language_guards(k: str, qs: dict, ids: list[str], base: dict, new: dict) -> None:
    langs: dict[str, list[str]] = {}
    for i in ids:
        langs.setdefault(qs[i]["lang"], []).append(i)
    pv, worst = {}, []
    for lang, li in langs.items():
        if len(li) < 8 or all(qs[i]["script"] in TARGET_SCRIPTS for i in li):
            continue
        d = [new[i] - base[i] for i in li]
        pv[lang] = sum(m >= 0 for m in boot(d)) / DRAWS  # share of draws with no harm
        if statistics.fmean(d) < -0.005:
            worst.append(f"{lang} {statistics.fmean(d):+.3f}")
    print(f"\n{k}: Holm-rejected (harm) {holm_fails(pv)}; point guard breaches {worst}\n")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("models", nargs="+", help="KEY=result.json")
    ap.add_argument("--base", default="bge-small")
    ap.add_argument("--mode", default="", help="EXPLORATORY: force this mode, no fitting")
    a = ap.parse_args()
    b = _bench()
    qs = {q["id"]: q for f in ("questions.jsonl", "heldout.jsonl") for q in b.load(f)}
    rel = {i: q["rel"] for i, q in qs.items()}
    rel |= {q["id"]: q["rel"] for q in b.load("negatives-5dec.jsonl")}
    results = {}
    for arg in a.models:
        key, path = arg.split("=", 1)
        results[key] = next(
            r for r in json.loads(Path(path).read_text("utf-8")) if r["model"] == key
        )
    fits = {k: fit_floor(b, r, rel, k == a.base, a.mode) for k, r in results.items()}
    base = held_scores(b, fits[a.base]["run"], rel)
    timing_table(b, fits, results)
    print("\n| model | group | n | base | model | delta | LB | verdict |")
    print("|---|---|---|---|---|---|---|---|")
    for k, f in fits.items():
        if k == a.base:
            continue
        new = held_scores(b, f["run"], rel)
        ids = sorted(base.keys() & new.keys())
        script = lambda i: qs[i]["script"] in TARGET_SCRIPTS  # noqa: E731
        groups = {
            "TARGET": [i for i in ids if script(i)],
            "NON-TARGET": [i for i in ids if not script(i)],
            "EN": [i for i in ids if qs[i]["lang"] == "en"],
        }
        group_rows(k, groups, base, new)
        language_guards(k, qs, ids, base, new)


if __name__ == "__main__":
    main()
