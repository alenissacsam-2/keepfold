"""R61 T4: the evaluation of the night pass's contradiction rules (Tier R) on the pair fixture.

Run: uv run python scripts/bench_contra.py [--split test|dev|all|fresh] [--out FILE]
Model arm (needs `keepfold model download nli`; set USERPROFILE and HOME to a scratch home first):
  uv run python scripts/bench_contra.py --model a|b --split dev|test [--latency N]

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

PRE-REGISTRATION, R61 F1 (11 Dec, written in the commit that adds tests/fixtures/contra/fresh.jsonl,
before any rule change and before any fresh row was read). pairs.jsonl (dev and test) is now
development data: the rule fixes D1-D4 are made on it only. fresh.jsonl (1,578 pairs, six forms,
the same categories and hard negatives plus extra year-beside-count ones, new names, objects,
topics and sentence frames from tests/fixtures/contra/gen_fresh.py) is the held-out set:
- the bar is unchanged: precision >= 0.90, Wilson 95% lower bound >= 0.80 and hard-negative
  false-flag rate <= 2%, per rule kind and form (a cell that fires and misses is no-go);
- a kind ships (nli.SHIP) only if every form where it fires is go; a kind that fires on no
  form is not shipped; `rule:number` is out of SHIP until it passes everywhere;
- the fresh set is read once, with `--split fresh`, after the fixes and the unit tests; its
  result is final, with no tuning after it; its rows are never opened by hand (the sha256
  below is checked on every load);
- SHIP at the time of this commit: rule:polarity and rule:date (rule:number is dropped: all 48
  test-split false flags were a year beside a count).
FRESH_SHA256 is the sha256 of fresh.jsonl.

PRE-REGISTRATION, R61 G (14 Dec, Tier M, the real-model check; written in the commit that adds
the model arm, before any model number was read on any split):
- the arm runs `nli_model.Model(spec).score` (both directions, the smaller contradiction
  probability) on every pair that both lines are checkable and no SHIP rule flags: what the pass
  sends to the model. A pair is flagged when its score >= the threshold. A cell is (form); the
  form is the fixture's `form` field. Spec A for `--model a`, spec B for `--model b`.
- the bar is the rules' bar, unchanged, per form on the frozen test split: precision >= 0.90,
  Wilson 95% lower bound >= 0.80, hard-negative false-flag rate <= 2% (every "no clash" pair that
  reaches the model is a hard negative), and at least MODEL_MIN_POS (40) pairs labelled "clash"
  reaching the model on that form (the plan's 40 test pairs per form). A form that misses any
  line keeps `nli_model.GATE[form]` False. Recall is reported per category with a bootstrap CI,
  with no bar.
- the threshold is fixed on the dev split only, by one rule: the smallest value of MODEL_GRID at
  which the dev pairs of all forms together meet precision >= 0.90, Wilson LB >= 0.80 and
  hard-negative rate <= 2%; if no value does, `nli_model.THRESHOLD` stays 0.9. The test split is
  scored once, at that frozen `nli_model.THRESHOLD`, and its sweep is not printed. The commit
  that freezes the threshold comes before the commit that reports test numbers.
- a pair is sent to the network only if both of its lines' forms (`nli_model.form_of`) are on, so
  the run also prints the as-gated end-to-end numbers (the gate as set, `form_of` per line) and how
  often `form_of` agrees with the fixture form.
- not run: the haystack (no MemLife world is wired to the model arm), XNLI and the other public
  sets (no download, licence unchecked), comparator C and the 2B LLM arm.
- Not covered here (stated, not silently skipped): "own vs outside" is the pass's eligibility,
  tested in tests/test_night_nli.py; XNLI and the other public sets are out of scope (no
  download).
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
FRESH = ROOT / "tests" / "fixtures" / "contra" / "fresh.jsonl"
FRESH_SHA256 = "be53eca6561c5e3b7e7656cce3c31f779297ad04dca853ea93ae8e553b0dcdc5"
TODAY = date(2026, 12, 11)
FORMS = ["en", "hi-deva", "hi-roman", "ml-mlym", "ml-roman", "zh"]
KINDS = ["rule:polarity", "rule:date", "rule:number"]
BAR_P, BAR_LB, BAR_HN = 0.90, 0.80, 0.02
# the cells (kind, form) that meet the bar on dev, as of the 11 Dec fixes (they decide the fast
# gate only; the shipped kinds come from `--split fresh`). Before them: polarity on en, hi-deva,
# hi-roman, zh and date on en, hi-deva, hi-roman, ml-mlym, ml-roman; no rule:number cell.
GO_DEV: set[tuple[str, str]] = {(k, f) for k in KINDS for f in FORMS}


def split_of(pid: str) -> str:
    return "dev" if int(hashlib.sha256(pid.encode()).hexdigest()[-1], 16) % 2 == 0 else "test"


def load(split: str) -> list[dict]:
    if split == "fresh":
        raw = FRESH.read_bytes()
        if hashlib.sha256(raw).hexdigest() != FRESH_SHA256:
            raise SystemExit("fresh.jsonl changed: it is frozen (FRESH_SHA256)")
        return [json.loads(ln) for ln in raw.decode("utf-8").splitlines() if ln]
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
            out.append(
                {
                    "kind": kind,
                    "form": form,
                    "flagged": n,
                    "tp": tp,
                    "precision": prec,
                    "wilson": lb,
                    "hard_n": len(hard),
                    "hard_fp": fp_h,
                    "hard_rate": hn,
                    "go": go,
                }
            )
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
    lines = [
        f"Split: {split}, {n} pairs. Bar: precision >= {BAR_P}, Wilson 95% LB >= {BAR_LB}, "
        f"hard-negative false-flag rate <= {BAR_HN:.0%}.",
        "",
        "| rule kind | form | flagged | true | precision | Wilson LB | hard neg flagged | "
        "hard neg rate | go/no-go |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for c in cs:
        verdict = "GO" if c["go"] else ("no flags" if not c["flagged"] else "no-go")
        lines.append(
            f"| {c['kind']} | {c['form']} | {c['flagged']} | {c['tp']} | "
            f"{c['precision']:.3f} | {c['wilson']:.3f} | {c['hard_fp']}/{c['hard_n']} | "
            f"{c['hard_rate']:.3f} | {verdict} |"
        )
    lines += [
        "",
        "Recall (a SHIP rule flags the pair; no bar), bootstrap 95% CI, 1,000 resamples, seed 0:",
        "",
        "| category | form | n | recall | 95% CI |",
        "|---|---|---|---|---|",
    ]
    for cat, form, k, r, lo, hi in rc:
        lines.append(f"| {cat} | {form} | {k} | {r:.3f} | {lo:.3f}-{hi:.3f} |")
    if split == "fresh":
        lines += [
            "",
            "Kinds that ship (fire somewhere, go on every form where they fire): "
            + (", ".join(ships(cs)) or "none"),
        ]
    return "\n".join(lines) + "\n"


def ships(cs: list[dict]) -> list[str]:
    """The kinds that may ship: they fire on at least one form and every form where they fire is
    go (the pre-registered rule)."""
    return [
        k
        for k in KINDS
        if any(c["flagged"] for c in cs if c["kind"] == k)
        and all(c["go"] for c in cs if c["kind"] == k and c["flagged"])
    ]


MODEL_GRID = (0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.98)
MODEL_MIN_POS = 40


def model_cells(rows: list[dict], thr: float) -> list[dict]:
    """One dict per form for the model arm: rows carry `_score` (None when the pair never reaches
    the model)."""
    out = []
    for form in FORMS:
        fr = [r for r in rows if r["form"] == form and r["_score"] is not None]
        flagged = [r for r in fr if r["_score"] >= thr]
        tp = sum(1 for r in flagged if r["label"])
        hard = [r for r in fr if not r["label"]]
        fp_h = sum(1 for r in hard if r["_score"] >= thr)
        pos = sum(1 for r in fr if r["label"])
        n = len(flagged)
        prec, lb = (tp / n if n else 0.0), wilson_lb(tp, n)
        hn = fp_h / len(hard) if hard else 0.0
        go = n > 0 and prec >= BAR_P and lb >= BAR_LB and hn <= BAR_HN and pos >= MODEL_MIN_POS
        out.append(
            {
                "form": form,
                "reach": len(fr),
                "pos": pos,
                "flagged": n,
                "tp": tp,
                "precision": prec,
                "wilson": lb,
                "hard_n": len(hard),
                "hard_fp": fp_h,
                "hard_rate": hn,
                "go": go,
            }
        )
    return out


def pooled_ok(rows: list[dict], thr: float) -> bool:
    fr = [r for r in rows if r["_score"] is not None]
    fl = [r for r in fr if r["_score"] >= thr]
    tp = sum(1 for r in fl if r["label"])
    hard = [r for r in fr if not r["label"]]
    hn = sum(1 for r in hard if r["_score"] >= thr) / len(hard) if hard else 0.0
    return bool(fl) and tp / len(fl) >= BAR_P and wilson_lb(tp, len(fl)) >= BAR_LB and hn <= BAR_HN


def score_rows(rows: list[dict], spec) -> None:
    """Set `_pred` (rules) and `_score` (the model, only for pairs the rules leave)."""
    from keepfold import nli_model

    for r in rows:
        r["_pred"] = predict(r)
        r["_score"] = None
    todo = [
        r
        for r in rows
        if r["_pred"] not in KINDS
        and nli.checkable(r["a"]) is not None
        and nli.checkable(r["b"]) is not None
    ]
    m = nli_model.Model(spec)
    sc = m.score([(r["a"], r["b"]) for r in todo])
    for r, x in zip(todo, sc, strict=True):
        r["_score"] = x


def peak_mb() -> float:
    """Peak working set of this process (Windows; 0.0 elsewhere)."""
    if sys.platform != "win32":
        return 0.0
    import ctypes
    from ctypes import wintypes

    class C(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("pf", wintypes.DWORD),
            ("peak", ctypes.c_size_t),
            ("ws", ctypes.c_size_t),
            ("a", ctypes.c_size_t),
            ("b", ctypes.c_size_t),
            ("c", ctypes.c_size_t),
            ("d", ctypes.c_size_t),
            ("pm", ctypes.c_size_t),
            ("pp", ctypes.c_size_t),
        ]

    k = ctypes.windll.kernel32
    k.GetCurrentProcess.restype = wintypes.HANDLE
    c = C()
    c.cb = ctypes.sizeof(C)
    f = ctypes.windll.psapi.GetProcessMemoryInfo
    f.argtypes = [wintypes.HANDLE, ctypes.POINTER(C), wintypes.DWORD]
    f(k.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.peak / 2**20


def latency(spec, n: int) -> list[str]:
    """Per-pair wall time on CPU (2 threads), one pair at a time (both directions), over n
    fixture pairs of the test split, plus batched throughput over the same pairs."""
    import statistics
    import time

    from keepfold import nli_model

    rows = [r for r in load("test") if r["form"] == "en"][: n // 2] + [
        r for r in load("test") if r["form"] != "en"
    ][: n - n // 2]
    pairs = [(r["a"], r["b"]) for r in rows]
    m = nli_model.Model(spec)
    t0 = time.perf_counter()
    m.score(pairs[:2])  # load + first run
    cold = time.perf_counter() - t0
    ts = []
    for p in pairs:
        t = time.perf_counter()
        m.score([p])
        ts.append(time.perf_counter() - t)
    ts.sort()
    t = time.perf_counter()
    m.score(pairs)
    batch = time.perf_counter() - t
    return [
        f"spec {spec.tag}, {len(pairs)} pairs, CPU, {nli_model.THREADS} threads",
        f"cold start (load + 2 pairs): {cold:.2f} s",
        f"per pair, both directions, one at a time: p50 {statistics.median(ts) * 1000:.0f} ms,"
        f" p95 {ts[int(0.95 * (len(ts) - 1))] * 1000:.0f} ms, max {ts[-1] * 1000:.0f} ms",
        f"batched ({nli_model.BATCH} a call): {len(pairs) / batch:.1f} pairs/s",
        f"peak working set of the process: {peak_mb():.0f} MB",
    ]


def _sweep_lines(rows: list[dict]) -> tuple[list[str], float]:
    """The dev threshold sweep and the threshold the pre-registered rule picks."""
    out: list[str] = []
    out += [
        "Threshold sweep on dev (pooled over forms, per the pre-registration):",
        "",
        "| threshold | flagged | precision | Wilson LB | hard neg rate | pooled ok |",
        "|---|---|---|---|---|---|",
    ]
    pick = None
    for g in MODEL_GRID:
        fr = [r for r in rows if r["_score"] is not None]
        fl = [r for r in fr if r["_score"] >= g]
        tp = sum(1 for r in fl if r["label"])
        hard = [r for r in fr if not r["label"]]
        hn = sum(1 for r in hard if r["_score"] >= g) / len(hard)
        ok = pooled_ok(rows, g)
        pick = g if ok and pick is None else pick
        out.append(
            f"| {g} | {len(fl)} | {tp / len(fl) if fl else 0:.3f} | "
            f"{wilson_lb(tp, len(fl)):.3f} | {hn:.3f} | {'yes' if ok else 'no'} |"
        )
    out += ["", f"Rule picks threshold: {pick if pick is not None else 'none (stays 0.9)'}."]
    thr = pick if pick is not None else 0.9
    out.append("")
    return out, thr


def _cell_lines(rows: list[dict], thr: float) -> list[str]:
    """The per-form table of the bar's numbers at threshold `thr`."""
    out = [
        f"Threshold used: {thr}. Bar: precision >= {BAR_P}, Wilson LB >= {BAR_LB}, "
        f"hard-negative rate <= {BAR_HN:.0%}, >= {MODEL_MIN_POS} positives reaching the model.",
        "",
        "| form | reach | positives | flagged | true | precision | Wilson LB | "
        "hard neg flagged | hard neg rate | go/no-go |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    cs = model_cells(rows, thr)
    for c in cs:
        v = "GO" if c["go"] else ("no flags" if not c["flagged"] else "no-go")
        out.append(
            f"| {c['form']} | {c['reach']} | {c['pos']} | {c['flagged']} | {c['tp']} | "
            f"{c['precision']:.3f} | {c['wilson']:.3f} | {c['hard_fp']}/{c['hard_n']} | "
            f"{c['hard_rate']:.3f} | {v} |"
        )
    return out


def _recall_lines(rows: list[dict], thr: float) -> list[str]:
    """The model's recall per category and form, with bootstrap intervals."""
    out: list[str] = []
    out += [
        "",
        "Recall of the model alone on the pairs it sees (positives reaching it), bootstrap 95% CI:",
        "",
        "| category | form | n | recall | 95% CI |",
        "|---|---|---|---|---|",
    ]
    for cat in sorted({r["category"] for r in rows if r["label"] and r["_score"] is not None}):
        for form in FORMS:
            pos = [
                r
                for r in rows
                if r["category"] == cat
                and r["form"] == form
                and r["label"]
                and r["_score"] is not None
            ]
            if pos:
                hits = [int(r["_score"] >= thr) for r in pos]
                lo, hi = boot_ci(hits)
                out.append(
                    f"| {cat} | {form} | {len(pos)} | {sum(hits) / len(pos):.3f} | "
                    f"{lo:.3f}-{hi:.3f} |"
                )
    return out


def _tail_lines(rows: list[dict], thr: float) -> list[str]:
    """Rules plus model together, form detection, and the pairs as the gate lets them through."""
    from keepfold import nli_model

    out: list[str] = []
    allpos = [r for r in rows if r["label"]]
    comb = sum(1 for r in allpos if r["_pred"] in KINDS or (r["_score"] or 0) >= thr)
    out += ["", f"Rules + model together: recall {comb}/{len(allpos)} = {comb / len(allpos):.3f}."]
    agree = sum(1 for r in rows if nli_model.form_of(r["a"]) == r["form"])
    out += [
        f"form_of agrees with the fixture form on line a for {agree}/{len(rows)} pairs "
        f"({agree / len(rows):.3f})."
    ]
    # as gated: the gate as set, `form_of` per line, the model's verdicts only
    gated = [
        r
        for r in rows
        if r["_score"] is not None
        and nli_model.GATE.get(nli_model.form_of(r["a"]))
        and nli_model.GATE.get(nli_model.form_of(r["b"]))
    ]
    fl = [r for r in gated if r["_score"] >= thr]
    tp = sum(1 for r in fl if r["label"])
    hard = [r for r in rows if r["_score"] is not None and not r["label"]]
    out += [
        f"As gated (GATE as set): {len(gated)} pairs reach the network, {len(fl)} flagged, "
        f"{tp} true"
        + (f", precision {tp / len(fl):.3f}, Wilson LB {wilson_lb(tp, len(fl)):.3f}" if fl else "")
        + f", hard negatives flagged {len(fl) - tp}/{len(hard)}."
    ]
    return out


def render_model(split: str, spec, lat: int) -> str:
    from keepfold import nli_model

    rows = load(split)
    score_rows(rows, spec)
    out = [
        f"Model arm, spec {spec.tag} ({spec.repo}@{spec.revision}), split {split}, "
        f"{len(rows)} pairs, {sum(r['_score'] is not None for r in rows)} reach the model.",
        "",
    ]
    thr = nli_model.THRESHOLD
    if split == "dev":
        sweep, thr = _sweep_lines(rows)
        out += sweep
    out += _cell_lines(rows, thr)
    out += _recall_lines(rows, thr)
    out += _tail_lines(rows, thr)
    if lat:
        out += ["", "Latency and RAM:", ""] + latency(spec, lat)
    return "\n".join(out) + "\n"


def go_cells(split: str) -> set[tuple[str, str]]:
    return {(c["kind"], c["form"]) for c in evaluate(split)[0] if c["go"]}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["dev", "test", "all", "fresh"], default="test")
    ap.add_argument("--out")
    ap.add_argument("--model", choices=["a", "b"], help="run the Tier M arm with spec A or B")
    ap.add_argument("--latency", type=int, default=0, help="with --model: time N test pairs")
    a = ap.parse_args()
    if a.model:
        from keepfold import nli_model

        text = render_model(a.split, nli_model.A if a.model == "a" else nli_model.B, a.latency)
    else:
        text = render(a.split)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8", newline="\n")
    else:
        sys.stdout.buffer.write(text.encode("utf-8"))
