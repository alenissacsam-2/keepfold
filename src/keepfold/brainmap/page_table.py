"""The page table of one build: ids, each page's lobe, links, vectors and the lobes' centres.

`read_table` turns the dashboard's pages and lobes into numpy arrays once, so every later step
of `build` (stored layout, placement, fibres) reads the same rows. It reads the vector cache and
never embeds.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import inlobe, lobe_regions, seeded, vectors

__all__ = ["Table", "read_table"]


@dataclass
class Table:
    """Arrays over the `n` pages and `nl` lobes of one build."""

    pages: list[dict]
    clusters: list[dict]
    ids: list[str]
    at: dict[str, int]  # page id -> row
    lid: list[str]  # lobe ids
    li: dict[str, int]  # lobe id -> index
    pl: np.ndarray  # each page's lobe index
    vec: np.ndarray  # page vectors (zero rows where `has` is false)
    has: np.ndarray  # which pages have a vector
    vec_ok: bool  # the vector cache was usable
    stamp: object  # the vector cache's stamp when `memo` can key on it, else a false value
    links: np.ndarray  # (m, 2): every wikilink once, smaller row first
    deg: np.ndarray  # links of each page
    nbrs: list[list[int]]  # linked rows of each page
    base: list  # a group lobe's parent id, else None
    archive: np.ndarray  # which lobes are chats' archive, by kind
    hasc: np.ndarray  # which lobes have a centre
    cent: np.ndarray  # each lobe's mean direction (unit length)
    aff: np.ndarray  # affinity between lobes

    @property
    def n(self) -> int:
        return len(self.pages)

    @property
    def nl(self) -> int:
        return len(self.clusters)


def read_table(root, pages: list[dict], clusters: list[dict], memo: dict | None) -> Table:
    """The arrays of `pages` (the dashboard's) and `clusters` (its lobes)."""
    ids = [p["id"] for p in pages]
    at = {i: k for k, i in enumerate(ids)}
    lid = [c["id"] for c in clusters]
    li = {c: k for k, c in enumerate(lid)}
    pl = np.array([li[p["cluster"]] for p in pages], dtype=np.int64)
    vec, has, vec_ok = vectors._vectors(root, ids, memo)
    links, deg, nbrs = _links(pages, at)
    base = [c["id"].removesuffix("-group") if c["kind"] == "group" else None for c in clusters]
    archive = np.array(
        [
            c["kind"] == "archive" or b in lobe_regions.ARCHIVE
            for c, b in zip(clusters, base, strict=True)
        ],
        bool,
    )
    stamp = vec_ok and memo["vectors"][0] if memo is not None else None
    cent, hasc = _lobe_centres(ids, lid, pl, vec, has, stamp=stamp, memo=memo)
    aff = inlobe._affinity(cent, hasc, links, pl, clusters)
    return Table(
        pages,
        clusters,
        ids,
        at,
        lid,
        li,
        pl,
        vec,
        has,
        vec_ok,
        stamp,
        links,
        deg,
        nbrs,
        base,
        archive,
        hasc,
        cent,
        aff,
    )


def _links(pages: list[dict], at: dict[str, int]):
    """Every wikilink between two known pages once, each page's degree, and its neighbours."""
    n = len(pages)
    ea = np.array(
        [(a, at[x]) for a, p in enumerate(pages) for x in p["links"] if x in at], dtype=np.int64
    ).reshape(-1, 2)
    links = np.unique(np.sort(ea[ea[:, 0] != ea[:, 1]], axis=1), axis=0).reshape(-1, 2)
    deg = np.bincount(links.ravel(), minlength=n)
    nbrs: list[list[int]] = [[] for _ in range(n)]
    for a, b in links.tolist():
        nbrs[a].append(b)
        nbrs[b].append(a)
    return links, deg, nbrs


def _lobe_centres(ids, lid, pl, vec, has, *, stamp, memo):
    """Each lobe's mean direction as a unit vector, and which lobes have one.

    A lobe's sum depends only on its pages' vectors in page order, so `memo` keeps it by lobe id."""
    was, sums = (memo.get("cent", {}) if memo is not None else {}), {}
    cent = np.zeros((len(lid), vec.shape[1]), np.float32)
    hr = np.flatnonzero(has)
    hr = hr[np.argsort(pl[hr], kind="stable")]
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
    return seeded._unit(cent) * hasc[:, None], hasc
