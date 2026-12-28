"""The two passes that give pages room once they are placed: `room_pass` and `apart_pass`.

`room_pass` pushes new points ROOM x their region's spacing off every other page (a full layout
relaxes every page RELAX x apart) and, once per stored layout, moves pages that were stacked.
`apart_pass` then makes sure no two drawn discs overlap at rest. Both push inside the loops of
`page_room` and call back into the `Placer` to put a pushed point back in its region.
"""

from __future__ import annotations

import hashlib

import numpy as np

from . import lobe_groups, nearest, page_room, placement, volume

__all__ = ["SNAP_BATCH", "room_pass", "apart_pass", "snap_back"]

SNAP_BATCH = 3  # snapped pages of a region from which they are put back all at once


# ---- room ----


def room_pass(placer, grp: np.ndarray, st: dict, *, full: bool) -> set:
    """Push new pages apart (and, once per stored layout, stacked old ones); returns the rows of
    stored pages that moved."""
    t, pos, fresh = placer.t, placer.pos, placer.fresh
    repair, moved, todo = st.get("room") != 1, set(), []
    for ks in placer.regs.values():
        rr = np.flatnonzero(np.isin(t.pl, ks))
        if not len(rr):
            continue
        s, mv = placer.spacing(ks[0]), fresh[rr].copy()
        if repair and (~mv).any():  # stored pages too close to another stored page
            o = np.flatnonzero(~mv)
            mv[o[page_room._pairs(pos[rr[o]], page_room.REPAIR * s, np.arange(len(o)))[0]]] = True
            moved.update(rr[mv & ~fresh[rr]].tolist())
        g = np.where(grp[rr] >= 0, t.pl[rr] * lobe_groups.GROUP_MAX + grp[rr], -1)
        if mv.any():
            todo.append((ks[0], rr, np.flatnonzero(mv), s, g if full and (g >= 0).any() else None))
    if todo:
        _push_room(placer, todo, full=full)
    return moved


def _push_room(placer, todo: list, *, full: bool) -> None:
    """Every region's new points pushed apart in one array (`page_room._room_many`)."""
    pos, ids = placer.pos, placer.t.ids
    all_rr = np.concatenate([rr for _, rr, *_ in todo])
    at = np.r_[0, np.cumsum([len(rr) for _, rr, *_ in todo])]

    def keep_room(pts, idx):
        us, cut = placement.runs(at, idx)
        placer.settle_rows(
            [todo[i][0] for i in us],
            pts,
            all_rr[idx],
            cut,
            crowds=[len(todo[i][1]) >= page_room.CROWD_MIN for i in us],
        )
        return pos[all_rr[idx]]

    grouped = [g is not None for *_, g in todo]
    moves = np.concatenate([o + item[2] for o, item in zip(at, todo, strict=False)])
    page_room._room_many(
        pos[all_rr],
        at,
        moves,
        (page_room.RELAX if full else page_room.ROOM) * np.array([item[3] for item in todo]),
        [ids[r] for r in all_rr],
        keep=keep_room,
        rounds=page_room.RELAX_ROUNDS if full else page_room.ROOM_ROUNDS,
        group=np.concatenate(
            [g if g is not None else np.full(len(rr), -1) for _, rr, _, _, g in todo]
        )
        if any(grouped)
        else None,
        grouped=np.array(grouped),
        gap=lobe_groups.GROUP_GAP,
    )


# ---- apart ----


def apart_pass(placer, st: dict, weight: np.ndarray, moved: set, *, full: bool) -> None:
    """No two drawn discs overlap at rest, a hub's included: in each region, on the ring, then
    every two pages as drawn. A new page moves off a placed one, and placed pages move only off
    each other (a page's importance, so its size, changed). `moved` gains the stored pages that
    moved.

    A stored layout the last overlap pass saw with these pages at these sizes, and no new page
    and none `room` moved, stays as that pass left it (at 50k pages a pass of 60 rounds can
    leave a few discs touching, and a rebuild would start the 60 again)."""
    t = placer.t
    rad = page_room._radii(weight, t.deg, t.pl)
    seen = hashlib.sha256("\n".join(t.ids).encode() + rad.astype(np.float32).tobytes()).hexdigest()
    settled = not (full or placer.fresh.any() or moved) and st.get("apart") == seen[:16]
    if not settled:
        _apart_regions(placer, rad, moved)
        _apart_ring(placer, rad, moved)
        _apart_drawn(placer, rad, moved)
    st["room"], st["apart"] = 1, seen[:16]


def _apart_regions(placer, rad: np.ndarray, moved: set) -> None:
    """Pages of each region off each other, all the regions in one array: no page ever meets
    another region's. And no new page nearer than ROOM x spacing to another, as `_room` left it."""
    t, pos, fresh = placer.t, placer.pos, placer.fresh
    sets = [
        (ks, rr)
        for ks in placer.regs.values()
        for rr in [np.flatnonzero(np.isin(t.pl, ks))]
        if len(rr) >= 2
    ]
    if not sets:
        return
    rows = np.concatenate([rr for _, rr in sets])
    off = np.r_[0, np.cumsum([len(rr) for _, rr in sets])]
    lobe = [ks[0] for ks, _ in sets]
    was_at = pos[rows].copy()

    def keep_regions(pts, idx):
        us, cut = placement.runs(off, idx)
        placer.settle_rows(
            [lobe[i] for i in us],
            pts,
            rows[idx],
            cut,
            crowds=[len(sets[i][1]) >= page_room.CROWD_MIN for i in us],
        )
        for a, b, i in zip(cut[:-1].tolist(), cut[1:].tolist(), us, strict=True):
            snap_back(placer, lobe[i], pts[a:b], idx[a:b] - off[i], sets[i][1])
        return pos[rows[idx]]

    page_room._apart_many(
        pos[rows],
        off,
        rad[rows],
        [t.ids[r] for r in rows],
        keep_regions,
        still=~fresh[rows],
        h=page_room.ROOM * np.array([placer.spacing(k) for k in lobe]),
    )
    moved.update(rows[(pos[rows] != was_at).any(1) & ~fresh[rows]].tolist())


def _apart_ring(placer, rad: np.ndarray, moved: set) -> None:
    """The chats on the ring off each other, back into the ring's band."""
    t, pos, fresh = placer.t, placer.pos, placer.fresh
    rr = np.flatnonzero(placer.ring[t.pl])
    if len(rr) < 2:
        return
    was_at = pos[rr].copy()
    page_room._apart(
        pos[rr],
        rad[rr],
        [t.ids[r] for r in rr],
        lambda pts, i: _ring_keep(placer, pts, i, rr),
        still=~fresh[rr],
    )
    moved.update(rr[(pos[rr] != was_at).any(1) & ~fresh[rr]].tolist())


def _apart_drawn(placer, rad: np.ndarray, moved: set) -> None:
    """Every two pages as drawn, each lobe TIGHT of the way to its centre: a page at
    pos + TIGHT / (1 - TIGHT) x its lobe's centre is where it is drawn, over 1 - TIGHT."""
    t, pos, fresh = placer.t, placer.pos, placer.fresh
    reg_of, regl = np.full(t.n, -1), list(placer.regs.values())
    for j, ks in enumerate(regl):
        reg_of[np.isin(t.pl, ks)] = j
    cer = np.flatnonzero(reg_of >= 0)
    if len(cer) <= 1:
        return
    tight = page_room.TIGHT
    shift = tight / (1 - tight) * np.round(placer.centre[t.pl[cer]], 4)
    in_reg: dict = {}  # a region's pages, once

    def keep_all(pts, idx):
        rows = cer[idx]
        pts = pts - shift[idx]
        reg = reg_of[rows]
        by = np.argsort(reg, kind="stable")  # the regions one after another, each in order
        js, cut = np.unique(reg[by], return_index=True)
        js = js.tolist()
        for j in js:
            if j not in in_reg:
                in_reg[j] = np.flatnonzero(reg_of == j)
        placer.settle_rows(
            [regl[j][0] for j in js],
            pts[by],
            rows[by],
            np.r_[cut, len(rows)],
            crowds=[len(in_reg[j]) >= page_room.CROWD_MIN for j in js],
        )
        for j in js:
            m = reg == j
            snap_back(placer, regl[j][0], pts[m], np.searchsorted(in_reg[j], rows[m]), in_reg[j])
        return pos[rows] + shift[idx]

    was_at = pos[cer].copy()
    ids = [t.ids[r] for r in cer]
    page_room._apart(pos[cer] + shift, rad[cer], ids, keep_all, still=~fresh[cer])
    moved.update(cer[(pos[cer] != was_at).any(1) & ~fresh[cer]].tolist())


# ---- putting a pushed point back ----


def _ring_keep(placer, pts, idx, rr) -> np.ndarray:
    """Back into the ring's band, clear of the cerebellum."""
    pos = placer.pos
    pts = np.array(pts, float)
    rho = np.maximum(np.hypot(pts[:, 0], pts[:, 2]), 1e-9)
    sec = np.c_[rho - volume.RING_R, pts[:, 1] - volume.RING_Y]
    sec *= np.minimum(1, volume.RING_W / np.maximum(np.linalg.norm(sec, axis=1), 1e-12))[:, None]
    pts[:, 0] *= (volume.RING_R + sec[:, 0]) / rho
    pts[:, 2] *= (volume.RING_R + sec[:, 0]) / rho
    pts[:, 1] = volume.RING_Y + sec[:, 1]
    pos[rr[idx]] = np.round(volume._lower(pts), 5)
    return pos[rr[idx]]


def snap_back(placer, k: int, pts, idx, rr) -> None:
    """A page `settle_rows` snapped takes the clearest spot near its place (a snap lands on the
    same spot: no way out). `pts` are where the pages were pushed to, `idx` their rows in `rr`,
    the pages of lobe `k`'s region."""
    pos = placer.pos
    out = pos[rr[idx]]
    q = placer.regions[k][4]
    snapped = np.flatnonzero(volume._len3(*(out - pts).T) > 2e-5).tolist()
    if not snapped:
        return
    if len(rr) >= page_room.CROWD_MIN or len(snapped) >= SNAP_BATCH:  # many: all at once
        pos[rr[idx[snapped]]] = np.round(
            nearest._clearest(q, placer.grid(k), pos[rr], idx[snapped], pts[snapped]), 5
        )
        return
    # a column a coordinate: an N x 3 sum over the short axis is several times slower
    cur, reach = pos[rr], 4 * placer.spacing(k)  # `cur` follows `pos`: each snap moves one page
    cc = np.ascontiguousarray(cur.T)
    # the APART_SPOTS nearest samples of every snapped page at once (a lower index on a tie),
    # from the grid of the samples: they do not depend on the pages moved below
    nn = nearest._spots(q, placer.grid(k), pts[snapped]) if len(q) > page_room.APART_SPOTS else None
    for s, i in enumerate(snapped):
        # (with fewer samples than spots: all of them, nearest first)
        c = q[nn[s]] if nn is not None else q[np.argsort(((q - pts[i]) ** 2).sum(1), kind="stable")]
        clear = _clearance(c, cc, idx[i], reach)
        spot = np.round(c[int(np.argmax(clear))], 5)
        cur[idx[i]] = spot
        cc[:, idx[i]] = spot
        pos[rr[idx[i]]] = spot


def _clearance(c: np.ndarray, cc: np.ndarray, row: int, reach: float) -> np.ndarray:
    """Each spot `c`'s distance to the nearest other page (columns `cc`, not page `row`), from
    the pages in a box round the spots: exact where under 0.99 x `reach`, and more than that where
    not (when two are, the pages are all measured)."""
    lo, hi = c.min(0) - reach, c.max(0) + reach
    # the columns of the box, ascending: the first axis cuts the pages down, the others test
    # only what is left (a test of every page on all three axes was a quarter of a snap's time)
    box = np.flatnonzero((cc[0] >= lo[0]) & (cc[0] <= hi[0]))
    for a in (1, 2):
        box = box[(cc[a, box] >= lo[a]) & (cc[a, box] <= hi[a])]
    box = box[box != row]
    clear = nearest._near2(c, cc[:, box]).min(1, initial=np.inf)
    far = clear > (0.99 * reach) ** 2
    if far.sum() > 1:
        clear = nearest._near2(c, cc)
        clear[:, row] = np.inf
        clear = clear.min(1)
    elif far.any():
        clear = far.astype(float)
    return clear
