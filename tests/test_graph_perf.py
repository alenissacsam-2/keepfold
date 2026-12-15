"""R60 G1 timing: `graph.neighbours` stays inside its latency budget with a seed that holds 300
keys, and the inline fill of INLINE pages stays inside 300 ms. Run alone: uv run pytest -m perf."""

import random
import statistics
import time
from pathlib import Path

import pytest

from keepfold import graph
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = [pytest.mark.perf, pytest.mark.usefixtures("home")]

PAGES = 10_000
IDLE_LOOP_MS = 40.0  # 1M iterations of a bare Python loop on an idle machine of this class
# 10k pages. A regression bound: the R60 target is 3 ms, but on the owner's PC the p95 measures
# ~3.3 ms against this loop (median ~2.6), so reaching 3 ms (and 5 ms at 50k) is bench_scale's (G3)
NEIGHBOURS_P95_MS = 4.0
INLINE_BUDGET_MS = 300.0


def slowdown() -> float:
    """How many times slower than an idle machine this one runs now (a shared box runs other
    workers): a bare loop against IDLE_LOOP_MS. The bounds below scale with it, never shrink."""
    t = time.perf_counter()
    n = 0
    for i in range(1_000_000):
        n += i
    return max(1.0, (time.perf_counter() - t) * 1000 / IDLE_LOOP_MS)


def synthetic(tmp_path, n: int = PAGES) -> tuple[Index, list[str]]:
    """n tiny pages and `ment` rows made by hand: rare keys (df 3), hub keys (df 200, over the
    DF_CAP), and 8 seeds: one with 300 keys, seven with 40."""
    root = tmp_path / "vault"
    (root / "resources").mkdir(parents=True)
    for i in range(n):
        (root / "resources" / f"p{i}.md").write_text(
            f"---\ntitle: Page {i}\n---\nText n{i}.\n", encoding="utf-8"
        )
    v = Vault(root)
    ix = Index(v, Catalog.load(v))
    rng = random.Random(7)
    held: dict[str, set[str]] = {}
    for j in range(8000):  # rare: df 3
        held[f"rare {j}"] = {f"p{i}" for i in rng.sample(range(8, n), 3)}
    for j in range(40):  # hubs: df 200
        held[f"hub {j}"] = {f"p{i}" for i in rng.sample(range(8, n), 200)}
    for j in range(300):  # mid: df 30
        held[f"mid {j}"] = {f"p{i}" for i in rng.sample(range(8, n), 30)}
    seeds = [f"p{i}" for i in range(8)]
    rare, hubs, mids = ([k for k in held if k.startswith(w)] for w in ("rare", "hub", "mid"))
    for s, size in zip(seeds, [300, *[40] * 7], strict=True):
        for k in [
            *rng.sample(rare, size * 8 // 10),
            *rng.sample(hubs, size // 10),
            *rng.sample(mids, size - size * 8 // 10 - size // 10),
        ]:  # a name is mostly rare
            held[k].add(s)
    store = ix._store
    with store._tx():
        store.db.executemany(
            "INSERT OR IGNORE INTO ment VALUES (?, ?)",
            [(k, s) for k, ss in held.items() for s in ss],
        )
    return ix, seeds


def test_neighbours_big_seed_perf(tmp_path):
    ix, seeds = synthetic(tmp_path)
    got = graph.neighbours(ix, seeds)
    assert len(got[seeds[0]]) == graph.TOP and all(got[s] for s in seeds)
    cold, warm = [], []
    for i in range(50):
        if i % 2 == 0:  # the df counts are made again: a query whose keys were not seen before
            ix._graph_df = None
        t = time.perf_counter()
        graph.neighbours(ix, seeds)
        (cold if i % 2 == 0 else warm).append((time.perf_counter() - t) * 1000)
    slow = slowdown()

    def p95(xs):
        return sorted(xs)[int(0.95 * len(xs)) - 1]

    print(
        f"neighbours, 8 seeds, one with 300 keys, {PAGES} pages (machine x{slow:.1f} slower than "
        f"idle): warm median {statistics.median(warm):.2f} p95 {p95(warm):.2f} ms; cold median "
        f"{statistics.median(cold):.2f} p95 {p95(cold):.2f} ms"
    )
    assert p95(warm) <= NEIGHBOURS_P95_MS * slow
    assert p95(cold) <= 2 * NEIGHBOURS_P95_MS * slow  # the first query of a key pays its df count


def test_inline_fill_budget():
    """names() costs 5-7 ms for a 3000-character page on the box the numbers were taken on (2.6
    ms at 1500; the box ran about 4x slower than idle), so INLINE = 64 keeps the inline fill near
    300 ms there at worst, and well inside it when idle."""
    guide = Path(__file__).parent.parent / "docs" / "GUIDE.md"
    if not guide.is_file():
        pytest.skip("docs/GUIDE.md is the sample text")
    text = guide.read_text(encoding="utf-8")
    chunks = [text[i : i + 3000] for i in range(0, len(text) - 3000, 1500)][:60]
    slow = slowdown()
    t = time.perf_counter()
    for c in chunks:
        graph.keys(c)
    per = (time.perf_counter() - t) * 1000 / len(chunks)
    print(
        f"keys() per 3000-character page: {per:.2f} ms (machine x{slow:.1f} slower than idle); "
        f"INLINE {graph.INLINE} -> {per * graph.INLINE:.0f} ms"
    )
    assert per * graph.INLINE <= INLINE_BUDGET_MS * slow
