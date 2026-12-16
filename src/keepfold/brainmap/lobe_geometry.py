"""Lobe geometry for a build: sites, regions, mesh and colours, kept in `memo`.

`_geometry` runs the volume, region and colour steps once per set of lobes."""

from __future__ import annotations

import base64
import json
import math
from functools import lru_cache

import numpy as np

from . import colours, lobe_regions, seeded, volume

__all__ = ["_b64", "_r", "_mesh_b64", "_sited", "_geometry"]


def _b64(a, dtype: str) -> str:
    return base64.b64encode(np.ascontiguousarray(a, dtype=dtype).tobytes()).decode("ascii")


def _r(v, nd=4) -> list[float]:
    return [round(float(x), nd) for x in v]


@lru_cache(maxsize=1)
def _mesh_b64() -> tuple[str, str, str]:
    vp, vn, tri = volume._mesh()
    return _b64(vp, "<f4"), _b64(vn, "<f4"), _b64(tri, "<u4")


def _sited(lobes: dict, memo: dict | None = None):
    """What the sites alone decide, whatever the lobes' order: `_regions` over every stored
    lobe id (sorted), each pool's cell of every mesh vertex, which lobes touch, and a dict that
    `_geometry` fills with each lobe's own region and centre. `memo` keeps it while the stored
    lobes stay the same (a lobe's page count reorders the lobes)."""
    key = json.dumps(
        {i: {f: v for f, v in e.items() if f != "slot"} for i, e in lobes.items()}, sort_keys=True
    )  # a slot is a colour: the sites do not depend on it
    hit = memo.get("sited") if memo is not None else None
    if hit is None or hit[0] != key:
        ids = sorted(lobes)
        geo, lab = lobe_regions._regions(lobes, ids)
        vp = volume._mesh()[0]
        split = any(e["body"] == "cerebellum" for e in lobes.values())
        vcb = np.argmin(volume._parts(vp), 1) == 4
        cells = {}
        for part in volume.PARTS:
            _, own, s, wt, _, _ = geo[part]
            m = volume._pool(vcb, part, split)
            if own and m.any():
                cells[part] = (m, lobe_regions._assign(vp[m], s, wt)[0])
        touch = lobe_regions._adjacent(lab, len(ids)) if ids else np.zeros((0, 0), bool)
        hit = (key, {i: k for k, i in enumerate(ids)}, geo, cells, touch, {})
        if memo is not None:
            memo["sited"] = hit
    return hit[1:]


def _geometry(lobes: dict, lid: list[str], kind: list[str], memo: dict | None = None):
    """What the stored lobes alone decide: each sited lobe's region (pool, cell index, the
    pool's sites and weights, interior samples), the lobes' centres, anchors, normals and areas,
    the mesh (each vertex takes the lobe of its region in its pool), the lobe colours and the
    volume a sample stands for."""
    nl = len(lid)
    li = {c: k for k, c in enumerate(lid)}
    ring = np.array([lobes[i]["body"] == "ring" for i in lid], bool)
    at, geo, cells, touch, own_part = _sited(lobes, memo)

    def placed(i):  # a sited lobe's region, centre, anchor, normal and area, whatever the order
        if i not in own_part:
            e = lobes[i]
            q, own, s, wt, cell, gap = geo[e["body"]]
            j = own.index(e.get("host", i))
            m = cell == j
            inner = m & (gap >= lobe_regions.GAP)
            q = q[inner if inner.any() else m]
            q = q if len(q) else s[j : j + 1]
            c = np.asarray(q.mean(0), float)
            a = np.asarray(q[np.argmin(((q - c) ** 2).sum(1))], float)
            own_part[i] = (
                (e["body"], j, s, wt, q),
                c,
                a,
                seeded._unit(a),
                0 if "host" in e else (cell == j).sum() / volume.SAMPLES,
            )
        return own_part[i]

    regions = {k: placed(lid[k])[0] for k in range(nl) if not ring[k]}
    centre, anchor, normal, area = (
        np.zeros((nl, 3)),
        np.zeros((nl, 3)),
        np.zeros((nl, 3)),
        np.zeros(nl),
    )
    for k in range(nl):
        if ring[k]:
            centre[k], anchor[k], normal[k] = (
                (0, volume.RING_Y, 0),
                (0, volume.RING_Y, volume.RING_R),
                (0, 0, 1),
            )
            continue
        _, centre[k], anchor[k], normal[k], area[k] = placed(lid[k])

    vl = np.full(len(volume._mesh()[0]), 65535)
    for part, (m, cell) in cells.items():
        vl[m] = np.array([li.get(i, 65535) for i in geo[part][1]])[cell]
    pos, nrm, idx = _mesh_b64()
    mesh = [{"name": "brain", "pos": pos, "nrm": nrm, "idx": idx, "lobe": _b64(vl, "<u2")}]

    # colours: a slot per tinted lobe, far apart where regions touch; the site's direction round
    # the vertical axis is the first-pass preference
    perm = [at[i] for i in lid]  # touching is pairwise: the stored lobes' matrix, in lid order
    adj = touch[np.ix_(perm, perm)] if nl else np.zeros((0, 0), bool)
    for k in range(nl):  # a guest touches its host and the host's neighbours
        h = li.get(lobes[lid[k]].get("host"))
        if h is not None:
            adj[k] |= adj[h]
            adj[:, k] |= adj[:, h]
            adj[k, h] = adj[h, k] = True
            adj[k, k] = False
    tinted = [k for k in range(nl) if not ring[k] and kind[k] in ("topic", "domain", "group")]
    angle, mid = {}, {}
    for k in tinted:
        e = lobes[lid[k]]
        if e["body"] not in mid:
            mid[e["body"]] = geo[e["body"]][0].mean(0)
        site, c = np.array(lobes[e.get("host", lid[k])]["site"]), mid[e["body"]]
        angle[k] = (
            math.degrees(math.atan2(site[2] - c[2], site[0] - c[0])) + (1e-3 if "host" in e else 0)
        ) % 360
    order = sorted(tinted, key=lambda k: (angle[k], k))
    stored = {k: s - 1 for k in tinted if type(s := lobes[lid[k]].get("slot")) is int and 0 < s < 9}
    slot = colours._slots(adj, order, stored)
    color: list[str] = []
    for k in range(nl):
        if k in slot:
            lobes[lid[k]]["slot"] = slot[k] + 1  # the layout keeps it: a lobe's colour holds
            color.append(colours.DARK[slot[k]])
        else:
            lobes[lid[k]].pop("slot", None)
            color.append(colours._shade(0.55 if ring[k] else 0.70, 0, 0, color))
    return regions, centre, anchor, normal, area, mesh, color, volume._samples()[2]
