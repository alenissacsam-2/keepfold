"""E-S18 timing addendum: `PAIR_ARM` off against entity on the E-LAT 50k vault, Fast on.

    uv run python scripts/s18_timing.py warm --vault V --home H --out F.json [--rounds 3]
    uv run python scripts/s18_timing.py cold --vault V --home H --arm off|entity

`warm`: one process, per query both arms in turn (the order flips each round), `keepfold_prime`
and `keepfold_recall`, an untimed filler query before each timed call. `cold`: the first `recall`
after opening, in a fresh process. Relative numbers only (the box is shared).
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_elat


def _open(vault: Path, home: Path):
    from bench_scale_env import DIM, FastEmbed

    from keepfold import semantic

    bench_elat._home(home)
    core = bench_elat._core(vault)
    semantic._embedder = embed = FastEmbed()
    semantic.vectors(core.index, embed, DIM)
    return core


def warm(vault: Path, home: Path, out: Path, rounds: int) -> None:
    from keepfold.semantic import rank

    core = _open(vault, home)
    qs = bench_elat.queries("val")
    filler = bench_elat.queries("prof")[0]
    calls = {
        "prime": lambda q: core.keepfold_prime(f"what do I know about {q}?"),
        "recall": lambda q: core.keepfold_recall(f"what do I know about {q}?", limit=8),
    }
    for fn in calls.values():  # warm every cache once
        fn(qs[0])
    res = {c: {"off": [[] for _ in qs], "entity": [[] for _ in qs]} for c in calls}
    for r in range(rounds):
        order = ("off", "entity") if r % 2 == 0 else ("entity", "off")
        for i, q in enumerate(qs):
            for call, fn in calls.items():
                for arm in order:
                    rank.PAIR_ARM = arm
                    fn(filler)
                    t = time.perf_counter()
                    fn(q)
                    res[call][arm][i].append((time.perf_counter() - t) * 1000)
    out.write_text(json.dumps(res), encoding="utf-8")


def cold(vault: Path, home: Path, arm: str) -> None:
    from keepfold.semantic import rank

    core = _open(vault, home)
    rank.PAIR_ARM = arm
    q = bench_elat.queries("val")[0]
    t = time.perf_counter()
    core.keepfold_recall(f"what do I know about {q}?", limit=8)
    print(f"cold {arm} {(time.perf_counter() - t) * 1000:.1f} ms")


def p95(xs: list[float]) -> float:
    s = sorted(xs)
    return s[int(len(s) * 0.95) - 1]


def summarize(path: Path) -> None:
    res = json.loads(path.read_text(encoding="utf-8"))
    rng = random.Random(0)
    for call, arms in res.items():
        n = len(arms["off"])
        flat = {a: [x for q in arms[a] for x in q] for a in arms}
        off95, ent95 = p95(flat["off"]), p95(flat["entity"])
        diff = ent95 - off95
        per = [  # per query: the mean over rounds, per arm
            (
                sum(arms["off"][i]) / len(arms["off"][i]),
                sum(arms["entity"][i]) / len(arms["entity"][i]),
            )
            for i in range(n)
        ]
        ds = []
        for _ in range(10_000):
            idx = [rng.randrange(n) for _ in range(n)]
            ds.append(p95([per[i][1] for i in idx]) - p95([per[i][0] for i in idx]))
        ds.sort()
        bar = max(10.0, 0.03 * off95)
        mean = sum(e - o for o, e in per) / n
        print(
            f"{call}: p50 off {sorted(flat['off'])[len(flat['off']) // 2]:.1f} "
            f"entity {sorted(flat['entity'])[len(flat['entity']) // 2]:.1f}; "
            f"p95 off {off95:.1f} entity {ent95:.1f} diff {diff:+.1f}; "
            f"query-mean p95 diff boot upper {ds[int(0.975 * len(ds))]:+.1f} "
            f"(lower {ds[int(0.025 * len(ds))]:+.1f}); mean paired {mean:+.2f}; bar {bar:.1f}"
        )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=("warm", "cold", "summ"))
    ap.add_argument("--vault", type=Path)
    ap.add_argument("--home", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--arm", default="off")
    a = ap.parse_args()
    if a.what == "warm":
        warm(a.vault, a.home, a.out, a.rounds)
    elif a.what == "cold":
        cold(a.vault, a.home, a.arm)
    else:
        summarize(a.out)
