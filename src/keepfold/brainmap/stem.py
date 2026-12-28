"""The brain stem: the owner's websites drawn below the brain (the app's live home only).

`with_stem` adds the sites as a column under a finished blob; the page layout is untouched."""

from __future__ import annotations

import base64
import math
from functools import lru_cache

import numpy as np

from keepfold.browse import lists

from . import bridges, colours, lobe_geometry, seeded, volume

__all__ = [
    "STEM_COL",
    "STEM_R",
    "STEM_TUBE",
    "STEM_LINKS",
    "HUB_SITES",
    "_CATS",
    "site_color",
    "stem_order",
    "stem_xyz",
    "stem_tube",
    "_stem_links",
    "with_stem",
]

STEM_COL, STEM_R = ((0.0, -0.92, -0.36), (0.0, -1.66, -0.36)), 0.05  # the sites' column below

# the shell (top: first seen, bottom: newest) and their farthest distance from its axis
STEM_TUBE = ((0.0, -0.70, -0.36), (0.0, -1.74, -0.36), 0.085, 0.06)  # the faint tube drawn

# round them: from inside the stem capsule down past the column's end; top and bottom radii
STEM_LINKS, HUB_SITES = 3, 10  # fibres per site at most; sites tied to one topic hub page at most

_CATS = (*lists.SITE_CATEGORIES, *lists.CATEGORIES)


@lru_cache(maxsize=64)
def site_color(category: str | None) -> str:
    """A site category's colour: a golden-angle hue by its place in the category lists, so
    neighbouring categories differ; "other" and unknown ones are grey."""
    if category not in _CATS or category == "other":
        return colours._hex(0.70, 0, 0)
    return colours._hex(0.74, 0.15, (_CATS.index(category) * 137.508 + 20) % 360)


def stem_order(rows: list[dict], placed: dict) -> None:
    """Give each site of `rows` ({site, first}) missing from `placed` its share (0-1) of the
    stem's axis, ordered by first seen: with nothing placed, its rank among `rows`; after
    that, interpolated between the placed sites by its first visit, so nothing placed moves
    (a site newer than all sits at the newest end). `placed`: {site: (first, share)}."""
    new = [r for r in rows if r["site"] not in placed]
    if not new:
        return
    if not placed:
        order = sorted(new, key=lambda r: (r["first"] or 0, r["site"]))
        placed.update(
            {r["site"]: (r["first"] or 0, (k + 0.5) / len(order)) for k, r in enumerate(order)}
        )
        return
    have = sorted(placed.values())
    xs, ts = np.array([f for f, _ in have], float), np.array([t for _, t in have])
    for r in new:
        placed[r["site"]] = (r["first"] or 0, float(np.interp(r["first"] or 0, xs, ts)))


def stem_xyz(sites: list[str], share: list[float]) -> np.ndarray:
    """Each site's point in the stem's column (STEM_COL) below the shell: down the axis by
    its share, round it at a seeded angle and radius (even over the cross-section)."""
    a, b = np.array(STEM_COL[0]), np.array(STEM_COL[1])
    ax = seeded._unit(b - a)
    e1 = seeded._unit(np.cross(ax, (1.0, 0.0, 0.0)))
    e2 = np.cross(ax, e1)
    u = np.array([seeded._u(f"stem:{s}", 3) for s in sites]).reshape(-1, 3)
    s = np.clip(np.asarray(share, float) + (u[:, 2] - 0.5) * 0.01, 0, 1)
    axis = a + s[:, None] * (b - a)
    ang, rad = 2 * np.pi * u[:, 1], STEM_R * np.sqrt(u[:, 0])
    return axis + rad[:, None] * (np.cos(ang)[:, None] * e1 + np.sin(ang)[:, None] * e2)


@lru_cache(maxsize=1)
def stem_tube() -> dict:
    """The mesh body (`build`'s mesh format, named "stem", no lobe) of the tube round the
    stem's column: a tapered cylinder (STEM_TUBE) with a rounded bottom and an open top
    inside the stem capsule."""
    a, b, r0, r1 = np.array(STEM_TUBE[0]), np.array(STEM_TUBE[1]), *STEM_TUBE[2:]
    around, length = 24, float(np.linalg.norm(b - a))
    prof: list[tuple[float, float]] = [
        (t * length, r0 + (r1 - r0) * t) for t in np.linspace(0, 1, 14)
    ]  # (depth, radius)
    prof += [(length + r1 * math.sin(q), r1 * math.cos(q)) for q in np.linspace(0.3, 1.35, 5)]
    ax = seeded._unit(b - a)
    e1 = seeded._unit(np.cross(ax, (1.0, 0.0, 0.0)))
    e2 = np.cross(ax, e1)
    ang = 2 * np.pi * np.arange(around) / around
    rim = np.cos(ang)[:, None] * e1 + np.sin(ang)[:, None] * e2  # unit, round the axis
    pos, nrm = [], []
    for k, (d, r) in enumerate(prof):
        d0, ra = prof[max(k - 1, 0)]
        d1, rb = prof[min(k + 1, len(prof) - 1)]
        tn = np.array([d1 - d0, ra - rb])  # the profile's outward normal: (out, along)
        tn /= np.linalg.norm(tn)
        pos.append(a + ax * d + rim * r)
        nrm.append(rim * tn[0] + ax * tn[1])
    pos.append((a + ax * (length + r1))[None])
    nrm.append(ax[None])
    idx = []
    for k in range(len(prof) - 1):
        for j in range(around):
            p, q = k * around + j, k * around + (j + 1) % around
            idx += [p, q + around, q, p, p + around, q + around]
    pole, base = len(prof) * around, (len(prof) - 1) * around
    for j in range(around):
        idx += [base + j, pole, base + (j + 1) % around]
    vp = np.concatenate(pos)
    return {
        "name": "stem",
        "pos": lobe_geometry._b64(vp, "<f4"),
        "nrm": lobe_geometry._b64(np.concatenate(nrm), "<f4"),
        "idx": lobe_geometry._b64(np.array(idx), "<u4"),
        "lobe": lobe_geometry._b64(np.full(len(vp), 65535), "<u2"),
    }


def _hub_links(sites: list[dict], hub_at: dict[str, int], first: int, order: list[int]):
    """Each site up to its biggest topic hub's page (a hub takes its HUB_SITES most visited
    sites): (the node pairs, each site's link count)."""
    deg, out, per_hub = [0] * len(sites), [], {}
    for k in order:
        hub = next((h for h, _ in sites[k]["hubs"] if h in hub_at), None)
        if hub is not None and per_hub.get(hub, 0) < HUB_SITES:
            per_hub[hub] = per_hub.get(hub, 0) + 1
            deg[k] += 1
            out.append((first + k, hub_at[hub]))
    return out, deg


def _similar_sites(sites: list[dict]) -> list[list[int]]:
    """For each site the sites it may link to: the related ones the store keeps, then its
    neighbours in first-seen order that share its biggest hub, then its category."""
    at = {r["site"]: k for k, r in enumerate(sites)}
    cand: list[list[int]] = [[at[s] for s in r["related"] if s in at] for r in sites]
    for key in (lambda r: r["hubs"][0][0] if r["hubs"] else None, lambda r: r["category"]):
        groups: dict = {}
        for k, r in enumerate(sites):  # node order is first-seen order
            if (g := key(r)) is not None:
                groups.setdefault(g, []).append(k)
        for ks in groups.values():
            for t, k in enumerate(ks):
                cand[k] += ks[max(t - 1, 0) : t] + ks[t + 1 : t + 2]
    return cand


def _stem_links(sites: list[dict], hub_at: dict[str, int], first: int) -> list[tuple[int, int]]:
    """The stem's fibres as node pairs (sites are `first` + their index): first each site up
    to its biggest topic hub's page (a hub takes its HUB_SITES most visited sites), then
    between similar sites: the related ones the store keeps, then the neighbours in
    first-seen order that share its biggest hub, then its category. Most visited sites
    choose first; no site gets more than STEM_LINKS."""
    order = sorted(range(len(sites)), key=lambda k: (-sites[k]["visits"], sites[k]["site"]))
    out, deg = _hub_links(sites, hub_at, first, order)
    cand, pairs = _similar_sites(sites), set()
    for k in order:
        for j in cand[k]:
            if deg[k] >= STEM_LINKS:
                break
            p = (min(j, k), max(j, k))
            if j == k or deg[j] >= STEM_LINKS or p in pairs:
                continue
            pairs.add(p)
            deg[k] += 1
            deg[j] += 1
            out.append((first + p[0], first + p[1]))
    return out


def _col(nd: dict, key: str, dtype: str, width: int = 1) -> np.ndarray:
    """A node array of the blob, decoded as `width` columns."""
    return np.frombuffer(base64.b64decode(nd[key]), dtype).reshape(-1, width)


def with_stem(brain: dict, sites: list[dict], placed: dict, total: int) -> dict:
    """`brain` (a `build` blob) with the websites as a stem below the lobes: one node per site
    (`site:<site>`) after the pages, outside every lobe (lobe 65535), weighted by visits; their
    fibres (`_stem_links`, as similar-meaning fibres); and `stem` {first, total, shown, sites:
    [[site, category, visits, first day, last day, private]], colors: {category: hex}}.
    The mesh gains the faint tube round them (`stem_tube`).
    `sites`: site_rows records in node order, each with `first_day`, `last_day` and
    `private`; `placed` holds their axis shares (`stem_order`). The blob's other parts are
    shared, not copied."""
    nd = brain["nodes"]
    n0, m = len(nd["ids"]), len(sites)
    xyz = stem_xyz([r["site"] for r in sites], [placed[r["site"]][1] for r in sites])
    links = np.array(
        _stem_links(sites, {i: k for k, i in enumerate(nd["ids"])}, n0), np.int64
    ).reshape(-1, 2)
    allp = np.concatenate([_col(nd, "xyz", "<f4", 3), xyz])
    return {
        **brain,
        "nodes": _stem_nodes(nd, sites, xyz),
        "near": _stem_near(brain, n0, m),
        "fibres": _stem_fibres(brain["fibres"], allp, links),
        "mesh": [*brain["mesh"], stem_tube()],
        "stem": {
            "first": n0,
            "total": total,
            "shown": m,
            "sites": [
                [
                    r["site"],
                    r["category"] or "other",
                    r["visits"],
                    r["first_day"],
                    r["last_day"],
                    int(r["private"]),
                ]
                for r in sites
            ],
            "colors": {c: site_color(c) for c in sorted({r["category"] or "other" for r in sites})},
        },
    }


def _stem_nodes(nd: dict, sites: list[dict], xyz: np.ndarray) -> dict:
    """The blob's `nodes` with one node per site after the pages, outside every lobe."""
    m = len(sites)
    visits = np.maximum(np.array([r["visits"] or 0 for r in sites], float), 0)
    weight = np.log1p(visits) / max(math.log1p(visits.max(initial=0)), 1e-9)
    return {
        "ids": [*nd["ids"], *(f"site:{r['site']}" for r in sites)],
        "xyz": lobe_geometry._b64(np.concatenate([_col(nd, "xyz", "<f4", 3), xyz]), "<f4"),
        "lobe": lobe_geometry._b64(
            np.concatenate([_col(nd, "lobe", "<u2")[:, 0], np.full(m, 65535)]), "<u2"
        ),
        "depth": lobe_geometry._b64(
            np.concatenate(
                [_col(nd, "depth", "<f4")[:, 0], np.maximum(-volume._field(xyz), 0) if m else []]
            ),
            "<f4",
        ),
        "embedded": lobe_geometry._b64(
            np.concatenate([_col(nd, "embedded", "u1")[:, 0], np.zeros(m)]), "u1"
        ),
        "weight": lobe_geometry._b64(
            np.concatenate([_col(nd, "weight", "<f4")[:, 0], weight]), "<f4"
        ),
        "added": nd.get("added", {}),  # pages only: a site is never a growth
        "born": nd.get("born", ""),  # likewise: shorter than ids, a site has no birth day
        "group": nd.get("group", ""),  # and no group
    }


def _stem_near(brain: dict, n0: int, m: int) -> dict:
    """The blob's `near` table with an empty row per site (the id width may grow)."""
    n = n0 + m
    old_none, none = (0xFFFFFFFF if n0 >= 65535 else 65535), (0xFFFFFFFF if n >= 65535 else 65535)
    near = (
        np.frombuffer(base64.b64decode(brain["near"]["ids"]), "<u4" if n0 >= 65535 else "<u2")
        .astype(np.int64)
        .reshape(-1, bridges.N_NEAR)
    )
    near = np.where(near == old_none, none, near)
    near = np.concatenate([near, np.full((m, bridges.N_NEAR), none, np.int64)])
    return {"ids": lobe_geometry._b64(near, "<u4" if n >= 65535 else "<u2")}


def _stem_fibres(fb: dict, allp: np.ndarray, links: np.ndarray) -> dict:
    """The blob's fibres plus the stem's `links`, each a straight, similar-meaning fibre."""

    def joined(key: str, dtype: str, extra) -> str:
        return lobe_geometry._b64(
            np.concatenate([np.frombuffer(base64.b64decode(fb[key]), dtype), extra]), dtype
        )

    return {
        "a": joined("a", "<u4", links[:, 0]),
        "b": joined("b", "<u4", links[:, 1]),
        "c": joined("c", "<f4", ((allp[links[:, 0]] + allp[links[:, 1]]) / 2).ravel()),
        "k": joined("k", "u1", np.ones(len(links))),
    }
