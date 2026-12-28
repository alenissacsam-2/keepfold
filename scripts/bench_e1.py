"""E1 wave search experiments on the bench: E1.1 conformal floors, E1.2 heat-kernel slots.

    uv run python scripts/bench_e1.py conformal|heat [--models bge-small,gemma2] [--n 10000]

Pre-registered in docs/benchmarks/prereg/E1-1-CONFORMAL.md and E1-2-HEAT.md. Each model runs in a
child process (a throwaway HOME, the shared bench models, offline). The child calibrates and picks
the arm on the TRAINING questions only (even-numbered `questions.jsonl` ids), then runs the judge
questions (odd ids + heldout.jsonl + the no-answer set) once, for A and the one picked arm. The
parent prints the tables and each kill-bar line as PASS or FAIL.

The `heat` experiment needs `hit_slots.HEAT_T` (commit da64cbe6, removed after the E1.2 result);
without it the script stops."""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import random
import statistics
import subprocess
import sys
import tempfile
from functools import partial
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_compare as bc
import bench_search as bs

ALPHAS = (0.05, 0.10, 0.20, 0.30)
VARIANTS = ("F1", "F2", "F1c", "F2c")
HEAT_TS = (0.1, 0.25, 0.4, 0.5, 0.75, 1.0)
COVER_MIN_N = 20  # fewer under-floor answering pages than this: the hand MIN_KW_COVER stays
GAIN, SLICE_LB, POINT_GUARD, MIN_LANG = 0.01, -0.005, -0.005, 10
PATH = bs.PATH_TYPES


def is_train(q: dict) -> bool:
    """An even-numbered `questions.jsonl` id (`bench_search.slices`'s "fit (even ids)")."""
    return int(q["id"].rsplit("-", 1)[1]) % 2 == 0


def quantile(scores: list[float], alpha: float) -> float:
    """The split-conformal lower quantile: the floor(alpha (n + 1))-th smallest score, so a new
    answering page scores at or above it with probability >= 1 - alpha (below the lowest score
    when that index is 0)."""
    s = sorted(scores)
    k = math.floor(alpha * (len(s) + 1))
    return s[k - 1] if k >= 1 else s[0] - 1e-6


def holm_all_reject(ps: list[float], alpha: float = 0.05) -> bool:
    """Holm-Bonferroni: every one-sided null is rejected (p ascending, the i-th of m against
    alpha / (m - i))."""
    ps = sorted(ps)
    return all(p < alpha / (len(ps) - i) for i, p in enumerate(ps))


# ---- the arms ------------------------------------------------------------------------------


def calibration(idx, embed, name: str, train: list[dict]) -> list[dict]:
    """One row per answering page of a training question: its raw cosine, its keyword cover (the
    better of the exact and the phonetic cover; 0 with no hit) and the question."""
    from keepfold import semantic

    rows = []
    with bs.patched(name):
        for q in train:
            if not q["rel"]:
                continue
            ex: dict = {}
            semantic._rank(idx, q["q"], embed, 50, 1, "weighted", False, explain=ex, near=True)
            for page, g in q["rel"].items():
                if g > 0 and page in ex["cos"]:
                    cover = max(ex["cover"].get(page, 0.0), ex["ph_cover"].get(page, 0.0))
                    rows.append({"q": q["id"], "cos": ex["cos"][page], "cover": cover})
    return rows


def conformal_arms(rows: list[dict], hand_low: float | None, hand_cover: float) -> dict[str, dict]:
    """label -> {floor, low, cover}: the 16 arms of E1.1 from the calibration rows."""
    best: dict[str, float] = {}
    for r in rows:
        best[r["q"]] = max(best.get(r["q"], -1.0), r["cos"])
    arms = {}
    for a in ALPHAS:
        q_page, q_gate = quantile([r["cos"] for r in rows], a), quantile(list(best.values()), a)
        for v in VARIANTS:
            floor, low = _floors(v, q_page, q_gate, hand_low)
            cover = _cover_for(rows, low or floor, a, hand_cover) if v.endswith("c") else hand_cover
            arms[f"{v}({a:.2f})"] = {"floor": floor, "low": low, "cover": cover}
    return arms


def _floors(variant: str, q_page: float, q_gate: float, hand_low: float | None):
    """(floor, low) of an arm: F1 takes the page quantile as the floor, F2 the question quantile."""
    if variant.startswith("F1"):
        return q_page, (None if hand_low is None else min(hand_low, q_page))
    return q_gate, min(q_gate, q_page)


def _cover_for(rows: list[dict], under: float, alpha: float, hand: float) -> float:
    """MIN_KW_COVER as the alpha-quantile of the cover of the answering pages under `under` that
    have a keyword hit (the hand value with fewer than COVER_MIN_N of them)."""
    covers = [r["cover"] for r in rows if r["cos"] < under and r["cover"] > 0]
    return quantile(covers, alpha) if len(covers) >= COVER_MIN_N else hand


@contextlib.contextmanager
def thresholds(name: str, arm: dict | None):
    """The arm's floor, `low` and MIN_KW_COVER in this process (None: today's)."""
    from keepfold import semantic

    if arm is None:
        yield
        return
    old_f, old_c = dict(semantic.FUSION), semantic.MIN_KW_COVER
    try:
        with bs.patched(name):
            row = semantic.fusion()
        semantic.FUSION[name] = row._replace(floor=arm["floor"], low=arm["low"])
        semantic.MIN_KW_COVER = arm["cover"]
        yield
    finally:
        semantic.FUSION.clear()
        semantic.FUSION.update(old_f)
        semantic.MIN_KW_COVER = old_c


@contextlib.contextmanager
def heat(t: float | None):
    """E1.2's `hit_slots.HEAT_T` (None: the flat decay)."""
    from keepfold.semantic import hit_slots

    if not hasattr(hit_slots, "HEAT_T"):
        raise SystemExit(
            "the heat arm needs hit_slots.HEAT_T (commit da64cbe6; removed after E1.2)"
        )
    old, hit_slots.HEAT_T = hit_slots.HEAT_T, t
    try:
        yield
    finally:
        hit_slots.HEAT_T = old


# ---- the child: one model --------------------------------------------------------------------


def got_of(idx, embed, name: str, qs: list[dict], arm) -> dict[str, list[str]]:
    """The ranked ids per question, in the context `arm()` makes (one per run: it is single-use)."""
    with arm():
        return {r["id"]: r["got"] for r in bs.run(idx, qs, embed, name=name)}


def train_stats(got: dict[str, list[str]], train: list[dict]) -> dict:
    """The training numbers of one arm: mean R@5 and nDCG@10 over the questions with a `rel`, and
    the zero-hit questions answered with a hit."""
    s = [bs.scores(got[q["id"]], q["rel"]) for q in train if q["rel"]]
    return {
        "R@5": statistics.fmean(x["R@5"] for x in s),
        "nDCG@10": statistics.fmean(x["nDCG@10"] for x in s),
        "false_present": sum(1 for q in train if not q["rel"] and got[q["id"]]),
    }


def question_sets(limit: int = 0) -> tuple[list[dict], list[dict], list[dict]]:
    """(training, judge, no-answer set); `limit` keeps only the first N of each source file (a
    smoke run)."""
    main, held, negs = (
        bs.load(f)[: limit or None]
        for f in ("questions.jsonl", "heldout.jsonl", "negatives-5dec.jsonl")
    )
    return [q for q in main if is_train(q)], [q for q in main if not is_train(q)] + held, negs


def child(exp: str, key: str, limit: int = 0) -> dict:
    import numpy as np

    from keepfold import semantic

    docs = bs.load("docs.jsonl")
    train, judge, negs = question_sets(limit)
    name = bs.MODELS[key]["name"]
    with tempfile.TemporaryDirectory(prefix="keepfold-e1-", ignore_cleanup_errors=True) as tmp:
        idx = bs.make_vault(Path(tmp) / "vault", docs)
        raw, memo = bs.embedder(key), {}

        def embed(texts):  # a query is embedded once for all arms; a chunk batch never repeats
            if len(texts) != 1:
                return raw(texts)
            return memo.setdefault(texts[0], np.asarray(raw(texts)))

        semantic.vectors(idx, embed, len(embed(["x"])[0]))
        if exp == "conformal":
            with bs.patched(name):
                hand = semantic.fusion()
            cal = calibration(idx, embed, name, train)
            arms = conformal_arms(cal, hand.low, semantic.MIN_KW_COVER)
            ctxs = {label: partial(thresholds, name, a) for label, a in arms.items()}
            info: dict = {"hand": hand._asdict(), "n_pages": len(cal), "arms": arms}
            fp_rule = True
        else:
            ctxs = {f"H({t:g})": partial(heat, t) for t in HEAT_TS}
            info, fp_rule = {}, False
        a_got = got_of(idx, embed, name, train, contextlib.nullcontext)
        table = {"A": train_stats(a_got, train)}
        train_got = {"A": a_got}
        for label, ctx in ctxs.items():
            train_got[label] = got_of(idx, embed, name, train, ctx)
            table[label] = train_stats(train_got[label], train)
        info["moved"] = {
            label: sum(train_got[label][q["id"]] != a_got[q["id"]] for q in train) for label in ctxs
        }
        picked = pick(exp, table, fp_rule)
        explo = pick(exp, table, False)  # EXPLORATORY: the training pick without the filter
        sets = {"A": contextlib.nullcontext} | {a: ctxs[a] for a in {picked, explo} if a}
        judge_got = {
            label: {
                "judge": got_of(idx, embed, name, judge, ctx),
                "negs": got_of(idx, embed, name, negs, ctx),
            }
            for label, ctx in sets.items()
        }
        semantic.release()
    return {
        "model": key,
        "train": table,
        "picked": picked,
        "explo": explo,
        "judge": judge_got,
        **info,
    }


def pick(exp: str, table: dict, fp_rule: bool) -> str | None:
    """The arm picked on the training table (see the pre-registrations)."""
    base = table["A"]
    arms = [
        label
        for label in table
        if label != "A" and not (fp_rule and table[label]["false_present"] > base["false_present"])
    ]
    if not arms:
        return None
    if exp == "conformal":  # R@5, then the larger alpha, then F1, F2, F1c, F2c
        return max(
            arms,
            key=lambda lab: (
                round(table[lab]["R@5"], 12),
                float(lab[lab.index("(") + 1 : -1]),
                -VARIANTS.index(lab[: lab.index("(")]),
            ),
        )
    return max(
        arms, key=lambda lab: (round(table[lab]["nDCG@10"], 12), -abs(float(lab[2:-1]) - 0.5))
    )


# ---- the parent: the tables and the bar ---------------------------------------------------------


def per_q(got: dict[str, list[str]], qs: list[dict], metric: str) -> dict[str, float]:
    return {q["id"]: bs.scores(got[q["id"]], q["rel"])[metric] for q in qs if q["rel"]}


def boot_p_below(d: list[float], bound: float, n: int, seed: int) -> float:
    """The share of bootstrap means of paired gains `d` at or under `bound` (non-inferiority)."""
    rng = random.Random(seed)
    return sum(statistics.fmean(rng.choices(d, k=len(d))) <= bound for _ in range(n)) / n


def fmt(c: dict) -> str:
    return f"{c['old']:.3f} -> {c['new']:.3f}, {c['delta']:+.4f} [{c['lo']:+.4f}, {c['hi']:+.4f}]"


def verdict(lines: list[str], ok: bool, what: str) -> bool:
    lines.append(f"- {'PASS' if ok else 'FAIL'}: {what}")
    return ok


def false_present(got: dict[str, list[str]], qs: list[dict]) -> tuple[int, int]:
    zero = [q for q in qs if not q["rel"]]
    return sum(1 for q in zero if got[q["id"]]), len(zero)


class Judge(NamedTuple):
    """One model's judge run: the questions, the nDCG@10 of A and of the arm per question, the
    bootstrap draws."""

    qs: list[dict]
    old: dict[str, float]
    new: dict[str, float]
    n: int


def _slice_lines(j: Judge, lines: list[str]) -> list[bool]:
    by = {q["id"]: q for q in j.qs}
    pools = {
        "all": lambda q: True,
        "retrieval": lambda q: q["type"] not in PATH,
        "path": lambda q: q["type"] in PATH,
        "latin": lambda q: q["script"] == "latin",
        "non-latin": lambda q: q["script"] != "latin",
    }
    out = []
    for label, f in pools.items():
        ids = [i for i in j.old if f(by[i])]
        c = bc.compare({i: j.old[i] for i in ids}, {i: j.new[i] for i in ids}, j.n, 0)
        out.append(
            verdict(lines, c["lo"] >= SLICE_LB, f"nDCG@10 slice {label} (n={c['n']}): {fmt(c)}")
        )
    return out


def _language_lines(j: Judge, lines: list[str]) -> list[bool]:
    by = {q["id"]: q for q in j.qs}
    ps, rows = {}, []
    for lang in sorted({q["lang"] for q in j.qs if q["rel"]}):
        d = [j.new[i] - j.old[i] for i in j.old if by[i]["lang"] == lang]
        if len(d) >= MIN_LANG:
            ps[lang] = boot_p_below(d, POINT_GUARD, j.n, 0)
            rows.append((lang, statistics.fmean(d)))
    worst = ", ".join(f"{lg} {m:+.4f}" for lg, m in sorted(rows, key=lambda r: r[1])[:3])
    return [
        verdict(
            lines,
            all(m >= POINT_GUARD for _, m in rows),
            f"no language (>= 10 judge questions) down more than 0.005; worst {worst}",
        ),
        verdict(
            lines,
            holm_all_reject(list(ps.values())),
            f"Holm non-inferiority over {len(ps)} languages "
            f"(largest p {max(ps.values(), default=0):.4f})",
        ),
    ]


def _absent_line(
    res: dict, arm: str, judge: list[dict], negs: list[dict], lines: list[str]
) -> bool:
    """False-present: the share of no-answer questions (judge zero-hit + negatives) answered."""
    shares = []
    for run in (res["judge"]["A"], res["judge"][arm]):
        a, b = false_present(run["judge"], judge), false_present(run["negs"], negs)
        shares.append((a[0] + b[0], a[1] + b[1]))
    (xa, na), (xb, nb) = shares
    return verdict(
        lines, xb / nb <= xa / na, f"false-present A {xa}/{na} -> arm {xb}/{nb} (not above A)"
    )


def judge_report(
    res: dict, arm: str | None, judge: list[dict], negs: list[dict], *, n: int, title: str
) -> tuple[list[str], bool]:
    """The tables and the bar lines of one model's arm `arm` (None: the filter kept no arm)."""
    lines = [f"### {res['model']}: {title}", ""]
    if not arm:
        lines.append("No arm kept on the training table (see above): FAIL, no judge run of an arm.")
        return lines, False
    ja, jb = res["judge"]["A"]["judge"], res["judge"][arm]["judge"]
    lines.append(f"Arm: **{arm}**.\n")
    r5 = bc.compare(per_q(ja, judge, "R@5"), per_q(jb, judge, "R@5"), n, 0)
    old, new = per_q(ja, judge, "nDCG@10"), per_q(jb, judge, "nDCG@10")
    nd = bc.compare(old, new, n, 0)
    lines += [f"R@5 (A -> arm, gain, 95%): {fmt(r5)}", f"nDCG@10: {fmt(nd)}", ""]
    ok = [verdict(lines, r5["delta"] >= GAIN and r5["lo"] > 0, "R@5 gain >= 0.01 and LB > 0")]
    if res["exp"] == "heat":
        ok.append(
            verdict(lines, nd["delta"] >= GAIN and nd["lo"] > 0, "nDCG@10 gain >= 0.01, LB > 0")
        )
    j = Judge(judge, old, new, n)
    ok += _slice_lines(j, lines) + _language_lines(j, lines)
    ok.append(_absent_line(res, arm, judge, negs, lines))
    return lines, all(ok)


def report(results: list[dict], exp: str, n: int, limit: int = 0) -> str:
    _, judge, negs = question_sets(limit)
    out = [f"## {exp}: training and judge, 10,000-draw paired bootstrap seed 0", ""]
    verdicts = {}
    for res in results:
        res["exp"] = exp
        out += [
            f"### {res['model']} training (even ids; moved = questions whose list changed)",
            "",
            "| arm | R@5 | nDCG@10 | zero-hit answered | moved |",
            "|---|---|---|---|---|",
        ]
        for label, s in res["train"].items():
            out.append(
                f"| {label} | {s['R@5']:.4f} | {s['nDCG@10']:.4f} | {s['false_present']} | "
                f"{res['moved'].get(label, '')} |"
            )
        if exp == "conformal":
            out += ["", f"hand: {res['hand']}; calibration pages: {res['n_pages']}", ""]
            out += [f"- {k}: {v}" for k, v in res["arms"].items()]
        out.append("")
        lines, verdicts[res["model"]] = judge_report(
            res, res["picked"], judge, negs, n=n, title="pre-registered pick (the verdict)"
        )
        out += lines + [""]
        if res.get("explo") and res["explo"] != res["picked"]:
            extra, _ = judge_report(
                res,
                res["explo"],
                judge,
                negs,
                n=n,
                title="EXPLORATORY, not the verdict (no filter)",
            )
            out += extra + [""]
    out.append(
        f"Verdict (every line, both models): {'PASS' if all(verdicts.values()) else 'FAIL'} "
        f"{verdicts}"
    )
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("exp", choices=("conformal", "heat"))
    ap.add_argument("--models", default="bge-small,gemma2")
    ap.add_argument("--n", type=int, default=10000)
    ap.add_argument("--one", help=argparse.SUPPRESS)
    ap.add_argument("--limit", type=int, default=0, help="smoke run: the first N of each set")
    ap.add_argument("--json", type=Path, help="the raw child results: written after each model")
    ap.add_argument("--from-json", type=Path, help="only print the report of a saved --json")
    a = ap.parse_args()
    if a.one:
        print(json.dumps(child(a.exp, a.one, a.limit)))
        return
    if a.from_json:
        sys.stdout.reconfigure(encoding="utf-8")
        print(report(json.loads(a.from_json.read_text("utf-8")), a.exp, a.n, a.limit))
        return
    results = []
    with tempfile.TemporaryDirectory(prefix="keepfold-e1-home-") as home:
        env = os.environ | {
            "HOME": home,
            "USERPROFILE": home,
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "HF_HUB_OFFLINE": "1",
            "HF_HOME": str(bs.BENCH / "hf"),
            "PYTHONIOENCODING": "utf-8",
        }
        for key in a.models.split(","):
            p = subprocess.run(
                [sys.executable, __file__, a.exp, "--one", key, "--limit", str(a.limit)],
                env=env,
                stdout=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
            if p.returncode:
                raise SystemExit(f"{key}: failed (exit {p.returncode})")
            results.append(json.loads(p.stdout.strip().splitlines()[-1]))
            if a.json:  # a late failure keeps the models done
                a.json.write_text(json.dumps(results), encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(report(results, a.exp, a.n, a.limit))


if __name__ == "__main__":
    main()
