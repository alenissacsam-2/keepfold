"""The JSON-ready blob the dashboard and the app's 3-D brain draw: arrays as base64 text.

`assemble` turns a finished layout (positions, fibres, groups, lobes, mesh) into the `brain`
dict, and `node_weight` gives each node the 0-1 size the renderer uses. Nothing here reads or
writes a file.
"""

from __future__ import annotations

import math

import numpy as np

from . import lobe_geometry, lobe_groups, seeded, store, volume

__all__ = ["LEGEND", "N_TRACTS", "RECENT", "PULL", "JITTER", "node_weight", "assemble"]

LEGEND = (
    "a colour separates the topics that touch, and the names tell them apart (eight "
    "colours serve every topic, so two far apart may share one); "
    "position = similar meaning (nearby points are related, distances "
    "are approximate); volume grows slower than the page count; counts are exact in "
    "text; bright fibres = your links; faint fibres = similar meaning; warm white "
    "fibres = bridges, the closest pages of two topics."
)

N_TRACTS = 150  # at most this many tracts, the strongest links between two lobes
RECENT = 30  # days: a node's weight for recency falls by e for each RECENT days older
PULL, JITTER = 0.35, 0.02  # fibre control points: toward the regions' centres, seeded jitter


def node_weight(t, sa: np.ndarray, sb: np.ndarray) -> np.ndarray:
    """Each node's size for the renderer, 0-1: links, similar-meaning fibres (`sa`-`sb`) and
    the recency of `updated`, each scaled by the vault's maximum."""
    sdeg = np.bincount(np.concatenate([sa, sb]).astype(np.int64), minlength=t.n)
    day = np.array([store._day(p.get("updated")) for p in t.pages], float)
    recent = np.exp((day - day.max()) / RECENT) if t.n else day
    return (
        0.6 * np.log1p(t.deg) / max(math.log1p(t.deg.max(initial=0)), 1e-9)
        + 0.25 * np.log1p(sdeg) / max(math.log1p(sdeg.max(initial=0)), 1e-9)
        + 0.15 * recent
    )


def assemble(t, placer, *, geo: tuple, st: dict, grp, ends, near, weight, born, full: bool) -> dict:
    """The `brain` dict. `geo` is `_geometry`'s result, `ends` the picked fibres' (a, b, kind)
    rows, `near` the `NearTable`, `born` each page's first day, `full` a layout from scratch."""
    pos, ring = placer.pos, placer.ring
    _, _, anchor, _, _, mesh, _, _ = geo
    return {
        "version": store.VERSION,
        "legend": LEGEND,
        "nodes": {
            "ids": t.ids,
            "xyz": lobe_geometry._b64(pos, "<f4"),
            "lobe": lobe_geometry._b64(t.pl, "<u2"),
            "depth": lobe_geometry._b64(_depth(t, placer), "<f4"),
            "embedded": lobe_geometry._b64(t.has, "u1"),
            "weight": lobe_geometry._b64(np.clip(weight, 0, 1), "<f4"),
            "added": store._recent(st["added"]),
            "born": lobe_geometry._b64([born[i] for i in t.ids], "<u2"),
            "group": lobe_geometry._b64(np.where(grp >= 0, grp, 255), "u1"),
        },
        "groups": _groups(t, grp, pos),
        "lobes": _lobe_entries(t, st["lobes"], geo),
        "mesh": mesh,
        "fibres": _fibres(t, placer, geo, ends),
        "tracts": _tracts(t, ring, anchor),
        "near": {"ids": lobe_geometry._b64(near.near, "<u4" if near.wide else "<u2")},
        "beacons": {
            str(r): bl for r in np.flatnonzero(ring[t.pl]).tolist() if (bl := placer.beacons(r))
        },
        "stats": {
            "embedded": int(t.has.sum()),
            "unembedded": int(t.n - t.has.sum()),
            "relayout": bool(full),
            "vectors": t.vec_ok,
        },
    }


def _depth(t, placer) -> np.ndarray:
    """Each page's depth inside the surface as placed; 0 on the ring."""
    dep = np.zeros(t.n)
    inner = ~placer.ring[t.pl] if t.n else np.zeros(0, bool)
    if inner.any():
        dep[inner] = np.maximum(-volume._field(placer.pos[inner]), 0)
    return dep


def _fibres(t, placer, geo: tuple, ends) -> dict:
    """Every link and picked fibre as a quadratic Bezier: its two ends and a control point
    pulled toward the regions' centres, with seeded jitter."""
    pos, ring = placer.pos, placer.ring
    centre = geo[1]
    ca, cb, ck = ends
    fa = np.concatenate([t.links[:, 0], ca]).astype(np.int64)
    fb = np.concatenate([t.links[:, 1], cb]).astype(np.int64)
    home = np.where(ring[t.pl][:, None], pos, centre[t.pl]) if t.n else pos  # ring ends: no pull
    mid = (pos[fa] + pos[fb]) / 2
    seed = np.array([seeded._u(f"fibre:{i}", 6) for i in t.ids]).reshape(-1, 6)  # both ends'
    ctrl = (
        mid
        + PULL * ((home[fa] + home[fb]) / 2 - mid)
        + ((seed[fa, :3] + seed[fb, 3:]) % 1 - 0.5) * 2 * JITTER
    )
    return {
        "a": lobe_geometry._b64(fa, "<u4"),
        "b": lobe_geometry._b64(fb, "<u4"),
        "c": lobe_geometry._b64(ctrl, "<f4"),
        "k": lobe_geometry._b64([0] * len(t.links) + ck.tolist(), "u1"),
    }


def _groups(t, grp: np.ndarray, pos: np.ndarray) -> list[dict]:
    """Each group: its lobe, centre, count and a label from its pages' titles."""
    groups, docs = [], []
    for k in range(t.nl):
        for g in range(int(grp[t.pl == k].max(initial=-1)) + 1):
            m = (t.pl == k) & (grp == g)
            groups.append(
                {
                    "lobe": t.lid[k],
                    "centre": lobe_geometry._rounded(pos[m].mean(0)),
                    "count": int(m.sum()),
                }
            )
            docs.append([t.pages[r]["title"] or "" for r in np.flatnonzero(m).tolist()])
    for group, label in zip(groups, lobe_groups._labels(docs), strict=True):
        group["label"] = label
    return groups


def _tracts(t, ring: np.ndarray, anchor: np.ndarray) -> list[dict]:
    """The strongest links between two lobes, as curves for the lobe inspector."""
    cross: dict = {}
    for la, lb in np.sort(t.pl[t.links], axis=1).tolist():
        if la != lb and not ring[la] and not ring[lb]:
            cross[la, lb] = cross.get((la, lb), 0) + 1
    tracts = []
    for (a, b), count in sorted(cross.items(), key=lambda item: (-item[1], item[0]))[:N_TRACTS]:
        if count < 2:
            break
        p1, p2 = (anchor[a] + (anchor[b] - anchor[a]) * f for f in (1 / 3, 2 / 3))
        r = lobe_geometry._rounded
        # 45 % toward the centre
        tracts.append(
            {
                "a": a,
                "b": b,
                "n": count,
                "p": [r(anchor[a]), r(0.55 * p1), r(0.55 * p2), r(anchor[b])],
            }
        )
    return tracts


def _lobe_entries(t, lobes: dict, geo: tuple) -> list[dict]:
    """One entry per lobe for the renderer: title, anchor, colour, slot and so on."""
    _, centre, anchor, normal, area, _, color, _ = geo
    r = lobe_geometry._rounded
    return [
        {
            "id": c["id"],
            "title": c["title"],
            "kind": c["kind"],
            "count": c["count"],
            "anchor": r(anchor[k]),
            "normal": r(normal[k]),
            "centre": r(centre[k]),
            "color": color[k],
            "slot": lobes[t.lid[k]].get("slot", 0),
            "archive": bool(t.archive[k]),
            "area": round(float(area[k]), 4),
        }
        for k, c in enumerate(t.clusters)
    ]
