"""Fit "never told" gates on the rows of scripts/bench_abstain.py, and report them.

Dev set: the LongMemEval-S question rows (30 `_abs`, 470 answerable) of lme.jsonl, per mode (with
`--power`, also the no-answer rows of scripts/gen_abstain_power.py, reported by source with the
official 30 apart). A gate fires "absent" for a question; with no hit at all the answer is absent
already ("Empty").
Per fold the fit maximises the share of `_abs` questions fired, subject to false-absent <= 0.5%
of the training answerable questions (Empty ones included), in two variants:

- threshold: the best single feature and direction (a score above a cut);
- logistic: a ridge logistic over at most 4 features, chosen greedily by training AUC.

Tiers: 0 (features that need no model), 0+1 (adds `d_emb`, the embedding contrast), 0+1+2 (adds
`ce_max` and `ce_drop`, the cross-encoder); tier 3 has no run. Stratified 5-fold CV (strata:
`_abs` or not; rows carrying a `group` are dealt by group, so a source question, its synthetic
twins and its haystack share a fold) repeated for seeds 0-19: a question's out-of-fold verdicts are
averaged over the repeats, and 95% bootstrap CIs resample the questions (10,000 times, `_abs` and
answerable separately, the same draws for every row of a table, so deltas are paired). Probes are
scored with the gate fitted on all 500 and resampled by probe text. LoCoMo is scored only through
`--frozen thresholds.json` (written by `--freeze`), once, after the lead froze the thresholds.

    uv run python scripts/abstain_fit.py --rows .bench/abstain/lme*.jsonl
        [--out docs/benchmarks/abstention.md] [--freeze thresholds.json]
    uv run python scripts/abstain_fit.py --frozen thresholds.json
        --locomo .bench/abstain/locomo.jsonl
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))  # scripts/: bench_abstain (report only)

BUDGET = 0.005  # false-absent on the training answerable questions (half the 1-point budget)
# Finite-sample cut (off keeps the published tables). A cut that lets k of n training answerable
# questions over it lets the next one over with probability (k+1)/(n+1), not k/n; with it on, the
# budget is read against n+1 and k loses one, so the expected held-out false-absent is the budget.
FINITE_SAMPLE = False
FOLDS, SEEDS, BOOT = 5, 20, 10_000
MAX_FEATURES = 4
LOGISTIC_GAIN = 0.10  # a logistic ships over a threshold only when it beats it by this much
TIER0 = (
    "gap_idf_share",
    "n_gaps",
    "gap_is_name",
    "n_content_words",
    "top_cover",
    "top_score",
    "rarest_gap_idf",
    "title_escape",
)
TIERS = {"0": TIER0, "0+1": (*TIER0, "d_emb"), "0+1+2": (*TIER0, "d_emb", "ce_max", "ce_drop")}
FEATURES = TIERS["0+1+2"]
VARIANTS = ("threshold", "logistic")
SCOPES = {
    "total": "budget counts the answerable questions with no hit (as specified)",
    "gate": "budget counts only what the gate adds (questions with no hit are free)",
}


# --- data -------------------------------------------------------------------------------------


class Data:
    """Rows as arrays: `abs` (the `_abs` flag), `has_hits`, `weak0`, `weak_now`, `gold` (the gold
    session is in the top 10), the features (NaN for None), `groups` (a group number a row, rows of
    one source question and its haystack sharing one; None when no row names a group), and `sets`
    (where an `_abs` row comes from: "official" for LongMemEval's 30, else its power set or bench
    set; "official24" for the bench's 24 no-answer questions of the six languages added on 17 Dec),
    `lang` and `ndcg` (the bench rows' language and plain nDCG@10)."""

    def __init__(self, rows: list[dict], features: tuple[str, ...] = FEATURES):
        self.rows = rows
        self.id = [r["id"] for r in rows]
        self.abs = np.array([bool(r["abs"]) for r in rows], dtype=bool)
        self.has_hits = np.array([bool(r["has_hits"]) for r in rows], dtype=bool)
        self.weak0 = np.array([bool(r["weak0"]) for r in rows], dtype=bool)
        self.weak_now = np.array([bool(r["weak_now"]) for r in rows], dtype=bool)
        self.gold = np.array([r["gold_rank"] is not None for r in rows], dtype=bool)
        self.X = {
            f: np.array([np.nan if r.get(f) is None else float(r[f]) for r in rows])
            for f in features
        }
        self.lang = np.array([r.get("lang", "") for r in rows])
        self.ndcg = np.array([np.nan if r.get("ndcg") is None else r["ndcg"] for r in rows])
        named = [r.get("group", r["id"]) for r in rows]
        self.groups = (
            np.unique(named, return_inverse=True)[1] if any("group" in r for r in rows) else None
        )
        self.sets = np.array(
            ["official24" if r.get("official24") else r.get("set", "official") for r in rows]
        )

    def __len__(self) -> int:
        return len(self.id)


def load_rows(path: Path) -> list[dict]:
    """The JSON lines of `path`, a half-written last line ignored."""
    out = []
    for line in path.read_text("utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def dev(rows: list[dict], mode: str, power: bool = False) -> Data:
    """The LongMemEval question rows of `mode`, in id order (so two modes align); with `power`
    also the power-set rows (`dataset` "power": no-answer questions of gen_abstain_power.py)."""
    sets = ("lme", "power") if power else ("lme",)
    return Data(
        sorted(
            (r for r in rows if r["mode"] == mode and r["dataset"] in sets and r["kind"] == "q"),
            key=lambda r: r["id"],
        )
    )


def probes(rows: list[dict], mode: str) -> Data:
    return Data([r for r in rows if r["mode"] == mode and r["kind"] == "probe"])


# --- fitting ----------------------------------------------------------------------------------


def auc(score: np.ndarray, y: np.ndarray) -> float:
    pos, neg = score[y], score[~y]
    if not len(pos) or not len(neg):
        return 0.5
    return float((pos[:, None] > neg).mean() + 0.5 * (pos[:, None] == neg).mean())


def cut(neg: np.ndarray, allowed: int, pos: np.ndarray) -> float:
    """The cut a score must exceed: the highest one that fires as many of `pos` as the budget
    cut does (at most `allowed` of `neg` over it), set midway between the lowest score it still
    fires and the next one below, so a separable feature costs no false-absent."""
    s = np.sort(neg)[::-1]
    base = float(s[allowed]) if allowed < len(s) else -math.inf
    firing = pos[pos > base]
    if not len(firing):
        return base
    low = float(firing.min())
    below = np.concatenate([neg, pos])
    below = below[below < low]
    top = float(below.max()) if len(below) else -math.inf
    return (top + low) / 2 if math.isfinite(top) else low - 1.0


def logistic(X: np.ndarray, y: np.ndarray, lam: float = 1.0) -> tuple[np.ndarray, float]:
    """Ridge logistic on standardised X with balanced class weights: (weights, bias)."""
    n, d = X.shape
    A = np.c_[X, np.ones(n)]
    sw = np.where(y, 0.5 / max(1, y.sum()), 0.5 / max(1, (~y).sum())) * n
    reg = np.r_[np.full(d, lam), 0.0]
    w = np.zeros(d + 1)
    for _ in range(60):
        p = 1 / (1 + np.exp(-np.clip(A @ w, -30, 30)))
        g = A.T @ (sw * (p - y)) + reg * w
        h = (A * (sw * p * (1 - p))[:, None]).T @ A + np.diag(reg + 1e-9)
        step = np.linalg.solve(h, g)
        w -= step
        if np.abs(step).max() < 1e-8:
            break
    return w[:-1], float(w[-1])


def score(rule: dict, X: dict[str, np.ndarray], idx: np.ndarray) -> np.ndarray:
    """A row's score under `rule` (higher: more absent-like); a missing feature never fires a
    threshold rule and is the training mean for a logistic one."""
    if rule["type"] == "single":
        v = rule["sign"] * X[rule["feature"]][idx]
        return np.where(np.isnan(v), -np.inf, v)
    m = np.stack([X[f][idx] for f in rule["features"]], 1)
    mean = np.array(rule["mean"])
    m = np.where(np.isnan(m), mean, m)
    return ((m - mean) / np.array(rule["std"])) @ np.array(rule["w"]) + rule["b"]


def fires(rule: dict | None, X: dict, idx: np.ndarray, has_hits: np.ndarray) -> np.ndarray:
    """No hit at all is absent; otherwise the rule's score is over its cut."""
    out = ~has_hits[idx]
    if rule is not None:
        out = out | (score(rule, X, idx) > rule["thr"])
    return out


def fit_logistic(X: dict, y: np.ndarray, rows: np.ndarray, feats: tuple[str, ...]) -> dict:
    """Greedy forward choice of up to MAX_FEATURES by the training AUC of the logistic score."""

    def make(names: list[str]) -> dict:
        m = np.stack([X[f][rows] for f in names], 1)
        ok = ~np.isnan(m)
        mean = np.where(ok, m, 0.0).sum(0) / np.maximum(ok.sum(0), 1)
        m = np.where(np.isnan(m), mean, m)
        std = np.where((s := m.std(0)) > 1e-12, s, 1.0)
        w, b = logistic((m - mean) / std, y)
        return {
            "type": "logistic",
            "features": names,
            "mean": mean.tolist(),
            "std": std.tolist(),
            "w": w.tolist(),
            "b": b,
            "thr": 0.0,
        }

    chosen: list[str] = []
    best = 0.5
    while len(chosen) < MAX_FEATURES:
        trials = [
            (auc(score(r := make([*chosen, f]), X, rows), y), f, r)
            for f in feats
            if f not in chosen
        ]
        if not trials:
            break
        a, f, r = max(trials, key=lambda t: t[0])
        if a <= best + 1e-3 and chosen:
            break
        chosen, best = [*chosen, f], a
        rule = r
    return rule


def fit_rule(
    D: Data,
    train: np.ndarray,
    feats: tuple[str, ...],
    variant: str,
    *,
    fixed: str | None = None,
    count_empty: bool = True,
) -> dict | None:
    """The gate fitted on the rows `train` only: the best rule of `variant` over `feats`
    (`fixed`: one named feature, both directions), its cut at the false-absent budget. With
    `count_empty` the answerable questions that have no hit at all (absent with no gate) use up
    the budget; without, the budget is what the gate itself adds."""
    hit = train[D.has_hits[train]]  # a row with no hit is absent without any rule
    y = D.abs[hit]
    n_ans = int((~D.abs[train]).sum())
    empties = int((~D.abs[train] & ~D.has_hits[train]).sum())
    slack = int(FINITE_SAMPLE)
    allowed = math.floor(BUDGET * (n_ans + slack) + 1e-9) - slack
    allowed = max(0, allowed - (empties if count_empty else 0))
    if not y.any() or y.all():
        return None
    if variant == "logistic":
        rule = fit_logistic(D.X, y, hit, feats)
        sc = score(rule, D.X, hit)
        rule["thr"] = cut(sc[~y], allowed, sc[y])
        return rule
    best = None
    for f in (fixed,) if fixed else feats:
        for sign in (1, -1):
            r = {"type": "single", "feature": f, "sign": sign}
            s = score(r, D.X, hit)
            r["thr"] = cut(s[~y], allowed, s[y])
            key = ((s[y] > r["thr"]).mean(), auc(s, y))
            if best is None or key > best[0]:
                best = (key, r)
    return best[1]


# --- cross-validation and metrics -------------------------------------------------------------


def folds(strata: np.ndarray, seed: int, groups: np.ndarray | None = None) -> np.ndarray:
    """A fold per row, stratified: each class dealt round-robin in a seeded order. With `groups`
    (a number a row) the unit dealt is the group, so a source question, its synthetic twins and
    its haystack never straddle a fold; a group is in the `_abs` class when any row of it is. A
    group of one row each reproduces the ungrouped deal."""
    rng = np.random.default_rng(seed)
    if groups is None:
        groups = np.arange(len(strata))
    first = np.unique(groups, return_index=True)[1]  # a row of each group, in group order
    is_abs = (np.bincount(groups, weights=strata.astype(float)) > 0)[groups[first]]
    fold_of = np.zeros(groups.max() + 1 if len(groups) else 0, dtype=int)
    for cls in (True, False):
        rows = first[is_abs == cls]
        rows = rows[rng.permutation(len(rows))]
        fold_of[groups[rows]] = np.arange(len(rows)) % FOLDS
    return fold_of[groups]


def cv(
    D: Data,
    feats: tuple[str, ...],
    variant: str,
    seeds: int = SEEDS,
    *,
    fixed: str | None = None,
    count_empty: bool = True,
) -> np.ndarray:
    """Per row, the share of the `seeds` repeats whose held-out fold fired it."""
    total = np.zeros(len(D))
    for seed in range(seeds):
        fold = folds(D.abs, seed, D.groups)
        for k in range(FOLDS):
            test, train = np.flatnonzero(fold == k), np.flatnonzero(fold != k)
            rule = fit_rule(D, train, feats, variant, fixed=fixed, count_empty=count_empty)
            total[test] += fires(rule, D.X, test, D.has_hits)
    return total / seeds


def draws(n_abs: int, n_ans: int, boot: int = BOOT, seed: int = 20261211) -> tuple:
    rng = np.random.default_rng(seed)
    return rng.integers(0, n_abs, (boot, n_abs)), rng.integers(0, n_ans, (boot, n_ans))


def interval(v: np.ndarray, ix: np.ndarray) -> tuple[float, float, float]:
    """(point, low, high): the mean of v and the 95% percentile interval of the resampled means."""
    m = v[ix].mean(1)
    return float(v.mean()), float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def sub_interval(v: np.ndarray, boot: int, seed: int = 11) -> tuple[float, float, float]:
    """The interval of a subset's mean, over draws of its own size."""
    return interval(v, np.random.default_rng(seed).integers(0, len(v), (boot, len(v))))


def metrics(P: np.ndarray, D: Data, d: tuple, prior: np.ndarray | None = None) -> dict:
    """Every metric of the absent shares `P` (1 = fired in every repeat), each as (point, low,
    high) over the draws `d`; with `prior` (another P) the paired deltas of the `_abs` absent
    rate and of the false-absent rate."""
    a, n = D.abs, ~D.abs
    flagged = 1 - (1 - P) * (1 - D.weak0)
    out = {
        "abs_absent": interval(P[a], d[0]),
        "abs_flagged": interval(flagged[a], d[0]),
        "false_absent": interval(P[n], d[1]),
        # the part of it a gate adds: questions with no hit at all are absent with no gate
        "gate_false_absent": interval((P * D.has_hits)[n], d[1]),
        "empty_answerable": interval((~D.has_hits)[n].astype(float), d[1]),
        "weak_answerable": interval(((1 - P) * D.weak0)[n], d[1]),
        "r_plain": interval(D.gold[n].astype(float), d[1]),
        "r_effective": interval((D.gold * (1 - P))[n], d[1]),
        "r_delta": interval(-(D.gold * P)[n], d[1]),
    }
    if prior is not None:
        out["abs_absent_delta"] = interval(P[a] - prior[a], d[0])
    if (D.sets[a] != "official").any():  # power rows: each set's own rate, the official 30 apart
        out["abs_absent_by_set"] = {
            name: sub_interval(P[a & (D.sets == name)], d[0].shape[0])
            for name in sorted(set(D.sets[a]))
        }
    return out


def probe_metrics(rule: dict | None, probe: Data, boot: int = BOOT, seed: int = 7) -> dict:
    """The share of probes absent and the share weak (not absent), over the probe texts."""
    fire = fires(rule, probe.X, np.arange(len(probe)), probe.has_hits)
    text = np.array([r["q"] for r in probe.rows])
    kind = np.array([r["probe_kind"] for r in probe.rows])
    out = {}
    for name, sel in (
        ("all", np.ones(len(text), bool)),
        ("off", kind == "off"),
        ("pers", kind == "pers"),
    ):
        uniq = sorted(set(text[sel]))
        per = {k: np.array([fire[sel & (text == t)].mean() for t in uniq]) for k in ("absent",)}
        per["weak"] = np.array([((~fire) & probe.weak0)[sel & (text == t)].mean() for t in uniq])
        ix = np.random.default_rng(seed).integers(0, len(uniq), (boot, len(uniq)))
        out[name] = {k: interval(v, ix) for k, v in per.items()}
        out[name]["flagged"] = interval(per["absent"] + per["weak"], ix)
    return out


# --- the study --------------------------------------------------------------------------------


def feature_auc(D: Data) -> dict:
    """Per feature, over the rows with a hit and a value: (AUC of its better direction, that
    direction, `_abs` rows, answerable rows). A gap-only feature (d_emb, ce_drop) has few rows."""
    out = {}
    for f in FEATURES:
        ok = D.has_hits & ~np.isnan(D.X[f])
        y = D.abs[ok]
        if y.any() and not y.all():
            a = auc(D.X[f][ok], y)
            out[f] = (
                max(a, 1 - a),
                "above" if a >= 0.5 else "below",
                int(y.sum()),
                int((~y).sum()),
            )
    return out


def tier_entry(
    D: Data,
    P0: Data | None,
    feats: tuple[str, ...],
    d: np.ndarray,
    *,
    seeds: int,
    boot: int,
    count_empty: bool,
) -> dict:
    """One tier's CV rows and all-rows rule for every variant, and which variant it chooses."""
    allrows = np.arange(len(D))
    entry: dict = {}
    for variant in VARIANTS:
        P = cv(D, feats, variant, seeds, count_empty=count_empty)
        rule = fit_rule(D, allrows, feats, variant, count_empty=count_empty)
        entry[variant] = {
            "P": P,
            "metrics": metrics(P, D, d),
            "rule": rule,
            "probes": probe_metrics(rule, P0, boot) if P0 is not None and len(P0) else None,
        }
    entry["P_logistic_vs_threshold"] = interval(
        entry["logistic"]["P"][D.abs] - entry["threshold"]["P"][D.abs], d[0]
    )
    gain = entry["logistic"]["metrics"]["abs_absent"][0]
    gain -= entry["threshold"]["metrics"]["abs_absent"][0]
    entry["choice"] = "logistic" if gain >= LOGISTIC_GAIN else "threshold"
    return entry


def run_mode(
    D: Data, P0: Data | None, seeds: int, boot: int, *, tiers=TIERS, count_empty: bool = True
) -> dict:
    """Per tier and variant: the CV rows' absent shares and metrics, the rule fitted on all of D
    and its probe metrics; plus today's baseline and the single-feature table."""
    d = draws(int(D.abs.sum()), int((~D.abs).sum()), boot)
    empty = (~D.has_hits).astype(float)
    res: dict = {
        "n": len(D),
        "n_abs": int(D.abs.sum()),
        "abs": D.abs,
        "sets": D.sets,
        "d": d,
        "tiers": {},
        "single": {},
    }
    res["today"] = metrics(empty, D, d) | {
        "flagged_now": interval(np.maximum(empty, D.weak_now)[D.abs].astype(float), d[0])
    }
    res["empty"] = {"P": empty, "metrics": metrics(empty, D, d)}
    res["auc"] = feature_auc(D)
    no_emb = np.isnan(D.X["d_emb"]).all()
    for tier, feats in tiers.items():
        if no_emb and tier == "0+1":
            continue  # no embedder in this mode: tier 1 does not exist
        if no_emb:  # the cross-encoder tier on lexical recall alone
            feats, tier = tuple(f for f in feats if f != "d_emb"), tier.replace("+1", "")
        entry = tier_entry(D, P0, feats, d, seeds=seeds, boot=boot, count_empty=count_empty)
        res["tiers"][tier] = entry
    for f in FEATURES:  # each feature alone, in the widest pool
        if not np.isnan(D.X[f]).all():
            P = cv(D, TIERS["0+1+2"], "threshold", seeds, fixed=f, count_empty=count_empty)
            res["single"][f] = metrics(P, D, d)
    return res


def freeze(study: dict[str, dict]) -> dict:
    """The gates fitted on every dev row:
    {mode: {scope: {tier: {variant: rule, "choice": name}}}}."""
    return {
        mode: {
            scope: {
                t: {**{v: e[v]["rule"] for v in VARIANTS}, "choice": e["choice"]}
                for t, e in res["tiers"].items()
            }
            for scope, res in scopes.items()
        }
        for mode, scopes in study.items()
    }


def score_frozen(rows: list[dict], rule: dict | None, mode: str) -> dict:
    """A frozen rule on another dataset's rows (LoCoMo): `_abs` absent and flagged shares,
    false-absent and effective R_any@10 on the answerable ones (those with a gold session),
    each with a bootstrap interval over the questions."""
    D = Data(
        [r for r in rows if r["mode"] == mode and r["kind"] == "q" and (r["abs"] or r["gold"])]
    )
    P = fires(rule, D.X, np.arange(len(D)), D.has_hits).astype(float)
    return {
        "n_abs": int(D.abs.sum()),
        "n_answerable": int((~D.abs).sum()),
        **metrics(P, D, draws(int(D.abs.sum()), int((~D.abs).sum()))),
    }


# --- the report -------------------------------------------------------------------------------


def f3(t: tuple) -> str:
    return f"{t[0]:.3f} [{t[1]:.3f}, {t[2]:.3f}]"


def d3(t: tuple) -> str:
    return f"{t[0]:+.3f} [{t[1]:+.3f}, {t[2]:+.3f}]"


def pt(t: tuple) -> str:
    return f"{100 * t[0]:+.2f} [{100 * t[1]:+.2f}, {100 * t[2]:+.2f}]"


def pct(t: tuple) -> str:
    return f"{100 * t[0]:.2f} [{100 * t[1]:.2f}, {100 * t[2]:.2f}]"


def describe(rule: dict | None) -> str:
    if rule is None:
        return "no rule (Empty only)"
    if rule["type"] == "single":
        return (
            f"{rule['feature']} {'above' if rule['sign'] > 0 else 'below'} "
            f"{rule['sign'] * rule['thr']:.4f}"
        )
    terms = " ".join(f"{w:+.2f}*z({f})" for f, w in zip(rule["features"], rule["w"], strict=True))
    return f"logistic {terms} {rule['b']:+.2f} > {rule['thr']:.3f}"


def _gate_rows(s: dict) -> list[str]:
    """The table rows of every tier and variant."""
    out = []
    for tier, entry in s["tiers"].items():
        for v in VARIANTS:
            m, p = entry[v]["metrics"], (entry[v]["probes"] or {}).get("all")
            out.append(
                f"| {tier} | {v}{' (chosen)' if entry['choice'] == v else ''} | "
                f"{f3(m['abs_absent'])} | {f3(m['abs_flagged'])} | {f3(m['r_effective'])} | "
                f"{pt(m['r_delta'])} | {pct(m['false_absent'])} | {pct(m['gate_false_absent'])} | "
                f"{pct(m['weak_answerable'])} | "
                + (f"{f3(p['absent'])} | {f3(p['flagged'])} |" if p else "- | - |")
            )
    return out


def _paired_lines(s: dict) -> list[str]:
    """The paired differences between variants and between tiers, one line each."""
    out = []
    prev = None
    for tier, entry in s["tiers"].items():
        c = entry[entry["choice"]]
        out.append(
            f"- tier {tier}, logistic minus threshold: "
            f"{d3(entry['P_logistic_vs_threshold'])} (a logistic is chosen only at "
            f"+{LOGISTIC_GAIN:.2f} or more)."
        )
        if prev is not None:
            q = interval(c["P"][s["abs"]] - prev["P"][s["abs"]], s["d"][0])
            out.append(f"- tier {tier} minus the tier before, chosen gates: {d3(q)}.")
        prev = c
    return out


def _set_rows(s: dict) -> list[str]:
    """With power sets in the data: the absent share of each source apart, the official 30 `_abs`
    first (they are the only ones that are LongMemEval's own)."""
    first = next(iter(s["tiers"].values()))["threshold"]["metrics"].get("abs_absent_by_set")
    if not first:
        return []
    names = ["official", *sorted(n for n in first if n != "official")]
    out = [
        "",
        "`_abs` absent share by source (the official 30 apart; each set's own interval):",
        "",
        "| tier | gate | " + " | ".join(f"{n} ({n_of(s, n)})" for n in names) + " |",
        "|" + "---|" * (len(names) + 2),
    ]
    for tier, entry in s["tiers"].items():
        for v in VARIANTS:
            by = entry[v]["metrics"]["abs_absent_by_set"]
            out.append(f"| {tier} | {v} | " + " | ".join(f3(by[n]) for n in names) + " |")
    return out


def n_of(s: dict, name: str) -> int:
    return int((s["sets"][s["abs"]] == name).sum())


def table(mode: str, scope: str, s: dict) -> list[str]:
    out = [
        f"### {mode}, {SCOPES[scope]}",
        "",
        f"{s['n']} questions ({s['n_abs']} `_abs`). Cross-validated: 5 folds, {SEEDS} repeats. "
        "Each cell is the point value and its 95% bootstrap interval. `_abs` absent and "
        "flagged: share of the `_abs` questions. False-absent and weak: share of the "
        "answerable ones, in percent. Delta R_any@10: effective minus plain, in points.",
        "",
        "| tier | gate | `_abs` absent | `_abs` flagged | effective R_any@10 | delta R_any@10 "
        "(pt) | false-absent (%) | of it, added by the gate (%) | weak on answerable (%) | "
        "probes absent | probes absent or weak |",
        "|" + "---|" * 11,
    ]
    t = s["today"]
    out.append(
        f"| today | Empty, weak_word | {f3(t['abs_absent'])} | {f3(t['flagged_now'])} | "
        f"{f3(t['r_effective'])} | {pt(t['r_delta'])} | {pct(t['false_absent'])} | 0 | "
        "- | - | - |"
    )
    e = s["empty"]["metrics"]
    out.append(
        f"| 0 | Empty only, weak0 flag | {f3(e['abs_absent'])} | {f3(e['abs_flagged'])} | "
        f"{f3(e['r_effective'])} | {pt(e['r_delta'])} | {pct(e['false_absent'])} | 0 | "
        f"{pct(e['weak_answerable'])} | - | - |"
    )
    out += _gate_rows(s)
    out.append(
        "| 0+1+2+3 | local 2B model | not run | not run | not run | not run | not run | "
        "not run | not run | not run | not run |"
    )
    out += [
        "",
        f"Plain R_any@10 on answerable questions (the gold session is in the top 10): "
        f"{f3(s['today']['r_plain'])}. Answerable questions with no hit at all (absent with "
        f"no gate, today): {pct(s['today']['empty_answerable'])} percent.",
        "",
        "Paired differences of the `_abs` absent share (a share of the `_abs` questions; "
        "point and 95% interval):",
        "",
    ]
    out += _paired_lines(s)
    out += _set_rows(s)
    out += [
        "",
        "Each feature alone (best direction per fold, false-absent budget 0.5%):",
        "",
        "| feature | `_abs` absent | false-absent (%) | delta R_any@10 (pt) |",
        "|---|---|---|---|",
    ]
    out += [
        f"| {f} | {f3(m['abs_absent'])} | {pct(m['false_absent'])} | {pt(m['r_delta'])} |"
        for f, m in s["single"].items()
    ]
    out += ["", "Gates fitted on all dev questions (the frozen candidates):", ""]
    out += [
        f"- tier {t}, {v}: {describe(e[v]['rule'])}"
        for t, e in s["tiers"].items()
        for v in VARIANTS
    ]
    probe_rows = [
        (t, e[e["choice"]]["probes"]) for t, e in s["tiers"].items() if e[e["choice"]]["probes"]
    ]
    if probe_rows:
        out += ["", "Probes by kind, chosen gate (share absent / share weak):", ""]
        out += [
            f"- tier {t}, {k}: absent {f3(p[k]['absent'])}, weak {f3(p[k]['weak'])}"
            for t, p in probe_rows
            for k in ("off", "pers")
        ]
    return out


def report(study: dict[str, dict]) -> str:
    import bench_abstain as ba  # the frame lists, in one place

    out = [
        "# Abstention on outside data: numbers",
        "",
        'The question: can recall say "never told" (absent) about a LongMemEval-S `_abs` '
        "question, a question whose entity was swapped for one the user never mentioned, "
        "without calling an answerable question absent? Retrieval only, no reader. The dev "
        "set is the 500 LongMemEval-S questions (30 `_abs`). With 30 `_abs` questions, every "
        "`_abs` interval below is about 0.3 wide: a point value of 0.80 has a lower bound "
        "near 0.63. The intervals resample questions, not fitted thresholds, so they do not "
        "include the variance of the fit across folds (that is the average over 20 repeats).",
        "",
        'Rules: a gate fires "absent" when its score is over a cut fitted on the '
        "training folds only, with false-absent at most 0.5% of the training answerable "
        "questions; a question with no hit is absent without a gate. Probes: 40 questions "
        "(20 off-topic, 20 made-up personal) asked of 60 haystacks, scored with the gate "
        "fitted on all 500; the interval resamples the 40 texts.",
        "",
        "## Pre-registered frame lists (fixed in the commit of scripts/bench_abstain.py, "
        "a6e51cc1, before any measurement)",
        "",
        "Recall frame (added to CHAT_WORDS for the gap count):",
        "",
        "`" + " ".join(sorted(ba.RECALL_FRAME)) + "`",
        "",
        "Calendar words (TIME_WORDS):",
        "",
        "`" + " ".join(sorted(ba.TIME_WORDS)) + "`",
        "",
        "## Results",
        "",
    ]
    for mode, scopes in study.items():
        a = next(iter(scopes.values()))["auc"]
        out += [
            f"### {mode}: each feature alone, no fitting",
            "",
            "AUC of the better direction over the questions with a hit and a value. "
            "`d_emb` and `ce_drop` exist only when the question has a gap.",
            "",
            "| feature | AUC | `_abs` fires when | `_abs` rows | answerable rows |",
            "|---|---|---|---|---|",
        ]
        out += [f"| {f} | {v[0]:.3f} | {v[1]} | {v[2]} | {v[3]} |" for f, v in a.items()] + [""]
        for scope, res in scopes.items():
            out += table(mode, scope, res) + [""]
    out += [
        "## Not measured here",
        "",
        "- Latency (plan §5 item 5, p50 and p95 on a 10k-note vault with and without each "
        "tier): a separate run. Slot: pending. Informal only, not a measurement: one "
        "cross-encoder call over 3 chunks of 256 tokens took 0.3 to 0.8 s on a busy "
        "16-thread box with 1 to 4 threads.",
        "- Tier 3 (local 2B model): `bench_abstain.py --llm` exists and was not run.",
        "- Guards (lifecycle absence, MemLife S5) and LoCoMo: LoCoMo is scored once with "
        "`abstain_fit.py --frozen`, after the thresholds are frozen. Slot: pending.",
        "",
    ]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--rows", type=Path, nargs="+", help="lme.jsonl and its lme-KofN.jsonl shards")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--freeze", type=Path, help="write the gates fitted on every dev row")
    ap.add_argument("--frozen", type=Path, help="score --locomo with these frozen gates")
    ap.add_argument("--locomo", type=Path)
    ap.add_argument("--seeds", type=int, default=SEEDS)
    ap.add_argument("--boot", type=int, default=BOOT)
    ap.add_argument("--modes", default="bm25,bge-small")
    ap.add_argument(
        "--power",
        action="store_true",
        help="also fit on the power-set rows of --rows (from bench_abstain --run power)",
    )
    ap.add_argument("--scopes", default=",".join(SCOPES))
    a = ap.parse_args(argv)
    if not a.frozen and not a.rows:
        ap.error("--rows is required")
    rows = list({(r["id"], r["mode"]): r for p in a.rows or () for r in load_rows(p)}.values())
    if a.frozen:
        gates = json.loads(a.frozen.read_text("utf-8"))
        loc = load_rows(a.locomo)
        for mode, scopes in gates.items():
            for scope, tier, e in (
                (sc, t, e) for sc, tiers in scopes.items() for t, e in tiers.items()
            ):
                m = score_frozen(loc, e[e["choice"]], mode)
                print(
                    f"{mode} {scope} tier {tier} ({e['choice']}): "
                    f"abs absent {f3(m['abs_absent'])}, "
                    f"flagged {f3(m['abs_flagged'])}, false-absent {pct(m['false_absent'])}, "
                    f"delta R_any@10 {pt(m['r_delta'])} (n_abs {m['n_abs']}, "
                    f"n {m['n_answerable']})"
                )
        return
    study = {}
    for mode in a.modes.split(","):
        D = dev(rows, mode, a.power)
        if not len(D):
            continue
        study[mode] = {
            sc: run_mode(D, probes(rows, mode), a.seeds, a.boot, count_empty=sc == "total")
            for sc in a.scopes.split(",")
        }
        print(f"{mode}: {len(D)} dev rows", file=sys.stderr)
    if a.freeze:
        a.freeze.write_text(json.dumps(freeze(study), indent=1), encoding="utf-8")
    md = report(study)
    if a.out:
        a.out.write_text(md + "\n", encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
