"""The embedder's cold start in fresh processes (docs/benchmarks/search.md).

Each run is a new Python process that imports keepfold.semantic, loads the fast preset's model
(`semantic.embedder_for`: what a first search or the MCP warm-up does) and embeds one text.
Variants run alternately (A, B, C, A, B, C ...), so the load other processes put on the box
falls on all of them alike. Per variant it prints the median and p95 of: `import keepfold.semantic`,
the model load, the first embed, their sum, and the process's peak working set; and the box's
busy share over the run (Windows `GetSystemTimes`).

  fastembed  the older loader: `fastembed.TextEmbedding`, onnxruntime's ENABLE_ALL
  light      `semantic._Light` (no fastembed), ENABLE_ALL: today's default, the same vectors
  light-ext  `semantic._Light`, ENABLE_EXTENDED: a quicker session, a slower first embed

    uv run python scripts/bench_cold.py --home <scratch dir> [--runs 10] [--variants a,b]
    uv run python scripts/bench_cold.py --home <scratch dir> --diff   (vector max abs diff)

--home holds `.keepfold/models` (`keepfold model download` with USERPROFILE set to it); it is
required, so a run never reads the real ~/.keepfold. Nothing is downloaded.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
VARIANTS = {  # name -> (semantic.LIGHT, semantic.ORT_LEVEL)
    "fastembed": (False, "ORT_ENABLE_ALL"),
    "light": (True, "ORT_ENABLE_ALL"),
    "light-ext": (True, "ORT_ENABLE_EXTENDED"),
}
TEXTS = [
    "keepfold",
    "what do I know about graphs",
    "Photosynthesis converts light. " * 150,
    "日本語 emoji 😀 café",
    "",
    "x" * 3000,
    *[f"note {i} about topic {i % 7} spaced repetition" for i in range(30)],
]


def peak_ws_mb() -> float:
    if sys.platform != "win32":
        import resource

        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024  # KB on Linux
    sys.path.insert(0, str(HERE))
    from memory_probe import MB, _Counters

    k = ctypes.WinDLL("kernel32")
    k.GetCurrentProcess.restype = ctypes.c_void_p
    k.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
    c = _Counters()
    c.cb = ctypes.sizeof(c)
    k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.peak_ws / MB


def child(variant: str) -> None:
    t0 = time.perf_counter()
    from keepfold import semantic

    semantic.LIGHT, semantic.ORT_LEVEL = VARIANTS[variant]
    t1 = time.perf_counter()
    emb = semantic.embedder_for(semantic.DEFAULT)
    assert emb is not None, "no model under --home"
    t2 = time.perf_counter()
    emb([semantic.QUERY_PREFIX + "keepfold"])
    t3 = time.perf_counter()
    print(
        json.dumps(
            {
                "import": (t1 - t0) * 1000,
                "load": (t2 - t1) * 1000,
                "first": (t3 - t2) * 1000,
                "peak_mb": peak_ws_mb(),
                "fastembed": "fastembed" in sys.modules,
            }
        )
    )


def diff() -> None:
    import numpy as np

    from keepfold import semantic

    out = {}
    for name, (light, lvl) in VARIANTS.items():
        semantic.LIGHT, semantic.ORT_LEVEL = light, lvl
        out[name] = np.asarray(list(semantic._text_embedding().embed(TEXTS, batch_size=16)))
    ref = out["fastembed"]
    for name, v in out.items():
        cos = (v * ref).sum(1)
        print(
            f"{name:10s} max abs diff vs fastembed {np.abs(v - ref).max():.3g}, "
            f"min cosine {cos.min():.7f}, {len(v)} texts"
        )


def _times() -> tuple[int, int] | None:
    """(busy, total) 100 ns ticks of the whole box since boot; None off Windows."""
    if sys.platform != "win32":
        return None
    f = [ctypes.c_ulonglong() for _ in range(3)]
    ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(x) for x in f))
    idle, kernel, user = (x.value for x in f)  # kernel includes idle
    return kernel + user - idle, kernel + user


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--variants", default=",".join(VARIANTS))
    ap.add_argument("--diff", action="store_true")
    ap.add_argument("--child")
    a = ap.parse_args()
    os.environ["USERPROFILE"] = os.environ["HOME"] = str(Path(a.home).resolve())
    if a.child:
        return child(a.child)
    if a.diff:
        return diff()
    names = a.variants.split(",")
    rows: dict[str, list[dict]] = {n: [] for n in names}
    before = _times()
    for _ in range(a.runs):
        for n in names:
            r = subprocess.run(
                [sys.executable, __file__, "--home", a.home, "--child", n],
                capture_output=True,
                text=True,
                check=True,
            )
            rows[n].append(json.loads(r.stdout.strip().splitlines()[-1]))
    after = _times()
    if before and after:
        busy = 100 * (after[0] - before[0]) / (after[1] - before[1])
        print(f"box CPU busy over the run: {busy:.0f}% ({os.cpu_count()} logical cores)")

    def q(xs, p):
        xs = sorted(xs)
        return xs[min(len(xs) - 1, round(p * (len(xs) - 1)))]

    print(
        f"n={a.runs} fresh processes per variant, alternating; ms (median / p95), "
        "MB peak working set"
    )
    print(
        f"{'variant':10s} {'import':>14s} {'load':>14s} {'first embed':>14s} {'total':>14s} "
        f"{'peak MB':>12s}"
    )
    for n in names:
        cells = []
        for k in ("import", "load", "first", "total", "peak_mb"):
            xs = [r["import"] + r["load"] + r["first"] if k == "total" else r[k] for r in rows[n]]
            cells.append(f"{statistics.median(xs):.0f} / {q(xs, 0.95):.0f}")
        print(f"{n:10s} " + " ".join(f"{c:>14s}" for c in cells))
    return None


if __name__ == "__main__":
    main()
