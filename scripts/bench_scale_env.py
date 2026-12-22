"""What every part of the scale bench shares: the sandboxed home and vault, the timing
helper, the fake embedder, memory and latency readings, and the child process that re-runs
`bench_scale.py` in a fresh interpreter."""

from __future__ import annotations

import ctypes
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent


SCRIPT = HERE / "bench_scale.py"
TESTS = HERE.parent / "tests"


DIM = 384


REAL_HOME = Path.home()  # before `_home` swaps it: only to refuse the learner's own vault


def _home(tmp: Path) -> None:
    """A temp HOME, so the real ~/.keepfold is never read or written."""
    h = tmp / "home"
    h.mkdir(parents=True)
    for var in ("HOME", "USERPROFILE"):
        os.environ[var] = str(h)
    for var in ("APPDATA", "LOCALAPPDATA"):
        os.environ[var] = str(h / var)
    Path.home = classmethod(lambda cls: h)  # type: ignore[method-assign]


def _vault(tmp: Path) -> Path:
    r = tmp / "vault"
    shutil.copytree(TESTS / "fixtures" / "vault_mini", r)
    return r


def timed(label: str, fn, repeat: int = 1):
    """Best of `repeat` runs."""
    best, out = float("inf"), None
    for _ in range(repeat):
        t = time.perf_counter()
        out = fn()
        best = min(best, time.perf_counter() - t)
    print(f"  {label:<34}{best:8.3f} s")
    return out


# ---- vectors ------------------------------------------------------------------------------


class FastEmbed:
    """Random unit-ish vectors: the store's cost, not the model's."""

    def __init__(self):
        self.rng, self.texts = np.random.default_rng(0), 0

    def __call__(self, texts):
        self.texts += len(texts)
        return self.rng.standard_normal((len(texts), DIM), dtype=np.float32)


def _page(rng, n_chars: int) -> str:
    words = "array graph tree heap stack queue sort cache memory thread index model vector".split()
    out, size = [], 0
    while size < n_chars:
        out.append(" ".join(rng.choice(words, 12)) + "\n")
        size += len(out[-1])
    return "".join(out)


def _memory() -> dict:
    """This process's working set, private bytes and their peaks in MB (memory_probe's
    GetProcessMemoryInfo; peak private is the peak commit charge)."""
    sys.path.insert(0, str(HERE))
    from memory_probe import MB, _Counters

    if sys.platform != "win32":
        return {}
    k = ctypes.WinDLL("kernel32")
    k.GetCurrentProcess.restype = ctypes.c_void_p
    k.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
    c = _Counters()
    c.cb = ctypes.sizeof(c)
    k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return {
        "ws_mb": c.ws / MB,
        "private_mb": c.private / MB,
        "peak_ws_mb": c.peak_ws / MB,
        "peak_private_mb": c.peak_pagefile / MB,
    }


def _lat(fn, items, between=None) -> dict:
    """One warm-up call, then each item timed: p50 and p95 in ms. `between()` runs after each
    call, untimed (a chat's next call comes seconds later, not at once)."""
    fn(items[0])
    xs = []
    for x in items[1:]:
        t = time.perf_counter()
        fn(x)
        xs.append((time.perf_counter() - t) * 1000)
        if between:
            between()
    return {
        "p50_ms": statistics.median(xs),
        "p95_ms": statistics.quantiles(xs, n=20)[18],
        "n": len(xs),
    }


def _machine() -> str:
    class _Status(ctypes.Structure):  # MEMORYSTATUSEX
        _fields_ = [("len", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
            (f, ctypes.c_uint64)
            for f in ("phys", "avail", "pf", "pf_avail", "virt", "virt_avail", "ext")
        ]

    ram = ""
    if sys.platform == "win32":
        s = _Status(len=ctypes.sizeof(_Status))
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
        ram = f", {s.phys / 2**30:.0f} GB RAM"
    return (
        f"{platform.system()} {platform.release()} {platform.machine()}, "
        f"{platform.processor() or '?'}, {os.cpu_count()} logical CPUs{ram}, "
        f"Python {platform.python_version()}"
    )


def _child(what: str, flags: list[str]) -> dict:
    """A fresh process of this script (`what`); its last stdout line is the JSON result."""
    r = subprocess.run(
        [sys.executable, str(SCRIPT), what, *flags],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
    )
    if r.returncode:
        raise SystemExit(f"{what} failed:\n{r.stderr}")
    got = json.loads(r.stdout.strip().splitlines()[-1])
    print(f"  {what}: {json.dumps(got)}")
    return got
