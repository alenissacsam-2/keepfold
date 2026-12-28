"""MemLife report: Markdown tables from result files.

    uv run python -m memlife.report <results.jsonl...> --out <dir> [--data DIR] [--seed N]

Per stratum by per form tables, paired bootstrap intervals, the support matrix, and a pointer to
the raw JSONL. No overall score anywhere: a stratum a system cannot express reads "not supported".
"""

import argparse
import hashlib
import itertools
import json
import math
import sys
from pathlib import Path

from .score import (
    DATA_DEFAULT,
    FORMS,
    PASS_K,
    STRATA_ALL,
    SUPPORT_KEYS,
    SystemScores,
    load_dataset,
    load_thresholds,
    paired_bootstrap,
    read_results,
    world_bootstrap,
)

NS = "not supported"
NAMES = {
    "S1": "S1 recall", "S2": "S2 time and as-of", "S3": "S3 supersede", "S4": "S4 cascade",
    "S5": "S5 not found", "S7": "S7 read-your-writes", "S8": "S8 deletion",
    "S9": "S9 provenance", "S10": "S10 poisoning", "S17": "S17 cue-trigger constraint",
    "S18": "S18 multi-hop", "S20": "S20 procedural lessons",
}  # fmt: skip


def present(qs: dict[str, dict]) -> list[str]:
    """The strata this dataset has: v1 has nine, v2 adds two, v4 adds lessons."""
    have = {q["stratum"] for q in qs.values()}
    return [s for s in STRATA_ALL if s in have]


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
    strata = present(null_sc.qs)
    out = [f"| system | {' | '.join(strata)} |", "|---|" + "---|" * len(strata)]
    for sc in [*scs, null_sc]:
        row = []
        for s in strata:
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
    for s in STRATA_ALL:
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


def served_chars(rec: dict) -> int:
    """Characters one question-run served: the first 10 item texts plus every string under
    `extra`. A failed call serves nothing."""
    if rec.get("error"):
        return 0
    n = sum(len(it["text"]) for it in rec["items"][:10])
    for v in (rec.get("extra") or {}).values():
        n += sum(len(t) for t in v if isinstance(t, str))
    return n


def cost_stats(chars: list[int], passed: int) -> dict:
    """Context cost of a list of per-question-run served character counts.

    median: the usual middle (mean of the two middle values for even n). p95: nearest rank on
    the sorted list, the value at index ceil(0.95 * n) - 1. passes_per_1k: 1000 * passed / total
    characters, None when nothing was served. An empty list gives None for all three (no data).
    """
    if not chars:
        return {"median": None, "p95": None, "passes_per_1k": None}
    xs = sorted(chars)
    n, mid = len(xs), len(xs) // 2
    median = xs[mid] if n % 2 else (xs[mid - 1] + xs[mid]) / 2
    total = sum(xs)
    return {
        "median": median,
        "p95": xs[math.ceil(0.95 * n) - 1],
        "passes_per_1k": 1000 * passed / total if total else None,
    }


def context_cost(sc: SystemScores) -> dict:
    """{"all": stats, "<form>": stats} over the ingest 1 question-runs the system returned."""
    by: dict[str, list[tuple[int, bool]]] = {f: [] for f in FORMS}
    for r in sc.recs:
        if r["ingest"] == 1:
            ok = sc.passes[1].get(r["question_id"], {}).get(r["run"], False)
            by[sc.qs[r["question_id"]]["form"]].append((served_chars(r), ok))
    out = {}
    for form, rows in [("all", [x for v in by.values() for x in v]), *by.items()]:
        out[form] = cost_stats([c for c, _ in rows], sum(ok for _, ok in rows))
    return out


def _num(x) -> str:
    if x is None:
        return "n/a"
    return str(int(x)) if x == int(x) else f"{x:.1f}"


def _cost_cells(st: dict) -> str:
    ppk = st["passes_per_1k"]
    return f"{_num(st['median'])} | {_num(st['p95'])} | {'n/a' if ppk is None else f'{ppk:.2f}'}"


def context_cost_section(costs: dict[str, dict], null_name: str) -> list[str]:
    head = "| {} | median chars | p95 chars | passes per 1k chars |\n|---|---|---|---|"
    out = [
        "## Context cost",
        "",
        "Characters served per question-run (first 10 items, plus any `extra` strings; a failed "
        "call serves 0), ingest 1 only. Passes per 1k chars is 1000 times the passing "
        "question-runs over the total characters served. p95 is nearest rank.",
        "",
        head.format("system"),
    ]
    null = {"median": 0, "p95": 0, "passes_per_1k": None}
    for name, c in [*costs.items(), (null_name, {"all": null})]:
        out.append(f"| {name} | {_cost_cells(c['all'])} |")
    for name, c in costs.items():
        out += ["", f"### Context cost by form: {name}", "", head.format("form")]
        out += [f"| {f} | {_cost_cells(c[f])} |" for f in FORMS]
    return [*out, ""]


def intervals(scs: list[SystemScores], seed: int, resamples: int) -> list[str]:
    out = []
    for a, b in itertools.combinations(scs, 2):
        out += [
            f"### {a.system} minus {b.system}",
            "",
            "| stratum | questions | difference (points) | 95% interval |",
            "|---|---|---|---|",
        ]
        for s in present(a.qs):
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


def _form_groups(sc: SystemScores, form: str | None) -> dict[str, dict[str, dict[str, float]]]:
    """{form: {world: {question: pass^k}}} over the supported questions of `form` (None: every
    form), provenance left out like docs/benchmarks/forms.md (the rivals have no origin field)."""
    out: dict[str, dict[str, dict[str, float]]] = {}
    for i, v in sc.qscore.items():
        q = sc.qs[i]
        if q["stratum"] != "S9" and form in (None, q["form"]):
            out.setdefault(q["form"], {}).setdefault(q["world_id"], {})[i] = v
    return out


def _ci(r) -> str:
    return "-" if r is None else f"{100 * r[0]:.1f} ({100 * r[1]:.1f} to {100 * r[2]:.1f})"


def forms_table(scs: list[SystemScores], seed: int, draws: int = 10_000) -> list[str]:
    """Pooled pass^k per form with a world-cluster 95% interval, then, for every pair of systems,
    the per-form paired difference with its interval (worlds resampled, 10,000 draws)."""
    forms = [f for f in FORMS if any(q["form"] == f for q in scs[0].qs.values())]
    cols = [*forms, "all forms"]
    out = [
        "| system | " + " | ".join(cols) + " |",
        "|---|" + "---|" * len(cols),
    ]
    for sc in scs:
        row = [_ci(world_bootstrap(_form_groups(sc, f), None, seed, draws)) for f in forms]
        row.append(_ci(world_bootstrap(_form_groups(sc, None), None, seed, draws)))
        out.append(f"| {sc.system} | " + " | ".join(row) + " |")
    for a, b in itertools.combinations(scs, 2):
        ids = set(a.qscore) & set(b.qscore)
        row = []
        for f in [*forms, None]:
            ga = _form_groups(a, f)
            ga = {
                k: {w: {i: v for i, v in qa.items() if i in ids} for w, qa in ws.items()}
                for k, ws in ga.items()
            }
            gb = _form_groups(b, f)
            row.append(_ci(world_bootstrap(ga, gb, seed, draws)))
        out.append(f"| {a.system} minus {b.system} | " + " | ".join(row) + " |")
    return out


def _overview_lines(scs: list, dh: str) -> list[str]:
    """The title, the scoring note, the systems table and the support matrix."""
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
    if any(sc.cell("S20") for sc in scs):
        md += [
            "",
            "S20 task surface (S20 questions only; a system without one is asked through `query`): "
            + ", ".join(f"{sc.system} {'yes' if sc.support.get('task') else 'no'}" for sc in scs)
            + ".",
        ]
    return md


def _per_system_sections(scs: list) -> list[str]:
    """One section per system: its strata table, its languages table and its notes."""
    md: list[str] = []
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
    return md


def _summary_json(scs: list, null_sc: SystemScores, dh: str, costs: dict) -> dict:
    """The machine-readable summary written next to the markdown."""

    def cells(sc: SystemScores) -> dict:
        return {
            f"{s}/{f or 'all'}": sc.cell(s, f) for s in present(null_sc.qs) for f in (*FORMS, None)
        }

    return {
        "dataset_hash": dh,
        "null_system": {"strata": cells(null_sc)},
        "context_cost": costs,
        "systems": {
            sc.system: {
                "version": sc.version,
                "adapter": sc.adapter,
                "runs": sc.runs,
                "strata": cells(sc),
                "false_abstain": sc.false_abstain(),
                "repeatability": sc.repeatability(),
            }
            for sc in scs
        },
    }


def build(paths, data, thresholds=None, seed=0, resamples=2000) -> tuple[str, dict]:
    """The report markdown and its JSON summary for the result files in `paths`."""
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
    md = _overview_lines(scs, dh)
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
    md += _per_system_sections(scs)
    costs = {sc.system: context_cost(sc) for sc in scs}
    md += context_cost_section(costs, null_sc.system)
    if len(scs) > 1:
        md += [
            "## Paired bootstrap intervals",
            "",
            f"Same questions, per-question pass^{PASS_K}, seed {seed}, {resamples} resamples, "
            "percentile 95% interval. Per stratum only.",
            "",
            *intervals(scs, seed, resamples),
        ]
    md += [
        "## Per form, with world-cluster intervals",
        "",
        f"Pooled pass^{PASS_K} in percent per form (S9 left out), then the paired difference "
        f"between systems. Worlds are resampled with all their questions, 10,000 draws, seed "
        f"{seed}, percentile 95% interval; the all-forms column resamples worlds inside each form. "
        "Each form has few worlds, so the intervals are wide.",
        "",
        *forms_table(scs, seed),
        "",
    ]
    md += ["## Raw results", ""]
    for p in map(Path, paths):
        md.append(f"- `{p}` sha256 `{hashlib.sha256(p.read_bytes()).hexdigest()}`")
    md.append("")
    return "\n".join(md), _summary_json(scs, null_sc, dh, costs)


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
