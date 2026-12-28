"""L27 timing: the first semantic recall after a 2,000-page import, with and without an idle drain
of the embedding backlog (X7.21; TRIAGE-R4 line 245; docs/benchmarks/prereg/L27.md).

    uv run python scripts/bench_l27_drain.py build --tmp T --pages 2000
    uv run python scripts/bench_l27_drain.py run --tmp T --trials 20 --out F.json [--note TEXT]

`build` writes a synthetic notes folder (40 topics, one page each), imports the first half, then
the second half (the mid-import pages), and keeps that vault as the pristine copy. `run` makes a
fresh copy per trial and runs it in a child process (a cold process per trial). Arm `none`: the
first `keepfold_recall` on a paraphrase of a second-half page, backlog left as it is. Arm `drain`:
`semantic.vectors` embeds the whole backlog first (the idle drain, untimed), then the same first
recall. The bar is on the p95 difference: drop when the drain arm's first call is more than 50 ms
slower at p95, or the drain ever runs on battery (see the battery test in
tests/test_import_prompts.py).

The model is bge-small from an existing folder (KEEPFOLD_BENCH_MODELS, default .bench/models); no
download. Synthetic text only. Relative numbers on a shared box are not decisive: say so in any
report made at Idle.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

MODELS = Path(os.environ.get("KEEPFOLD_BENCH_MODELS", HERE.parent / ".bench" / "models"))
BAR_MS = 50.0
DIM = 384  # bge-small
# (title, paraphrase): the paraphrase shares no content word with the page, so only meaning finds it
TOPICS = [
    ("photosynthesis", "how plants turn sunlight into sugar"),
    ("plate tectonics", "why continents drift over the mantle"),
    ("compound interest", "how savings grow when the interest itself earns interest"),
    ("the French Revolution", "the upheaval that ended the Bourbon monarchy in Paris"),
    ("binary search", "finding a value fast by halving a sorted list"),
    ("supply and demand", "why prices rise when buyers outnumber sellers"),
    ("the water cycle", "how rain returns to the sea through rivers"),
    ("cell division", "how one cell splits into two identical copies"),
    ("Newton's laws", "why a moving object keeps moving unless something pushes it"),
    ("the Krebs cycle", "how the body burns fuel to make usable energy"),
    ("linear regression", "fitting a straight line through scattered measurements"),
    ("the Silk Road", "ancient trade routes linking China with the Mediterranean"),
    ("vaccines", "training the immune system before a real infection"),
    ("recursion", "a function that solves a problem by calling itself on smaller inputs"),
    ("the Renaissance", "the rebirth of classical learning in fifteenth-century Italy"),
    ("ocean tides", "why the sea rises and falls twice a day under the moon"),
    ("hash tables", "constant-time lookup by mapping keys to buckets"),
    ("the greenhouse effect", "gases that trap heat near the surface of the planet"),
    ("market failure", "when a free market still wastes resources or harms bystanders"),
    ("Mendel's peas", "how traits pass from parents to offspring in fixed ratios"),
    ("the Ottoman Empire", "a Turkish state that ruled Anatolia, the Balkans and Arabia"),
    ("graph traversal", "visiting every node of a network without going in circles"),
    ("insulin", "the hormone that lets cells take sugar out of the blood"),
    ("probability", "the chance of an event out of all the equally likely outcomes"),
    ("the Cold War", "the rivalry between two superpowers that never fought directly"),
    ("sorting algorithms", "putting a jumbled list into order with the fewest comparisons"),
    ("volcanoes", "molten rock that breaks out through a crack in the crust"),
    ("the immune response", "white cells that hunt invaders the body has never met"),
    ("opportunity cost", "what you give up by choosing one option over another"),
    ("the Magna Carta", "a charter that limited the power of an English king"),
    ("neural networks", "layers of simple units that learn patterns from examples"),
    ("erosion", "wind and water wearing rock down over long spans of time"),
    ("the Pythagorean theorem", "the square on the longest side of a right triangle"),
    ("inflation", "a general rise in prices that shrinks the value of money"),
    ("enzymes", "proteins that speed up chemical reactions inside living things"),
    ("the Industrial Revolution", "factories and steam replacing hand work in Britain"),
    ("public key cryptography", "sharing a lock anyone can close but only you can open"),
    ("the carbon cycle", "how carbon moves between air, living things and rock"),
    ("game theory", "choosing a move when the best outcome depends on the others' choices"),
    ("memory consolidation", "how the brain moves a day's experiences into lasting storage"),
    ("the Roman road network", "straight paved routes that carried armies across the empire"),
    (
        "derivatives in calculus",
        "the instantaneous rate at which one quantity changes with another",
    ),
]
TITLES = len(TOPICS)


def _page(i: int) -> str:
    title, para = TOPICS[i % TITLES]
    n = i // TITLES
    return (
        f"# {title} (note {i:05d})\n\n"
        f"Study notes, round {n}. {title[0].upper() + title[1:]} comes up again and again in "
        f"my reading. In short: {para}. Example {n} of this idea, written in my own words.\n"
    )


def _target(pages: int) -> int:
    """A second-half page: imported after the first half, so the backlog is still there."""
    return pages // 2 + 7


def _home_and_models(home: Path) -> None:
    import bench_elat

    bench_elat._home(home)
    from keepfold.semantic import presets

    presets.models_dir = lambda: MODELS  # the folder that holds the model; never a download
    # the local bge-small copy's tokenizer_config.json is not the pinned size (the other pinned
    # files match): timing does not depend on it, so the pin check is skipped here, and only here
    presets.changed = lambda preset: []


def build(tmp: Path, pages: int) -> None:

    from keepfold import importers
    from keepfold.vault import Vault

    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    home, vault = tmp / "pristine" / "home", tmp / "pristine" / "vault"
    _home_and_models(home)
    shutil.copytree(HERE.parent / "tests" / "fixtures" / "vault_mini", vault)
    v = Vault(vault)
    half = pages // 2
    for lo, hi, name in ((0, half, "first"), (half, pages, "second")):
        folder = tmp / "notes" / name
        folder.mkdir(parents=True)
        for i in range(lo, hi):
            (folder / f"note-{i:05d}.md").write_text(_page(i), encoding="utf-8")
        t = time.perf_counter()
        r = importers.import_notes(v, folder)
        print(f"imported {name} half: {r['new']} new in {time.perf_counter() - t:.1f} s")


def trial(vault: Path, home: Path, arm: str, target: int) -> dict:
    """One cold process: optional idle drain, then the first recall on the paraphrase."""
    import numpy as np  # noqa: F401  (loaded before the timed call)

    _home_and_models(home)
    import bench_elat

    from keepfold import semantic
    from keepfold.semantic import embedder

    core = bench_elat._core(vault)
    embed = embedder.load_embedder()  # the model load is not in the timed call
    if embed is None:
        raise SystemExit("no bge-small under KEEPFOLD_BENCH_MODELS: nothing to measure")
    semantic._embedder = embed
    drain_s = None
    if arm == "drain":
        t = time.perf_counter()
        semantic.vectors(core.index, embed, DIM)
        drain_s = time.perf_counter() - t
    _, para = TOPICS[target % TITLES]
    query = f"what do I know about {para}?"
    t = time.perf_counter()
    res = core.keepfold_recall(query, limit=8)
    first_ms = (time.perf_counter() - t) * 1000
    # found by meaning: a top-8 page of the same topic (each topic has ~50 near-copies)
    nums = [int(m) for m in re.findall(r"note-(\d{5})", json.dumps(res))]
    hits = [k + 1 for k, n in enumerate(nums) if n % TITLES == target % TITLES]
    rank = hits[0] if hits else None
    return {"arm": arm, "first_ms": first_ms, "drain_s": drain_s, "rank": rank}


def p95(xs: list[float]) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, round(0.95 * (len(s) - 1))))]


def run(tmp: Path, trials: int, out: Path, note: str) -> None:
    target = _target(int(json.loads((tmp / "pages.json").read_text())["pages"]))
    rows = []
    for k in range(trials):
        for arm in ("none", "drain"):
            w = tmp / "trial"
            if w.exists():
                shutil.rmtree(w)
            shutil.copytree(tmp / "pristine", w)
            cmd = [
                sys.executable,
                __file__,
                "child",
                "--vault",
                str(w / "vault"),
                "--home",
                str(w / "home"),
                "--arm",
                arm,
                "--target",
                str(target),
            ]
            r = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if r.returncode != 0:
                raise SystemExit(f"child failed rc={r.returncode}: {r.stderr[-800:]}")
            row = json.loads(r.stdout.strip().splitlines()[-1])
            row["trial"] = k
            rows.append(row)
            print(f"trial {k} {arm}: first {row['first_ms']:.1f} ms rank {row['rank']}", flush=True)
            shutil.rmtree(w, ignore_errors=True)
    none = [r["first_ms"] for r in rows if r["arm"] == "none"]
    drain = [r["first_ms"] for r in rows if r["arm"] == "drain"]
    diff = p95(drain) - p95(none)
    summary = {
        "note": note,
        "trials": trials,
        "bar_ms": BAR_MS,
        "p95_none_ms": p95(none),
        "p95_drain_ms": p95(drain),
        "p95_diff_ms": diff,
        "median_diff_ms": statistics.median(drain) - statistics.median(none),
        "hit_none": sum(r["rank"] is not None for r in rows if r["arm"] == "none"),
        "hit_drain": sum(r["rank"] is not None for r in rows if r["arm"] == "drain"),
        "drain_s_median": statistics.median(r["drain_s"] for r in rows if r["arm"] == "drain"),
        "verdict": "PASS" if diff <= BAR_MS else "FAIL",
        "rows": rows,
    }
    out.write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--tmp", type=Path, required=True)
    b.add_argument("--pages", type=int, default=2000)
    r = sub.add_parser("run")
    r.add_argument("--tmp", type=Path, required=True)
    r.add_argument("--trials", type=int, default=20)
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--note", default="")
    c = sub.add_parser("child")
    c.add_argument("--vault", type=Path, required=True)
    c.add_argument("--home", type=Path, required=True)
    c.add_argument("--arm", choices=("none", "drain"), required=True)
    c.add_argument("--target", type=int, required=True)
    a = ap.parse_args()
    if a.cmd == "build":
        build(a.tmp, a.pages)
        (a.tmp / "pages.json").write_text(json.dumps({"pages": a.pages}), encoding="utf-8")
    elif a.cmd == "run":
        run(a.tmp, a.trials, a.out, a.note)
    else:
        print(json.dumps(trial(a.vault, a.home, a.arm, a.target)))


if __name__ == "__main__":
    main()
