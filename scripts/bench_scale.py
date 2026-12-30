"""Keepfold's big data paths at scale, on synthetic data only (a temp folder and a temp HOME).

  vectors  a vault of --notes pages of ~10 chunks each, embedded once by a fast fake embedder
           (384 dimensions); then the time to add one page, a query's vector part (the cache
           brought up to date and every chunk scored) and a cold start (that query with no
           in-memory copy, as a new process's first one; the OS file cache is warm).
  browse   a Chromium History of --visits visits over a year imported once (no local model);
           then a live read with 50 new visits, as the app's import every 10 minutes, per step.
  vault    a vault of --pages synthetic notes and resources; the index build, a find, a read.
  home     a vault of about --pages pages shaped like a real one (topics, chats, links, vectors,
           an index snapshot); the app's home and its brain, each start a fresh process: the
           first layout, then cold and warm builds (`bench_home`).

    uv run python scripts/bench_scale.py vectors [--notes 10000]
    uv run python scripts/bench_scale.py browse [--visits 200000]
    uv run python scripts/bench_scale.py vault [--pages 10000] [--keep]
    uv run python scripts/bench_scale.py home [--pages 10000] [--runs 5] [--keep | --vault DIR]
    uv run python scripts/bench_scale.py baseline --pages 1000 [--cap-gb 8] [--tmp DIR]
    uv run python scripts/bench_scale.py baseline --pages 20000 --rich   (a ", rich" row)
    uv run python scripts/bench_scale.py recall --pages 2000 [--plant DIR]

  baseline a vault of --pages synthetic pages (`scale_vault`: a Zipf vocabulary, so a
           query matches some pages, not all), then two fresh processes: the index build (its
           time and peak memory), then a cold start (import + open + first find), the warm
           p50/p95 of find, prime and recall's vector part (fake embedder) and peak memory.
           --cap-gb caps both processes' committed memory with a Windows job object. The row
           goes into docs/benchmarks/scale.json and the table in docs/benchmarks/scale.md.
           --tmp (or KEEPFOLD_BENCH_TMP) is where the temp vault and HOME go.
  --rich  every mode's vault from scripts/gen_vault.py (a deterministic mix of notes, resources,
          chats, concepts in 40 domains, mistakes, people, journal days and ~2 events a page;
          `forget` is not available with it). --plant [DIR] adds the search fixture corpus.
  recall  recall@50 and nDCG@10 with bge-small over a rich vault with the corpus planted
          (offline: the model must be in .bench/models or KEEPFOLD_BENCH_MODELS).
  Further modes (each prints one `<mode>: ...` line: a number, or "not available" until the feature
  it measures exists, detected by import):
    reopen       process start to first find on an existing store (keepfold.index_store)
    incremental  edit one page through the vault, then refresh and the next find
    scan         the stat scan of an unchanged vault (an Index.refresh with nothing to do)
    brain        a real `keepfold mcp` subprocess: spawn to first keepfold_find answer, cold
                 and warm brain (keepfold.brain_host, keepfold.mcp_proxy)
    clients      three proxies on one brain: its working set and private bytes against one
                 client's (Windows only)
    forget       forget 100 pages as one batch (`forget_s`, the gate) and 100 more one by one
                 (`forget_loop_s`; --no-loop skips it), and the leftover bytes in .keepfold
    failover     kill the brain under a live proxy session: seconds to the next find that answers
                 (keepfold.mcp_proxy)
    prefetch     `keepfold_prime(related_only=true)` as an MCP tool call in the brain
                 (build_server with the brain's call lock, the SDK's in-memory client): request in
                 to result out, p50 / p75 / p95 when keepfold.prefetch had computed it (a hit) and
                 when it had not (a miss), over --queries prompts; the first prefetch's time too
  --pages 1000000 needs --tmp (or KEEPFOLD_BENCH_TMP) on D:; the generator streams its pages.

To compare with an older checkout: `git archive <rev> src | tar -x -C build/old`, then run
this with PYTHONPATH=build/old/src.

The code is split by job: `bench_scale_env.py` (shared plumbing), `bench_scale_vault.py` (the
synthetic vault), `bench_scale_components.py` (vectors, vault, browse, home) and
`bench_scale_modes.py` (rest and the service modes); this file holds baseline, recall, the
command line and `main`.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_scale_components import _home_once, bench_browse, bench_home, bench_vault, bench_vectors
from bench_scale_env import (
    DIM,
    HERE,
    TESTS,
    FastEmbed,
    _child,
    _home,
    _lat,
    _machine,
    _memory,
    _vault,
)
from bench_scale_modes import (
    CHECK_DELAY,
    LIVE_MODES,
    _stop_brain,
    bench_forget,
    forget_run,
    prefetch_lat,  # noqa: F401  (tests load this file and call it)
    reopen_run,
    rest_run,
)
from bench_scale_vault import (  # noqa: F401  (scale_vault: bench_prime_order and the tests call it)
    GRAPH,
    RICH,
    _check_big,
    _fill,
    _queries,
    scale_vault,
)

# ---- baseline (today's code, before the persistent index) --------------------------

DOCS = HERE.parent / "docs" / "benchmarks"


def bench_recall(tmp: Path, pages: int) -> None:
    """recall@50 and nDCG@10 of keepfold's hybrid recall (bge-small from .bench/models, or the
    folder KEEPFOLD_BENCH_MODELS names, exactly as bench_search loads it; HF_HUB_OFFLINE=1,
    so never a download) over a rich vault with the search fixture corpus planted in it, the
    fixture's questions (the 692 and the held-out 220; no-answer ones left out)."""
    os.environ["HF_HUB_OFFLINE"] = "1"
    sys.path.insert(0, str(HERE))
    import bench_search as bs

    from keepfold import semantic
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.vault import Vault

    root = _vault(tmp)
    RICH["on"], RICH["plant"] = True, RICH["plant"] or bs.FIXTURE
    _fill(root, pages)
    embed = bs.embedder("bge-small")
    name = bs.MODELS["bge-small"]["name"]
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    t = time.perf_counter()
    semantic.vectors(idx, embed, len(embed(["x"])[0]))
    print(f"  embedded in {time.perf_counter() - t:.1f} s")
    qs = [q for q in bs.load("questions.jsonl") + bs.load("heldout.jsonl") if q["rel"]]
    r50, nd = [], []
    with bs.patched(name):
        semantic.recall(idx, "warm up", embed, 50, near=True)
        for q in qs:
            got = [h["id"] for h in semantic.recall(idx, q["q"], embed, 50, near=True)]
            r50.append(sum(1 for i in q["rel"] if i in got[:50]) / len(q["rel"]))
            nd.append(bs.scores(got, q["rel"])["nDCG@10"])
    semantic.release()  # the mapped vector file: Windows cannot delete the folder under it
    print(
        f"recall: pages={pages} questions={len(qs)} model=bge-small "
        f"recall@50={statistics.mean(r50):.3f} ndcg@10={statistics.mean(nd):.3f}"
    )


class _Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [
        ("user_time", ctypes.c_int64),
        ("job_time", ctypes.c_int64),
        ("flags", ctypes.c_uint32),
        ("min_ws", ctypes.c_size_t),
        ("max_ws", ctypes.c_size_t),
        ("active", ctypes.c_uint32),
        ("affinity", ctypes.c_size_t),
        ("priority", ctypes.c_uint32),
        ("scheduling", ctypes.c_uint32),
        ("io", ctypes.c_uint64 * 6),
        ("process_limit", ctypes.c_size_t),
        ("job_limit", ctypes.c_size_t),
        ("peak_process", ctypes.c_size_t),
        ("peak_job", ctypes.c_size_t),
    ]


def _cap_memory(gb: float):
    """Put this process in a Windows job whose per-process committed memory is capped at `gb`
    (JOB_OBJECT_LIMIT_PROCESS_MEMORY): past it an allocation fails. Returns the job handle."""
    if sys.platform != "win32":
        raise SystemExit("--cap-gb needs Windows (a job object)")
    assert ctypes.sizeof(_Limits) == 144, ctypes.sizeof(_Limits)  # the 64-bit layout
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = k.GetCurrentProcess.restype = ctypes.c_void_p
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    k.SetInformationJobObject.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint32,
    ]
    k.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    job = k.CreateJobObjectW(None, None)
    lim = _Limits(flags=0x100, process_limit=int(gb * 2**30))
    if not (
        job
        and k.SetInformationJobObject(job, 9, ctypes.byref(lim), ctypes.sizeof(lim))
        and k.AssignProcessToJobObject(job, k.GetCurrentProcess())
    ):
        raise OSError(ctypes.get_last_error(), "the job object's memory cap failed")
    return job


def baseline_build(root: Path) -> dict:
    """A fresh process: the index build (catalog + Index, as `bench_vault`; it saves the
    snapshot a later start reads) and this process's peak memory."""
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.vault import Vault

    t = time.perf_counter()
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    out = {"index_build_s": time.perf_counter() - t, **_memory()}
    return {**out, "graph": _graph_fill(idx)} if GRAPH["on"] else out


def _graph_fill(idx) -> dict:
    """--graph: the name keys filled the way a user's store gets them (the background thread,
    `fill_later`), timed; the keys per page and index.db's size before and after (WAL included
    after a truncating checkpoint)."""
    from keepfold import graph

    store, db = idx._store, Path(idx._store.path)

    def size():
        with store.lock:
            store.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return db.stat().st_size / 1e6

    before = size()
    t = time.perf_counter()
    th = graph.fill_later(store)
    th.join()
    fill_s = time.perf_counter() - t
    assert graph.pending(store) == 0, "the fill left pages"
    with store.lock:
        rows, pages_with = store.db.execute(
            "SELECT count(*), count(DISTINCT src) FROM ment"
        ).fetchone()
        n = store.db.execute("SELECT count(*) FROM pages WHERE state = 0").fetchone()[0]
    return {
        "fill_s": fill_s,
        "rows": rows,
        "pages": n,
        "keys_per_page": rows / max(n, 1),
        "pages_with_keys": pages_with,
        "index_mb_before": before,
        "index_mb_after": size(),
    }


def _settle_graph(core) -> float:
    """Seconds to run the entity-name fill (graph.fill_later: the first find starts it) to its
    end, before anything is timed. This bench calls the tools without the server's call gate, so
    the fill would run beside the calls instead of resting for them, and a warm call's p95
    would be an import's first-fill cost (a 50k vault: ~1.4 s a prime against ~0.1 s)."""
    from keepfold import graph

    t, store = time.perf_counter(), core.index._store
    graph.fill(store)
    if (thread := graph._FILLS.get(id(store))) is not None:
        thread.join()
    return time.perf_counter() - t


def _settle_hot(core, limit_s: float = 1800.0) -> float:
    """Seconds until the scan thread has built the hot-posting entries of the most frequent words
    (`Hot.step(seed=True)`: it plans them on its first idle step, then builds one a step), so a
    find's first hot word is not timed against FTS5's own walk of its postings."""
    t, hot = time.perf_counter(), core.index._store.hot
    while time.perf_counter() - t < limit_s and (not hot._seeded or hot._seeds or hot._want):
        time.sleep(0.5)
    return time.perf_counter() - t


def baseline_run(root: Path, n: int) -> dict:
    """A fresh process, as an MCP server's start on a built vault: the cold start (import +
    open + first find; numpy is already imported by this script), then warm find, prime (no
    embedder loaded: the keyword arm) and recall's vector part (FastEmbed vectors, the cache
    built first), and peak memory."""
    t = time.perf_counter()
    from keepfold.mcp_server import Keepfold
    from keepfold.vault import Vault

    core = Keepfold(Vault(root))
    qs = _queries(n + 2)
    core.keepfold_find(qs[0])
    out: dict = {"cold_start_s": time.perf_counter() - t}
    out["graph_fill_s"] = _settle_graph(core)
    out["hot_seed_s"] = _settle_hot(core)
    assert core.keepfold_find(qs[1]).get("hits"), "a mid-frequency query finds pages"
    from keepfold import logwriter

    # a chat's next call comes seconds after the last, when its X-ray row (a rewrite of the
    # capped ring, ~50-300 ms on a full one) has landed; `prime_back_to_back` has no such gap
    out["find"] = _lat(core.keepfold_find, qs[1:], logwriter.flush)
    prime = lambda q: core.keepfold_prime(f"what do I know about {q}?")  # noqa: E731
    out["prime"] = _lat(prime, qs[1:], logwriter.flush)
    out["prime_back_to_back"] = _lat(prime, qs[1:])
    if GRAPH["on"]:
        out["graph"] = _graph_run(core, qs[1:], out["prime"])

    from keepfold import semantic

    embed = FastEmbed()
    t = time.perf_counter()
    ids, _, _, m = semantic.vectors(core.index, embed, DIM)
    out["vector_build_s"], out["chunks"] = time.perf_counter() - t, len(m)

    def vector_part(q):
        qv = np.asarray(embed([q])[0], np.float32)
        ids, page, start, m = semantic.vectors(
            core.index, embed, DIM, semantic.RECALL_BUDGET, heads=semantic.HEAD_BUDGET
        )
        return semantic.best_chunks(page, start, m @ qv, len(ids))

    out["recall_vectors"] = _lat(vector_part, qs[1:])
    return {**out, **_memory()}


def _graph_run(core, qs: list[str], prime: dict) -> dict:
    """--graph, in this process: prime with the entity step off (same warm caches, same queries,
    measured before and after the graph-on `prime` above, so a drift shows), and
    `graph.neighbours` for 8 random seeds (p50 / p95 over 200 calls)."""
    from keepfold import graph, semantic

    def prime_q(q):
        return core.keepfold_prime(f"what do I know about {q}?")

    real = semantic._entities
    semantic._entities = lambda index, seeds: {s: [] for s in seeds}
    try:
        off = _lat(prime_q, qs)
    finally:
        semantic._entities = real
    on2 = _lat(prime_q, qs)
    ids = sorted(core.index._notes)
    rng = np.random.default_rng(7)
    sets = [[ids[i] for i in rng.integers(0, len(ids), 8)] for _ in range(201)]
    got = _lat(lambda s: graph.neighbours(core.index, s), sets)
    return {"prime_off": off, "prime_on_again": on2, "neighbours_8": got}


def _du(root: Path) -> tuple[float, float]:
    """(markdown pages, whole vault incl. .keepfold) in MB, by file size."""
    md = total = 0
    for p in root.rglob("*"):
        if p.is_file():
            s = p.stat().st_size
            total += s
            md += s if p.suffix == ".md" else 0
    return md / 1e6, total / 1e6


def _table(rows: dict) -> str:
    def p(d):
        return f"{d['p50_ms']:.1f} / {d['p95_ms']:.1f}"

    head = (
        "| pages | write s | index build s | build peak WS / private MB | cold start s "
        "| find p50 / p95 ms | prime p50 / p95 ms | recall vectors p50 / p95 ms "
        "| run peak WS / private MB | vault MB (md / all) |\n" + "|---" * 10 + "|\n"
    )
    return head + "".join(
        f"| {k} | {r['write_s']:.1f} | {r['build']['index_build_s']:.2f} "
        f"| {r['build'].get('peak_ws_mb', 0):.0f} / {r['build'].get('peak_private_mb', 0):.0f} "
        f"| {r['run']['cold_start_s']:.2f} | {p(r['run']['find'])} | {p(r['run']['prime'])} "
        f"| {p(r['run']['recall_vectors'])} | {r['run'].get('peak_ws_mb', 0):.0f} / "
        f"{r['run'].get('peak_private_mb', 0):.0f} | {r['md_mb']:.0f} / {r['vault_mb']:.0f} |\n"
        for k, r in sorted(rows.items(), key=lambda kv: (kv[1]["pages"], kv[0]))
    )


def bench_baseline(
    tmp: Path, pages: int, cap_gb: float | None, n: int, tmp_root: str | None
) -> None:
    """One --pages row: the vault written here, then the build and run children (fresh
    processes); the row merged into scale.json and scale.md's table (between its markers)."""
    import compileall
    import sysconfig

    import keepfold

    # bytecode compiled once, as an installed Keepfold has it: with PYTHONDONTWRITEBYTECODE
    # (or uv's default of no compile) every cold start compiled ~1,000 modules (~3 s)
    for d in (Path(keepfold.__file__).parent, Path(sysconfig.get_paths()["purelib"])):
        compileall.compile_dir(d, quiet=2)
    root = _vault(tmp)
    t = time.perf_counter()
    _fill(root, pages)
    write_s = time.perf_counter() - t
    print(f"  wrote {pages} pages in {write_s:.1f} s")
    flags = (
        ["--vault", str(root), "--queries", str(n)]
        + (["--graph"] if GRAPH["on"] else [])
        + (["--tmp", tmp_root] if tmp_root else [])
        + (["--cap-gb", str(cap_gb)] if cap_gb else [])
    )

    build, run = (_child(w, flags) for w in ("baseline-build", "baseline-run"))
    md_mb, vault_mb = _du(root)
    label = (
        f"{pages:,}"
        + (", rich" if RICH["on"] else "")
        + (", graph" if GRAPH["on"] else "")
        + (", names" if GRAPH["names"] else "")
        + (f", {cap_gb:g} GB cap" if cap_gb else "")
    )
    row = {
        "pages": pages,
        "cap_gb": cap_gb,
        "write_s": write_s,
        "build": build,
        "run": run,
        "md_mb": md_mb,
        "vault_mb": vault_mb,
        "machine": _machine(),
        "date": date.today().isoformat(),
    }
    path = DOCS / "scale.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"rows": {}}
    data["rows"][label] = row
    path.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    md = DOCS / "scale.md"
    a, b = "<!-- table -->\n", "<!-- /table -->"
    if md.is_file() and a in (text := md.read_text(encoding="utf-8")):
        md.write_text(
            text[: text.index(a) + len(a)] + _table(data["rows"]) + text[text.index(b) :],
            encoding="utf-8",
        )
    print(_table({label: row}))


def _parse_args() -> argparse.Namespace:
    """The command line."""
    ap = argparse.ArgumentParser()
    _add_mode_argument(ap)
    _add_vault_flags(ap)
    _add_run_flags(ap)
    return ap.parse_args()


def _add_mode_argument(ap: argparse.ArgumentParser) -> None:
    """The positional argument: which bench (or child step) to run."""
    ap.add_argument(
        "what",
        choices=(
            "vectors",
            "browse",
            "vault",
            "home",
            "home-once",
            "baseline",
            "baseline-build",
            "baseline-run",
            "reopen",
            "reopen-run",
            "incremental",
            "scan",
            "brain",
            "clients",
            "failover",
            "rest",
            "rest-run",
            "prefetch",
            "forget",
            "forget-run",
            "recall",
        ),
    )


def _add_vault_flags(ap: argparse.ArgumentParser) -> None:
    """The flags that shape the synthetic vault."""
    ap.add_argument(
        "--rich",
        action="store_true",
        help="the vault from scripts/gen_vault.py (events, concepts, chats...)",
    )
    ap.add_argument(
        "--graph",
        action="store_true",
        help="baseline, reopen: fill the name keys (graph.fill_later) after the build "
        "and measure prime with them on and off, and graph.neighbours",
    )
    ap.add_argument(
        "--names",
        action="store_true",
        help="baseline, reopen: the plain vault's pages also hold 6 capitalised "
        "two-word names each, so the name graph has keys (the plain one has ~2)",
    )
    ap.add_argument(
        "--plant",
        type=Path,
        nargs="?",
        const=TESTS / "fixtures" / "bench",
        help="with --rich or recall: plant the search fixture corpus (a folder)",
    )


def _add_run_flags(ap: argparse.ArgumentParser) -> None:
    """The flags that shape the run: caps, sizes, folders, and what to skip or keep."""
    ap.add_argument("--cap-gb", type=float, help="baseline: cap committed memory (Windows)")
    ap.add_argument("--queries", type=int, default=30, help="baseline: warm queries per kind")
    ap.add_argument(
        "--tmp",
        default=os.environ.get("KEEPFOLD_BENCH_TMP"),
        help="the folder for temp vaults and HOMEs (default: the system temp)",
    )
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument(
        "--vault",
        type=Path,
        help="home: reuse a vault an earlier --keep left; incremental, brain: use "
        "this existing vault and its store (refused under ~/.keepfold)",
    )
    ap.add_argument(
        "--check-delay",
        type=float,
        help="incremental: IndexStore.CHECK_DELAY_S for the run (default: its own)",
    )
    ap.add_argument("--edit", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--miss", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--notes", type=int, default=10_000)
    ap.add_argument("--visits", type=int, default=200_000)
    ap.add_argument("--pages", type=int, default=10_000)
    ap.add_argument("--keep", action="store_true", help="keep the temp folder")
    ap.add_argument(
        "--no-loop",
        action="store_true",
        help="forget: skip the loop of 100 single forgets (forget_loop_s)",
    )
    ap.add_argument(
        "--no-relayout",
        action="store_true",
        help="home: keep the stored layout (no first-layout start)",
    )


# the child-process modes: each prints one JSON line for its parent to read
_CHILD_RUNS = {
    "baseline-build": lambda a: baseline_build(a.vault),
    "baseline-run": lambda a: baseline_run(a.vault, a.queries),
    "rest-run": lambda a: rest_run(a.vault),
    "reopen-run": lambda a: reopen_run(a.vault),
    "forget-run": lambda a: forget_run(a.vault, not a.no_loop),
}


def _run_bench(args: argparse.Namespace, tmp: Path) -> None:
    """Run the benchmark `args.what` names in `tmp`."""
    simple = {
        "baseline": lambda: bench_baseline(tmp, args.pages, args.cap_gb, args.queries, args.tmp),
        "recall": lambda: bench_recall(tmp, args.pages),
        "forget": lambda: bench_forget(tmp, args.pages, args.tmp, not args.no_loop),
        "vectors": lambda: bench_vectors(tmp, args.notes),
        "vault": lambda: bench_vault(tmp, args.pages),
        "home": lambda: bench_home(tmp, args.pages, args.runs, args.vault, not args.no_relayout),
        "home-once": lambda: print(json.dumps(_home_once(args.vault, args.edit, args.miss))),
    }
    if args.what in ("incremental", "brain"):
        LIVE_MODES[args.what](tmp, args.pages, args.tmp, args.vault)
    elif args.what in simple:
        simple[args.what]()
    elif args.what in LIVE_MODES:
        LIVE_MODES[args.what](tmp, args.pages, args.tmp)
    else:
        bench_browse(tmp, args.visits)


def main() -> None:
    args = _parse_args()
    RICH["on"], RICH["plant"] = args.rich, args.plant
    GRAPH["on"], GRAPH["names"] = args.graph, args.names
    CHECK_DELAY["s"] = args.check_delay
    _check_big(args.pages, args.tmp)
    if args.tmp:
        Path(args.tmp).mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="keepfold-bench-scale-", dir=args.tmp))
    _home(tmp)
    if args.cap_gb and args.what.startswith("baseline-"):
        job = _cap_memory(args.cap_gb)  # noqa: F841  (held: the job lives as long as its handle)
    try:
        if args.what in _CHILD_RUNS:
            print(json.dumps(_CHILD_RUNS[args.what](args)))
            return
        import keepfold

        print(f"{args.what} with {Path(keepfold.__file__).parent}")
        _run_bench(args, tmp)
    finally:
        stopping = args.vault if args.what == "brain" and args.vault else tmp / "vault"
        if args.what in ("brain", "clients", "failover") and stopping.is_dir():
            _stop_brain(stopping)
        if args.keep:
            print(f"kept at {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
