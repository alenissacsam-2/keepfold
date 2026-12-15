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

  baseline (R53) a vault of --pages synthetic pages (`scale_vault`: a Zipf vocabulary, so a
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
  R71 modes (each prints one `<mode>: ...` line: a number, or "not available" until the feature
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
    prefetch     R56: `keepfold_prime(related_only=true)` as an MCP tool call in the brain
                 (build_server with the brain's call lock, the SDK's in-memory client): request in
                 to result out, p50 / p75 / p95 when keepfold.prefetch had computed it (a hit) and
                 when it had not (a miss), over --queries prompts; the first prefetch's time too
  --pages 1000000 needs --tmp (or KEEPFOLD_BENCH_TMP) on D:; the generator streams its pages.

To compare with an older checkout: `git archive <rev> src | tar -x -C build/old`, then run
this with PYTHONPATH=build/old/src.
"""

from __future__ import annotations

import argparse
import ctypes
import importlib.util
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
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


def bench_vectors(tmp: Path, notes: int) -> None:
    from keepfold import semantic
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.vault import Vault

    root = _vault(tmp)
    rng = np.random.default_rng(1)
    (root / "resources").mkdir(exist_ok=True)
    for i in range(notes):
        (root / "resources" / f"bench-{i}.md").write_text(
            f'---\ntitle: "bench {i}"\nkind: resource\n---\n# bench {i}\n\n{_page(rng, 8300)}',
            encoding="utf-8",
        )
    v = Vault(root)
    index = timed("index build", lambda: Index(v, Catalog.load(v)))
    embed = FastEmbed()
    ids, page, start, m = timed(
        "first build (all chunks)", lambda: semantic.vectors(index, embed, DIM)
    )
    print(
        f"  {len(ids)} pages, {len(m)} chunks; on disk "
        + ", ".join(
            f"{p.name} {p.stat().st_size / 1e6:.0f} MB"
            for p in sorted((root / ".keepfold").glob("vectors*"))
            if p.is_file()
        )
    )
    q = np.asarray(embed(["query"])[0], np.float32)

    def query():
        ids, page, start, m = semantic.vectors(
            index, embed, DIM, semantic.RECALL_BUDGET, heads=semantic.HEAD_BUDGET
        )
        return semantic.best_chunks(page, start, m @ q, len(ids))

    timed("query (vector part, warm)", query, repeat=3)
    (root / "resources" / "bench-new.md").write_text(
        f'---\ntitle: "bench new"\nkind: resource\n---\n# new\n\n{_page(rng, 8300)}',
        encoding="utf-8",
    )
    index = Index(v, Catalog.load(v))
    before = embed.texts
    timed("add one page", lambda: semantic.vectors(index, embed, DIM))
    print(f"  ({embed.texts - before} chunks embedded for it)")
    semantic._MEM.clear()
    timed("cold start (first query)", query)


# ---- vault --------------------------------------------------------------------------------


def bench_vault(tmp: Path, pages: int) -> None:
    """A --pages vault of synthetic notes and resources (~1.5 KB each, linked in chains of
    ten); then the index build, a warm find and a read. --keep leaves it for other runs."""
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.vault import Vault

    root = _vault(tmp)
    rng = np.random.default_rng(2)

    def write():
        for d in ("notes", "resources"):
            (root / d).mkdir(exist_ok=True)
        for i in range(pages):
            kind = "note" if i % 2 else "resource"
            link = f'related: ["[[page-{i - 1}]]"]\n' if i % 10 else ""
            (root / f"{kind}s" / f"page-{i}.md").write_text(
                f'---\nid: page-{i}\ntitle: "Page {i}"\nkind: {kind}\n{link}---\n'
                f"# Page {i}\n\n{_page(rng, 1500)}",
                encoding="utf-8",
            )

    timed(f"write {pages} pages", write)
    v = Vault(root)
    index = timed("index build", lambda: Index(v, Catalog.load(v)))
    hits = timed("find 'heap cache' (warm)", lambda: index.find("heap cache"), repeat=3)
    assert hits, "the synthetic pages hold every query word"
    timed("read one page", lambda: index.read(f"page-{pages // 2}"), repeat=3)
    print(f"  vault at {root}")


# ---- browse -------------------------------------------------------------------------------


def bench_browse(tmp: Path, visits: int) -> None:
    sys.path.insert(0, str(TESTS))
    from test_browse_perf import NOW, STEPS, Embed, heavy_history

    from keepfold.browse import Settings, build, sources, store
    from keepfold.vault import Vault

    root = _vault(tmp)
    for d in ("notes", "resources"):
        (root / d).mkdir(exist_ok=True)
    for hub, word in (("chess", "chess"), ("cooking", "cooking recipe")):
        (root / "notes" / f"{hub}.md").write_text(
            f'---\ntitle: "{hub.title()} hub"\nkind: note\nnote_type: structure\n'
            f'tags: ["topic"]\nrelated: []\n---\n# {hub.title()}\n',
            encoding="utf-8",
        )
        for k in range(3):
            (root / "resources" / f"{hub}-{k}.md").write_text(
                f'---\ntitle: "{hub} page {k}"\nkind: resource\nrelated: ["[[{hub}]]"]\n---\n'
                f"# {hub} page\n\n{word} {word}\n",
                encoding="utf-8",
            )
    local = tmp / "local"
    hist = heavy_history(
        local / "Google" / "Chrome" / "User Data" / "Default" / "History",
        n=visits,
        n_sites=5000,
        days=365,
    )
    settings = Settings(visible_to_claude=True, hidden_from_claude=("adult",))
    v = Vault(root)
    srcs = sources.discover(local, tmp / "roaming")
    embed = Embed(per_text=0)
    store.migrate(v, settings=settings)  # as the app's job: the store holds the site pages

    def run(now):
        return build.run(
            v,
            srcs,
            settings,
            embed=embed,
            runner=None,
            tz=UTC,
            now=now,
            summaries=False,
            keep_local=False,
            ask=False,
        )

    rep = timed(f"first import ({visits} visits)", lambda: run(NOW))
    print(
        f"  {rep.get('visits_new')} new, sites {rep.get('sites_visible')} visible "
        f"{rep.get('sites_hidden')} hidden"
    )
    timed("nothing new", lambda: run(NOW))
    heavy_history(hist, n=50, start_id=10 * visits, days=9 / 1440, end=NOW + timedelta(minutes=10))
    took: Counter = Counter()
    for mod, name in STEPS:
        fn = getattr(mod, name)

        def wrapped(*a, _fn=fn, _name=name, **k):
            t = time.perf_counter()
            try:
                return _fn(*a, **k)
            finally:
                took[_name] += time.perf_counter() - t

        setattr(mod, name, wrapped)
    rep = timed("live read, 50 new visits", lambda: run(NOW + timedelta(minutes=10)))
    assert rep["visits_new"], rep  # not == 50: "new" counts changed rows, random URLs can drop
    for k, s in took.most_common():
        if s >= 0.005:
            print(f"    {k:<32}{s:8.3f} s")


# ---- home and brain -----------------------------------------------------------------------


def _store_home_vectors(root: Path, vecs: dict, dim: int) -> None:
    """Write the page vectors into the vault's vector cache, one chunk each."""
    import hashlib
    from contextlib import closing

    from keepfold import vecstore
    from keepfold.semantic import CACHE

    with closing(vecstore.connect(root / CACHE)) as con:
        vecstore.prepare(con, {"model": "fake", "dim": dim})
        vecstore.put(
            con,
            {
                i: (
                    hashlib.md5(np.asarray(v).tobytes()).hexdigest(),
                    True,
                    np.zeros(1, np.int32),
                    np.asarray(v, np.float32)[None],
                )
                for i, v in vecs.items()
            },
        )


def home_vault(root: Path, pages: int, dim: int = DIM) -> None:
    """A vault of about `pages` pages shaped like a real one: topic hubs of uneven size (the
    big ones split into groups), pages in 4 sub-topics each and chained by links, 8 % unsorted
    chats (the ring), journal days, a few unfiled pages and 5 % with no vector."""
    rng = np.random.default_rng(4)
    for d in ("notes", "resources", "journal"):
        (root / d).mkdir(exist_ok=True)

    def unit(v):
        return v / np.linalg.norm(v, axis=-1, keepdims=True)

    def note(folder, i, fields, body):
        fm = "".join(f"{k}: {v}\n" for k, v in fields.items())
        (root / folder / f"{i}.md").write_text(f"---\n{fm}---\n{body}", encoding="utf-8")

    # at most 60: 160 touching topics hang brainmap._geometry's colour pass (an open bug)
    topics = min(60, max(8, pages // 125))
    chats, days = pages * 8 // 100, min(365, pages // 100)
    loose = pages * 3 // 100
    share = 1 / np.arange(1, topics + 1) ** 0.7
    size = np.maximum(
        3, (share / share.sum() * (pages - topics - chats - days - loose)).astype(int)
    )
    family = unit(rng.normal(size=((topics + 2) // 3, dim)))
    cent = unit(family[np.arange(topics) // 3] + 0.5 * unit(rng.normal(size=(topics, dim))))
    vecs, n = {}, 0
    for k in range(topics):
        note(
            "notes",
            f"hub-{k}",
            {"kind": "note", "title": f'"Topic {k}"', "tags": "[topic]"},
            f"# Topic {k}\n\n{_page(rng, 400)}",
        )
        vecs[f"hub-{k}"] = cent[k]
        subs = unit(cent[k] + 0.6 * unit(rng.normal(size=(4, dim))))
        for i in range(size[k]):
            rel = f'"[[hub-{k}]]"' + (f', "[[p-{k}-{i - 1}]]"' if i % 2 else "")
            note(
                "notes",
                f"p-{k}-{i}",
                {"kind": "note", "title": f'"Page {k} {i}"', "related": f"[{rel}]"},
                f"# Page {k} {i}\n\n{_page(rng, 1200)}",
            )
            if rng.random() > 0.05:
                vecs[f"p-{k}-{i}"] = unit(subs[i % 4] + 0.3 * unit(rng.normal(size=dim)))
            n += 1
    for i in range(chats):
        note(
            "resources",
            f"chat-{i}",
            {"kind": "resource", "title": f'"Chat {i}"'},
            f"Timeline: [[2026-03-01]] · Source: Gemini · Date: 2026-03-05\n{_page(rng, 1200)}",
        )
        vecs[f"chat-{i}"] = unit(cent[i % topics] + 0.3 * unit(rng.normal(size=dim)))
    for i in range(days):
        d = (date(2026, 11, 30) - timedelta(days=i)).isoformat()
        note("journal", d, {"kind": "journal"}, _page(rng, 600))
        vecs[d] = unit(rng.normal(size=dim))
    for i in range(loose):
        note("notes", f"loose-{i}", {"kind": "note", "title": f'"Loose {i}"'}, _page(rng, 800))
        vecs[f"loose-{i}"] = unit(rng.normal(size=dim))
    _store_home_vectors(root, vecs, dim)
    print(
        f"  {topics} topics, {n} topic pages, {chats} chats, {days} days, {loose} unfiled, "
        f"{len(vecs)} vectors"
    )


def _home_once(root: Path, edit: bool, miss: bool) -> dict:
    """One app start in this process: the first home (`cold`, the brain's share of it apart;
    `miss`: with no stored brain blob, as after a change while the app was closed), the same
    home again (`warm`), then (`edit`) one page saved and the home after it, and that page
    embedded again and the home after it (`embed`)."""
    import json

    from keepfold import brainmap
    from keepfold.home import HomeCache
    from keepfold.vault import Vault

    if miss:
        (root / getattr(brainmap, "BLOB", ".keepfold/brain-blob.json")).unlink(missing_ok=True)

    took = {"brain": 0.0}
    real = brainmap.build

    def build(*a, **k):
        t = time.perf_counter()
        try:
            return real(*a, **k)
        finally:
            took["brain"] += time.perf_counter() - t

    brainmap.build = build
    cache = HomeCache(Vault(root))
    t = time.perf_counter()
    home = cache.get(False)
    out = {"cold": time.perf_counter() - t, "cold_brain": took["brain"]}
    t = time.perf_counter()
    json.dumps(home)
    out["json"] = time.perf_counter() - t
    t = time.perf_counter()
    cache.get(False)
    out["warm"] = time.perf_counter() - t
    if edit:
        p = root / "notes" / "p-0-1.md"
        p.write_text(p.read_text(encoding="utf-8") + "\nedited\n", encoding="utf-8")
        took["brain"] = 0.0
        t = time.perf_counter()
        cache.get(False)
        out["edit"], out["edit_brain"] = time.perf_counter() - t, took["brain"]
        # the page embedded again, as the app's background embedding saves it: a new vector
        import hashlib
        from contextlib import closing

        from keepfold import vecstore
        from keepfold.semantic import CACHE

        with closing(vecstore.connect(root / CACHE)) as con:
            v = vecstore.heads(con, DIM)
            i = v[0].index("p-0-1")
            u = v[1][i] + np.float32(0.01) * np.roll(v[1][i], 1)
            vecstore.put(
                con,
                {
                    "p-0-1": (
                        hashlib.md5(u.tobytes()).hexdigest(),
                        True,
                        np.zeros(1, np.int32),
                        (u / np.linalg.norm(u))[None],
                    )
                },
            )
        took["brain"] = 0.0
        t = time.perf_counter()
        cache.get(False)
        out["embed"], out["embed_brain"] = time.perf_counter() - t, took["brain"]
    out["pages"] = len(home["pages"])
    return out


def bench_home(tmp: Path, pages: int, runs: int, vault: Path | None, relayout: bool = True) -> None:
    """Home and its brain on a --pages vault (`home_vault`, or --vault from an earlier --keep),
    each app start a fresh process: the first layout (no stored layout; --no-relayout skips
    it), then `runs` pairs of starts with the layout stored, each the first home (cold: after
    a change while the app was closed, then with nothing changed since the last start), the
    same home again (warm) and the home after one page is saved (edit) and embedded (embed)."""
    import json
    import subprocess

    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.vault import Vault

    root = vault or _vault(tmp)
    if vault is None:
        timed(f"write ~{pages} pages", lambda: home_vault(root, pages))
    # as the app keeps it: the home's first build reads unchanged notes from its snapshot
    if not (root / ".keepfold" / "index-snapshot.json").is_file():
        timed("search index (its snapshot)", lambda: Index(Vault(root), Catalog.load(Vault(root))))
    layout = root / ".keepfold" / "brain-layout.json"

    def start(*flags):
        r = subprocess.run(
            [sys.executable, __file__, "home-once", "--vault", str(root), *flags],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
        )
        if r.returncode:
            raise SystemExit(r.stderr)
        return json.loads(r.stdout.strip().splitlines()[-1])

    if relayout:
        layout.unlink(missing_ok=True)
        first = start("--miss")
        print(
            f"  {first['pages']} pages; first layout: home {first['cold']:.2f} s "
            f"(brain {first['cold_brain']:.2f} s)"
        )
    got, miss = [], []
    for _ in range(runs):  # a start after a change while closed, then one with nothing changed
        miss.append(start("--miss"))
        got.append(start("--edit"))
        print("  run", json.dumps({"miss": miss[-1], "hit": got[-1]}))
    rows = [(k, [g[k] for g in got]) for k in ("cold", "cold_brain")]
    rows += [
        ("cold_miss", [g["cold"] for g in miss]),
        ("cold_miss_brain", [g["cold_brain"] for g in miss]),
    ]
    rows += [
        (k, [g[k] for g in got])
        for k in ("warm", "edit", "edit_brain", "embed", "embed_brain", "json")
    ]
    for k, xs in rows:
        xs = sorted(xs)
        print(f"  {k:<16}median {xs[len(xs) // 2]:7.3f} s  min {xs[0]:7.3f}  max {xs[-1]:7.3f}")
    print(f"  vault at {root}")


# ---- baseline (today's code, before the persistent index) --------------------------

DOCS = HERE.parent / "docs" / "benchmarks"
_SYL = "ka lo mi ne ru sa te vi zo ba de fi gu ho ja ku le mo nu pi".split()
VOCAB = np.array(sorted({a + b + c for a in _SYL for b in _SYL for c in _SYL}))[:4000]


GRAPH = {"on": False, "names": False}  # --graph / --names
_PLACE = "Bay Hall Lane Court Ridge Mill Quay Park Hill Row".split()


def scale_vault(root: Path, pages: int, seed: int = 3) -> None:
    """`pages` notes and resources of ~1.5 KB each (Zipf-drawn words from VOCAB, so a query
    word is common or rare as in real text), linked in chains of ten as `bench_vault`'s. Fast
    enough for --pages 1000000 (numpy draws, one write per page; ~6 ms a page on Windows)."""
    rng = np.random.default_rng(seed)
    for d in ("notes", "resources"):
        (root / d).mkdir(exist_ok=True)
    for i in range(pages):
        kind = "note" if i % 2 else "resource"
        link = f'related: ["[[page-{i - 1}]]"]\n' if i % 10 else ""
        words = VOCAB[(rng.zipf(1.2, 216) - 1) % len(VOCAB)]
        body = "\n".join(" ".join(words[j : j + 12]) for j in range(0, 216, 12))
        if GRAPH["names"]:  # --names: 6 capitalised two-word names a page, Zipf over 4,000 of them
            nm = (rng.zipf(1.3, 6) - 1) % 4000
            body += (
                "\nWe met "
                + ", ".join(f"{VOCAB[n].title()} {_PLACE[n % len(_PLACE)]}" for n in nm)
                + " again.\n"
            )
        (root / f"{kind}s" / f"page-{i}.md").write_text(
            f'---\nid: page-{i}\ntitle: "Page {i}"\nkind: {kind}\n{link}---\n'
            f"# Page {i}\n\n{body}\n",
            encoding="utf-8",
        )


RICH = {"on": False, "plant": None, "notes": []}  # --rich / --plant: scripts/gen_vault.py


def _fill(root: Path, pages: int) -> None:
    """The bench's vault: `scale_vault`'s, or with --rich gen_vault's (events, concepts, chats,
    mistakes, people, journal; --plant adds the search fixture corpus)."""
    if not RICH["on"]:
        scale_vault(root, pages)
        return
    sys.path.insert(0, str(HERE))
    import gen_vault

    RICH["notes"] = gen_vault.generate(root, pages, seed=3, plant=RICH["plant"])["notes"]


def bench_recall(tmp: Path, pages: int) -> None:
    """recall@50 and nDCG@10 of keepfold's hybrid recall (bge-small from .bench/models, or the
    folder KEEPFOLD_BENCH_MODELS names, exactly as bench_search loads it; HF_HUB_OFFLINE=1,
    so never a download) over a rich vault with the search fixture corpus planted in it, the
    fixture's questions (the 139 and the held-out 40; no-answer ones left out)."""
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


def _queries(n: int) -> list[str]:
    """n two-word queries of mid-frequency words (Zipf ranks 20-400): each matches some pages."""
    rng = np.random.default_rng(5)
    return [f"{VOCAB[a]} {VOCAB[b]}" for a, b in rng.integers(20, 400, (n, 2))]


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


def _lat(fn, items) -> dict:
    """One warm-up call, then each item timed: p50 and p95 in ms."""
    fn(items[0])
    xs = []
    for x in items[1:]:
        t = time.perf_counter()
        fn(x)
        xs.append((time.perf_counter() - t) * 1000)
    return {
        "p50_ms": statistics.median(xs),
        "p95_ms": statistics.quantiles(xs, n=20)[18],
        "n": len(xs),
    }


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
    assert core.keepfold_find(qs[1]).get("hits"), "a mid-frequency query finds pages"
    out["find"] = _lat(core.keepfold_find, qs[1:])
    out["prime"] = _lat(lambda q: core.keepfold_prime(f"what do I know about {q}?"), qs[1:])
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


def _child(what: str, flags: list[str]) -> dict:
    """A fresh process of this script (`what`); its last stdout line is the JSON result."""
    r = subprocess.run(
        [sys.executable, __file__, what, *flags],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
    )
    if r.returncode:
        raise SystemExit(f"{what} failed:\n{r.stderr}")
    got = json.loads(r.stdout.strip().splitlines()[-1])
    print(f"  {what}: {json.dumps(got)}")
    return got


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


# ---- the rest at 50k -------------------------------------------------------------

REST_GATES = {  # seconds at 50,000 pages (docs/benchmarks/scale.md, "The rest at 50k")
    # about 1.5x the 11 Dec run on a loaded box; the plan's were 30, 10, 60, 2, 30, 40, 40. The
    # dashboard's is the first layout of the brain (98 s measured since the brain layout change, a rebuild 53 s):
    # see the doc.
    # lint_s and night_lint_s: 1.5x the T8d runs (39 s and 42 s)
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


# ---- the persistent-index modes ----------------------------------------------------------------------------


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
    """R71 G2: kill the brain under a live proxy session; seconds from the kill to the next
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


def _check_big(pages: int, tmp_root: str | None) -> None:
    """A big vault goes on D: (or, off Windows, in an explicit --tmp); never the system temp."""
    if pages >= 100_000 and not (tmp_root and Path(tmp_root).resolve().drive.upper() in ("D:", "")):
        raise SystemExit("--pages 100000 or more needs --tmp (or KEEPFOLD_BENCH_TMP) on D:")


def _latency_stats(xs: list[float]) -> dict:
    """The median, p75 and p95 (ms) of `xs`, and how many there are."""
    return {
        "p50_ms": statistics.median(xs),
        "p75_ms": statistics.quantiles(xs, n=4)[2],
        "p95_ms": statistics.quantiles(xs, n=20)[18],
        "n": len(xs),
    }


def prefetch_lat(root: Path, n: int) -> dict:
    """R56, in this process: `keepfold_prime(prompt, related_only=true)` through the brain's
    server (`build_server(..., call_lock=...)`, so its cache) with the SDK's in-memory client,
    for `n` prompts, each timed as a miss (cache empty) and as a hit (`prefetch._run` first, as
    the brain does after the hook's answer). Asserts every timed hit computed no selection and
    gave the miss's result. No embedder is loaded (as `baseline_run`'s prime), so the search is
    its keyword arm."""
    import anyio
    from mcp import Client
    from mcp.types import Implementation

    from keepfold import brain_mcp, mcp_server, prefetch
    from keepfold.mcp_tools.prime import PrimeTools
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


R71 = {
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


def _parse_args() -> argparse.Namespace:
    """The command line."""
    ap = argparse.ArgumentParser()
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
    return ap.parse_args()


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
        R71[args.what](tmp, args.pages, args.tmp, args.vault)
    elif args.what in simple:
        simple[args.what]()
    elif args.what in R71:
        R71[args.what](tmp, args.pages, args.tmp)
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
