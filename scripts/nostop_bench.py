"""E-NOSTOP' bench: arms A / B / C of the shared-script stopword lists, per picker slice.

    uv run python scripts/nostop_bench.py run --out FILE [--models bm25,bge-small] [--base]
    uv run python scripts/nostop_bench.py report BASE.json NEW.json

`run` builds the bench vault once per model and runs every question under each arm and picker,
patching `query_words.picked_languages` and `SHARED_ARM` in this process only (no config is read or
written). `--base` runs main's code (put its `src/` first on PYTHONPATH) once, unpatched.
`report` pairs the arms per question (nDCG@10, 10,000 bootstrap draws, seed 0), applies the
pre-registered kill bar (docs/benchmarks/prereg/E-NOSTOP.md) and checks the name traps. The model
is read from `.bench/models` (or KEEPFOLD_BENCH_ROOT) offline; nothing is downloaded.
"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bench_compare as bc  # noqa: E402
import bench_search as bs  # noqa: E402

if root := os.environ.get("KEEPFOLD_BENCH_ROOT"):  # a worktree reads the main checkout's .bench
    bs.BENCH = Path(root)
SLICES = {"hi": "hi", "mr": "mr", "ne": "ne", "bn": "bn", "as": "as"}  # lang -> its picker
TARGET = frozenset(SLICES)
PICKERS = [*SLICES.values(), "en"]
BAND = -0.005  # the non-inferiority margin of the kill bar


def _arms(base: bool):
    if base:
        return [("main", None, None)]
    return [("A", "A", None), ("B-none", "B", None)] + [
        (f"{arm}-{p}", arm, p) for arm in "BC" for p in PICKERS
    ]


def run(models: list[str], out: Path, base: bool) -> None:
    from keepfold import semantic
    from keepfold.semantic import query_words as qw

    docs = bs.load("docs.jsonl")
    sets = {n: bs.load(f) for n, f in (("dev", "questions.jsonl"), ("held", "heldout.jsonl"))}
    sets["neg"] = bs.load("negatives-5dec.jsonl")
    allq = sets["dev"] + sets["held"]
    result = {"lang": {q["id"]: q["lang"] for q in allq + sets["neg"]}, "models": {}}
    for key in models:
        name = bs.MODELS[key]["name"]
        with tempfile.TemporaryDirectory(
            prefix="keepfold-nostop-", ignore_cleanup_errors=True
        ) as t:
            idx = bs.make_vault(Path(t) / "vault", docs)
            embed = bs.embedder(key) if name else None
            if embed:
                semantic.vectors(idx, embed, len(embed(["x"])[0]))
            rows = {}
            for label, arm, picker in _arms(base):
                if arm:
                    qw.SHARED_ARM = arm
                    langs = frozenset([picker]) if picker else None
                    qw.picked_languages = lambda langs=langs: langs
                got = bs.run(idx, allq + sets["neg"], embed, name=name)
                rows[label] = {r["id"]: r["got"] for r in got}
                print(key, label, len(got), file=sys.stderr, flush=True)
            semantic.release()
        result["models"][key] = rows
    result["traps"] = _traps()
    out.write_text(json.dumps(result), encoding="utf-8")


def _traps() -> dict[str, bool]:
    """{trap id: its name word stays in the query's words} under the code that is loaded."""
    from keepfold.semantic import query_words as qw

    if hasattr(qw, "picked_languages"):
        qw.picked_languages = lambda: None
    path = HERE / "abstain_power" / "name_traps.jsonl"
    out = {}
    for line in path.read_text("utf-8").splitlines():
        d = json.loads(line)
        out[d["id"]] = d["word"].lower() in qw._words(d["q"])
    return out


# ---- the report ---------------------------------------------------------------------------


def _scores(rows: dict[str, list[str]], ids, rel) -> dict[str, float]:
    return {i: bs.scores(rows[i], rel[i])["nDCG@10"] for i in ids if rel[i]}


def _pool(groups: list[tuple], rel, seed: int) -> dict:
    """Paired comparison over several (old rows, new rows, ids) groups pooled as one list."""
    o, n = {}, {}
    for k, (ro, rn, ids) in enumerate(groups):
        o |= {(k, i): s for i, s in _scores(ro, ids, rel).items()}
        n |= {(k, i): s for i, s in _scores(rn, ids, rel).items()}
    return bc.compare(o, n, 10_000, seed)


def _p_below(old: dict, new: dict, ids, rel) -> float:
    """One-sided bootstrap p that the paired gain is <= BAND (the share of draws at or below it)."""
    import random
    import statistics

    o, n = _scores(old, ids, rel), _scores(new, ids, rel)
    d = [n[i] - o[i] for i in sorted(o.keys() & n.keys())]
    if not d:
        return 1.0
    rng = random.Random(0)
    return sum(statistics.fmean(rng.choices(d, k=len(d))) <= BAND for _ in range(10_000)) / 10_000


def _holm(ps: dict[str, float]) -> dict[str, bool]:
    ok, alive = {}, True
    for i, (k, p) in enumerate(sorted(ps.items(), key=lambda kv: kv[1])):
        alive = alive and p < 0.05 / (len(ps) - i)
        ok[k] = alive
    return ok


def _row(tag: str, c: dict) -> str:
    return (
        f"| {tag} | {c['old']:.3f} | {c['new']:.3f} | {c['delta']:+.4f} | "
        f"[{c['lo']:+.4f}, {c['hi']:+.4f}] | {c['wins']}/{c['losses']}/{c['ties']} | {c['n']} |"
    )


def _arm_block(arm: str, rows: dict, ids: list[str], lang: dict, rel: dict) -> bool:
    """Print one arm's slice rows and its kill-bar line; whether it passes."""
    ps, firsts = {}, {}
    for code, picker in SLICES.items():
        new = rows[f"{arm}-{picker}"]
        sl = [i for i in ids if lang[i] == code]
        firsts[code] = _pool([(rows["A"], new, sl)], rel, 0)
        ps[code] = _p_below(rows["A"], new, sl, rel)
        print(_row(f"{arm} {code} slice (picker {picker})", firsts[code]))
    other = [i for i in ids if lang[i] not in TARGET]
    pooled = _pool([(rows["A"], rows[f"{arm}-{p}"], other) for p in PICKERS], rel, 0)
    print(_row(f"{arm} pooled non-target (6 pickers)", pooled))
    holm = _holm(ps)
    hindi = firsts["hi"]["delta"] >= 0 and firsts["hi"]["lo"] > BAND
    per_lang = all(firsts[c]["delta"] >= BAND and holm[c] for c in ("mr", "ne", "bn", "as"))
    passed = hindi and per_lang and pooled["lo"] >= BAND
    print(
        f"\n{arm}: hindi {hindi}, per-language (point guard + Holm) {per_lang}, holm {holm}, "
        f"pooled {pooled['lo'] >= BAND} -> {'PASS' if passed else 'FAIL'}\n"
    )
    return passed


def _model_block(model: str, base: dict, new: dict, rel: dict, lang: dict) -> None:
    ids = list(rel)
    rows, main = new["models"][model], base["models"][model]["main"]
    head = "| Pair | old | new | gain | 95% interval | w/l/t | n |\n" + "|---" * 7 + "|"
    print(f"\n### {model}\n\n{head}")
    for tag, keep in (
        ("all questions", ids),
        ("non-si pooled", [i for i in ids if lang[i] != "si"]),
        ("si slice", [i for i in ids if lang[i] == "si"]),
    ):
        print(_row(f"Sinhala gate, {tag} (main -> A)", _pool([(main, rows["A"], keep)], rel, 0)))
    same = all(rows["B-none"][i] == rows["A"][i] for i in rows["A"])
    print(f"\nB with no picker answer equals A on every question: {same}\n\n{head}")
    for arm in "BC":
        _arm_block(arm, rows, ids, lang, rel)
    mr_ne = [i for i in ids if lang[i] in ("mr", "ne")]  # informational: left out of the picker
    for arm in "BC":
        row = _pool([(rows["A"], rows[f"{arm}-hi"], mr_ne)], rel, 0)
        print(_row(f"info {arm}: mr+ne questions under the Hindi picker", row))
    changed = sum(
        rows[f"B-{p}"][i] != rows["A"][i]
        for p in PICKERS
        for i in rows["A"]
        if i.startswith("neg-")
    )
    print(f"\nno-answer questions whose hit list changed under B (6 pickers): {changed}")


def report(base_p: Path, new_p: Path) -> None:
    """Print the paired tables, the kill-bar lines and the name-trap result."""
    base = json.loads(base_p.read_text("utf-8"))
    new = json.loads(new_p.read_text("utf-8"))
    rel = {q["id"]: q["rel"] for f in ("questions.jsonl", "heldout.jsonl") for q in bs.load(f)}
    for model in new["models"]:
        _model_block(model, base, new, rel, new["lang"])
    tb, tn = base["traps"], new["traps"]
    print("\n### name traps (30)\n")
    print("main keeps the name:", sum(tb.values()), "| new keeps the name:", sum(tn.values()))
    print("fixed:", sorted(i for i in tn if tn[i] and not tb[i]))
    print("lost:", sorted(i for i in tn if tb[i] and not tn[i]))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--models", default="bm25,bge-small")
    r.add_argument("--base", action="store_true")
    p = sub.add_parser("report")
    p.add_argument("base", type=Path)
    p.add_argument("new", type=Path)
    a = ap.parse_args()
    if a.cmd == "run":
        run(a.models.split(","), a.out, a.base)
    else:
        report(a.base, a.new)


if __name__ == "__main__":
    main()
