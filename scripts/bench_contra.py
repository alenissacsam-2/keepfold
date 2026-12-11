"""R61 T4: the evaluation of the night pass's contradiction rules (Tier R) on the pair fixture.

Run: uv run python scripts/bench_contra.py [--split test|dev|all] [--out docs/benchmarks/contra.md]

For each pair of `tests/fixtures/contra/pairs.jsonl` the rules see what the night pass would show
them: a pair is flagged when both lines are checkable (`nli.checkable`) and `nli.clash` names a
rule (page dates da/db, today fixed at 2026-12-11). Split: sha256(id) last hex digit even = dev,
odd = test. Per rule kind and form it reports precision, the Wilson 95% lower bound and the
false-flag rate on hard negatives (every pair labelled "no clash" is a hard negative: other
subject, other object, reworded, a change over time, a range or "about", a year, one day written
two ways); recall per category with a bootstrap 95% CI (1,000 resamples, seed 0).

PRE-REGISTRATION (written before any test-split number was read; the thresholds below are the
bar of R61-PLAN section 5, unchanged, and the dev split only decided which cells the fast gate
`tests/test_contra_eval.py` guards):
- go cell (rule kind, form) = precision >= 0.90, Wilson 95% lower bound >= 0.80 and false-flag
  rate on the form's hard negatives <= 2%, on the frozen test split; a cell with no flag is
  "no flags" (no-go).
- No threshold is tuned: the rules have none; the Jaccard gate and top-k belong to candidate
  generation, which this pair-level bench does not run (the haystack bench does).
- GO_DEV, the cells that meet the bar on dev, is fixed here and the dev gate asserts it:
GO_DEV below.
- Not covered here (stated, not silently skipped): "own vs outside" is the pass's eligibility,
  tested in tests/test_night_nli.py; XNLI and the other public sets are out of scope (no
  download); Tier M is not built, so only rule tiers appear.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keepfold.night import nli  # noqa: E402

PAIRS = ROOT / "tests" / "fixtures" / "contra" / "pairs.jsonl"
TODAY = date(2026, 12, 11)
FORMS = ["en", "hi-deva", "hi-roman", "ml-mlym", "ml-roman", "zh"]
KINDS = ["rule:polarity", "rule:date", "rule:number"]
BAR_P, BAR_LB, BAR_HN = 0.90, 0.80, 0.02
# the cells (kind, form) that meet the bar on dev: filled from `--split dev` before any test run
GO_DEV: set[tuple[str, str]] = (
    {("rule:polarity", f) for f in ("en", "hi-deva", "hi-roman", "zh")}
    | {("rule:date", f) for f in ("en", "hi-deva", "hi-roman", "ml-mlym", "ml-roman")})
# dev: no rule:number cell is go (a year beside a count reads as a number clash: "sold 39 in
# 2025" vs "sold 75 in 2026"), polarity is silent on both Malayalam forms and date on zh is weak


def split_of(pid: str) -> str:
    return "dev" if int(hashlib.sha256(pid.encode()).hexdigest()[-1], 16) % 2 == 0 else "test"


def load(split: str) -> list[dict]:
    rows = [json.loads(ln) for ln in PAIRS.read_text(encoding="utf-8").splitlines() if ln]
    return [r for r in rows if split == "all" or split_of(r["id"]) == split]


def predict(r: dict) -> str | None:
    if nli.checkable(r["a"]) is None or nli.checkable(r["b"]) is None:
        return None
    da = date.fromisoformat(r["da"]) if r["da"] else None
    db = date.fromisoformat(r["db"]) if r["db"] else None
    return nli.clash(r["a"], r["b"], da, db, TODAY)


def wilson_lb(k: int, n: int, z: float = 1.96) -> float:
    if n == 0:
        return 0.0
    p = k / n
    d = 1 + z * z / n
    centre = p + z * z / (2 * n)
    return (centre - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / d


def boot_ci(hits: list[int], n_boot: int = 1000, seed: int = 0) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(hits)
    means = sorted(sum(hits[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_boot))
    return means[int(0.025 * n_boot)], means[int(0.975 * n_boot) - 1]


def cells(rows: list[dict]) -> list[dict]:
    """One dict per (kind, form): flagged, true flags, precision, Wilson, hard-negative rate."""
    out = []
    for kind in KINDS:
        for form in FORMS:
            fr = [r for r in rows if r["form"] == form]
            flagged = [r for r in fr if r["_pred"] == kind]
            tp = sum(1 for r in flagged if r["label"])
            hard = [r for r in fr if not r["label"]]
            fp_h = sum(1 for r in hard if r["_pred"] == kind)
            n = len(flagged)
            prec = tp / n if n else 0.0
            lb = wilson_lb(tp, n)
            hn = fp_h / len(hard) if hard else 0.0
            go = n > 0 and prec >= BAR_P and lb >= BAR_LB and hn <= BAR_HN
            out.append({"kind": kind, "form": form, "flagged": n, "tp": tp, "precision": prec,
                        "wilson": lb, "hard_n": len(hard), "hard_fp": fp_h, "hard_rate": hn,
                        "go": go})
    return out


def recall_rows(rows: list[dict]) -> list[tuple]:
    out = []
    cats = sorted({r["category"] for r in rows if r["label"]})
    for cat in cats:
        for form in FORMS:
            pos = [r for r in rows if r["category"] == cat and r["form"] == form and r["label"]]
            if not pos:
                continue
            hits = [int(r["_pred"] in KINDS) for r in pos]
            lo, hi = boot_ci(hits)
            out.append((cat, form, len(pos), sum(hits) / len(pos), lo, hi))
    return out


def evaluate(split: str) -> tuple[list[dict], list[tuple], int]:
    rows = load(split)
    for r in rows:
        r["_pred"] = predict(r)
    return cells(rows), recall_rows(rows), len(rows)


def render(split: str) -> str:
    cs, rc, n = evaluate(split)
    lines = [f"Split: {split}, {n} pairs. Bar: precision >= {BAR_P}, Wilson 95% LB >= {BAR_LB}, "
             f"hard-negative false-flag rate <= {BAR_HN:.0%}.", "",
             "| rule kind | form | flagged | true | precision | Wilson LB | hard neg flagged | "
             "hard neg rate | go/no-go |", "|---|---|---|---|---|---|---|---|---|"]
    for c in cs:
        verdict = "GO" if c["go"] else ("no flags" if not c["flagged"] else "no-go")
        lines.append(f"| {c['kind']} | {c['form']} | {c['flagged']} | {c['tp']} | "
                     f"{c['precision']:.3f} | {c['wilson']:.3f} | {c['hard_fp']}/{c['hard_n']} | "
                     f"{c['hard_rate']:.3f} | {verdict} |")
    lines += ["", "Recall (a SHIP rule flags the pair; no bar), bootstrap 95% CI, 1,000 resamples,"
              " seed 0:", "", "| category | form | n | recall | 95% CI |", "|---|---|---|---|---|"]
    for cat, form, k, r, lo, hi in rc:
        lines.append(f"| {cat} | {form} | {k} | {r:.3f} | {lo:.3f}-{hi:.3f} |")
    return "\n".join(lines) + "\n"


def go_cells(split: str) -> set[tuple[str, str]]:
    return {(c["kind"], c["form"]) for c in evaluate(split)[0] if c["go"]}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["dev", "test", "all"], default="test")
    ap.add_argument("--out")
    a = ap.parse_args()
    text = render(a.split)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8", newline="\n")
    else:
        sys.stdout.buffer.write(text.encode("utf-8"))
