"""The dashboard's `brain` blob: lays the pages out and returns the JSON-ready dict."""

from __future__ import annotations

import hashlib
import json
import logging
import math

import numpy as np

from keepfold import semantic
from keepfold.vault import VaultError

from . import (
    bridges,
    inlobe,
    lobe_geometry,
    lobe_groups,
    lobe_regions,
    nearest,
    neighbours,
    page_room,
    seeded,
    store,
    vectors,
    volume,
)

__all__ = ["LEGEND", "RELAYOUT_SHARE", "build"]

log = logging.getLogger(__name__)

LEGEND = (
    "a colour separates the topics that touch, and the names tell them apart (eight "
    "colours serve every topic, so two far apart may share one); "
    "position = similar meaning (nearby points are related, distances "
    "are approximate); volume grows slower than the page count; counts are exact in "
    "text; bright fibres = your links; faint fibres = similar meaning; warm white "
    "fibres = bridges, the closest pages of two topics."
)

RELAYOUT_SHARE = 0.2


def build(
    vault,
    pages: list[dict],
    clusters: list[dict],
    relayout: bool = False,
    auto_relayout: bool = True,
    memo: dict | None = None,
) -> dict:
    """The dashboard's `brain` key for build_data's pages and
    lobes; reads and, when it changed, rewrites `.keepfold/brain-layout.json`.
    `auto_relayout=False` (the app's live home) never lays the brain out again by itself,
    however much changed: placed pages keep their place and new ones join their neighbours;
    `relayout` still does. `memo` is a dict the caller keeps between builds: the same inputs
    then give the same blob object, and the vector cache, the parsed layout, the lobe geometry,
    each lobe's groups and the nearest-page search are reused while their inputs stay the same.
    With `memo` the blob is also stored in BLOB under a digest of its inputs (`_blob_key`),
    and a process's first build returns the stored one when the digests match; the memo's
    geometry, groups and nearest-page search go to MEMO with it, and come back for the next
    build of the process that read the blob."""
    root, n, nl = vault.root, len(pages), len(clusters)
    inputs = None
    if memo is not None and not relayout:
        inputs = (
            auto_relayout,
            json.dumps(clusters, sort_keys=True),
            [(p["id"], p["cluster"], p["updated"], p["links"]) for p in pages],
            semantic.stamp(root),
            vectors._stamp(root / store.LAYOUT),
        )
        if memo.get("inputs") == inputs:
            return memo["out"]
        if "out" not in memo:  # this process's first build: the stored blob, if it is this one
            key = store._blob_key(inputs, pages)
            if (got := store._read_blob(root, key)) is not None:
                memo["inputs"], memo["out"], memo["blob"] = inputs, got, key
                memo["restore"] = True  # MEMO, read by the next build that needs it
                return got
    if memo is not None and memo.pop("restore", False):
        store._read_memo(root, memo)
    elif memo is not None and "knn" not in memo:  # a stale blob's table still serves
        store._read_memo(root, memo, knn_only=True)
    ids = [p["id"] for p in pages]
    at = {i: k for k, i in enumerate(ids)}
    lid = [c["id"] for c in clusters]
    li = {c: k for k, c in enumerate(lid)}
    pl = np.array([li[p["cluster"]] for p in pages], dtype=np.int64)
    vec, has, vec_ok = vectors._vectors(root, ids, memo)
    ea = np.array(
        [(a, at[x]) for a, p in enumerate(pages) for x in p["links"] if x in at], dtype=np.int64
    ).reshape(-1, 2)
    links = np.unique(np.sort(ea[ea[:, 0] != ea[:, 1]], axis=1), axis=0).reshape(-1, 2)
    deg = np.bincount(links.ravel(), minlength=n)
    nbrs: list[list[int]] = [[] for _ in range(n)]
    for a, b in links.tolist():
        nbrs[a].append(b)
        nbrs[b].append(a)
    base = [c["id"].removesuffix("-group") if c["kind"] == "group" else None for c in clusters]
    ring = np.array(
        [
            c["kind"] == "archive" or b in lobe_regions.ARCHIVE
            for c, b in zip(clusters, base, strict=True)
        ],
        bool,
    )
    hr = np.flatnonzero(has)
    hr = hr[np.argsort(pl[hr], kind="stable")]
    # a lobe's sum depends only on its pages' vectors in page order: `memo` keeps it by lobe id
    stamp = vec_ok and memo["vectors"][0] if memo is not None else None
    was, sums = (memo.get("cent", {}) if memo is not None else {}), {}
    cent = np.zeros((nl, vec.shape[1]), np.float32)
    lk, cut = np.unique(pl[hr], return_index=True)
    ends = [*cut.tolist(), len(hr)]
    for j, k in enumerate(lk.tolist()):  # in page order, bit for bit as np.add.at summed
        rows = hr[ends[j] : ends[j + 1]]
        key = (stamp, [ids[r] for r in rows])
        got = was.get(lid[k])
        if got is None or got[0] != key:
            got = (key, np.cumsum(vec[rows], axis=0)[-1])
        sums[lid[k]] = got
        cent[k] = got[1]
    if memo is not None:
        memo["cent"] = sums
    hasc = np.linalg.norm(cent, axis=1) > 0
    cent = seeded._unit(cent) * hasc[:, None]
    aff = inlobe._affinity(cent, hasc, links, pl, clusters)

    old_text, st = store._read_layout(root, memo)
    # when each page first entered the layout: none for an old layout's pages or a first layout
    had = set(st["pages"]) if st is not None else None
    was_added = st.get("added") if st is not None else None
    if not isinstance(was_added, dict):
        was_added = {}
    was_added = {i: v for i, v in was_added.items() if isinstance(v, str)}
    # `born` outlives a relayout and a parameter change: it is read from the old text too
    try:
        was_born = store._born_days(
            (st if st is not None else json.loads(old_text or "{}")).get("born")
        )
    except ValueError, AttributeError:
        was_born = {}
    # a lobe's colour slot outlives a relayout and a parameter change too, by lobe id
    try:
        was_slot = {
            i: e["slot"]
            for i, e in (st if st is not None else json.loads(old_text or "{}"))
            .get("lobes", {})
            .items()
            if type(e.get("slot")) is int
        }
    except ValueError, AttributeError, TypeError:
        was_slot = {}
    plid = [lid[k] for k in pl.tolist()]  # each page's lobe id
    hasl = has.tolist()
    changed = (
        n
        if st is None
        else sum(
            1
            for k, i in enumerate(ids)
            if (s := st["pages"].get(i)) is None or s[3] != plid[k] or (hasl[k] and not s[4])
        )
    )
    full = relayout or st is None or (auto_relayout and changed > RELAYOUT_SHARE * n)
    if full:
        st = {
            "version": store.VERSION,
            "params_hash": store.PARAMS_HASH,
            "pages": {},
            "lobes": lobe_regions._sites(clusters, base, ring, aff),
        }
    else:
        st["pages"] = {
            i: s for k, i in enumerate(ids) if (s := st["pages"].get(i)) and s[3] == plid[k]
        }
    lobes = st["lobes"]
    for k in range(nl):  # a lobe new since the last layout: a guest in its most affine region
        if lid[k] in lobes:
            continue
        owners = [h for h in range(nl) if "site" in lobes.get(lid[h], {})]
        sited = sorted(i for i, e in lobes.items() if "site" in e)
        if ring[k] or not sited:
            lobes[lid[k]] = {"body": "ring"}
        else:
            host = lid[max(owners, key=lambda h: (aff[k, h], -h))] if owners else sited[0]
            lobes[lid[k]] = {"body": lobes[host]["body"], "host": host}
    if full:  # stored for `_slots`, which holds each while it scores SLOT_FLOOR or more
        for i, v in was_slot.items():
            if i in lobes:
                lobes[i]["slot"] = v
    ring_k = ring  # the lobe's kind; where it sits is the stored body
    ring = np.array([lobes[i]["body"] == "ring" for i in lid], bool)
    # groups inside each big lobe, by meaning; a page with no vector joins its most linked
    # embedded neighbour's in the lobe
    grp = np.full(n, -1, np.int64)
    # `memo` keeps each lobe's groups by its id and its rows' vectors: an embedding saved in
    # one lobe redoes only that lobe's seeded runs
    was_g, by_g = (memo.get("groups", {}) if memo is not None else {}), {}
    for k in range(nl):
        rows = np.flatnonzero((pl == k) & has)
        if ring[k] or len(rows) < lobe_groups.GROUP_MIN:
            continue
        gk = (lid[k], hashlib.blake2b(vec[rows].tobytes(), digest_size=16).digest())
        got = by_g[gk] = was_g[gk] if gk in was_g else lobe_groups._groups(vec[rows], lid[k])
        if got is None:
            continue
        grp[rows] = got
        for r in np.flatnonzero((pl == k) & ~has).tolist():
            nb = [x for x in nbrs[r] if pl[x] == k and has[x]]
            if nb:
                grp[r] = grp[max(nb, key=lambda x: (deg[x], -x))]
    if memo is not None:
        memo["groups"] = by_g
    kind = [c["kind"] for c in clusters]
    gkey = json.dumps([lobes, lid, kind], sort_keys=True)
    hit = memo.get("geometry") if memo is not None else None
    if hit is None or hit[0] != gkey:
        hit = (None, lobe_geometry._geometry(lobes, lid, kind, memo))
        hit = (json.dumps([lobes, lid, kind], sort_keys=True), hit[1])  # now with the slots
        if memo is not None:
            memo["geometry"] = hit
    regions, centre, anchor, normal, area, mesh, color, vol = hit[1]

    # place every page that has no stored position
    pos = np.full((n, 3), np.nan)
    if st["pages"]:
        pos[[at[i] for i in st["pages"]]] = [s[:3] for s in st["pages"].values()]
    fresh = np.isnan(pos[:, 0])
    regs: dict = {}  # each region's lobes: a sited lobe and its guests share one
    for k in range(nl):
        if not ring[k]:
            regs.setdefault(regions[k][:2], []).append(k)

    def jitter(rows, tag, size):
        return (
            np.array([seeded._u(f"{tag}:{ids[r]}", 3) for r in rows]).reshape(-1, 3) - 0.5
        ) * size

    grids = {}  # each region's sample grid, for a crowd

    def grid(k):
        if k not in grids:
            grids[k] = nearest._grid(regions[k][4], 16)
        return grids[k]

    def settle_rows(ks, pts, rows, cuts, crowds):
        """Into their regions: points outside it, near a border or near the surface snap to its
        nearest interior sample. Region i is lobe `ks[i]`'s, its points `pts[cuts[i]:cuts[i +
        1]]`, pages `rows` of them; `crowds[i]` is whether it is a crowd. Every region gets what
        it would alone (a point's cell, border distance and field come from its row alone)."""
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
            sb = sg[bad]
            at = np.r_[0, np.flatnonzero(sb[1:] != sb[:-1]) + 1, len(bad)]
            to = np.empty((len(bad), 3))
            for a, b in zip(at[:-1].tolist(), at[1:].tolist(), strict=True):
                i = int(sb[a])
                q = regions[ks[i]][4]
                x = pts[bad[a:b]]
                near = (
                    nearest._spots(q, grid(ks[i]), x, 1)[:, 0]
                    if crowds[i]
                    else nearest._nearest(q, x)
                )
                to[a:b] = q[near]
            pts[bad] = to + jitter(rows[bad], "snap", 0.6 * lobe_regions.GAP)
        pos[rows] = np.round(pts, 5)

    def settle(k, pts, rows, crowd=False):
        settle_rows([k], pts, rows, [0, len(pts)], [crowd])
        return pos[rows]

    def runs(off, idx):  # the sets (by `off`) the rows `idx` fall in, and where each one starts
        if not len(idx):
            return [], np.zeros(1, np.int64)
        sg = np.searchsorted(off, idx, "right") - 1
        cut = np.r_[0, np.flatnonzero(sg[1:] != sg[:-1]) + 1, len(idx)]
        return sg[cut[:-1]].tolist(), cut

    def spacing(k):  # the region's volume over every page in it, a guest's pages included
        ks = regs[regions[k][:2]]
        a = (
            max(area[h] for h in ks) or len(regions[k][4]) / volume.SAMPLES
        )  # a guest of a gone host
        return (
            max(a * volume.SAMPLES * vol, 1e-6) / max(sum(clusters[h]["count"] for h in ks), 1)
        ) ** (1 / 3)

    cand = [
        k
        for k in range(nl)
        if not ring[k] and hasc[k] and clusters[k]["kind"] in ("topic", "domain")
    ] or [k for k in range(nl) if not ring[k] and hasc[k]]

    beaconed: dict = {}  # (a ring page's beacons are asked for twice)

    def beacons(r):
        if not has[r] or not cand:
            return []
        if r not in beaconed:
            sims = cent[cand] @ vec[r]
            beaconed[r] = [
                cand[t]
                for t in sorted(range(len(cand)), key=lambda t: (-sims[t], t))[: bridges.N_BEACONS]
            ]
        return beaconed[r]

    fresh_lobes = []  # (a lobe's own pages are placed by its own turn below, and no other's)
    for k in range(nl):
        emb = [r for r in np.flatnonzero((pl == k) & np.isnan(pos[:, 0])).tolist() if has[r]]
        if (
            not ring[k]
            and emb
            and "host" not in lobes[lid[k]]
            and not ((pl == k) & has & ~np.isnan(pos[:, 0])).any()
        ):
            fresh_lobes.append((k, emb))
    maps = dict(
        zip(
            (k for k, _ in fresh_lobes),  # the maps of every fresh lobe, in one array
            inlobe._embed_many(
                [vec[emb] for _, emb in fresh_lobes], [lid[k] for k, _ in fresh_lobes]
            ),
            strict=True,
        )
    )

    later = []
    for k in range(nl):
        rows = np.flatnonzero((pl == k) & np.isnan(pos[:, 0])).tolist()
        if not rows:
            continue
        if ring[k]:
            pts = []
            for r in rows:
                u = seeded._u(f"ring:{ids[r]}", 4)
                bl = beacons(r)
                if bl:
                    wgt = np.exp(20 * (cent[bl] @ vec[r] - 1))
                    a = math.atan2(float(wgt @ anchor[bl, 0]), float(wgt @ anchor[bl, 2]))
                else:
                    a = 2 * math.pi * u[3]
                a += (u[0] - 0.5) * 0.3
                rho, phi = (
                    volume.RING_W * math.sqrt(u[1]),
                    2 * math.pi * u[2],
                )  # in the band's section
                rr, y = volume.RING_R + rho * math.cos(phi), volume.RING_Y + rho * math.sin(phi)
                pts.append((rr * math.sin(a), y, rr * math.cos(a)))
            pos[rows] = np.round(volume._lower(np.array(pts)), 5)  # clear of the cerebellum
            continue
        emb = [r for r in rows if has[r]]
        later += [r for r in rows if not has[r]]
        own_placed = ((pl == k) & has & ~np.isnan(pos[:, 0])).any()
        if emb and "host" not in lobes[lid[k]] and not own_placed:
            q = regions[k][4]  # a fresh region: the lobe's map, filling it
            settle(k, inlobe._fill(inlobe._fit(maps[k], q), q, lid[k]), emb)
            continue
        if not emb:
            continue
        host = li.get(lobes[lid[k]].get("host"), k)
        # next to its 3 nearest placed neighbours by vector, inside its lobe (its host's at first)
        pool = np.flatnonzero((pl == k) & has & ~np.isnan(pos[:, 0]))
        if not len(pool):
            pool = np.flatnonzero((pl == host) & has & ~np.isnan(pos[:, 0]))
        if not len(pool):
            later += emb
            continue
        best, sims = neighbours._top(vec[emb], vec[pool], 3)
        wgt = np.exp(50 * (sims - sims[:, :1]))  # the closest in meaning weighs most
        pt = (wgt[..., None] * pos[pool[best]]).sum(1) / wgt.sum(1, keepdims=True)
        settle(k, pt + jitter(emb, "new", 0.3 * spacing(k)), emb)
    crowd = set()  # the lobes of a region with a crowd: its pages are settled together below
    if len(later) >= page_room.CROWD_MIN:
        for ks in regs.values():
            if np.isin(pl[later], ks).sum() >= page_room.CROWD_MIN:
                crowd.update(ks)
    for r in sorted(later, key=lambda r: (-deg[r], ids[r])):  # by links, else a seeded spot
        k = pl[r]
        placed = [x for x in nbrs[r] if not np.isnan(pos[x, 0])]
        if placed:
            pt = pos[placed].mean(0) + jitter([r], "link", 0.5 * spacing(k))[0]
        else:
            q = regions[k][4]
            pt = (
                q[int(seeded._u(f"seed:{ids[r]}", 1)[0] * len(q))]
                + jitter([r], "seed", 0.5 * lobe_regions.GAP)[0]
            )
        if k in crowd:  # (a place to sort by: `_level` and the settle below take it from here)
            pos[r] = np.round(pt, 5)
        else:
            settle(k, pt[None], [r])
    if len(later) >= page_room.CROWD_MIN:
        rows = np.array(sorted(later))
        for ks in regs.values():
            rr = rows[np.isin(pl[rows], ks)]
            if len(rr) >= page_room.CROWD_MIN:
                q = regions[ks[0]][4]
                settle(
                    ks[0],
                    lobe_regions._level(pos[rr], q) + jitter(rr, "level", 0.5 * spacing(ks[0])),
                    rr,
                    True,
                )

    wide = n >= 65535
    none = 0xFFFFFFFF if wide else 65535
    near = np.full((n, bridges.N_NEAR), none, np.int64)
    emb = np.flatnonzero(has)
    nb, ns = neighbours._near(
        memo, [ids[r] for r in emb], vec[emb], max(bridges.N_NEAR, bridges.CSLS_K)
    )
    near[emb, : min(bridges.N_NEAR, nb.shape[1])] = emb[nb[:, : bridges.N_NEAR]]
    r10 = np.zeros(n, np.float32)  # each page's mean cosine to its CSLS_K nearest
    if ns.shape[1]:
        r10[emb] = ns[:, : bridges.CSLS_K].mean(1)

    # fibres: every link; similar pairs, each among the other's N_SIMILAR best by CSLS of its
    # N_NEAR nearest, not a link, the top 1 - SIMILAR_Q of them by CSLS; bridges
    # between lobes; then at most MAX_AUTO similar fibres and bridges a page, the strongest
    sh = nb[:, : bridges.N_NEAR]
    sc = 2 * ns[:, : bridges.N_NEAR] - r10[emb][:, None] - r10[emb[sh]]
    top = np.take_along_axis(sh, np.argsort(-sc, axis=1, kind="stable")[:, : bridges.N_SIMILAR], 1)
    ra, rb = np.repeat(np.arange(len(emb)), top.shape[1]), top.ravel()
    m = (ra < rb) & (top[rb] == ra[:, None]).any(1) if len(ra) else np.zeros(0, bool)
    sa, sb = emb[ra[m]], emb[rb[m]]
    keep = ~np.isin(sa * max(n, 1) + sb, links[:, 0] * max(n, 1) + links[:, 1])
    sa, sb = sa[keep], sb[keep]
    ss = 2 * (vec[sa] * vec[sb]).sum(1) - r10[sa] - r10[sb]
    if len(ss):
        keep = ss >= np.quantile(ss, bridges.SIMILAR_Q)
        sa, sb, ss = sa[keep], sb[keep], ss[keep]
    rows = emb[~ring[pl[emb]]]
    rows = rows[np.argsort(pl[rows], kind="stable")]
    # a full matmul: `memo` keeps the bridges while the vectors, their lobes and the links stay
    key = (stamp, [ids[r] for r in rows], pl[rows].tobytes(), links.tobytes(), r10.tobytes())
    hit = memo.get("bridges") if memo is not None else None
    if not stamp or hit is None or hit[0] != key:
        hit = (
            key,
            bridges._bridges(
                vec,
                rows,
                pl,
                links,
                n,
                r10,
                memo,
                [ids[r] for r in rows],
                np.array([lid[k] for k in pl[rows]]),
            ),
        )
        if memo is not None:
            memo["bridges"] = hit
    ba, bb, bs = hit[1]
    ca, cb = np.concatenate([ba, sa]), np.concatenate([bb, sb])
    cs, ck = np.concatenate([bs, ss]), np.r_[np.full(len(ba), 2), np.ones(len(sa))]
    _, first = np.unique(np.minimum(ca, cb) * max(n, 1) + np.maximum(ca, cb), return_index=True)
    cnt, pick = np.zeros(n, np.int64), []  # a pair both kinds chose stays a bridge
    for t in sorted(first.tolist(), key=lambda t: (-cs[t], t)):
        if cnt[ca[t]] < bridges.MAX_AUTO and cnt[cb[t]] < bridges.MAX_AUTO:
            cnt[ca[t]] += 1
            cnt[cb[t]] += 1
            pick.append(t)
    ca, cb, ck = ca[pick].astype(np.int64), cb[pick].astype(np.int64), ck[pick].astype(np.int64)
    sa, sb = ca[ck == 1], cb[ck == 1]

    # node weight for the renderer's size: links, similar-meaning fibres, recency of `updated`
    sdeg = np.bincount(np.concatenate([sa, sb]).astype(np.int64), minlength=n)
    day = np.array([store._day(p.get("updated")) for p in pages], float)
    recent = np.exp((day - day.max()) / bridges.RECENT) if n else day
    weight = (
        0.6 * np.log1p(deg) / max(math.log1p(deg.max(initial=0)), 1e-9)
        + 0.25 * np.log1p(sdeg) / max(math.log1p(sdeg.max(initial=0)), 1e-9)
        + 0.15 * recent
    )

    # room: a full layout relaxes every page RELAX x spacing apart; later new pages keep ROOM x
    # spacing apart; once per stored layout, its stacked pages move
    repair, moved, todo = st.get("room") != 1, set(), []
    for ks in regs.values():
        rr = np.flatnonzero(np.isin(pl, ks))
        if not len(rr):
            continue
        s, mv = spacing(ks[0]), fresh[rr].copy()
        if repair and (~mv).any():  # stored pages too close to another stored page
            o = np.flatnonzero(~mv)
            mv[o[page_room._pairs(pos[rr[o]], page_room.REPAIR * s, np.arange(len(o)))[0]]] = True
            moved.update(rr[mv & ~fresh[rr]].tolist())
        g = np.where(grp[rr] >= 0, pl[rr] * lobe_groups.GROUP_MAX + grp[rr], -1)
        if mv.any():
            todo.append((ks[0], rr, np.flatnonzero(mv), s, g if full and (g >= 0).any() else None))
    if todo:  # every region in one array
        all_rr = np.concatenate([rr for _, rr, *_ in todo])
        at = np.r_[0, np.cumsum([len(rr) for _, rr, *_ in todo])]

        def keep_room(pts, idx):
            us, cut = runs(at, idx)
            settle_rows(
                [todo[i][0] for i in us],
                pts,
                all_rr[idx],
                cut,
                [len(todo[i][1]) >= page_room.CROWD_MIN for i in us],
            )
            return pos[all_rr[idx]]

        grouped = [g is not None for *_, g in todo]
        moves = np.concatenate([o + t[2] for o, t in zip(at, todo, strict=False)])
        page_room._room_many(
            pos[all_rr],
            at,
            moves,
            (page_room.RELAX if full else page_room.ROOM) * np.array([t[3] for t in todo]),
            [ids[r] for r in all_rr],
            keep_room,
            page_room.RELAX_ROUNDS if full else page_room.ROOM_ROUNDS,
            np.concatenate(
                [g if g is not None else np.full(len(rr), -1) for _, rr, _, _, g in todo]
            )
            if any(grouped)
            else None,
            np.array(grouped),
            lobe_groups.GROUP_GAP,
        )

    def ring_keep(pts, idx, rr):  # back into the ring's band, clear of the cerebellum
        pts = np.array(pts, float)
        rho = np.maximum(np.hypot(pts[:, 0], pts[:, 2]), 1e-9)
        sec = np.c_[rho - volume.RING_R, pts[:, 1] - volume.RING_Y]
        sec *= np.minimum(1, volume.RING_W / np.maximum(np.linalg.norm(sec, axis=1), 1e-12))[
            :, None
        ]
        pts[:, 0] *= (volume.RING_R + sec[:, 0]) / rho
        pts[:, 2] *= (volume.RING_R + sec[:, 0]) / rho
        pts[:, 1] = volume.RING_Y + sec[:, 1]
        pos[rr[idx]] = np.round(volume._lower(pts), 5)
        return pos[rr[idx]]

    def snap_back(k, pts, idx, rr):  # a page `settle_rows` snapped takes the clearest spot near
        crowd = len(rr) >= page_room.CROWD_MIN
        out = pos[rr[idx]]  # (a snap lands on the same spot: no way out)
        q = regions[k][4]
        snapped = np.flatnonzero(volume._len3(*(out - pts).T) > 2e-5).tolist()
        if not snapped:
            return
        if crowd:  # a crowd: the snapped pages together, not one after another
            pos[rr[idx[snapped]]] = np.round(
                nearest._clearest(q, grid(k), pos[rr], idx[snapped], pts[snapped]), 5
            )
            return
        # a column a coordinate: an N x 3 sum over the short axis is several times slower
        cur, reach = pos[rr], 4 * spacing(k)  # `cur` follows `pos`: each snap moves one page
        cc = np.ascontiguousarray(cur.T)
        # the APART_SPOTS nearest samples of every snapped page at once (a lower index on a
        # tie), from the grid of the samples: they do not depend on the pages moved below
        nn = nearest._spots(q, grid(k), pts[snapped]) if len(q) > page_room.APART_SPOTS else None
        for s, t in enumerate(snapped):
            # (with fewer samples than spots: all of them, nearest first)
            c = (
                q[nn[s]]
                if nn is not None
                else q[np.argsort(((q - pts[t]) ** 2).sum(1), kind="stable")]
            )
            # each one's distance to the nearest other page, from the pages in a box round the
            # spots: exact where under 0.99 x `reach`, and more than that where not (when two
            # are, the pages are all measured)
            lo, hi = c.min(0) - reach, c.max(0) + reach
            box = (
                (cc[0] >= lo[0])
                & (cc[0] <= hi[0])
                & (cc[1] >= lo[1])
                & (cc[1] <= hi[1])
                & (cc[2] >= lo[2])
                & (cc[2] <= hi[2])
            )
            box[idx[t]] = False
            clear = nearest._near2(c, cc[:, box]).min(1, initial=np.inf)
            far = clear > (0.99 * reach) ** 2
            if far.sum() > 1:
                clear = nearest._near2(c, cc)
                clear[:, idx[t]] = np.inf
                clear = clear.min(1)
            elif far.any():
                clear = far.astype(float)
            cur[idx[t]] = cc[:, idx[t]] = pos[rr[idx[t]]] = np.round(c[int(np.argmax(clear))], 5)

    # apart: no two drawn discs overlap at rest, a hub's included; in each region, and on the ring;
    # a new page moves off a placed one, and placed pages move only off each other (a page's
    # importance, so its size, changed)
    rad = page_room._radii(weight, deg, pl)
    # a stored layout the last overlap pass saw with these pages at these sizes, and no new page
    # and none `room` moved: it stays as that pass left it (at 50k pages a pass of 60 rounds can
    # leave a few discs touching, and a rebuild would start the 60 again)
    seen = hashlib.sha256("\n".join(ids).encode() + rad.astype(np.float32).tobytes()).hexdigest()
    settled = not (full or fresh.any() or moved) and st.get("apart") == seen[:16]
    if not settled:
        sets = [
            (ks, rr)
            for ks in regs.values()
            for rr in [np.flatnonzero(np.isin(pl, ks))]
            if len(rr) >= 2
        ]
        if sets:  # all the regions in one array: no page ever meets another region's
            rows = np.concatenate([rr for _, rr in sets])
            off = np.r_[0, np.cumsum([len(rr) for _, rr in sets])]
            lobe = [ks[0] for ks, _ in sets]
            was_at = pos[rows].copy()

            def keep_regions(pts, idx):
                us, cut = runs(off, idx)
                settle_rows(
                    [lobe[i] for i in us],
                    pts,
                    rows[idx],
                    cut,
                    [len(sets[i][1]) >= page_room.CROWD_MIN for i in us],
                )
                for a, b, i in zip(cut[:-1].tolist(), cut[1:].tolist(), us, strict=True):
                    snap_back(lobe[i], pts[a:b], idx[a:b] - off[i], sets[i][1])
                return pos[rows[idx]]

            # and no new page nearer than ROOM x spacing to another, as `_room` left it
            page_room._apart_many(
                pos[rows],
                off,
                rad[rows],
                [ids[r] for r in rows],
                keep_regions,
                ~fresh[rows],
                page_room.ROOM * np.array([spacing(k) for k in lobe]),
            )
            moved.update(rows[(pos[rows] != was_at).any(1) & ~fresh[rows]].tolist())
        rr = np.flatnonzero(ring[pl])
        if len(rr) >= 2:
            was_at = pos[rr].copy()
            page_room._apart(
                pos[rr],
                rad[rr],
                [ids[r] for r in rr],
                lambda pts, i, rr=rr: ring_keep(pts, i, rr),
                ~fresh[rr],
            )
            moved.update(rr[(pos[rr] != was_at).any(1) & ~fresh[rr]].tolist())
        # then every two pages as drawn, each lobe TIGHT of the way to its centre: a page at
        # pos + TIGHT / (1 - TIGHT) x its lobe's centre is where it is drawn, over 1 - TIGHT
        reg_of, regl = np.full(n, -1), list(regs.values())
        for j, ks in enumerate(regl):
            reg_of[np.isin(pl, ks)] = j
        cer = np.flatnonzero(reg_of >= 0)
        shift = page_room.TIGHT / (1 - page_room.TIGHT) * np.round(centre[pl[cer]], 4)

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
            settle_rows(
                [regl[j][0] for j in js],
                pts[by],
                rows[by],
                np.r_[cut, len(rows)],
                [len(in_reg[j]) >= page_room.CROWD_MIN for j in js],
            )
            for j in js:
                m = reg == j
                snap_back(regl[j][0], pts[m], np.searchsorted(in_reg[j], rows[m]), in_reg[j])
            return pos[rows] + shift[idx]

        if len(cer) > 1:
            was_at = pos[cer].copy()
            page_room._apart(
                pos[cer] + shift, rad[cer], [ids[r] for r in cer], keep_all, ~fresh[cer]
            )
            moved.update(cer[(pos[cer] != was_at).any(1) & ~fresh[cer]].tolist())
    st["room"], st["apart"] = 1, seen[:16]

    for k, i in enumerate(ids):
        s = st["pages"].get(i)
        if s is None or k in moved:
            st["pages"][i] = [
                *(float(x) for x in pos[k]),
                lid[pl[k]],
                int(has[k]) if s is None else s[4],
            ]
    now = store._now() if had is not None and any(i not in had for i in ids) else None
    st["added"] = {
        i: v
        for i in ids
        if (v := was_added.get(i) or (now if had is not None and i not in had else None))
    }
    born = st["born"] = store._stamp_born(vault, pages, was_born)
    text = json.dumps(st, sort_keys=True, separators=(",", ":"))
    if text != old_text:
        try:
            vault.write_text(root / store.LAYOUT, text)
            if memo is not None:  # what was just written is what the next build reads
                memo["layout"] = (vectors._stamp(root / store.LAYOUT), text, st)
        except (VaultError, OSError) as e:  # a view cache: the next build lays it out again
            log.warning("brain layout not saved: %s", e)

    # depth inside the surface as placed; 0 on the ring
    dep = np.zeros(n)
    keepfold = ~ring[pl] if n else np.zeros(0, bool)
    if keepfold.any():
        dep[keepfold] = np.maximum(-volume._field(pos[keepfold]), 0)

    fa = np.concatenate([links[:, 0], ca]).astype(np.int64)
    fb = np.concatenate([links[:, 1], cb]).astype(np.int64)
    home = np.where(ring[pl][:, None], pos, centre[pl]) if n else pos  # ring ends: no pull
    mid = (pos[fa] + pos[fb]) / 2
    seed = np.array([seeded._u(f"fibre:{i}", 6) for i in ids]).reshape(
        -1, 6
    )  # a pair's: both ends'
    ctrl = (
        mid
        + bridges.PULL * ((home[fa] + home[fb]) / 2 - mid)
        + ((seed[fa, :3] + seed[fb, 3:]) % 1 - 0.5) * 2 * bridges.JITTER
    )
    fibres = {
        "a": lobe_geometry._b64(fa, "<u4"),
        "b": lobe_geometry._b64(fb, "<u4"),
        "c": lobe_geometry._b64(ctrl, "<f4"),
        "k": lobe_geometry._b64([0] * len(links) + ck.tolist(), "u1"),
    }

    # groups: each page's within its lobe (255: none), and each group's lobe, label, centre, count
    groups, docs = [], []
    for k in range(nl):
        for t in range(int(grp[pl == k].max(initial=-1)) + 1):
            m = (pl == k) & (grp == t)
            groups.append(
                {"lobe": lid[k], "centre": lobe_geometry._r(pos[m].mean(0)), "count": int(m.sum())}
            )
            docs.append([pages[r]["title"] or "" for r in np.flatnonzero(m).tolist()])
    for g, label in zip(groups, lobe_groups._labels(docs), strict=True):
        g["label"] = label

    cross: dict = {}
    for la, lb in np.sort(pl[links], axis=1).tolist():
        if la != lb and not ring[la] and not ring[lb]:
            cross[la, lb] = cross.get((la, lb), 0) + 1
    tracts = []
    for (a, b), cnt in sorted(cross.items(), key=lambda t: (-t[1], t[0]))[: bridges.N_TRACTS]:
        if cnt < 2:
            break
        p1, p2 = (anchor[a] + (anchor[b] - anchor[a]) * t for t in (1 / 3, 2 / 3))
        tracts.append(
            {
                "a": a,
                "b": b,
                "n": cnt,
                "p": [
                    lobe_geometry._r(anchor[a]),
                    lobe_geometry._r(0.55 * p1),
                    lobe_geometry._r(0.55 * p2),
                    lobe_geometry._r(anchor[b]),
                ],
            }
        )  # 45 % toward the centre

    out = {
        "version": store.VERSION,
        "legend": LEGEND,
        "nodes": {
            "ids": ids,
            "xyz": lobe_geometry._b64(pos, "<f4"),
            "lobe": lobe_geometry._b64(pl, "<u2"),
            "depth": lobe_geometry._b64(dep, "<f4"),
            "embedded": lobe_geometry._b64(has, "u1"),
            "weight": lobe_geometry._b64(np.clip(weight, 0, 1), "<f4"),
            "added": store._recent(st["added"]),
            "born": lobe_geometry._b64([born[i] for i in ids], "<u2"),
            "group": lobe_geometry._b64(np.where(grp >= 0, grp, 255), "u1"),
        },
        "groups": groups,
        "lobes": [
            {
                "id": c["id"],
                "title": c["title"],
                "kind": c["kind"],
                "count": c["count"],
                "anchor": lobe_geometry._r(anchor[k]),
                "normal": lobe_geometry._r(normal[k]),
                "centre": lobe_geometry._r(centre[k]),
                "color": color[k],
                "slot": lobes[lid[k]].get("slot", 0),
                "archive": bool(ring_k[k]),
                "area": round(float(area[k]), 4),
            }
            for k, c in enumerate(clusters)
        ],
        "mesh": mesh,
        "fibres": fibres,
        "tracts": tracts,
        "near": {"ids": lobe_geometry._b64(near, "<u4" if wide else "<u2")},
        "beacons": {str(r): bl for r in np.flatnonzero(ring[pl]).tolist() if (bl := beacons(r))},
        "stats": {
            "embedded": int(has.sum()),
            "unembedded": int(n - has.sum()),
            "relayout": bool(full),
            "vectors": vec_ok,
        },
    }
    if inputs is not None:  # the layout as it is now on disk: this build may have written it
        memo["inputs"], memo["out"] = (*inputs[:4], vectors._stamp(root / store.LAYOUT)), out
        key = store._blob_key(memo["inputs"], pages)
        if memo.get("blob") != key and store._if_current(
            vault,
            inputs[3],
            lambda: store._write_blob(vault, key, out, st["added"]),
            lambda: store._write_memo(vault, key, memo),
        ):
            memo["blob"] = key
    return out
