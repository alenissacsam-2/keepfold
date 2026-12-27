"""E-PHON bench: per-page Latin spelling variants, arms A-D in one process.

Pre-registration: docs/benchmarks/prereg/E-PHON.md. The arms are `keepfold.semantic.variants.ARM`
("A" today, "B" symmetric English-pair gate, "C" B plus the homograph gate, "D" query-side
subtraction only); `variants.W_VAR` is fitted first on the 40 dev variant pairs (arm B, grid
0.5 / 0.7 / 1.0, a tie goes to the smallest) and written to the result before anything else is
read.

    uv run python scripts/bench_phon.py run [--models bm25,fast] [--out FILE]
    uv run python scripts/bench_phon.py report FILE
    uv run python scripts/bench_phon.py timing [--pages 10000] [--terms 200000]

`run` reads the power sets (scripts/abstain_power: variants, sound_alikes, homographs) and
the bench fixture (tests/fixtures/bench) with `bench_search`'s own vault and recall, per model:
`bm25` (no embedder) and `fast` (the bge-small the product's Fast preset is, read from
KEEPFOLD_BENCH_MODELS, never downloaded). The child runs with a throwaway home. `report` prints the
tables: paired bootstrap (10,000 draws, seed 0) against A, per-language guards, Holm tests.
`timing` measures the spelling map's first build and one-page refresh on a synthetic vault of
random words (D: only)."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
ROOT = HERE.parent
POWER = HERE / "abstain_power"
ARMS = ("A", "B", "C", "D")
GRID = (0.5, 0.7, 1.0)
DRAWS, SEED = 10_000, 0
MIN_LANG = 20  # a language slice smaller than this is listed, not a guard


# ---- the power sets ----------------------------------------------------------------------------


def _items(name: str) -> list[dict]:
    return [json.loads(x) for x in (POWER / name).read_text("utf-8").splitlines() if x.strip()]


def _page(path: Path, title: str, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    head = f"---\ntitle: {json.dumps(title, ensure_ascii=False)}\n---\n"
    path.write_text(f"{head}# {title}\n\n{text}\n", encoding="utf-8", newline="\n")


@contextlib.contextmanager
def _vault(bs, pages: list[dict]):
    """A throwaway vault of `pages` ({id, title, text}) and its index."""
    from keepfold import semantic
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.vault import Vault

    with tempfile.TemporaryDirectory(prefix="keepfold-phon-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp) / "vault"
        for p in pages:
            _page(root / "notes" / f"{p['id']}.md", p["title"], p["text"])
        v = Vault(root)
        try:
            yield Index(v, Catalog.load(v))
        finally:
            semantic.release()


def _recall(bs, idx, q: str, embed, name) -> list[str]:
    from keepfold import semantic

    with bs.patched(name):
        return [
            h["id"]
            for h in semantic.recall(
                idx, q, embed, bs.LIMIT, fuse="weighted", chats=False, near=True
            )
        ]


def r_at_5(got: list[str], gold: set[str]) -> float:
    return len(set(got[:5]) & gold) / min(5, len(gold))


def _set_arm(arm: str, w_var: float) -> None:
    from keepfold.semantic import variants

    variants.ARM, variants.W_VAR = arm, w_var


def _prep(bs, idx, embed) -> None:
    if embed is not None:
        from keepfold import semantic

        semantic.vectors(idx, embed, len(embed(["x"])[0]))


def variant_rows(bs, items: list[dict], runs: list[tuple[str, float]], embed, name) -> list[dict]:
    """One row per (pair, direction, run): the top ten ids and R@5 against all pages of the pair."""
    out = []
    for it in items:
        gold = {p["id"] for p in it["pages"]}
        with _vault(bs, it["pages"]) as idx:
            _prep(bs, idx, embed)
            for arm, w in runs:
                _set_arm(arm, w)
                for d in "ab":
                    got = _recall(bs, idx, it[f"query_{d}"], embed, name)
                    out.append(
                        {
                            "id": f"{it['id']}-{d}",
                            "split": it["split"],
                            "lang": it["lang"],
                            "dir": d,
                            "arm": arm,
                            "w": w,
                            "got": got,
                            "r5": r_at_5(got, gold),
                        }
                    )
    return out


def trap_rows(bs, items: list[dict], arms: list[tuple[str, float]], embed, name) -> list[dict]:
    out = []
    for it in items:
        with _vault(bs, it["pages"]) as idx:
            _prep(bs, idx, embed)
            for arm, w in arms:
                _set_arm(arm, w)
                got = _recall(bs, idx, it["q"], embed, name)
                out.append({"id": it["id"], "arm": arm, "got": got, "hit": float(bool(got))})
    return out


def homograph_rows(bs, items: list[dict], arms, embed, name) -> list[dict]:
    out = []
    for it in items:
        gold = set(it["relevant"])
        with _vault(bs, it["pages"]) as idx:
            _prep(bs, idx, embed)
            for arm, w in arms:
                _set_arm(arm, w)
                got = _recall(bs, idx, it["q"], embed, name)
                out.append({"id": it["id"], "arm": arm, "got": got, "r5": r_at_5(got, gold)})
    return out


def fit_w_var(bs, embed, name) -> dict:
    """arm B's mean R@5 on the 40 dev pairs for each w_var of the grid; the highest wins, a tie
    goes to the smallest (the prereg's rule). Nothing else is read first."""
    dev = [it for it in _items("variants.jsonl") if it["split"] == "dev"]
    rows = variant_rows(bs, dev, [("A", 0.7), *(("B", w) for w in GRID)], embed, name)
    mean = {
        f"{r['arm']}{r['w'] if r['arm'] == 'B' else ''}": statistics.fmean(
            x["r5"] for x in rows if (x["arm"], x["w"]) == (r["arm"], r["w"])
        )
        for r in rows
    }
    best = max(GRID, key=lambda w: (round(mean[f"B{w}"], 12), -w))
    return {"mean_dev_r5": mean, "w_var": best, "n_dev_queries": len(rows) // 4}


# ---- the bench fixture ----------------------------------------------------------------------


def bench_rows(bs, key: str, w_var: float) -> dict:
    """Every arm over the questions, the held-out questions and the no-answer set of one model:
    {arm: {question id: {"got": ids, **scores}}}."""
    from keepfold import semantic

    docs = bs.load("docs.jsonl")
    sets = {
        "questions": bs.load("questions.jsonl"),
        "held": bs.load("heldout.jsonl"),
        "neg": bs.load("negatives-5dec.jsonl"),
    }
    name = bs.MODELS[key]["name"]
    out: dict = {"questions": {}, "meta": {"model": key}}
    with tempfile.TemporaryDirectory(prefix="keepfold-phon-", ignore_cleanup_errors=True) as tmp:
        idx = bs.make_vault(Path(tmp) / "vault", docs)
        embed = bs.embedder(key) if name else None
        _prep(bs, idx, embed)
        for arm in ARMS:
            _set_arm(arm, w_var)
            for split, qs in sets.items():
                rows = bs.run(idx, qs, embed, name=name)
                by = {q["id"]: q for q in qs}
                for r in rows:
                    q = by[r["id"]]
                    out["questions"].setdefault(
                        r["id"], {"lang": q["lang"], "split": split, "q": q["q"]}
                    )[arm] = {"got": r["got"], **bs.scores(r["got"], q["rel"])}
        semantic.release()
    return out


def _bench_embed(bs, key: str):
    return bs.embedder(key) if bs.MODELS[key]["name"] else None


# ---- the run (a child, with a throwaway home) -----------------------------------------------


def child_run(models: list[str], out: Path) -> None:
    import bench_search as bs

    result: dict = {"models": {}, "prereg": "22ac76cf"}
    # the prereg's fit: arm B on bm25's 40 dev pairs, before any other set is read
    fit = fit_w_var(bs, None, None)
    w = fit["w_var"]
    print(f"fit: {json.dumps(fit)}", flush=True)
    result["fit"] = fit
    out.write_text(json.dumps(result), encoding="utf-8")
    for key in models:
        embed = _bench_embed(bs, key)
        name = bs.MODELS[key]["name"]
        runs = [(a, w) for a in ARMS]
        m = {"fit": fit, "w_var": w}
        m["variants"] = variant_rows(bs, _items("variants.jsonl"), runs, embed, name)
        m["traps"] = trap_rows(bs, _items("sound_alikes.jsonl"), runs, embed, name)
        m["homographs"] = homograph_rows(bs, _items("homographs.jsonl"), runs, embed, name)
        m["bench"] = bench_rows(bs, key, w)
        result["models"][key] = m
        out.write_text(json.dumps(result), encoding="utf-8")
        print(f"[{key}] done", flush=True)


def run(a: argparse.Namespace) -> None:
    out = Path(a.out or f"D:/tmp/pt/phon/results-{datetime.now():%Y%m%d-%H%M%S}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="keepfold-phon-home-", ignore_cleanup_errors=True
    ) as home:
        env = os.environ | {
            "HOME": home,
            "USERPROFILE": home,
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "HF_HUB_OFFLINE": "1",  # a model is read from the shared folder, never fetched
            "PYTHONIOENCODING": "utf-8",
            "KEEPFOLD_BENCH_MODELS": os.environ.get(
                "KEEPFOLD_BENCH_MODELS", "D:/Dev/K-Graph/.bench/models"
            ),
        }
        p = subprocess.run(
            [sys.executable, __file__, "child", "--models", a.models, "--out", str(out)], env=env
        )
    print(f"results: {out} (exit {p.returncode})", file=sys.stderr)
    raise SystemExit(p.returncode)


# ---- statistics -----------------------------------------------------------------------------


def paired(old: dict[str, float], new: dict[str, float]) -> dict:
    """The paired bootstrap of `new - old` (10,000 draws, seed 0): mean, 95% interval, the
    one-sided p (the share of draws with a mean >= 0: small = significantly worse), counts."""
    ids = sorted(old.keys() & new.keys())
    d = [new[i] - old[i] for i in ids]
    if not d:
        return {"n": 0, "delta": 0.0, "lo": 0.0, "hi": 0.0, "p_worse": 1.0}
    rng = random.Random(SEED)
    means = sorted(statistics.fmean(rng.choices(d, k=len(d))) for _ in range(DRAWS))
    return {
        "n": len(d),
        "old": statistics.fmean(old[i] for i in ids),
        "new": statistics.fmean(new[i] for i in ids),
        "delta": statistics.fmean(d),
        "lo": means[int(0.025 * (len(means) - 1))],
        "hi": means[int(0.975 * (len(means) - 1))],
        "p_worse": sum(m >= 0 for m in means) / DRAWS,
        "wins": sum(x > 1e-9 for x in d),
        "losses": sum(x < -1e-9 for x in d),
    }


def holm(ps: dict[str, float], alpha: float = 0.05) -> dict[str, bool]:
    """Holm-Bonferroni: {slice: rejected} for the one-sided p-values `ps`."""
    order = sorted(ps, key=ps.__getitem__)
    out, stop = dict.fromkeys(ps, False), False
    for k, s in enumerate(order):
        if stop or ps[s] > alpha / (len(order) - k):
            stop = True
            continue
        out[s] = True
    return out


def _per(rows: list[dict], arm: str, field: str) -> dict[str, float]:
    return {r["id"]: r[field] for r in rows if r["arm"] == arm}


def _bench_metric(bench: dict, arm: str, metric: str, splits=("questions", "held")) -> dict:
    return {
        i: q[arm][metric]
        for i, q in bench["questions"].items()
        if q["split"] in splits and metric in q[arm]
    }


def judge(model: str, m: dict) -> dict:
    """Every kill-bar line for arms B, C, D of one model against A."""
    out: dict = {}
    held = [r for r in m["variants"] if r["split"] == "heldout"]
    dev = [r for r in m["variants"] if r["split"] == "dev"]
    langs = {}
    scored = _bench_metric(m["bench"], "A", "nDCG@10")
    for i, q in m["bench"]["questions"].items():
        if i in scored:
            langs.setdefault(q["lang"], []).append(i)
    big = {k: v for k, v in langs.items() if len(v) >= MIN_LANG}
    for arm in ARMS[1:]:
        v = paired(_per(held, "A", "r5"), _per(held, arm, "r5"))
        vd = paired(_per(dev, "A", "r5"), _per(dev, arm, "r5"))
        pooled = paired(
            _bench_metric(m["bench"], "A", "nDCG@10"), _bench_metric(m["bench"], arm, "nDCG@10")
        )
        per = {
            k: paired(
                {i: _bench_metric(m["bench"], "A", "nDCG@10")[i] for i in ids},
                {i: _bench_metric(m["bench"], arm, "nDCG@10")[i] for i in ids},
            )
            for k, ids in sorted(big.items())
        }
        rejected = holm({k: r["p_worse"] for k, r in per.items()})
        trap = paired(_per(m["traps"], "A", "hit"), _per(m["traps"], arm, "hit"))
        neg_a = _bench_metric(m["bench"], "A", "Empty", ("neg",))
        neg_x = _bench_metric(m["bench"], arm, "Empty", ("neg",))
        empty = (statistics.fmean(neg_a.values()), statistics.fmean(neg_x.values()))
        hom = (
            statistics.fmean(_per(m["homographs"], "A", "r5").values()),
            statistics.fmean(_per(m["homographs"], arm, "r5").values()),
        )
        by_dir = {
            d: paired(
                {r["id"]: r["r5"] for r in held if r["arm"] == "A" and r["dir"] == d},
                {r["id"]: r["r5"] for r in held if r["arm"] == arm and r["dir"] == d},
            )
            for d in "ab"
        }
        ok = {
            "variant R@5 LB >= +0.15": v["lo"] >= 0.15,
            "pooled nDCG LB >= -0.005": pooled["lo"] >= -0.005,
            "per-language point guard": all(r["delta"] >= -0.005 for r in per.values()),
            "Holm: no language worse": not any(rejected.values()),
            "trap false-hit UB <= 0.02": trap["hi"] <= 0.02,
            "no-answer Empty not down": empty[1] >= empty[0] - 1e-12,
        }
        out[arm] = {
            "variant_heldout": v,
            "variant_dev": vd,
            "variant_by_direction": by_dir,
            "pooled": pooled,
            "per_language": per,
            "holm_rejected": rejected,
            "trap": trap,
            "empty": empty,
            "homograph": hom,
            "bar": ok,
            "clears": all(ok.values()),
        }
    return out


# ---- the report -----------------------------------------------------------------------------


def _ci(r: dict) -> str:
    return f"{r['delta']:+.3f} [{r['lo']:+.3f}, {r['hi']:+.3f}]"


def report(path: Path) -> str:
    res = json.loads(path.read_text("utf-8"))
    lines = [f"Source: `{path.name}` (pre-registration {res['prereg']})", ""]
    for model, m in res["models"].items():
        j = judge(model, m)
        lines += [
            f"### {model}",
            "",
            f"Fit on the 40 dev pairs: mean arm-B R@5 {json.dumps(m['fit']['mean_dev_r5'])}; "
            f"w_var = {m['w_var']}.",
            "",
            "| Arm | Held-out variant R@5 gain | a-queries | b-queries | Trap false-hit change | "
            "Pooled bench nDCG@10 | No-answer Empty (A -> arm) | "
            "Homograph R@5 (A -> arm) | Clears |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        held = [r for r in m["variants"] if r["split"] == "heldout"]
        base = statistics.fmean(r["r5"] for r in held if r["arm"] == "A")
        for arm, r in j.items():
            failed = ", ".join(k for k, v in r["bar"].items() if not v)
            lines.append(
                f"| {arm} | {_ci(r['variant_heldout'])} | {_ci(r['variant_by_direction']['a'])} | "
                f"{_ci(r['variant_by_direction']['b'])} | {_ci(r['trap'])} | {_ci(r['pooled'])} | "
                f"{r['empty'][0]:.3f} -> {r['empty'][1]:.3f} | "
                f"{r['homograph'][0]:.3f} -> {r['homograph'][1]:.3f} | "
                f"{'yes' if r['clears'] else 'NO: ' + failed} |"
            )
        lines += ["", f"Arm A held-out variant R@5 mean: {base:.3f}.", ""]
        lines += ["Per-language pooled nDCG@10 change (20+ questions), arm B / C / D:", ""]
        lines += ["| Language | n | B | C | D |", "|---|---|---|---|---|"]
        for k in j["B"]["per_language"]:
            cells = " | ".join(_ci(j[a]["per_language"][k]) for a in ("B", "C", "D"))
            lines.append(f"| {k} | {j['B']['per_language'][k]['n']} | {cells} |")
        lines += [""]
    return "\n".join(lines)


def changed(path: Path) -> str:
    """The bench questions whose top ten differs between A and each other arm, per model."""
    res = json.loads(path.read_text("utf-8"))
    out = []
    for model, m in res["models"].items():
        for arm in ARMS[1:]:
            ids = [
                (i, q["q"])
                for i, q in m["bench"]["questions"].items()
                if q[arm]["got"] != q["A"]["got"]
            ]
            out.append(f"{model} arm {arm}: {len(ids)} questions changed")
            out += [f"  {i}: {q}" for i, q in ids]
    return "\n".join(out)


# ---- timing of the spelling map -------------------------------------------------------------


def timing(a: argparse.Namespace) -> None:
    """The first build and a one-page refresh of the spelling map on a synthetic vault of random
    words (`--pages` pages, `--terms` distinct terms, Zipf), the prereg's 2 s and 50 ms lines."""
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.semantic import variants
    from keepfold.vault import Vault

    rng = random.Random(7)
    letters, vowels = "bcdfghjklmnprstvz", "aeiou"
    words = []
    for _ in range(a.terms):
        n = rng.randint(2, 4)
        words.append(
            "".join(rng.choice(letters) + rng.choice(vowels) for _ in range(n))
            + rng.choice(letters)
        )
    words = sorted(set(words))
    weights = [1 / (r + 1) ** 1.05 for r in range(len(words))]
    root = Path(a.root)
    (root / "notes").mkdir(parents=True, exist_ok=True)
    t = time.perf_counter()
    for n in range(a.pages):
        body = " ".join(rng.choices(words, weights, k=150))
        (root / "notes" / f"p{n:06d}.md").write_text(
            f'---\ntitle: "Page {n}"\n---\n# Page {n}\n\n{body}\n', encoding="utf-8", newline="\n"
        )
    print(f"wrote {a.pages} pages, {len(words)} word types, {time.perf_counter() - t:.1f}s")
    v = Vault(root)
    t = time.perf_counter()
    idx = Index(v, Catalog.load(v))
    idx.fts_any('"zzzz"')
    print(f"index built in {time.perf_counter() - t:.1f}s")
    variants.ARM = "B"
    sm = variants.surface_map(idx)
    t = time.perf_counter()
    sm.refresh()
    first = (time.perf_counter() - t) * 1000
    print(
        f"first build {first:.0f} ms; terms {sm.stats['terms']}, skeletons {sm.stats['skeletons']}"
    )
    ups = []
    for k in range(5):
        (root / "notes" / f"new{k}.md").write_text(
            f'---\ntitle: "New {k}"\n---\n# New {k}\n\nzebrafish{"x" * k} tank\n',
            encoding="utf-8",
            newline="\n",
        )
        idx.refresh()
        t = time.perf_counter()
        sm.refresh()
        ups.append((time.perf_counter() - t) * 1000)
    print(f"one-page refresh ms: {[round(x) for x in ups]}; median {statistics.median(ups):.0f}")
    print(
        json.dumps(
            {"first_ms": first, "refresh_ms": ups, "pages": a.pages, "terms": sm.stats["terms"]}
        )
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--models", default="bm25,bge-small")
    r.add_argument("--out")
    c = sub.add_parser("child")
    c.add_argument("--models", required=True)
    c.add_argument("--out", required=True)
    p = sub.add_parser("report")
    p.add_argument("file")
    ch = sub.add_parser("changed")
    ch.add_argument("file")
    t = sub.add_parser("timing")
    t.add_argument("--pages", type=int, default=10_000)
    t.add_argument("--terms", type=int, default=200_000)
    t.add_argument("--root", default="D:/tmp/pt/phon/timing-vault")
    a = ap.parse_args()
    if a.cmd == "run":
        run(a)
    elif a.cmd == "child":
        child_run(a.models.split(","), Path(a.out))
    elif a.cmd == "report":
        sys.stdout.reconfigure(encoding="utf-8")
        print(report(Path(a.file)))
    elif a.cmd == "changed":
        sys.stdout.reconfigure(encoding="utf-8")
        print(changed(Path(a.file)))
    else:
        timing(a)


if __name__ == "__main__":
    main()
