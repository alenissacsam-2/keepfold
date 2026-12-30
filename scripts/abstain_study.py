"""The abstention study of docs/benchmarks/prereg/E-ABS.md: feature groups fitted on the rows of
scripts/bench_abstain.py, the pre-registered bars read off them, and the dated results section.

Pool E (English): LongMemEval's 470 answerable and 30 official `_abs` questions plus the 200 English
entity-swap no-answer questions; judged for words only (bm25) and Fast, each with the hit lists of
today and with the rare-word pin on. Pool I (Indic): the bench's Indic answerable and no-answer
questions plus the 150 Indic no-answer questions; judged for every model. Each group (a set of
features added to tier 0) is fitted per fold exactly as scripts/abstain_fit.py does (grouped 5 x 20
CV, false-absent budget 0.5%), then compared with tier 0 on the same folds.

    uv run python scripts/abstain_study.py --rows .bench/abstain/*.jsonl --out section.md
        [--freeze gates.json] [--seeds 20] [--boot 10000] [--modes bm25,bge-small,...]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import abstain_fit as fit
from abstain_fit import (
    TIER0,
    Data,
    auc,
    describe,
    draws,
    fires,
    interval,
    load_rows,
    metrics,
    tier_entry,
)

QPP = ("nqc_10", "wig_10", "smv_10", "pot_margin", "med_mad_z")
PENT = ("pent_cover", "pent_rare", "pent_missing_name")
FAM = ("fam_top", "fam_gap", "fam_top_all", "fam_gap_all", "fok_level")
ERAS = ("v_perp_e",)
CE = ("ce_max", "ce_drop")
GROUPS = {
    "tier0": TIER0,
    "ce": (*TIER0, *CE),
    "fam": (*TIER0, *FAM),
    "qpp": (*TIER0, *QPP),
    "pent": (*TIER0, *PENT),
    "eras": (*TIER0, *ERAS),
    "combo": (*TIER0, *FAM, *QPP, *PENT, *ERAS),
}
INDIC_GROUPS = tuple(g for g in GROUPS if g != "ce")  # the cross-encoder reads English only
ALL = tuple(dict.fromkeys(f for g in GROUPS.values() for f in g))
INDIC = frozenset(
    "hi ml bn ur mr te ta ne gu kn or pa as si bho mai kok doi brx sa mni sat ks sd".split()
)
SPEC = {  # the bars, copied from the pre-registration
    "fa_point": 0.005,
    "fa_ub": 0.010,
    "gain_lb": 0.08,
    "official_bm25": 0.053,
    "official_fast": 0.200,
    "ind_gain_lb": 0.30,
    "ind_official24": 8,
    "ind_ndcg_lb": -0.005,
    "lang_guard": -0.005,
    "pent_p95_ms": 2.0,
    "eras_ms": 40.0,
}
BONFERRONI = 6  # groups tested against one bar


# --- pools -------------------------------------------------------------------------------------


def _pool(rows: list[dict], mode: str, keep) -> Data:
    chosen = (r for r in rows if r["mode"] == mode and r["kind"] == "q" and keep(r))
    return Data(sorted(chosen, key=lambda r: r["id"]), ALL)


def pool_e(rows: list[dict], mode: str) -> Data:
    """LongMemEval's questions and the English entity-swap no-answer questions."""
    return _pool(
        rows,
        mode,
        lambda r: r["dataset"] == "lme" or (r["dataset"] == "power" and r["set"] == "english_abs"),
    )


def pool_i(rows: list[dict], mode: str) -> Data:
    """The bench's Indic questions (answerable and no-answer) and the Indic no-answer power set."""
    return _pool(
        rows,
        mode,
        lambda r: (
            (r["dataset"] == "bench" and r["lang"] in INDIC)
            or (r["dataset"] == "power" and r["set"] == "indic_noans")
        ),
    )


def pool_dated(rows: list[dict], mode: str) -> Data:
    """The dated no-answer questions: scored by the gate of pool E, never fitted."""
    return _pool(rows, mode, lambda r: r["dataset"] == "power" and r["set"] == "dated_noans")


def usable(D: Data, feats: tuple[str, ...]) -> tuple[str, ...]:
    """`feats` without the ones that have no value on any row (a model that was not run)."""
    return tuple(f for f in feats if not np.isnan(D.X[f]).all())


# --- fitting every group -----------------------------------------------------------------------


def evaluate(
    D: Data, groups: tuple[str, ...], *, scope: str, seeds: int, boot: int
) -> tuple[dict, tuple]:
    """The CV entry of each group in `groups` (see abstain_fit.tier_entry) on `D`, and the
    bootstrap draws they share. A group whose extra features are all missing is left out."""
    d = draws(int(D.abs.sum()), int((~D.abs).sum()), boot)
    out = {}
    for name in groups:
        feats = usable(D, GROUPS[name])
        if name != "tier0" and set(feats) <= set(TIER0):
            continue
        out[name] = tier_entry(
            D, None, feats, d, seeds=seeds, boot=boot, count_empty=scope == "total"
        )
    return out, d


def chosen(entry: dict) -> dict:
    return entry[entry["choice"]]


def paired(
    P: np.ndarray, base: np.ndarray, sel: np.ndarray, boot: int, seed: int = 11
) -> tuple[float, float, float, float]:
    """(point, 2.5%, 97.5%, 2.5%/BONFERRONI) of the mean of P - base over the rows `sel`, on the
    same draws for every pair of arrays."""
    v = (P - base)[sel]
    if not len(v):
        return (0.0,) * 4
    m = v[np.random.default_rng(seed).integers(0, len(v), (boot, len(v)))].mean(1)
    lo, hi, adj = np.percentile(m, [2.5, 97.5, 2.5 / BONFERRONI])
    return float(v.mean()), float(lo), float(hi), float(adj)


def holm(p: dict[str, float], alpha: float = 0.05) -> list[str]:
    """The names Holm-Bonferroni rejects at family-wise `alpha`, smallest p first."""
    out = []
    for k, (name, value) in enumerate(sorted(p.items(), key=lambda kv: kv[1])):
        if value > alpha / (len(p) - k):
            break
        out.append(name)
    return out


# --- E-ABS: the English pool -------------------------------------------------------------------


def abs_lines(D: Data, E: dict, *, scope: str, target: float, ref_fa: float, boot: int) -> dict:
    """Per group, the chosen variant's numbers and each bar of the pre-registration as true/false:
    held-out false-absent (point <= 0.5%, upper bound <= 1.0%; the gate's own under `gate`), paired
    gain over tier 0 on the English power set (lower bound >= +0.08), official-30 absent share
    (>= `target`) and total false-absent no higher than today's Fast (`ref_fa`)."""
    base = chosen(E["tier0"])["P"]
    english, official = D.abs & (D.sets == "english_abs"), D.abs & (D.sets == "official")
    fa_key = "false_absent" if scope == "total" else "gate_false_absent"
    out = {}
    for name, entry in E.items():
        P, m = chosen(entry)["P"], chosen(entry)["metrics"]
        gain = paired(P, base, english, boot)
        fa = m[fa_key]
        out[name] = {
            "variant": entry["choice"],
            "english": float(P[english].mean()),
            "official": float(P[official].mean()),
            "gain": gain,
            "fa": fa,
            "total_fa": m["false_absent"][0],
            "rule": chosen(entry)["rule"],
            "lines": {
                "fa_point": fa[0] <= SPEC["fa_point"],
                "fa_ub": fa[2] <= SPEC["fa_ub"],
                "gain": gain[1] >= SPEC["gain_lb"],
                "official": float(P[official].mean()) >= target,
                "fa_vs_today": m["false_absent"][0] <= ref_fa + 1e-12,
            },
        }
    return out


def winner(lines: dict) -> str | None:
    """The group that clears every line with the highest English power-set share, ties to the one
    with fewer features, else None."""
    ok = [(g, v) for g, v in lines.items() if all(v["lines"].values())]
    if not ok:
        return None
    return max(ok, key=lambda gv: (gv[1]["english"], -len(gv[1]["rule"].get("features", [1]))))[0]


def joint_table(D: Data, lines: dict, ref: dict) -> list[str]:
    """The joint reading of the pre-registration on the hit lists with the rare-word pin: the
    official-30 absent count against today's Fast Empty count minus one, the answerable no-hit share
    not up, and every English-pool line of the group."""
    official = D.abs & (D.sets == "official")
    no_hit = float((~D.has_hits)[~D.abs].mean())
    out = [
        f"Joint (pin on + gate): answerable no-hit {100 * no_hit:.2f}% against "
        f"{100 * ref['fa']:.2f}% today ({_ok(no_hit <= ref['fa'] + 1e-12)}).",
        "",
        f"| group | official-30 absent (count; today {ref['fa_off_count']}, floor "
        f"{ref['fa_off_count'] - 1}) | count line | every English-pool line | joint |",
        "|---|---|---|---|---|",
    ]
    for g, v in lines.items():
        count = v["official"] * int(official.sum())
        ok_count = count >= ref["fa_off_count"] - 1 - 1e-9
        every = all(v["lines"].values())
        out.append(
            f"| {g} | {count:.1f} | {_ok(ok_count)} | {_ok(every)} | "
            f"{_ok(ok_count and every and no_hit <= ref['fa'] + 1e-12)} |"
        )
    return [*out, ""]


def dated_table(dated: Data, E: dict) -> list[str]:
    """The share of the dated no-answer questions each group's rule (fitted on every row of the
    English pool, none of these) calls absent."""
    if not len(dated):
        return []
    out = ["| group | dated no-answer (40) absent |", "|---|---|"]
    for g, entry in E.items():
        fired = fires(chosen(entry)["rule"], dated.X, np.arange(len(dated)), dated.has_hits)
        out.append(f"| {g} | {fired.mean():.3f} |")
    return [*out, ""]


def timing(rows: list[dict], mode: str, key: str) -> tuple[float, float, int] | None:
    """(median, p95, count) in ms of the `key` times of `mode`'s rows."""
    v = [r[key] for r in rows if r["mode"] == mode and r.get(key) is not None]
    return (float(np.median(v)), float(np.percentile(v, 95)), len(v)) if v else None


# --- E-IND: the Indic pool ---------------------------------------------------------------------


def ind_lines(D: Data, E: dict, d: tuple, *, boot: int) -> dict:
    """Per group, the E-IND bar of the pre-registration: abstain share on the 150 + 24 and its
    paired gain over Empty alone, abstained official-24 count, effective nDCG change (pooled lower
    bound, the worst language, the languages Holm-Bonferroni rejects) and held-out false-absent."""
    today = (~D.has_hits).astype(float)
    pool = D.abs & np.isin(D.sets, ("indic_noans", "official24"))
    o24, answerable = D.sets == "official24", ~D.abs
    out = {}
    for name, entry in E.items():
        P = chosen(entry)["P"]
        gain = paired(P, today, pool, boot)
        change = -(np.nan_to_num(D.ndcg) * P)  # the nDCG a false-absent costs
        ndcg = interval(change[answerable], d[1])
        per, p_worse = _per_language(D, change, boot)
        fa = chosen(entry)["metrics"]["gate_false_absent"]
        out[name] = {
            "variant": entry["choice"],
            "share": float(P[pool].mean()),
            "today": float(today[pool].mean()),
            "gain": gain,
            "official24": float(P[o24].sum()),
            "today24": float(today[o24].sum()),
            "ndcg": ndcg,
            "worst_lang": min(per.items(), key=lambda kv: kv[1], default=("", 0.0)),
            "holm": holm(p_worse),
            "fa": fa,
            "rule": chosen(entry)["rule"],
        }
        out[name]["lines"] = {
            "gain": gain[1] >= SPEC["ind_gain_lb"],
            "official24": out[name]["official24"] >= SPEC["ind_official24"],
            "ndcg": ndcg[1] >= SPEC["ind_ndcg_lb"],
            "guard": out[name]["worst_lang"][1] >= SPEC["lang_guard"],
            "holm": not out[name]["holm"],
            "fa_point": fa[0] <= SPEC["fa_point"],
            "fa_ub": fa[2] <= SPEC["fa_ub"],
        }
    return out


def _per_language(D: Data, change: np.ndarray, boot: int) -> tuple[dict, dict]:
    """The mean effective-nDCG change of each language of the answerable questions, and the
    one-sided p of "this language got worse" (the share of resamples whose mean is not negative)."""
    mean, p = {}, {}
    for lang in sorted(set(D.lang[~D.abs])):
        v = change[(~D.abs) & (D.lang == lang)]
        m = v[np.random.default_rng(13).integers(0, len(v), (boot, len(v)))].mean(1)
        mean[lang], p[lang] = float(v.mean()), float((m >= 0).mean())
    return mean, p


# --- the report --------------------------------------------------------------------------------


def _ok(flag: bool) -> str:
    return "pass" if flag else "FAIL"


def abs_table(title: str, lines: dict, today: dict) -> list[str]:
    """The E-ABS table of one model, hit-list condition and scope."""
    out = [
        f"#### {title}",
        "",
        "| group | gate | official-30 absent | English 200 absent | "
        "gain over tier 0 [LB, Bonf. LB] | "
        "held-out false-absent % [UB] | total false-absent % | FA pt / UB / gain / official / "
        "vs today |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for g, v in lines.items():
        gain, ln = v["gain"], v["lines"]
        out.append(
            f"| {g} | {v['variant']} | {v['official']:.3f} | {v['english']:.3f} | "
            f"{gain[0]:+.3f} [{gain[1]:+.3f}, {gain[3]:+.3f}] | "
            f"{100 * v['fa'][0]:.2f} [{100 * v['fa'][2]:.2f}] | {100 * v['total_fa']:.2f} | "
            + " / ".join(
                _ok(ln[k]) for k in ("fa_point", "fa_ub", "gain", "official", "fa_vs_today")
            )
            + " |"
        )
    out += [
        "",
        f"Today's lists (Empty alone): official-30 {today['official']:.3f}, English 200 "
        f"{today['english']:.3f}, answerable no-hit {100 * today['fa']:.2f}%.",
        "",
    ]
    return out


def ind_table(title: str, lines: dict) -> list[str]:
    """The E-IND table of one model and hit-list condition."""
    out = [
        f"#### {title}",
        "",
        "| group | gate | 150+24 absent (today) | gain over today [LB] | official-24 (today) | "
        "nDCG change [LB] | worst language | Holm rejects | held-out FA % [UB] | "
        "gain / 8 of 24 / nDCG / guard / Holm / FA pt / FA UB |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for g, v in lines.items():
        ln, w = v["lines"], v["worst_lang"]
        out.append(
            f"| {g} | {v['variant']} | {v['share']:.3f} ({v['today']:.3f}) | "
            f"{v['gain'][0]:+.3f} [{v['gain'][1]:+.3f}] | {v['official24']:.1f} "
            f"({v['today24']:.0f}) | {v['ndcg'][0]:+.4f} [{v['ndcg'][1]:+.4f}] | "
            f"{w[0] or '-'} {w[1]:+.4f} | {', '.join(v['holm']) or 'none'} | "
            f"{100 * v['fa'][0]:.2f} [{100 * v['fa'][2]:.2f}] | "
            + " / ".join(_ok(ln[k]) for k in ln)
            + " |"
        )
    return [*out, ""]


def auc_table(D: Data, feats: tuple[str, ...]) -> list[str]:
    """Each feature alone: the AUC of its better direction over the rows with a hit and a value."""
    out = [
        "| feature | AUC | `_abs` fires when | `_abs` rows | answerable rows |",
        "|---|---|---|---|---|",
    ]
    for f in feats:
        ok = D.has_hits & ~np.isnan(D.X[f])
        y = D.abs[ok]
        if y.any() and not y.all():
            a = auc(D.X[f][ok], y)
            side = "above" if a >= 0.5 else "below"
            out.append(
                f"| {f} | {max(a, 1 - a):.3f} | {side} | {int(y.sum())} | {int((~y).sum())} |"
            )
    return [*out, ""]


def freeze(study: dict) -> dict:
    """{pool: {mode: {group: the chosen variant and its rule, fitted on every row}}}."""
    return {
        pool: {
            mode: {
                g: {
                    "variant": e["choice"],
                    "rule": chosen(e)["rule"],
                    "described": describe(chosen(e)["rule"]),
                }
                for g, e in entries.items()
            }
            for mode, (_, entries, _) in modes.items()
        }
        for pool, modes in study.items()
    }


def study_scope(pool: str, mode: str) -> str:
    """The budget scope each model is judged on: words only never returns nothing for an
    answerable question, so the scopes agree there; Fast and Best are judged on the gate's own."""
    return "total" if mode == "bm25" else "gate"


def base_mode(mode: str) -> str:
    return mode.partition("/")[0]


def run(rows: list[dict], modes: list[str], *, seeds: int, boot: int) -> dict:
    """{"E": {mode: (Data, entries, draws)}, "I": {...}} for the modes with rows."""
    study: dict = {"E": {}, "I": {}}
    for mode in modes:
        scope = study_scope("", mode)
        for pool, build, groups in (("E", pool_e, tuple(GROUPS)), ("I", pool_i, INDIC_GROUPS)):
            D = build(rows, mode)
            if not len(D) or not D.abs.any():
                continue
            entries, d = evaluate(D, groups, scope=scope, seeds=seeds, boot=boot)
            study[pool][mode] = (D, entries, d)
            print(f"{pool} {mode}: {len(D)} rows", file=sys.stderr)
    return study


def section(rows: list[dict], study: dict, *, boot: int, date: str, prereg: str) -> str:
    """The dated results section for docs/benchmarks/abstention.md."""
    out = [
        f"## E-ABS and E-IND ({date})",
        "",
        f"Pre-registered in `docs/benchmarks/prereg/E-ABS.md` at commit `{prereg}`.",
        "",
    ]
    refs = {}
    for mode, (D, _, d) in study["E"].items():
        today = metrics((~D.has_hits).astype(float), D, d)
        eng, off = D.abs & (D.sets == "english_abs"), D.abs & (D.sets == "official")
        refs[mode] = {
            "official": float((~D.has_hits)[off].mean()),
            "english": float((~D.has_hits)[eng].mean()),
            "fa": today["false_absent"][0],
            "fa_off_count": int((~D.has_hits)[off].sum()),
        }
    for mode, (D, E, _) in study["E"].items():
        ref = refs.get(mode.replace("/rareB", ""), refs[mode])
        target = SPEC["official_bm25"] if base_mode(mode) == "bm25" else SPEC["official_fast"]
        lines = abs_lines(
            D, E, scope=study_scope("E", mode), target=target, ref_fa=ref["fa"], boot=boot
        )
        out += abs_table(
            f"English pool, {mode}, scope `{study_scope('E', mode)}`", lines, refs[mode]
        )
        out += [f"Winner (every line): {winner(lines) or 'none'}.", ""]
        if mode.endswith("/rareB") and mode.replace("/rareB", "") in refs:
            out += joint_table(D, lines, refs[mode.replace("/rareB", "")])
        out += dated_table(pool_dated(rows, mode), E)
        english = [r for r in rows if r["dataset"] == "lme" or r.get("set") == "english_abs"]
        for key, bar in (("t_pent_ms", SPEC["pent_p95_ms"]), ("t_eras_ms", SPEC["eras_ms"])):
            if t := timing(english, mode, key):
                out.append(
                    f"- `{key}`: median {t[0]:.2f} ms, p95 {t[1]:.2f} ms over {t[2]} questions "
                    f"(bar {bar} ms)."
                )
        out += ["", *auc_table(D, tuple(f for f in ALL if f not in TIER0))]
    for mode, (D, E, d) in study["I"].items():
        out += ind_table(f"Indic pool, {mode}", ind_lines(D, E, d, boot=boot))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--rows", type=Path, nargs="+", required=True)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--freeze", type=Path)
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--boot", type=int, default=10_000)
    ap.add_argument("--modes", default="bm25,bge-small,bge-small/rareB,gemma2,gemma2/rareB")
    ap.add_argument("--date", default="")
    ap.add_argument("--prereg", default="86449189")
    ap.add_argument("--finite-sample", action="store_true", help="abstain_fit.FINITE_SAMPLE on")
    a = ap.parse_args(argv)
    fit.FINITE_SAMPLE = a.finite_sample
    rows = list({(r["id"], r["mode"]): r for p in a.rows for r in load_rows(p)}.values())
    study = run(rows, a.modes.split(","), seeds=a.seeds, boot=a.boot)
    if a.freeze:
        a.freeze.write_text(json.dumps(freeze(study), indent=1, default=float), encoding="utf-8")
    md = section(rows, study, boot=a.boot, date=a.date, prereg=a.prereg)
    if a.out:
        a.out.write_text(md + "\n", encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
