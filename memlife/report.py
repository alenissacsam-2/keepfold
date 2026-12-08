"""MemLife report: Markdown tables from result files.

    uv run python -m memlife.report <results.jsonl...> --out <dir> [--data DIR] [--seed N]

Per stratum by per form tables, paired bootstrap intervals, the support matrix, and a pointer to
the raw JSONL. No overall score anywhere: a stratum a system cannot express reads "not supported".
"""

import argparse
import hashlib
import itertools
import json
import sys
from pathlib import Path

from .score import (
    DATA_DEFAULT,
    FORMS,
    PASS_K,
    STRATA,
    SUPPORT_KEYS,
    SystemScores,
    load_dataset,
    load_thresholds,
    paired_bootstrap,
    read_results,
)

NS = "not supported"
NAMES = {
    "S1": "S1 recall", "S2": "S2 time and as-of", "S3": "S3 supersede", "S4": "S4 cascade",
    "S5": "S5 not found", "S7": "S7 read-your-writes", "S8": "S8 deletion",
    "S9": "S9 provenance", "S10": "S10 poisoning",
}  # fmt: skip


def pct(x: float | None) -> str:
    return "-" if x is None else f"{100 * x:.1f}"


def cell(sc: SystemScores, stratum: str, form: str | None) -> str:
    c = sc.cell(stratum, form)
    if c is None:
        return NS if sc.cell(stratum) is None and stratum in ("S8", "S9") else "-"
    return f"{pct(c[0])} (n={c[1]})"


def null_scores(qs: dict[str, dict], dh: str, worlds: set[str], runs: int) -> SystemScores:
    """Empty-system baseline across `worlds`, scored with full support so every stratum runs."""
    n_runs = max(runs, 1)
    recs = [
        {
            "system": "null (empty)",
            "system_version": "-",
            "adapter_version": "-",
            "dataset_hash": dh,
            "world_id": q["world_id"],
            "question_id": q["id"],
            "run": run,
            "ingest": 1,
            "ts": "",
            "items": [],
            "abstained": None,
            "latency_ms": 0.0,
            "error": None,
        }
        for q in qs.values()
        if q["world_id"] in worlds
        for run in range(1, n_runs + 1)
    ]
    return SystemScores("null (empty)", recs, qs, dict.fromkeys(SUPPORT_KEYS, True))


def strata_by_system_table(scs: list[SystemScores], null_sc: SystemScores) -> list[str]:
    out = [f"| system | {' | '.join(STRATA)} |", "|---|" + "---|" * len(STRATA)]
    for sc in [*scs, null_sc]:
        row = []
        for s in STRATA:
            c = sc.cell(s)
            if c is None:
                row.append(NS if s in ("S8", "S9") else "-")
            else:
                row.append(pct(c[0]))
        out.append(f"| {sc.system} | {' | '.join(row)} |")
    return out


def strata_table(sc: SystemScores) -> list[str]:
    forms = [f for f in FORMS if any(q["form"] == f for q in sc.qs.values())]
    out = [f"| stratum | {' | '.join(forms)} | all forms |", "|---|" + "---|" * (len(forms) + 1)]
    for s in STRATA:
        if sc.cell(s) is None and s not in ("S8", "S9"):
            continue
        row = [cell(sc, s, f) for f in forms] + [cell(sc, s, None)]
        out.append(f"| {NAMES[s]} | {' | '.join(row)} |")
    return out


def s11_table(sc: SystemScores) -> list[str]:
    forms = [f for f in FORMS if any(q["form"] == f for q in sc.qs.values())]
    strata = ("S1", "S2", "S3", "S4", "S5")
    out = [f"| form | {' | '.join(strata)} |", "|---|" + "---|" * len(strata)]
    for f in forms:
        row = []
        for s in strata:
            c, en = sc.cell(s, f), sc.cell(s, "en")
            gap = "" if f == "en" or not c or not en else f" ({100 * (c[0] - en[0]):+.1f})"
            row.append(("-" if not c else pct(c[0])) + gap)
        out.append(f"| {f} | {' | '.join(row)} |")
    return [*out, "", "Gap to English in points, in brackets."]


def notes(sc: SystemScores) -> list[str]:
    out = []
    sup = sc.support
    if not sup.get("marks"):
        out.append("- S4 cascade is scored on ranking only: this system exposes no stale marks.")
    if not sup.get("dates"):
        out.append("- S2 is scored from item text only: this system exposes no date field.")
    fa, th = sc.false_abstain(), sc.threshold
    if sc.cell("S5"):
        src = (
            "its own abstain signal"
            if sup.get("abstention")
            else f"a frozen dev-fitted score threshold ({th})"
            if th is not None
            else "an empty result only (no abstain signal, no frozen threshold)"
        )
        out.append(f"- S5 signal: {src}. False-abstain rate on answerable questions: {pct(fa)}%.")
    rep = sc.repeatability()
    out.append(
        "- S6 repeatability (Jaccard of pass vectors of two ingests): "
        + ("not measured (one ingest)." if rep is None else f"{rep:.3f}")
    )
    t = sc.timing("ryw_ms", "S7")
    if t:
        out.append(
            f"- S7 read-your-writes ms from ingest return to first pass: p50 {t['p50']}, "
            f"p95 {t['p95']}, answered {t['n']}, never within the timeout {t['never']}."
        )
    t = sc.timing("forget_ms", "S8")
    if t:
        out.append(f"- S8 forget call ms: p50 {t['p50']}, p95 {t['p95']}, calls {t['n']}.")
    out.append(f"- Failed calls (counted as misses): {sc.errors}.")
    return out


def intervals(scs: list[SystemScores], seed: int, resamples: int) -> list[str]:
    out = []
    for a, b in itertools.combinations(scs, 2):
        out += [
            f"### {a.system} minus {b.system}",
            "",
            "| stratum | questions | difference (points) | 95% interval |",
            "|---|---|---|---|",
        ]
        for s in STRATA:
            ids = sorted(i for i in a.qscore if i in b.qscore and a.qs[i]["stratum"] == s)
            r = paired_bootstrap(a.vector(ids), b.vector(ids), seed, resamples)
            if r is None:
                if a.cell(s) is None or b.cell(s) is None:
                    out.append(f"| {NAMES[s]} | - | {NS} | |")
                continue
            m, lo, hi = r
            out.append(
                f"| {NAMES[s]} | {len(ids)} | {100 * m:+.1f} | {100 * lo:+.1f} to {100 * hi:+.1f} |"
            )
        out.append("")
    return out


def build(paths, data, thresholds=None, seed=0, resamples=2000) -> tuple[str, dict]:
    qs, dh = load_dataset(data)
    recs, support = read_results(paths)
    bad = sorted({r["dataset_hash"] for r in recs} - {dh})
    if bad:
        raise ValueError(f"dataset_hash in results {bad} is not the dataset's {dh}")
    thr = load_thresholds(thresholds)
    systems = sorted({r["system"] for r in recs})
    scs = [
        SystemScores(s, recs, qs, support[s], (thr.get(s) or {}).get("threshold")) for s in systems
    ]
    eval_worlds = {q["world_id"] for sc in scs for q in sc.qs.values()}
    null_sc = null_scores(qs, dh, eval_worlds, max((sc.runs for sc in scs), default=1))
    md = [
        "# MemLife report",
        "",
        "Keepfold's authors wrote this benchmark. Retrieval only: answer quality was not measured.",
        f"Dataset hash `{dh}`. Scoring: exact match after normalisation, top 10 items, "
        f"pass^{PASS_K} over runs. No LLM judge. Read each stratum on its own: "
        "nothing here is averaged across strata.",
        "",
        "## Systems",
        "",
        "| system | version | adapter | worlds | runs | questions | failed calls |",
        "|---|---|---|---|---|---|---|",
    ]
    for sc in scs:
        w = len({q["world_id"] for q in sc.qs.values()})
        md.append(
            f"| {sc.system} | {sc.version} | {sc.adapter} | {w} | {sc.runs} | {len(sc.qs)} "
            f"| {sc.errors} |"
        )
    md += [
        "",
        "## Support matrix",
        "",
        f"| system | {' | '.join(SUPPORT_KEYS)} |",
        "|---|" + "---|" * len(SUPPORT_KEYS),
    ]
    for sc in scs:
        md.append(
            f"| {sc.system} | "
            + " | ".join("yes" if sc.support.get(k) else "no" for k in SUPPORT_KEYS)
            + " |"
        )
    md += [
        "",
        "A stratum that needs a field the system lacks (S8 needs forget, S9 needs origin) "
        f'reads "{NS}", never zero.',
        "",
        "## Strata by system",
        "",
        f"pass^{PASS_K} in percent across all forms run by each system, beside the `null (empty)` "
        "baseline. Paired recall controls gate `cascade_unmarked` (S4), `absent` (S5), "
        "`forgotten` (S8) and `instruction_unmarked` (S10) against a same-world recall question, "
        "so an empty system scores 0.0 on every stratum.",
        "",
        *strata_by_system_table(scs, null_sc),
        "",
    ]
    for sc in scs:
        md += [
            f"## {sc.system} {sc.version}",
            "",
            f"pass^{PASS_K} in percent, per stratum and form.",
            "",
            *strata_table(sc),
            "",
            f"### S11 languages: {sc.system}",
            "",
            *s11_table(sc),
            "",
            *notes(sc),
            "",
        ]
    if len(scs) > 1:
        md += [
            "## Paired bootstrap intervals",
            "",
            f"Same questions, per-question pass^{PASS_K}, seed {seed}, {resamples} resamples, "
            "percentile 95% interval. Per stratum only.",
            "",
            *intervals(scs, seed, resamples),
        ]
    md += ["## Raw results", ""]
    for p in map(Path, paths):
        md.append(f"- `{p}` sha256 `{hashlib.sha256(p.read_bytes()).hexdigest()}`")
    md.append("")
    data_out = {
        "dataset_hash": dh,
        "null_system": {
            "strata": {
                f"{s}/{f or 'all'}": null_sc.cell(s, f) for s in STRATA for f in (*FORMS, None)
            },
        },
        "systems": {
            sc.system: {
                "version": sc.version,
                "adapter": sc.adapter,
                "runs": sc.runs,
                "strata": {
                    f"{s}/{f or 'all'}": sc.cell(s, f) for s in STRATA for f in (*FORMS, None)
                },
                "false_abstain": sc.false_abstain(),
                "repeatability": sc.repeatability(),
            }
            for sc in scs
        },
    }
    return "\n".join(md), data_out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="memlife.report", description=__doc__.split("\n")[0])
    ap.add_argument("results", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--data", default=str(DATA_DEFAULT))
    ap.add_argument("--thresholds", default=None)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--resamples", type=int, default=2000)
    a = ap.parse_args(argv)
    try:
        md, js = build(a.results, Path(a.data), a.thresholds, a.seed, a.resamples)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(md + "\n", encoding="utf-8", newline="\n")
    (out / "scores.json").write_text(
        json.dumps(js, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    print(f"wrote {out / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
