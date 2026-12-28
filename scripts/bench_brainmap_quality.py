"""Quality of the brain's first layout, for comparing two commits (R58c pre-registration).

Builds the bench's synthetic vault (`bench_brainmap.make`) afresh, lays it out (`relayout=True`),
and measures the final layout: the overlapping page discs after the overlap pass, how well the
map keeps each page's 10 nearest pages by vector among its 30 nearest on the map, the lobe and
group labels (adjusted Rand against another run), and the build's CPU seconds. Synthetic data
only; no private data, no network, no model.

    uv run python scripts/bench_brainmap_quality.py --pages 10000 --save new.npz
    PYTHONPATH=<old src> uv run python scripts/bench_brainmap_quality.py --pages 10000 --save old.npz
    uv run python scripts/bench_brainmap_quality.py --pages 10000 --compare old.npz new.npz

`--twice` builds twice in one process and checks the two layouts are the same bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_brainmap as bm  # noqa: E402

NEAR, MAP_NEAR, SAMPLE = 10, 30, 4000


def overlaps(placer, rad: np.ndarray) -> int:
    """Pairs of drawn discs closer than the sum of their radii, as `_apart_drawn` and
    `_apart_ring` draw them (a region's pages shifted toward their lobe's centre)."""
    from keepfold.brainmap import page_room

    t, pos = placer.t, placer.pos
    tight = page_room.TIGHT
    shift = tight / (1 - tight) * np.round(placer.centre[t.pl], 4)
    ring = placer.ring[t.pl]
    p = np.where(ring[:, None], pos, pos + shift)
    lobe = np.where(ring, -1, t.pl)  # (a region is a lobe or its guests; the key is good enough)
    q90 = float(np.quantile(rad, 0.9))
    big = np.flatnonzero(rad > q90)
    found = []
    for h, q in ((2 * q90 + 1e-6, np.arange(t.n)), (float(rad.max()) + float(rad[big].max()), big)):
        if len(q):
            a, b, d = page_room._pairs(p, h, q)
            found.append((a, b, d))
    n, keys = t.n, set()
    for a, b, d in found:
        m = (a != b) & (np.linalg.norm(d, axis=1) < rad[a] + rad[b] - 1e-9)
        m &= (lobe[a] >= 0) == (lobe[b] >= 0)
        keys.update((np.minimum(a, b)[m] * n + np.maximum(a, b)[m]).tolist())
    return len(keys)


def keeps(xyz: np.ndarray, vec: np.ndarray, rows: np.ndarray) -> np.ndarray:
    """For each page in `rows` (pages with a vector): the share of its NEAR nearest pages by
    vector that are among its MAP_NEAR nearest on the map (3-D distance, ties by index)."""
    out = np.empty(len(rows))
    v = vec.astype(np.float32)
    for s in range(0, len(rows), 200):
        r = rows[s : s + 200]
        sim = v[r] @ v.T
        sim[np.arange(len(r)), r] = -np.inf
        by_vec = np.argpartition(-sim, NEAR, axis=1)[:, :NEAR]
        d = ((xyz[r][:, None, :] - xyz[None, :, :]) ** 2).sum(2)
        d[np.arange(len(r)), r] = np.inf
        by_map = np.argpartition(d, MAP_NEAR, axis=1)[:, :MAP_NEAR]
        for k in range(len(r)):
            out[s + k] = len(set(by_vec[k].tolist()) & set(by_map[k].tolist())) / NEAR
    return out


def ari(a: np.ndarray, b: np.ndarray) -> float:
    """Adjusted Rand index of two labelings."""
    _, x = np.unique(a, return_inverse=True)
    _, y = np.unique(b, return_inverse=True)
    c = np.zeros((x.max() + 1, y.max() + 1))
    np.add.at(c, (x, y), 1)
    comb = lambda m: m * (m - 1) / 2  # noqa: E731
    s, sa, sb = comb(c).sum(), comb(c.sum(1)).sum(), comb(c.sum(0)).sum()
    exp = sa * sb / comb(len(a))
    top = (sa + sb) / 2 - exp
    return 1.0 if top == 0 else float((s - exp) / top)


def build_once(n: int, tmp: str | None) -> dict:
    from keepfold.brainmap import blob_build, lobe_groups, settling
    from keepfold.vault import Vault

    base = Path(tempfile.mkdtemp(prefix="bq-", dir=tmp))
    got: dict = {}
    real_apart, real_groups = settling.apart_pass, lobe_groups.page_groups

    def apart(placer, st, weight, moved, *, full):
        real_apart(placer, st, weight, moved, full=full)
        from keepfold.brainmap import page_room

        rad = page_room._radii(weight, placer.t.deg, placer.t.pl)
        got["t"], got["pos"] = placer.t, placer.pos.copy()
        got["overlaps"] = overlaps(placer, rad)

    def groups(t, ring, memo):
        got["grp"] = real_groups(t, ring, memo)
        return got["grp"]

    settling.apart_pass, lobe_groups.page_groups = apart, groups
    try:
        root = base / "v"
        root.mkdir()
        pages, clusters, _ = bm.make(root, n)
        cpu, wall = time.process_time(), time.perf_counter()
        from keepfold import brainmap

        brainmap.build(Vault(root), pages, clusters, relayout=True, memo={})
        out = {"cpu_s": time.process_time() - cpu, "wall_s": time.perf_counter() - wall}
        lay = (root / brainmap.LAYOUT).read_bytes()
        out["layout_sha"] = hashlib.sha256(lay).hexdigest()[:16]
        t, pos = got["t"], got["pos"]
        order = np.argsort(np.array(t.ids))
        out["order_ids"] = np.array(t.ids)[order]
        out["xyz"], out["lobe"], out["grp"] = pos[order], t.pl[order], got["grp"][order]
        out["overlaps"] = got["overlaps"]
        has = np.flatnonzero(t.has)
        pick = np.sort(
            np.random.default_rng(0).choice(has, size=min(SAMPLE, len(has)), replace=False)
        )
        pick_ids = np.array(t.ids)[pick]
        sub = np.flatnonzero(t.has)
        out["pick_ids"] = pick_ids
        # rank among vector pages only, in id order so a run's rows line up with another's
        vorder = sub[np.argsort(np.array(t.ids)[sub])]
        row_of = {t.ids[r]: i for i, r in enumerate(vorder)}
        out["keeps"] = keeps(pos[vorder], t.vec[vorder], np.array([row_of[i] for i in pick_ids]))
        return out
    finally:
        settling.apart_pass, lobe_groups.page_groups = real_apart, real_groups
        shutil.rmtree(base, ignore_errors=True)


def compare(old_path: str, new_path: str) -> dict:
    o, n = np.load(old_path), np.load(new_path)
    same_ids = bool((o["order_ids"] == n["order_ids"]).all())
    return {
        "same pages": same_ids,
        "overlaps old/new": [int(o["overlaps"]), int(n["overlaps"])],
        "keep10in30 mean old/new": [float(o["keeps"].mean()), float(n["keeps"].mean())],
        "keep delta (new - old), mean over the same pages": float((n["keeps"] - o["keeps"]).mean()),
        "lobe labels equal": bool((o["lobe"] == n["lobe"]).all()),
        "group ARI": ari(o["grp"], n["grp"]),
        "cpu_s old/new": [float(o["cpu_s"]), float(n["cpu_s"])],
        "layout sha old/new": [str(o["layout_sha"]), str(n["layout_sha"])],
        "pages moved (share)": float((np.abs(o["xyz"] - n["xyz"]).max(1) > 1e-9).mean()),
        "median move": float(np.median(np.linalg.norm(o["xyz"] - n["xyz"], axis=1))),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pages", type=int, default=10_000)
    ap.add_argument("--save", help="write the run's arrays and numbers to this .npz")
    ap.add_argument("--twice", action="store_true", help="build twice; the layouts must match")
    ap.add_argument("--compare", nargs=2, metavar=("OLD", "NEW"))
    ap.add_argument("--tmp", default=os.environ.get("TMP"))
    a = ap.parse_args()
    if a.compare:
        print(json.dumps(compare(*a.compare), indent=1))
        return
    first = build_once(a.pages, a.tmp)
    summary = {k: (v if np.ndim(v) == 0 else f"array{np.shape(v)}") for k, v in first.items()}
    summary["keeps_mean"] = float(first["keeps"].mean())
    if a.twice:
        second = build_once(a.pages, a.tmp)
        summary["deterministic"] = bool(
            first["layout_sha"] == second["layout_sha"]
            and np.array_equal(first["xyz"], second["xyz"])
        )
        summary["cpu_s_second"] = second["cpu_s"]
    print(json.dumps(summary, indent=1, default=str))
    if a.save:
        np.savez(a.save, **{k: np.asarray(v) for k, v in first.items()})


if __name__ == "__main__":
    main()
