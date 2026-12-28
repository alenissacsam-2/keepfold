"""E2.12 E-PAN: a pan-phonemic arm against the shipped sound rules (prereg/E-PAN.md).

Arm A is `semantic.recall` as shipped (keyword arm with its phonetic arm, plus the Fast embedder
when asked). Arm B fuses a shared phoneme-key arm onto A's ranking by reciprocal rank: every word
of a page and of the query gets one key, and a page shares a key of length >= k_min with the query.
The threshold (k_min) and the weight (w) are fit on the even ids only; the odd ids and the 20
traps are read once. Made-up data only: tests/fixtures/pan/.

Run from the repo root: uv run python scripts/bench_pan.py [--out PATH] [--models bm25,bge-small]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import random
import re
import tempfile
from pathlib import Path

from keepfold import translit

ROOT = Path(__file__).resolve().parents[1]
# the shipped search, its fixture vault and embedders (scripts/bench_search.py)
_SPEC = importlib.util.spec_from_file_location("bench_search", ROOT / "scripts" / "bench_search.py")
bs = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bs)

FIX = ROOT / "tests" / "fixtures" / "pan"
TOP = 5  # recall@5 and the trap's top 5
POOL = 40  # arm A's ranked list the fusion reads
GRID = [(k, w) for k in (3, 4, 5) for w in (0.5, 1.0)]  # (k_min, w)
BOOT, SEED = 10_000, 0
SPLIT = re.compile(r"[\s.,;:!?।\-()\[\]\"'/]+")


def load(name: str) -> list[dict]:
    return [json.loads(x) for x in (FIX / name).read_text("utf-8").splitlines() if x.strip()]


def reduce_key(s: str) -> str:
    """One shared phoneme key: aspirates merge with plain stops, short and long vowels and
    doubled letters merge, e/o/y and i/u merge, v and w merge, z and j merge."""
    s = re.sub(r"(?<=[bcdfgjklmnpqrstvwxyz])h", "", s)
    s = s.translate(str.maketrans({"e": "i", "o": "u", "y": "i", "v": "w", "z": "j"}))
    return re.sub(r"(.)\1", r"\1", s)


def keys(text: str) -> set[str]:
    """The phoneme keys of every word in `text`, whatever its script."""
    out = set()
    for w in SPLIT.split(text):
        if w:
            k = reduce_key(translit.skeleton(w))
            if re.fullmatch(r"[a-z]+", k):
                out.add(k)
    return out


def fused(a_ids: list[str], qkeys: set[str], dockeys: dict, kmin: int, w: float) -> list[str]:
    """Arm A's order, with the pan hits (most shared keys first) added by reciprocal rank."""
    qk = {k for k in qkeys if len(k) >= kmin}
    counts = {d: len(qk & dk) for d, dk in dockeys.items()}
    pan = sorted((d for d, c in counts.items() if c), key=lambda d: (-counts[d], d))
    arank = {d: i for i, d in enumerate(a_ids, 1)}
    prank = {d: i for i, d in enumerate(pan, 1)}

    def score(d: str) -> float:
        s = 1 / (60 + arank[d]) if d in arank else 0.0
        return s + (w / (60 + prank[d]) if d in prank else 0.0)

    return sorted(set(arank) | set(prank), key=lambda d: (-score(d), arank.get(d, 10**6), d))


def r5(got: list[str], rel: dict) -> int:
    return int(any(g in rel for g in got[:TOP]))


def fm(got: list[str], decoy: str) -> int:
    return int(decoy in got[:TOP])


def boot_ci(diffs: list[float]) -> tuple[float, float, float]:
    """Point mean and the 95% percentile bounds of a paired bootstrap (10,000 draws, seed 0)."""
    rng = random.Random(SEED)
    n = len(diffs)
    means = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(BOOT))
    return sum(diffs) / n, means[int(0.025 * BOOT)], means[int(0.975 * BOOT) - 1]


def is_even(item_id: str) -> bool:
    return int(item_id.split("-")[1]) % 2 == 0


def base_rank(idx, q: str, embed, name) -> list[str]:
    with bs.patched(name):
        return [
            h["id"] for h in bs.semantic.recall(idx, q, embed, POOL, fuse="weighted", near=True)
        ]


def base_lists(key: str, docs, queries, traps) -> tuple[dict, dict]:
    """Arm A's ranked ids for every query and every trap, from the shipped search."""
    name = bs.MODELS[key]["name"]
    with tempfile.TemporaryDirectory(prefix="keepfold-pan-", ignore_cleanup_errors=True) as tmp:
        idx = bs.make_vault(Path(tmp) / "vault", docs)
        embed = None
        if name:
            embed = bs.embedder(key)
            bs.semantic.vectors(idx, embed, len(embed(["x"])[0]))
        base_rank(idx, "warm up", embed, name)
        A = {q["id"]: base_rank(idx, q["q"], embed, name) for q in queries}
        TA = {t["id"]: base_rank(idx, t["q"], embed, name) for t in traps}
    return A, TA


def fit_cell(A, TA, queries, traps, dockeys) -> tuple[dict, tuple[int, float], bool]:
    """Every grid cell's even-id gain and even-trap change, and the cell the fit picks."""
    ev = [q for q in queries if is_even(q["id"])]
    tev = [t for t in traps if is_even(t["id"])]
    fit = {}
    for k, w in GRID:
        gain = sum(
            r5(fused(A[q["id"]], keys(q["q"]), dockeys, k, w), q["rel"]) - r5(A[q["id"]], q["rel"])
            for q in ev
        ) / len(ev)
        tdiff = sum(
            fm(fused(TA[t["id"]], keys(t["q"]), dockeys, k, w), t["decoy"])
            - fm(TA[t["id"]], t["decoy"])
            for t in tev
        )
        fit[(k, w)] = {"even_gain": gain, "even_trap_diff": tdiff}
    feasible = [c for c in GRID if fit[c]["even_trap_diff"] <= 2]
    if feasible:
        pick = min(feasible, key=lambda c: (-fit[c]["even_gain"], c[1], -c[0]))
    else:  # no cell keeps the even traps within 2: take the fewest false matches
        pick = min(GRID, key=lambda c: (fit[c]["even_trap_diff"], -fit[c]["even_gain"]))
    return fit, pick, bool(feasible)


def read_once(key: str, lists: tuple, data: tuple, fitres: tuple) -> dict:
    """The odd ids and all 20 traps, read once at the chosen cell."""
    (A, TA), (queries, traps, dockeys), (fit, pick, feasible) = lists, data, fitres
    k, w = pick
    od = [q for q in queries if not is_even(q["id"])]
    diffs, a_odd, b_odd = [], [], []
    for q in od:
        ra = r5(A[q["id"]], q["rel"])
        rb = r5(fused(A[q["id"]], keys(q["q"]), dockeys, k, w), q["rel"])
        diffs.append(rb - ra)
        a_odd.append(ra)
        b_odd.append(rb)
    mean, lb, ub = boot_ci(diffs)
    a_fm = sum(fm(TA[t["id"]], t["decoy"]) for t in traps)
    b_fm = sum(fm(fused(TA[t["id"]], keys(t["q"]), dockeys, k, w), t["decoy"]) for t in traps)
    return {
        "model": key,
        "fit_grid": {f"k{kk}_w{ww}": v for (kk, ww), v in fit.items()},
        "chosen": {"k_min": k, "w": w, "feasible": feasible},
        "odd_n": len(od),
        "odd_recall5_A": sum(a_odd) / len(od),
        "odd_recall5_B": sum(b_odd) / len(od),
        "odd_gain": mean,
        "odd_gain_lb": lb,
        "odd_gain_ub": ub,
        "traps_n": len(traps),
        "traps_fm_A": a_fm,
        "traps_fm_B": b_fm,
        "traps_fm_diff": b_fm - a_fm,
        "gain_pass": lb > 0,
        "traps_pass": b_fm - a_fm <= 2,
    }


def descriptive(A, queries, dockeys, pick) -> dict:
    """All 100 queries, for context only (not the verdict)."""
    k, w = pick
    cat: dict = {}
    for q in queries:
        b = r5(fused(A[q["id"]], keys(q["q"]), dockeys, k, w), q["rel"])
        c = cat.setdefault(q["cat"], [0, 0, 0])
        c[0] += 1
        c[1] += r5(A[q["id"]], q["rel"])
        c[2] += b
    n = len(queries)
    return {
        "all100_recall5_A": sum(v[1] for v in cat.values()) / n,
        "all100_recall5_B": sum(v[2] for v in cat.values()) / n,
        "by_cat_all100": {c: {"n": v[0], "A": v[1], "B": v[2]} for c, v in sorted(cat.items())},
    }


def run_model(key: str, docs, queries, traps, dockeys) -> dict:
    A, TA = base_lists(key, docs, queries, traps)
    fit, pick, feasible = fit_cell(A, TA, queries, traps, dockeys)
    out = read_once(key, (A, TA), (queries, traps, dockeys), (fit, pick, feasible))
    out.update(descriptive(A, queries, dockeys, pick))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "e212-results.json"))
    ap.add_argument("--models", default="bm25,bge-small")
    a = ap.parse_args()
    docs, queries, traps = load("docs.jsonl"), load("queries.jsonl"), load("traps.jsonl")
    dockeys = {d["id"]: keys(d["title"] + " " + d["text"]) for d in docs}
    out = []
    for key in a.models.split(","):
        r = run_model(key, docs, queries, traps, dockeys)
        out.append(r)
        ok = "PASS" if r["gain_pass"] and r["traps_pass"] else "FAIL"
        print(
            f"{key}: k_min={r['chosen']['k_min']} w={r['chosen']['w']} "
            f"feasible={r['chosen']['feasible']}\n"
            f"  odd R@5 A={r['odd_recall5_A']:.3f} B={r['odd_recall5_B']:.3f}\n"
            f"  gain={r['odd_gain']:+.3f} 95% [{r['odd_gain_lb']:+.3f}, "
            f"{r['odd_gain_ub']:+.3f}] gain_pass={r['gain_pass']}\n"
            f"  traps (20) false matches A={r['traps_fm_A']} B={r['traps_fm_B']} "
            f"diff={r['traps_fm_diff']:+d} traps_pass={r['traps_pass']}\n"
            f"  all-100 R@5 A={r['all100_recall5_A']:.3f} B={r['all100_recall5_B']:.3f}\n"
            f"  verdict {ok}",
            flush=True,
        )
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, indent=1, ensure_ascii=False), "utf-8")


if __name__ == "__main__":
    main()
