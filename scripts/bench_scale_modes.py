"""The service modes of `bench_scale.py`: the `rest` gates, the store's `reopen`, `incremental` and
`scan` costs, `forget`, the brain (`brain`, `clients`, `failover`) and the `prefetch` latency.
Each prints one `<mode>: ...` line: a number, or "not available" until the feature it measures
exists (detected by import)."""

from __future__ import annotations

import importlib.util
import json
import os
import statistics
import subprocess
import sys
import threading
import time
from datetime import UTC, date, datetime
from pathlib import Path

from bench_scale_env import (
    HERE,
    REAL_HOME,
    _child,
    _machine,
    _memory,
    _vault,
)
from bench_scale_vault import GRAPH, RICH, _fill, _queries

# ---- the rest at 50k -------------------------------------------------------------

REST_GATES = {  # seconds at 50,000 pages (docs/benchmarks/scale.md, "The rest at 50k")
    # about 1.5x a run on a loaded box. The
    # dashboard's is the first layout of the brain (98 s measured since the layout change, a
    # rebuild 53 s): see the doc.
    # lint_s and night_lint_s: 1.5x their measured runs (39 s and 42 s)
    "dashboard_s": 150.0,
    "today_s": 8.0,
    "rollups_s": 35.0,
    "rollups_noop_s": 0.5,
    "lint_s": 60.0,
    "night_lint_s": 65.0,
    "night_edges_s": 100.0,
}


def _med(fn, reps: int = 3, slow_s: float = 20.0) -> float:
    """Median of `reps` runs; one run when the first is over `slow_s` (50k builds take minutes)."""
    xs = []
    for _ in range(reps):
        t = time.perf_counter()
        fn()
        xs.append(time.perf_counter() - t)
        if xs[0] > slow_s:
            break
    return statistics.median(xs)


def rest_run(root: Path) -> dict:
    """A fresh process on a built vault: the dashboard build and render, Today.md's planner
    pass and render, the rollups (the first run writes; a second is the stamp check), lint, and
    the night's lint and edges passes (the ledger and event writes go to this synthetic vault).
    The brain pass needs vectors: it is timed by `home` and `brainmap`'s bench, not here."""
    from types import SimpleNamespace

    from keepfold import dashboard, lint, planner, render, rollups
    from keepfold.catalog import Catalog
    from keepfold.events import local_day
    from keepfold.night import lint as night_lint
    from keepfold.vault import Vault

    vault, now = Vault(root), datetime.now(UTC)
    out: dict = {}

    def dash():
        dashboard.render_dash_snapshot(dashboard.build(vault, now=now))

    out["dashboard_s"] = _med(dash)

    def today():
        day, cat = local_day(now), Catalog.load(vault)
        states, _ = planner.current_states(vault, day, cat)
        render.today_md(
            today=planner.today(vault, cat, states, now=now),
            assessments=planner.assessments(vault),
            as_of=day,
            cues=planner.last_questions(vault),
            deadlines=planner.deadlines(vault, day),
            overdue=planner.overdue_plans(vault, day),
            applications=planner.applications(vault, day),
        )

    out["today_s"] = _med(today)

    t = time.perf_counter()
    out["rollups_written"] = (rollups.run(vault) or {}).get("written", 0)
    out["rollups_s"] = time.perf_counter() - t
    out["rollups_noop_s"] = _med(lambda: rollups.run(vault))

    out["lint_s"] = _med(lambda: lint.lint_report(vault))
    app = SimpleNamespace(root=root)
    t = time.perf_counter()
    night_lint.run(app, time.monotonic() + 1e6)
    out["night_lint_s"] = time.perf_counter() - t
    from keepfold import edge_history

    t = time.perf_counter()
    edge_history.run(app, time.monotonic() + 1e6)
    out["night_edges_s"] = time.perf_counter() - t
    return {**out, **_memory()}


def bench_rest(tmp: Path, pages: int, tmp_root: str | None) -> None:
    """--rich recommended. One size: the vault, an index build (its own process, which saves the
    snapshot the dashboard reads), then `rest_run`; rows and gates (50k)."""
    root = _vault(tmp)
    t = time.perf_counter()
    _fill(root, pages)
    print(f"  wrote {pages} pages in {time.perf_counter() - t:.1f} s")
    _child("baseline-build", _flags(root, tmp_root))
    r = _child("rest-run", _flags(root, tmp_root))
    for k, gate in REST_GATES.items():
        verdict = "" if pages < 50_000 else ("  ok" if r[k] <= gate else "  MISS")
        print(f"rest: {pages:>6} {k:<16}{r[k]:9.2f} s  (gate {gate:g} s at 50k){verdict}")
    out = HERE.parent / ".bench"
    out.mkdir(exist_ok=True)
    (out / f"rest-{pages}.json").write_text(
        json.dumps(
            {
                "pages": pages,
                "rich": RICH["on"],
                "gates": REST_GATES,
                **r,
                "machine": _machine(),
                "date": date.today().isoformat(),
            },
            indent=1,
        )
        + "\n",
        encoding="utf-8",
    )


# ---- the persistent-index modes ----------------------------------------------------------


def _need(mode: str, *mods: str) -> bool:
    """False, after printing "not available", while any of keepfold's `mods` does not exist."""
    missing = [m for m in mods if importlib.util.find_spec(f"keepfold.{m}") is None]
    if missing:
        print(f"{mode}: not available (no keepfold.{', keepfold.'.join(missing)} yet)")
    return not missing


def _flags(root: Path, tmp_root: str | None) -> list[str]:
    return (
        ["--vault", str(root)]
        + (["--tmp", tmp_root] if tmp_root else [])
        + (["--graph"] if GRAPH["on"] else [])
    )


def _paths_in(x):
    """Every non-blank string in a loaded config (nested too), as a resolved path."""
    if isinstance(x, str):
        if x.strip():
            yield Path(os.path.expanduser(x)).resolve()
    elif isinstance(x, dict):
        for y in x.values():
            yield from _paths_in(y)
    elif isinstance(x, list):
        for y in x:
            yield from _paths_in(y)


def _existing(vault: Path) -> Path:
    """--vault DIR for `incremental` and `brain`: exit unless it is a folder that is not under
    the real ~/.keepfold nor a path named in its config.yaml (read to compare, never printed)."""
    root = vault.resolve()
    home = (REAL_HOME / ".keepfold").resolve()
    named = {home}
    cfg = home / "config.yaml"
    if cfg.is_file():
        from ruamel.yaml import YAML

        named |= set(_paths_in(YAML(typ="safe").load(cfg.read_text(encoding="utf-8"))))
    if any(root == n or n in root.parents or root in n.parents for n in named):
        raise SystemExit("--vault: refused, that is under ~/.keepfold or a vault its config names")
    if not root.is_dir():
        raise SystemExit(f"--vault: {root} is not a folder")
    print(
        f"using the existing vault {root}: no writes except the incremental edits "
        "(each edited page is restored byte for byte)"
    )
    return root


def _built(tmp: Path, pages: int, vault: Path | None = None):
    """The scale vault written here (or --vault, as is) and its Index built; (Vault, Index)."""
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.vault import Vault

    if vault is not None:
        root = _existing(vault)
    else:
        root = _vault(tmp)
        _fill(root, pages)
    v = Vault(root)
    return v, Index(v, Catalog.load(v))


def _kind(i: int) -> str:
    return "note" if i % 2 else "resource"  # as scale_vault's


def bench_scan(tmp: Path, pages: int, tmp_root: str | None) -> None:
    """Index.refresh() on an unchanged vault: the stat scan alone (no store needed today)."""
    _, index = _built(tmp, pages)
    xs = []
    for _ in range(5):
        t = time.perf_counter()
        index.refresh()
        xs.append((time.perf_counter() - t) * 1000)
    print(
        f"scan: pages={pages} refresh_ms_median={statistics.median(xs):.1f} "
        f"min={min(xs):.1f} max={max(xs):.1f}"
    )


CHECK_WAIT_S = 300.0  # the longest wait for the store's startup check


CHECK_DELAY = {"s": None}  # --check-delay: IndexStore.CHECK_DELAY_S for this run (tests)


def _checking(index) -> bool:
    t = getattr(index._store, "_check_thread", None)
    return t is not None and t.is_alive()


def _wait_for_check(index) -> None:
    """Wait (at most CHECK_WAIT_S) for the store's startup check, and say how long it took."""
    if not _checking(index):
        return
    t = time.perf_counter()
    index._store._check_thread.join(CHECK_WAIT_S)
    end = "ended" if not _checking(index) else f"still running after {CHECK_WAIT_S:.0f} s"
    print(f"waited {time.perf_counter() - t:.1f} s for the store's startup check ({end})")


def bench_incremental(
    tmp: Path, pages: int, tmp_root: str | None, vault: Path | None = None
) -> None:
    """Edit one page through the vault (set_field), then time `refresh(scan=False)` (the MCP path
    for a page this process wrote) and the next find. Refreshes that ran while the store's
    startup check was going are reported apart; the rest wait until it ended."""
    if CHECK_DELAY["s"] is not None:
        from keepfold import index_store

        index_store.CHECK_DELAY_S = CHECK_DELAY["s"]
    v, index = _built(tmp, pages, vault)
    q = _queries(1)[0]
    index.find(q)
    refresh, in_check, find, undo = [], [], [], []

    def edit(k: int) -> bool:
        i = (pages // 7) * (k + 1) % pages
        kind, pid = (
            ("note", RICH["notes"][i % len(RICH["notes"])])
            if RICH["on"]
            else (_kind(i), f"page-{i}")
        )
        if not v.path_for(kind, pid).is_file():
            return False
        path = v.path_for(kind, pid)
        undo.append((path, path.read_bytes()))
        v.set_field(kind, pid, "summary", f"edit {k}")
        return True

    def step(k: int, into: list) -> None:
        if not edit(k):
            return
        t = time.perf_counter()
        n = index.refresh(scan=False)
        into.append((time.perf_counter() - t) * 1000)
        assert n >= 1, "the edit is seen"
        t = time.perf_counter()
        index.find(q)
        find.append((time.perf_counter() - t) * 1000)

    try:
        k = 0
        while _checking(index) and k < 5:  # they run while the check does
            step(k, in_check)
            k += 1
        _wait_for_check(index)
        for j in range(5):
            step(k + j, refresh)
    finally:
        for path, old in reversed(undo):  # the exact bytes back, atomically, as the vault writes
            v._atomic_write(path, old)
        index.refresh(scan=False)  # the store reads the restored pages back (tracked writes)
    if not refresh:
        print("incremental: not available (no page-N pages to edit in the vault)")
        return
    ic = f"{statistics.median(in_check):.1f}" if in_check else "n/a"
    print(
        f"incremental: pages={pages} refresh_ms_median={statistics.median(refresh):.1f} "
        f"in_check_refresh_ms_median={ic} find_ms_median={statistics.median(find):.1f}"
    )


def reopen_run(root: Path) -> dict:
    """A fresh process: import + open the store + first find."""
    t = time.perf_counter()
    from keepfold.mcp_server import Keepfold
    from keepfold.vault import Vault

    Keepfold(Vault(root)).keepfold_find(_queries(1)[0])
    return {"reopen_s": time.perf_counter() - t}


def bench_reopen(tmp: Path, pages: int, tmp_root: str | None) -> None:
    if not _need("reopen", "index_store"):
        return
    root = _vault(tmp)
    _fill(root, pages)
    _child("baseline-build", _flags(root, tmp_root))  # builds the store
    r = _child("reopen-run", _flags(root, tmp_root))
    print(f"reopen: pages={pages} reopen_s={r['reopen_s']:.2f}")


FORGET_N = 100


def _marker_bytes(root: Path, marker: bytes) -> int:
    return sum(p.read_bytes().count(marker) for p in (root / ".keepfold").rglob("*") if p.is_file())


def forget_run(root: Path, loop: bool = True) -> dict:
    """A fresh process: plant a marker word in FORGET_N pages for a batch and another in FORGET_N
    more for a loop of single forgets (the temp vault only), index them, forget the first
    through `forget.batch` (the gate: `forget_s`) and the others one by one through
    `forget.forget` (`forget_loop_s`, for information; `loop` False skips it), then count each
    marker's bytes left in .keepfold (`leftover`, the two summed)."""
    from keepfold import forget
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.vault import Vault

    v = Vault(root)
    marks = (b"zqxforgetmarker", b"zqxloopmarker")
    groups = (range(FORGET_N), range(FORGET_N, 2 * FORGET_N if loop else FORGET_N))
    for mark, ids in zip(marks, groups, strict=True):
        for i in ids:
            path = root / f"{_kind(i)}s" / f"page-{i}.md"
            path.write_text(
                path.read_text(encoding="utf-8") + f"\n{mark.decode()}\n", encoding="utf-8"
            )
    Index(v, Catalog.load(v))  # the markers are in the store now
    t = time.perf_counter()
    forget.batch(v, [f"page-{i}" for i in groups[0]])
    out = {"forget_s": time.perf_counter() - t, "leftover": _marker_bytes(root, marks[0])}
    if loop:
        t = time.perf_counter()
        for i in groups[1]:
            forget.forget(v, f"page-{i}")
        out["forget_loop_s"] = time.perf_counter() - t
        out["leftover"] += _marker_bytes(root, marks[1])
    return out


def bench_forget(tmp: Path, pages: int, tmp_root: str | None, loop: bool = True) -> None:
    if not _need("forget", "index_store"):
        return
    if RICH["on"]:
        print("forget: not available with --rich (it edits scale_vault's page-N pages)")
        return
    root = _vault(tmp)
    _fill(root, pages)
    _child("baseline-build", _flags(root, tmp_root))
    r = _child("forget-run", [*_flags(root, tmp_root), *([] if loop else ["--no-loop"])])
    print(
        f"forget: pages={pages} n={FORGET_N} forget_s={r['forget_s']:.2f} "
        + (f"forget_loop_s={r['forget_loop_s']:.2f} " if loop else "")
        + f"leftover_bytes={r['leftover']}"
    )


class McpClient:
    """A `keepfold mcp --vault` subprocess spoken to in JSON-RPC lines over stdio."""

    def __init__(self, root: Path):
        self.p = subprocess.Popen(
            [sys.executable, "-m", "keepfold", "mcp", "--vault", str(root)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            # the bench needs the brain; a test run's KEEPFOLD_NO_BRAIN=1 must not reach it
            env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), "KEEPFOLD_NO_BRAIN": ""},
        )
        self.n = 0
        self.call(
            "initialize",
            protocolVersion="2025-06-18",
            capabilities={},
            clientInfo={"name": "bench", "version": "0"},
        )
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _send(self, msg: dict) -> None:
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

    def call(self, method: str, **params) -> dict:
        self.n += 1
        self._send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        while line := self.p.stdout.readline():
            msg = json.loads(line)
            if msg.get("id") == self.n:
                return msg
        raise RuntimeError("the MCP server closed its output")

    def find(self, q: str) -> dict:
        return self.call("tools/call", name="keepfold_find", arguments={"query": q})

    def close(self) -> None:
        self.p.stdin.close()
        try:
            self.p.wait(10)
        except subprocess.TimeoutExpired:
            self.p.kill()


def _first_find(root: Path) -> tuple[float, McpClient]:
    """Spawn to the first keepfold_find answer, seconds; the client stays open."""
    t = time.perf_counter()
    c = McpClient(root)
    assert "error" not in c.find(_queries(1)[0]), "keepfold_find answers"
    return time.perf_counter() - t, c


def bench_brain(tmp: Path, pages: int, tmp_root: str | None, vault: Path | None = None) -> None:
    if not _need("brain", "brain_host", "mcp_proxy"):
        return
    if vault is not None:  # its store is used as it is; no build
        root = _existing(vault)
    else:
        root = _vault(tmp)
        _fill(root, pages)
        _child("baseline-build", _flags(root, tmp_root))
    cold, first = _first_find(root)  # no brain yet: the proxy starts one
    warm, second = _first_find(root)  # the first client's brain is up
    for c in (second, first):
        c.close()
    print(f"brain: pages={pages} cold_s={cold:.2f} warm_s={warm:.2f}")


def _kill_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    else:
        os.kill(pid, 9)


def bench_failover(tmp: Path, pages: int, tmp_root: str | None) -> None:
    """Kill the brain under a live proxy session; seconds from the kill to the next
    keepfold_find that answers (the proxy starts a cold brain on the same store)."""
    if not _need("failover", "brain_host", "mcp_proxy"):
        return
    root = _vault(tmp)
    _fill(root, pages)
    _child("baseline-build", _flags(root, tmp_root))
    q = _queries(1)[0]
    _, c = _first_find(root)
    pid = _brain_pid()
    assert pid, "the brain's discovery file is under ~/.keepfold/brains"
    t = time.perf_counter()
    _kill_tree(pid)
    errors = 0
    while "error" in (got := c.find(q)):  # one JSON-RPC error if the call raced the death
        errors += 1
        assert errors < 3, got
    took = time.perf_counter() - t
    assert "error" not in got["result"].get("structuredContent", {}), got
    c.close()
    print(f"failover: pages={pages} recovery_s={took:.2f} errors={errors}")


def _stop_brain(root: Path) -> None:
    """Ask the brain the proxies started on `root` to yield and wait for it (it holds files in
    the temp HOME; left alone it runs 20 minutes)."""
    pid = _brain_pid()
    if pid is None:
        return
    from keepfold import brain_client, pids

    if (c := brain_client.connect(root)) is not None:
        with c:
            c.request({"op": "yield"})
    end = time.monotonic() + 15
    while pids.alive(pid) and time.monotonic() < end:
        time.sleep(0.1)


def _brain_pid() -> int | None:
    for f in (Path.home() / ".keepfold" / "brains").glob("*.json"):
        return json.loads(f.read_text(encoding="utf-8")).get("pid")
    return None


def bench_clients(tmp: Path, pages: int, tmp_root: str | None) -> None:
    if not _need("clients", "brain_host", "mcp_proxy"):
        return
    if sys.platform != "win32":
        print("clients: not available (memory counters are Windows only)")
        return
    sys.path.insert(0, str(HERE))
    from memory_probe import usage

    root = _vault(tmp)
    _fill(root, pages)
    _child("baseline-build", _flags(root, tmp_root))
    q = _queries(1)[0]

    def peak(clients, pid):
        # shortcut: the max of samples after each find, not the counters' own peaks; take
        # those (GetProcessMemoryInfo peak fields) if a spike between samples ever matters
        ws = pv = 0.0
        for _ in range(5):
            for c in clients:
                c.find(q)
                _, w, p = usage(pid)
                ws, pv = max(ws, w), max(pv, p)
        return ws, pv

    _, first = _first_find(root)
    pid = _brain_pid()
    assert pid, "the brain's discovery file is under ~/.keepfold/brains"
    one = peak([first], pid)
    others = [_first_find(root)[1] for _ in range(2)]
    three = peak([first, *others], pid)
    for c in (*others, first):
        c.close()
    print(
        f"clients: pages={pages} one_ws_mb={one[0]:.0f} one_private_mb={one[1]:.0f} "
        f"three_ws_mb={three[0]:.0f} three_private_mb={three[1]:.0f} "
        f"private_ratio={three[1] / one[1]:.2f}"
    )


def _latency_stats(xs: list[float]) -> dict:
    """The median, p75 and p95 (ms) of `xs`, and how many there are."""
    return {
        "p50_ms": statistics.median(xs),
        "p75_ms": statistics.quantiles(xs, n=4)[2],
        "p95_ms": statistics.quantiles(xs, n=20)[18],
        "n": len(xs),
    }


def prefetch_lat(root: Path, n: int) -> dict:
    """In this process: `keepfold_prime(prompt, related_only=true)` through the brain's
    server (`build_server(..., call_lock=...)`, so its cache) with the SDK's in-memory client,
    for `n` prompts, each timed as a miss (cache empty) and as a hit (`prefetch._run` first, as
    the brain does after the hook's answer). Asserts every timed hit computed no selection and
    gave the miss's result. No embedder is loaded (as `baseline_run`'s prime), so the search is
    its keyword arm."""
    import anyio
    from mcp import Client
    from mcp.types import Implementation

    from keepfold import brain_mcp, mcp_server, prefetch
    from keepfold.tools.prime import PrimeTools
    from keepfold.vault import Vault

    settle, prefetch.SETTLE_S = prefetch.SETTLE_S, 0.0
    computed = []
    real = PrimeTools._prime_select

    def counted(self, *a, **k):
        computed.append(1)
        return real(self, *a, **k)

    PrimeTools._prime_select = counted
    prompts = [f"what do I know about {q}?" for q in _queries(n + 1)]
    server = mcp_server.build_server(Vault(root), "owner", None, call_lock=brain_mcp.CALL_LOCK)
    out: dict = {}

    def prefetched(p):
        assert prefetch._BUSY.acquire(blocking=False)
        prefetch._run(root, "claude-code", p, True)  # releases _BUSY

    async def main():
        async with Client(server, client_info=Implementation(name="claude-code", version="1")) as c:

            async def call(p):
                t = time.perf_counter()
                r = await c.call_tool("keepfold_prime", {"prompt": p, "related_only": True})
                return (time.perf_counter() - t) * 1000, r.structured_content

            await call(prompts[0])  # the core's index ready, modules loaded
            # start-up work of a new store: not a call's cost, and a thread on the GIL it shares
            # (the format stamp, catalog sync, embedder, the name keys' fill)
            late = [
                server.keepfold.stamping,
                server.keepfold.warming,
                *(t for t in threading.enumerate() if t.name == "keepfold-graph-fill"),
            ]
            for th in late:
                if th is not None:
                    await anyio.to_thread.run_sync(th.join, 300)
            t = time.perf_counter()
            await anyio.to_thread.run_sync(prefetched, prompts[0])
            out["first_prefetch_s"] = time.perf_counter() - t  # builds the prefetch core too
            miss, hit = [], []
            for p in prompts[1:]:
                prefetch.CACHE.clear()
                ms, want = await call(p)
                miss.append(ms)
                await anyio.to_thread.run_sync(prefetched, p)  # a fresh entry for the hit
                before = len(computed)
                ms, got = await call(p)
                hit.append(ms)
                assert len(computed) == before, "a prefetched call must compute nothing"
                assert got == want, "a hit is the miss's result"
            out["miss"], out["hit"] = _latency_stats(miss), _latency_stats(hit)

    try:
        anyio.run(main)
    finally:
        PrimeTools._prime_select, prefetch.SETTLE_S = real, settle
    return out


def bench_prefetch(tmp: Path, pages: int, tmp_root: str | None, n: int = 40) -> None:
    root = _vault(tmp)
    _fill(root, pages)
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.vault import Vault

    Index(Vault(root), Catalog.load(Vault(root)))  # the store a brain starts from
    r = prefetch_lat(root, n)
    print(
        f"prefetch: pages={pages} first_prefetch_s={r['first_prefetch_s']:.2f} "
        + " ".join(
            f"{k}_{m}={r[k][m]:.1f}"
            for k in ("hit", "miss")
            for m in ("p50_ms", "p75_ms", "p95_ms")
        )
    )


LIVE_MODES = {
    "reopen": bench_reopen,
    "incremental": bench_incremental,
    "scan": bench_scan,
    "brain": bench_brain,
    "clients": bench_clients,
    "forget": bench_forget,
    "failover": bench_failover,
    "rest": bench_rest,
    "prefetch": bench_prefetch,
}
