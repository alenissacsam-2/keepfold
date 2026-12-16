"""Brain map bench (R58 T6): the layout and the nearest-page search at 10k to 50k pages, and the
cost of one changed page. Synthetic data only: pages and lobes are made here (no notes are
written), vectors go through a fake-model vector store in a temp vault. No private data, no
network, no model.

    uv run python scripts/bench_brainmap.py --pages 10000 --dump out.json
    uv run python scripts/bench_brainmap.py --pages 50000 --out .bench/results/r58t6

Modes (all in one run): `full` (the first build, relayout), `again` (nothing changed, same memo),
`edit` (one page's vector changed, same memo), `restart` (one more page changed after the memo
went to disk and a new process state: an empty memo). `--dump` writes a digest of the blob and the
neighbour search so two commits can be compared byte for byte.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import tempfile
import time
from contextlib import closing
from pathlib import Path

import numpy as np

DIM = 384


def unit(v):
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def _cluster_rows(count: dict[str, int]) -> list[dict]:
    """One row per cluster, the biggest first: id, title, kind (group, unfiled or topic), count."""

    def kind(c: str) -> str:
        return "group" if c == "chats-group" else "unfiled" if c == "unfiled" else "topic"

    return [
        {"id": c, "title": c, "kind": kind(c), "count": k}
        for c, k in sorted(count.items(), key=lambda x: (-x[1], x[0]))
    ]


def _store_vectors(root: Path, vecs: dict, dim: int) -> None:
    """Write the page vectors into the vault's vector cache, one chunk each."""
    from keepfold import vecstore
    from keepfold.semantic import CACHE

    (root / ".keepfold").mkdir(parents=True, exist_ok=True)
    with closing(vecstore.connect(root / CACHE)) as con:
        vecstore.prepare(con, {"model": "fake", "dim": dim})
        vecstore.put(
            con,
            {
                i: (
                    hashlib.md5(v.tobytes()).hexdigest(),
                    True,
                    np.zeros(1, np.int32),
                    np.asarray(v, np.float32)[None],
                )
                for i, v in vecs.items()
            },
        )


def make(root: Path, n: int, seed: int = 4, dim: int = DIM):
    """`n` pages in about n / 125 topic lobes (60 at most), 8 % unsorted chats (the ring), a few
    unfiled, 5 % without a vector; vectors clustered by topic. Returns (pages, clusters, vecs)."""
    rng = np.random.default_rng(seed)
    topics = min(60, max(8, n // 125))
    chats, loose = n * 8 // 100, n * 3 // 100
    share = 1 / np.arange(1, topics + 1) ** 0.7
    size = np.maximum(3, (share / share.sum() * (n - topics - chats - loose)).astype(int))
    family = unit(rng.normal(size=((topics + 2) // 3, dim)))
    cent = unit(family[np.arange(topics) // 3] + 0.5 * unit(rng.normal(size=(topics, dim))))
    pages, vecs, count = [], {}, {}

    def add(i, cluster, title, links, vec):
        pages.append(
            {
                "id": i,
                "title": title,
                "cluster": cluster,
                "links": links,
                "updated": f"2026-11-{1 + len(pages) % 28:02d}",
                "date": None,
            }
        )
        count[cluster] = count.get(cluster, 0) + 1
        if vec is not None:
            vecs[i] = vec

    for k in range(topics):
        add(f"hub-{k}", f"hub-{k}", f"Topic {k}", [], cent[k])
        subs = unit(cent[k] + 0.6 * unit(rng.normal(size=(4, dim))))
        for i in range(size[k]):
            links = [f"hub-{k}"] + ([f"p-{k}-{i - 1}"] if i % 2 else [])
            add(
                f"p-{k}-{i}",
                f"hub-{k}",
                f"Page {k} {i}",
                links,
                unit(subs[i % 4] + 0.3 * unit(rng.normal(size=dim)))
                if rng.random() > 0.05
                else None,
            )
    for i in range(chats):
        add(
            f"chat-{i}",
            "chats-group",
            f"Chat {i}",
            [],
            unit(cent[i % topics] + 0.3 * unit(rng.normal(size=dim))),
        )
    for i in range(loose):
        add(f"loose-{i}", "unfiled", f"Loose {i}", [], unit(rng.normal(size=dim)))
    _store_vectors(root, vecs, dim)
    return pages, _cluster_rows(count), vecs


def change(root: Path, page: str, dim: int = DIM) -> None:
    """The page embedded again with a slightly different vector (the app's background embed)."""
    from keepfold import vecstore
    from keepfold.semantic import CACHE

    with closing(vecstore.connect(root / CACHE)) as con:
        ids, heads = vecstore.heads(con, dim)
        page = page if page in ids else ids[0]  # (a page may have no vector)
        u = heads[ids.index(page)]
        u = unit(u + np.float32(0.05) * np.roll(u, 7))
        vecstore.put(
            con,
            {page: (hashlib.md5(u.tobytes()).hexdigest(), True, np.zeros(1, np.int32), u[None])},
        )


def digest(blob: dict, root: Path) -> dict:
    """What two builds must agree on, byte for byte: the blob without its mesh, and the layout
    file."""
    from keepfold import brainmap

    flat = json.dumps({k: v for k, v in blob.items() if k != "mesh"}, sort_keys=True)
    lay = (root / brainmap.LAYOUT).read_bytes() if (root / brainmap.LAYOUT).is_file() else b""
    return {
        "blob": hashlib.sha256(flat.encode()).hexdigest(),
        "layout": hashlib.sha256(lay).hexdigest(),
        "near": hashlib.sha256(blob["near"]["ids"].encode()).hexdigest(),
        "fibres": hashlib.sha256(json.dumps(blob["fibres"], sort_keys=True).encode()).hexdigest(),
    }


def run(n: int, keep: bool, tmp: str | None, profile: bool) -> dict:
    from keepfold import brainmap
    from keepfold.vault import Vault

    base = Path(tempfile.mkdtemp(prefix="bm-", dir=tmp))
    out: dict = {"pages": n}
    try:
        root = base / "v"
        root.mkdir()
        t = time.perf_counter()
        pages, clusters, _ = make(root, n)
        out["gen_s"] = round(time.perf_counter() - t, 2)
        v, memo = Vault(root), {}

        def timed(label, fn):
            t = time.perf_counter()
            if profile:
                import cProfile
                import pstats

                pr = cProfile.Profile()
                got = pr.runcall(fn)
                print(f"--- {label}")
                pstats.Stats(pr).sort_stats("cumulative").print_stats(14)
            else:
                got = fn()
            out[label + "_s"] = round(time.perf_counter() - t, 3)
            print(f"{label}: {out[label + '_s']} s", flush=True)
            return got

        blob = timed("full", lambda: brainmap.build(v, pages, clusters, relayout=True, memo=memo))
        out["digest_full"] = digest(blob, root)
        timed("again", lambda: brainmap.build(v, pages, clusters, memo=memo))
        change(root, "p-0-3")
        blob = timed("edit", lambda: brainmap.build(v, pages, clusters, memo=memo))
        out["digest_edit"] = digest(blob, root)
        change(root, "p-1-4")
        blob = timed("restart", lambda: brainmap.build(v, pages, clusters, memo={}))
        out["digest_restart"] = digest(blob, root)
        return out
    finally:
        if not keep:
            shutil.rmtree(base, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pages", type=int, default=10_000)
    ap.add_argument("--out", help="a folder under .bench/results for the result file")
    ap.add_argument("--dump", help="write the digests to this file")
    ap.add_argument("--note", default="", help="the load on the box while it ran")
    ap.add_argument("--profile", action="store_true")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--tmp", default=os.environ.get("TMP"))
    a = ap.parse_args()
    res = run(a.pages, a.keep, a.tmp, a.profile)
    res["host"] = f"{platform.processor()} {os.cpu_count()} cpus"
    res["note"] = a.note
    text = json.dumps(res, indent=1, sort_keys=True)
    print(text)
    if a.dump:
        Path(a.dump).write_text(text, encoding="utf-8")
    if a.out:
        d = Path(a.out)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"brainmap-{a.pages}-{time.strftime('%Y%m%d-%H%M%S')}.json").write_text(
            text, encoding="utf-8"
        )


if __name__ == "__main__":
    main()
