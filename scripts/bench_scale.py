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

To compare with an older checkout: `git archive <rev> src | tar -x -C build/old`, then run
this with PYTHONPATH=build/old/src.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import time
from collections import Counter
from datetime import UTC, date, timedelta
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
TESTS = HERE.parent / "tests"
DIM = 384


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
            encoding="utf-8")
    v = Vault(root)
    index = timed("index build", lambda: Index(v, Catalog.load(v)))
    embed = FastEmbed()
    ids, page, start, m = timed("first build (all chunks)",
                                lambda: semantic.vectors(index, embed, DIM))
    print(f"  {len(ids)} pages, {len(m)} chunks; on disk "
          + ", ".join(f"{p.name} {p.stat().st_size / 1e6:.0f} MB"
                      for p in sorted((root / ".keepfold").glob("vectors*")) if p.is_file()))
    q = np.asarray(embed(["query"])[0], np.float32)

    def query():
        ids, page, start, m = semantic.vectors(index, embed, DIM, semantic.RECALL_BUDGET,
                                               heads=semantic.HEAD_BUDGET)
        return semantic.best_chunks(page, start, m @ q, len(ids))
    timed("query (vector part, warm)", query, repeat=3)
    (root / "resources" / "bench-new.md").write_text(
        f'---\ntitle: "bench new"\nkind: resource\n---\n# new\n\n{_page(rng, 8300)}',
        encoding="utf-8")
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
                f"# Page {i}\n\n{_page(rng, 1500)}", encoding="utf-8")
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
            f'tags: ["topic"]\nrelated: []\n---\n# {hub.title()}\n', encoding="utf-8")
        for k in range(3):
            (root / "resources" / f"{hub}-{k}.md").write_text(
                f'---\ntitle: "{hub} page {k}"\nkind: resource\nrelated: ["[[{hub}]]"]\n---\n'
                f"# {hub} page\n\n{word} {word}\n", encoding="utf-8")
    local = tmp / "local"
    hist = heavy_history(local / "Google" / "Chrome" / "User Data" / "Default" / "History",
                         n=visits, n_sites=5000, days=365)
    settings = Settings(visible_to_claude=True, hidden_from_claude=("adult",))
    v = Vault(root)
    srcs = sources.discover(local, tmp / "roaming")
    embed = Embed(per_text=0)
    store.migrate(v, settings=settings)  # as the app's job: the store holds the site pages

    def run(now):
        return build.run(v, srcs, settings, embed=embed, runner=None, tz=UTC, now=now,
                         summaries=False, keep_local=False, ask=False)
    rep = timed(f"first import ({visits} visits)", lambda: run(NOW))
    print(f"  {rep.get('visits_new')} new, sites {rep.get('sites_visible')} visible "
          f"{rep.get('sites_hidden')} hidden")
    timed("nothing new", lambda: run(NOW))
    heavy_history(hist, n=50, start_id=10 * visits, days=9 / 1440,
                  end=NOW + timedelta(minutes=10))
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

def home_vault(root: Path, pages: int, dim: int = DIM) -> None:
    """A vault of about `pages` pages shaped like a real one: topic hubs of uneven size (the
    big ones split into groups), pages in 4 sub-topics each and chained by links, 8 % unsorted
    chats (the ring), journal days, a few unfiled pages and 5 % with no vector."""
    import hashlib
    from contextlib import closing

    from keepfold import vecstore
    from keepfold.semantic import CACHE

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
    size = np.maximum(3, (share / share.sum() * (pages - topics - chats - days - loose))
                      .astype(int))
    family = unit(rng.normal(size=((topics + 2) // 3, dim)))
    cent = unit(family[np.arange(topics) // 3] + 0.5 * unit(rng.normal(size=(topics, dim))))
    vecs, n = {}, 0
    for k in range(topics):
        note("notes", f"hub-{k}", {"kind": "note", "title": f'"Topic {k}"', "tags": "[topic]"},
             f"# Topic {k}\n\n{_page(rng, 400)}")
        vecs[f"hub-{k}"] = cent[k]
        subs = unit(cent[k] + 0.6 * unit(rng.normal(size=(4, dim))))
        for i in range(size[k]):
            rel = f'"[[hub-{k}]]"' + (f', "[[p-{k}-{i - 1}]]"' if i % 2 else "")
            note("notes", f"p-{k}-{i}", {"kind": "note", "title": f'"Page {k} {i}"',
                                         "related": f"[{rel}]"},
                 f"# Page {k} {i}\n\n{_page(rng, 1200)}")
            if rng.random() > 0.05:
                vecs[f"p-{k}-{i}"] = unit(subs[i % 4] + 0.3 * unit(rng.normal(size=dim)))
            n += 1
    for i in range(chats):
        note("resources", f"chat-{i}", {"kind": "resource", "title": f'"Chat {i}"'},
             f"Timeline: [[2026-03-01]] · Source: Gemini · Date: 2026-03-05\n{_page(rng, 1200)}")
        vecs[f"chat-{i}"] = unit(cent[i % topics] + 0.3 * unit(rng.normal(size=dim)))
    for i in range(days):
        d = (date(2026, 11, 30) - timedelta(days=i)).isoformat()
        note("journal", d, {"kind": "journal"}, _page(rng, 600))
        vecs[d] = unit(rng.normal(size=dim))
    for i in range(loose):
        note("notes", f"loose-{i}", {"kind": "note", "title": f'"Loose {i}"'}, _page(rng, 800))
        vecs[f"loose-{i}"] = unit(rng.normal(size=dim))
    with closing(vecstore.connect(root / CACHE)) as con:
        vecstore.prepare(con, {"model": "fake", "dim": dim})
        vecstore.put(con, {i: (hashlib.md5(np.asarray(v).tobytes()).hexdigest(), True,
                               np.zeros(1, np.int32), np.asarray(v, np.float32)[None])
                           for i, v in vecs.items()})
    print(f"  {topics} topics, {n} topic pages, {chats} chats, {days} days, {loose} unfiled, "
          f"{len(vecs)} vectors")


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
            vecstore.put(con, {"p-0-1": (hashlib.md5(u.tobytes()).hexdigest(), True,
                                         np.zeros(1, np.int32), (u / np.linalg.norm(u))[None])})
        took["brain"] = 0.0
        t = time.perf_counter()
        cache.get(False)
        out["embed"], out["embed_brain"] = time.perf_counter() - t, took["brain"]
    out["pages"] = len(home["pages"])
    return out


def bench_home(tmp: Path, pages: int, runs: int, vault: Path | None,
               relayout: bool = True) -> None:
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
        timed("search index (its snapshot)",
              lambda: Index(Vault(root), Catalog.load(Vault(root))))
    layout = root / ".keepfold" / "brain-layout.json"

    def start(*flags):
        r = subprocess.run([sys.executable, __file__, "home-once", "--vault", str(root), *flags],
                           capture_output=True, text=True,
                           env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
        if r.returncode:
            raise SystemExit(r.stderr)
        return json.loads(r.stdout.strip().splitlines()[-1])
    if relayout:
        layout.unlink(missing_ok=True)
        first = start("--miss")
        print(f"  {first['pages']} pages; first layout: home {first['cold']:.2f} s "
              f"(brain {first['cold_brain']:.2f} s)")
    got, miss = [], []
    for _ in range(runs):  # a start after a change while closed, then one with nothing changed
        miss.append(start("--miss"))
        got.append(start("--edit"))
        print("  run", json.dumps({"miss": miss[-1], "hit": got[-1]}))
    rows = [(k, [g[k] for g in got]) for k in ("cold", "cold_brain")]
    rows += [("cold_miss", [g["cold"] for g in miss]),
             ("cold_miss_brain", [g["cold_brain"] for g in miss])]
    rows += [(k, [g[k] for g in got])
             for k in ("warm", "edit", "edit_brain", "embed", "embed_brain", "json")]
    for k, xs in rows:
        xs = sorted(xs)
        print(f"  {k:<16}median {xs[len(xs) // 2]:7.3f} s  min {xs[0]:7.3f}  max {xs[-1]:7.3f}")
    print(f"  vault at {root}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=("vectors", "browse", "vault", "home", "home-once"))
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--vault", type=Path, help="home: reuse a vault an earlier --keep left")
    ap.add_argument("--edit", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--miss", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--notes", type=int, default=10_000)
    ap.add_argument("--visits", type=int, default=200_000)
    ap.add_argument("--pages", type=int, default=10_000)
    ap.add_argument("--keep", action="store_true", help="keep the temp folder")
    ap.add_argument("--no-relayout", action="store_true",
                    help="home: keep the stored layout (no first-layout start)")
    args = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="keepfold-bench-scale-"))
    _home(tmp)
    try:
        import keepfold
        print(f"{args.what} with {Path(keepfold.__file__).parent}")
        if args.what == "vectors":
            bench_vectors(tmp, args.notes)
        elif args.what == "vault":
            bench_vault(tmp, args.pages)
        elif args.what == "home":
            bench_home(tmp, args.pages, args.runs, args.vault, not args.no_relayout)
        elif args.what == "home-once":
            import json
            print(json.dumps(_home_once(args.vault, args.edit, args.miss)))
        else:
            bench_browse(tmp, args.visits)
    finally:
        if args.keep:
            print(f"kept at {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
