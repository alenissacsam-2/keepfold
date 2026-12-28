"""Where each page sits while a build runs: stored positions first, then every new page.

A `Placer` holds the position array and a region's pages' state. A new page takes the place of
its nearest placed neighbours by meaning, or its linked pages, or a seeded spot; a lobe with no
placed page at all is laid out whole from its vectors. Every point is then settled into its own
region (`settle_rows`): out of reach of the borders, inside the surface.
"""

from __future__ import annotations

import math

import numpy as np

from . import (
    inlobe,
    lobe_regions,
    nearest,
    neighbours,
    page_room,
    seeded,
    volume,
)

__all__ = ["N_BEACONS", "Placer"]

N_BEACONS = 3  # a ring page points toward this many lobes


def runs(off: np.ndarray, idx: np.ndarray) -> tuple[list, np.ndarray]:
    """The sets (by the starts `off`) the rows `idx` fall in, and where each one starts in `idx`."""
    if not len(idx):
        return [], np.zeros(1, np.int64)
    sg = np.searchsorted(off, idx, "right") - 1
    cut = np.r_[0, np.flatnonzero(sg[1:] != sg[:-1]) + 1, len(idx)]
    return sg[cut[:-1]].tolist(), cut


class Placer:
    """The positions of every page of a build, and the rules that put a point in its region.

    `t` is the build's `Table`, `st` the layout being built, `ring` marks the lobes on the chat
    ring, `geo` is `_geometry`'s result (regions, centres, anchors, ...)."""

    def __init__(self, t, st: dict, ring: np.ndarray, geo: tuple):
        self.t, self.ring, self.lobes = t, ring, st["lobes"]
        self.regions, self.centre, self.anchor, _, self.area, _, _, self.vol = geo
        self.pos = np.full((t.n, 3), np.nan)
        if st["pages"]:
            self.pos[[t.at[i] for i in st["pages"]]] = [s[:3] for s in st["pages"].values()]
        self.fresh = np.isnan(self.pos[:, 0])  # the pages that had no stored position
        self.regs: dict = {}  # each region's lobes: a sited lobe and its guests share one
        for k in range(t.nl):
            if not ring[k]:
                self.regs.setdefault(self.regions[k][:2], []).append(k)
        self._grids: dict = {}  # each region's sample grid, for a crowd
        self._beaconed: dict = {}  # (a ring page's beacons are asked for twice)
        self._cand = self._beacon_lobes()

    # ---- the rules a point obeys ----

    def jitter(self, rows, tag: str, size: float) -> np.ndarray:
        """A seeded offset for each of `rows`, up to half of `size` either way."""
        ids = self.t.ids
        return (
            np.array([seeded._u(f"{tag}:{ids[r]}", 3) for r in rows]).reshape(-1, 3) - 0.5
        ) * size

    def grid(self, k: int):
        """Lobe `k`'s region samples on a hash grid, built once."""
        if k not in self._grids:
            self._grids[k] = nearest._grid(self.regions[k][4], 16)
        return self._grids[k]

    def spacing(self, k: int) -> float:
        """The region's volume over every page in it, a guest's pages included."""
        ks = self.regs[self.regions[k][:2]]
        a = max(self.area[h] for h in ks) or len(self.regions[k][4]) / volume.SAMPLES  # host gone
        count = max(sum(self.t.clusters[h]["count"] for h in ks), 1)
        return (max(a * volume.SAMPLES * self.vol, 1e-6) / count) ** (1 / 3)

    def settle_rows(self, ks, pts, rows, cuts, *, crowds) -> None:
        """Into their regions: points outside it, near a border or near the surface snap to its
        nearest interior sample. Region i is lobe `ks[i]`'s, its points `pts[cuts[i]:cuts[i +
        1]]`, pages `rows` of them; `crowds[i]` is whether it is a crowd. Every region gets what
        it would alone (a point's cell, border distance and field come from its row alone)."""
        regions = self.regions
        pts = np.array(pts, float)
        rows = np.asarray(rows)
        sg = np.repeat(np.arange(len(ks)), np.diff(cuts))
        cell, gap = np.empty(len(pts), np.int64), np.empty(len(pts))
        for body in {regions[k][0] for k in ks}:  # a part's regions share its sites
            mine = [i for i, k in enumerate(ks) if regions[k][0] == body]
            sel = np.isin(sg, mine)
            _, _, s, wt, _ = regions[ks[mine[0]]]
            cell[sel], gap[sel] = lobe_regions._assign(pts[sel], s, wt)
        fld = volume._field_in(pts, cuts)
        j = np.array([regions[k][1] for k in ks])[sg]
        bad = np.flatnonzero(
            (cell != j) | (gap < lobe_regions.GAP / 2) | (fld > -volume.MARGIN / 2)
        )
        if len(bad):
            pts[bad] = self._snapped(ks, pts, rows, sg, bad, crowds=crowds)
        self.pos[rows] = np.round(pts, 5)

    def _snapped(self, ks, pts, rows, sg, bad, *, crowds) -> np.ndarray:
        """Where the points `bad` go: the nearest sample of their region, a little jittered."""
        sb = sg[bad]
        at = np.r_[0, np.flatnonzero(sb[1:] != sb[:-1]) + 1, len(bad)]
        to = np.empty((len(bad), 3))
        for a, b in zip(at[:-1].tolist(), at[1:].tolist(), strict=True):
            i = int(sb[a])
            q = self.regions[ks[i]][4]
            x = pts[bad[a:b]]
            near = (
                nearest._spots(q, self.grid(ks[i]), x, 1)[:, 0]
                if crowds[i]
                else nearest._nearest(q, x)
            )
            to[a:b] = q[near]
        return to + self.jitter(rows[bad], "snap", 0.6 * lobe_regions.GAP)

    def settle(self, k: int, pts, rows, crowd: bool = False) -> np.ndarray:
        """`settle_rows` for one lobe; returns where its pages are now."""
        self.settle_rows([k], pts, rows, [0, len(pts)], crowds=[crowd])
        return self.pos[rows]

    def _beacon_lobes(self) -> list[int]:
        """The lobes a ring page points toward: topic and domain lobes with a centre."""
        t, ring = self.t, self.ring
        return [
            k
            for k in range(t.nl)
            if not ring[k] and t.hasc[k] and t.clusters[k]["kind"] in ("topic", "domain")
        ] or [k for k in range(t.nl) if not ring[k] and t.hasc[k]]

    def beacons(self, r: int) -> list[int]:
        """The N_BEACONS lobes nearest in meaning to page `r` (none without a vector)."""
        t, cand = self.t, self._cand
        if not t.has[r] or not cand:
            return []
        if r not in self._beaconed:
            sims = t.cent[cand] @ t.vec[r]
            self._beaconed[r] = [
                cand[i] for i in sorted(range(len(cand)), key=lambda i: (-sims[i], i))[:N_BEACONS]
            ]
        return self._beaconed[r]

    # ---- new pages ----

    def place_new(self) -> None:
        """Give every page that has no stored position one."""
        maps = self._fresh_maps()
        later = self._place_lobes(maps)
        crowd = self._crowd_lobes(later)
        self._place_by_links(later, crowd)
        self._level_crowds(later)

    def _fresh_maps(self) -> dict:
        """The map of every lobe with no placed page of its own (and no host): one array."""
        t, pos = self.t, self.pos
        fresh_lobes = []  # (a lobe's own pages are placed by its own turn below, and no other's)
        for k in range(t.nl):
            emb = [
                r for r in np.flatnonzero((t.pl == k) & np.isnan(pos[:, 0])).tolist() if t.has[r]
            ]
            if (
                not self.ring[k]
                and emb
                and "host" not in self.lobes[t.lid[k]]
                and not ((t.pl == k) & t.has & ~np.isnan(pos[:, 0])).any()
            ):
                fresh_lobes.append((k, emb))
        return dict(
            zip(
                (k for k, _ in fresh_lobes),  # the maps of every fresh lobe, in one array
                inlobe._embed_many(
                    [t.vec[emb] for _, emb in fresh_lobes], [t.lid[k] for k, _ in fresh_lobes]
                ),
                strict=True,
            )
        )

    def _place_lobes(self, maps: dict) -> list[int]:
        """Place what each lobe can place on its own; returns the rows left for the links."""
        t, pos = self.t, self.pos
        later: list[int] = []
        for k in range(t.nl):
            rows = np.flatnonzero((t.pl == k) & np.isnan(pos[:, 0])).tolist()
            if not rows:
                continue
            if self.ring[k]:
                self._place_ring(rows)
                continue
            emb = [r for r in rows if t.has[r]]
            later += [r for r in rows if not t.has[r]]
            own_placed = ((t.pl == k) & t.has & ~np.isnan(pos[:, 0])).any()
            if emb and "host" not in self.lobes[t.lid[k]] and not own_placed:
                q = self.regions[k][4]  # a fresh region: the lobe's map, filling it
                self.settle(k, inlobe._fill(inlobe._fit(maps[k], q), q, t.lid[k]), emb)
            elif emb:
                self._place_by_meaning(k, emb, later)
        return later

    def _place_ring(self, rows: list[int]) -> None:
        """Chats on the ring: round it toward the lobes they are about, seeded for the rest."""
        t = self.t
        pts = []
        for r in rows:
            u = seeded._u(f"ring:{t.ids[r]}", 4)
            bl = self.beacons(r)
            if bl:
                wgt = np.exp(20 * (t.cent[bl] @ t.vec[r] - 1))
                a = math.atan2(float(wgt @ self.anchor[bl, 0]), float(wgt @ self.anchor[bl, 2]))
            else:
                a = 2 * math.pi * u[3]
            a += (u[0] - 0.5) * 0.3
            rho, phi = volume.RING_W * math.sqrt(u[1]), 2 * math.pi * u[2]  # in the band's section
            rr = volume.RING_R + rho * math.cos(phi)
            y = volume.RING_Y + rho * math.sin(phi)
            pts.append((rr * math.sin(a), y, rr * math.cos(a)))
        self.pos[rows] = np.round(volume._lower(np.array(pts)), 5)  # clear of the cerebellum

    def _place_by_meaning(self, k: int, emb: list[int], later: list[int]) -> None:
        """Next to the 3 nearest placed neighbours by vector, inside the lobe (its host's first)."""
        t, pos = self.t, self.pos
        host = t.li.get(self.lobes[t.lid[k]].get("host"), k)
        pool = np.flatnonzero((t.pl == k) & t.has & ~np.isnan(pos[:, 0]))
        if not len(pool):
            pool = np.flatnonzero((t.pl == host) & t.has & ~np.isnan(pos[:, 0]))
        if not len(pool):
            later += emb
            return
        best, sims = neighbours._top(t.vec[emb], t.vec[pool], 3)
        wgt = np.exp(50 * (sims - sims[:, :1]))  # the closest in meaning weighs most
        pt = (wgt[..., None] * pos[pool[best]]).sum(1) / wgt.sum(1, keepdims=True)
        self.settle(k, pt + self.jitter(emb, "new", 0.3 * self.spacing(k)), emb)

    def _crowd_lobes(self, later: list[int]) -> set:
        """The lobes of a region with a crowd: its pages are settled together afterwards."""
        crowd: set = set()
        if len(later) >= page_room.CROWD_MIN:
            for ks in self.regs.values():
                if np.isin(self.t.pl[later], ks).sum() >= page_room.CROWD_MIN:
                    crowd.update(ks)
        return crowd

    def _place_by_links(self, later: list[int], crowd: set) -> None:
        """Pages with no vector: by their placed links (best linked first), else a seeded spot.
        A page reads only the places of pages before it in that order, so the pages with no such
        link between them (a wave, `_link_waves`) are placed in one go: the same places as one at
        a time, a thousand fewer settle calls."""
        t, pos = self.t, self.pos
        for wave in _link_waves(t, sorted(later, key=lambda r: (-t.deg[r], t.ids[r]))):
            pts = []
            for r in wave:  # every page of a wave reads `pos` as it stood before the wave
                k = t.pl[r]
                placed = [x for x in t.nbrs[r] if not np.isnan(pos[x, 0])]
                if placed:
                    pt = pos[placed].mean(0) + self.jitter([r], "link", 0.5 * self.spacing(k))[0]
                else:
                    q = self.regions[k][4]
                    spot = int(seeded._u(f"seed:{t.ids[r]}", 1)[0] * len(q))
                    pt = q[spot] + self.jitter([r], "seed", 0.5 * lobe_regions.GAP)[0]
                pts.append(pt)
            # (a crowd's page keeps its point as it is: `_level` and the settle below take it
            # from here); each other page is a region of its own, so it settles as it would alone
            lone = [i for i, r in enumerate(wave) if t.pl[r] not in crowd]
            for i in set(range(len(wave))) - set(lone):
                pos[wave[i]] = np.round(pts[i], 5)
            if lone:
                self.settle_rows(
                    [t.pl[wave[i]] for i in lone],
                    np.array([pts[i] for i in lone]),
                    [wave[i] for i in lone],
                    np.arange(len(lone) + 1),
                    crowds=[False] * len(lone),
                )

    def _level_crowds(self, later: list[int]) -> None:
        """A crowd of pages with no vector is spread over its region's samples, rank for rank."""
        if len(later) < page_room.CROWD_MIN:
            return
        t, pos = self.t, self.pos
        rows = np.array(sorted(later))
        for ks in self.regs.values():
            rr = rows[np.isin(t.pl[rows], ks)]
            if len(rr) >= page_room.CROWD_MIN:
                q = self.regions[ks[0]][4]
                spread = lobe_regions._level(pos[rr], q) + self.jitter(
                    rr, "level", 0.5 * self.spacing(ks[0])
                )
                self.settle(ks[0], spread, rr, True)


def _link_waves(t, order: list[int]) -> list[list[int]]:
    """`order` (pages in the order they are placed) cut into waves: a page's wave is one after
    the latest wave of a linked page that comes before it, so a wave's pages do not read each
    other's places. Each wave keeps the order."""
    rank = {r: i for i, r in enumerate(order)}
    wave: dict[int, int] = {}
    out: list[list[int]] = []
    for r in order:
        w = 1 + max((wave[x] for x in t.nbrs[r] if rank.get(x, len(order)) < rank[r]), default=-1)
        wave[r] = w
        if w == len(out):
            out.append([])
        out[w].append(r)
    return out
