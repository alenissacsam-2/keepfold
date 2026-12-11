"""R61 T4 performance of the night pass `nli` (rules only), synthetic vaults only. Run alone:
uv run pytest -m perf -n 0 tests/test_contra_perf.py -q -s

(a) a tick with no changed page (every page already in the ledger) costs at most 1 s at 50k
pages (R61 section 5), measured against a floor (opening the index and the ledger, no pass),
alternating, 3 rounds of 3 runs; medians and p95 are printed. (b) a tick with a full backlog
returns within the night CAP_S of 30 s. (c) the backlog time per 1,000 pages, rules only (the
per-day read/new-flag budgets lifted), is printed. A miss of (a) is profiled with cProfile and
the top cost centres are printed. Sizes: 10,000 pages always; 50,000 when KEEPFOLD_PERF_50K=1
(about 10 min to build)."""

import cProfile
import io
import os
import pstats
import random
import shutil
import statistics
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.night import nli
from keepfold.night.ledger import Ledger
from keepfold.night.passes import CAP_S
from keepfold.vault import Vault

pytestmark = [pytest.mark.perf, pytest.mark.usefixtures("home")]

FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
NO_CHANGE_S, ROUNDS, REPS = 1.0, 3, 3
SIZES = [10_000] + ([50_000] if os.environ.get("KEEPFOLD_PERF_50K") == "1" else [])
NAMES = [f"Person{chr(97 + i // 26)}{chr(97 + i % 26)}" for i in range(300)]
THINGS = "boxes lamps clocks jars chairs kites cards pots bikes bags".split()
FRAMES = ["{N} keeps {k} {o} in the shed.", "{N} has {k} {o} at home.",
          "{N} does not keep {k} {o} in the shed.", "{N} sells {k} {o} every week.",
          "{N} signed the lease on 2026-03-{d:02d}.", "{N} was hired on 2026-04-{d:02d}."]


def make_pages(root: Path, n: int) -> None:
    shutil.copytree(FIXTURE, root)
    (root / "resources").mkdir()
    rng = random.Random(7)
    for i in range(n):
        lines = [FRAMES[rng.randrange(len(FRAMES))].format(
            N=rng.choice(NAMES), o=rng.choice(THINGS), k=rng.randrange(3, 60),
            d=rng.randrange(1, 29)) for _ in range(6)]
        body = "\n".join(f"- {ln}" for ln in lines)
        (root / "resources" / f"r-{i}.md").write_text(
            f'---\ntitle: "Page {i}"\n---\n# Page {i}\n\n{body}\n', encoding="utf-8")


def _ledger_all_done(root: Path) -> int:
    v = Vault(root)
    idx, led = Index(v, Catalog.load(v)), Ledger(v)
    try:
        rows = idx._q("SELECT id, mtime_ns, size FROM pages WHERE state = 0")
        for i, mt, sz in rows:
            led.put(nli.PASS, i, "done", sig=f"{mt}:{sz}", ext=nli.RULES, at=time.time())
        return len(rows)
    finally:
        led.close()
        idx.close()


def _forget(root: Path) -> None:
    led = Ledger(Vault(root))
    try:
        led.forget([r["item"] for r in led.items(nli.PASS)])
    finally:
        led.close()


def _tick(app) -> tuple[float, dict]:
    t = time.perf_counter()
    out = nli.run(app, time.monotonic() + CAP_S)
    return time.perf_counter() - t, out


def _floor(root: Path) -> float:
    t = time.perf_counter()
    v = Vault(root)
    idx, led = Index(v, Catalog.load(v)), Ledger(v)
    led.close()
    idx.close()
    return time.perf_counter() - t


def _p95(xs: list[float]) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, round(0.95 * (len(xs) - 1)))]


@pytest.mark.parametrize("pages", SIZES)
def test_night_nli_cost(tmp_path, pages, monkeypatch, capsys):
    root = tmp_path / "vault"
    t0 = time.perf_counter()
    make_pages(root, pages)
    app = SimpleNamespace(root=root)
    done = _ledger_all_done(root)
    build_s = time.perf_counter() - t0
    assert done >= pages

    # (a) no changed page: pass tick vs the floor, alternating
    tick_s, floor_s = [], []
    for _ in range(ROUNDS):
        for _ in range(REPS):
            tick_s.append(_tick(app)[0])
            floor_s.append(_floor(root))
    res = _tick(app)[1]
    assert res["left"] == 0 and res["pages"] == 0 and res["flags"] == 0
    med = statistics.median(tick_s)
    report = [f"[{pages} pages] build+ledger {build_s:.0f}s",
              f"no-change tick: median {med:.3f}s p95 {_p95(tick_s):.3f}s | floor (index+ledger "
              f"open): median {statistics.median(floor_s):.3f}s p95 {_p95(floor_s):.3f}s"]
    if med > NO_CHANGE_S:
        prof = cProfile.Profile()
        prof.runcall(nli.run, app, time.monotonic() + CAP_S)
        buf = io.StringIO()
        pstats.Stats(prof, stream=buf).sort_stats("cumulative").print_stats(14)
        report.append("profile (cumulative):\n" + buf.getvalue())

    # (b) a full backlog under the real budgets: the tick returns inside the cap
    _forget(root)
    secs, out = _tick(app)
    report.append(f"backlog tick (real budgets): {secs:.2f}s, {dict(out)}")
    assert secs <= CAP_S + 5

    # (c) backlog speed, rules only: budgets lifted, 30 s deadline, pages per second
    _forget(root)
    led = Ledger(Vault(root))
    led.set_meta("nli_read", 0)
    led.close()
    monkeypatch.setattr(nli, "MAX_READ", 10**9)
    monkeypatch.setattr(nli, "MAX_NEW", 10**9)
    monkeypatch.setattr(nli, "MAX_OPEN", 10**9)
    monkeypatch.setattr(nli, "MAX_PER_PAGE", 10**9)
    secs, out = _tick(app)
    per_k = secs / max(out["pages"], 1) * 1000
    report.append(f"backlog, rules only, budgets lifted: {out['pages']} pages in {secs:.1f}s = "
                  f"{per_k:.1f}s per 1k pages ({dict(out)})")
    with capsys.disabled():
        print("\n" + "\n".join(report))
    assert med <= NO_CHANGE_S, f"no-change tick {med:.2f}s > {NO_CHANGE_S}s"
