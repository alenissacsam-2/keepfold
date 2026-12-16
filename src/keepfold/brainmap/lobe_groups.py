"""Groups inside a big lobe: spherical k-means that must hold across seeded runs.

A lobe splits by meaning only where the split is stable; each group is named by the words
its page titles share (`_labels`)."""

from __future__ import annotations

import hashlib
import math
from collections import Counter

import numpy as np

from keepfold.index import STOPWORDS
from keepfold.textnorm import WORD_RE

from . import seeded

__all__ = [
    "GROUP_MIN",
    "GROUP_MAX",
    "GROUP_ROUNDS",
    "GROUP_GAP",
    "GROUP_SEEDS",
    "GROUP_JACCARD",
    "GROUP_AGREE",
    "_kmeans",
    "_stable",
    "_groups",
    "_words",
    "_labels",
    "page_groups",
]

# a non-ring lobe of GROUP_MIN+ embedded pages splits in two (spherical k-means, GROUP_ROUNDS at
# most), and so does each half of GROUP_MIN+ pages, up to GROUP_MAX groups; a full layout keeps
# pages of two groups GROUP_GAP x the room of one group apart, so the groups read as patches
# (3 Dec, the owner's 85 groups: a page's nearest page in its group 0.83 -> 0.95 at 1.3, 0.96 at
# 1.5; the bench's meaning kept 0.551 -> 0.550 at 1.3, 0.549 at 1.5, 0.544 at 1.8)
GROUP_MIN, GROUP_MAX, GROUP_ROUNDS, GROUP_GAP = 60, 8, 30, 1.3

# ... a split only where both halves hold across GROUP_SEEDS seeded runs, a mean best-match
# Jaccard of GROUP_JACCARD or more, and a page stays in its half only when it follows it in
# GROUP_AGREE of the runs; the rest stays ungrouped (4 Dec, the owner's 24 big lobes: whole-
# partition agreement, a mean ARI of 0.8 over a sqrt(n / 15)-way split, split 2 into 4 groups;
# this splits 15 into 39, in 1.3 s)
GROUP_SEEDS, GROUP_JACCARD, GROUP_AGREE = 10, 0.75, 0.8


def _kmeans(v: np.ndarray, g: int, key: str) -> np.ndarray:
    """Each unit row's group of `g` by spherical k-means (k-means++ seeded by `key`), at most
    GROUP_ROUNDS rounds; groups numbered largest first (ties by their first row), an empty one
    left out."""
    n = len(v)
    rng = np.random.default_rng(
        int.from_bytes(hashlib.blake2b(f"group:{key}".encode(), digest_size=8).digest(), "little")
    )
    c = [int(rng.integers(n))]
    d = 1 - v @ v[c[0]]
    for _ in range(1, g):  # a squared chord is 2 (1 - cos)
        w = np.maximum(d, 0).astype(np.float64)
        c.append(int(rng.choice(n, p=w / w.sum())) if w.sum() > 0 else int(rng.integers(n)))
        d = np.minimum(d, 1 - v @ v[c[-1]])
    cen, lab = v[c].copy(), None
    for _ in range(GROUP_ROUNDS):
        new = np.argmax(v @ cen.T, axis=1)
        if lab is not None and (new == lab).all():
            break
        lab = new
        for t in range(g):
            if (m := lab == t).any():
                cen[t] = seeded._unit(v[m].sum(0))
    cnt = np.bincount(lab, minlength=g)
    first = [int(np.argmax(lab == t)) if cnt[t] else n for t in range(g)]
    rank = np.empty(g, np.int64)
    rank[sorted(range(g), key=lambda t: (-cnt[t], first[t]))] = np.arange(g)
    return rank[lab]


def _stable(v: np.ndarray, g: int, key: str) -> np.ndarray | None:
    """The groups of `g` that hold across GROUP_SEEDS seeded `_kmeans` runs (`key`, `key#1`,
    ...), the best run by k-means' objective the reference: a kept group's best-match
    Jaccard with the other runs' groups, averaged over them, is GROUP_JACCARD or more, and a
    page stays in it only when it follows it (lands in its best match) in GROUP_AGREE of the
    other runs. Kept groups are numbered largest first; any other page gets -1. None when
    fewer than 2 groups hold."""
    runs = [_kmeans(v, g, key if s == 0 else f"{key}#{s}") for s in range(GROUP_SEEDS)]

    v64 = v.astype(np.float64)  # the matmul below took this copy on every call

    def fit(lab):  # spherical k-means' objective: the length of each group's summed vector
        return float(np.linalg.norm(np.eye(g)[lab].T @ v64, axis=1).sum())

    best = max(range(len(runs)), key=lambda s: (fit(runs[s]), -s))
    ref, n, others = runs[best], len(v), max(len(runs) - 1, 1)
    size = np.bincount(ref, minlength=g)
    jac, agree = np.zeros(g), np.zeros(n)
    for s, r in enumerate(runs):
        if s == best:
            continue
        inter = np.bincount(ref * g + r, minlength=g * g).reshape(g, g)
        j = inter / (size[:, None] + np.bincount(r, minlength=g)[None] - inter).clip(1)
        jac += j.max(1)
        agree += r == j.argmax(1)[ref]  # the page follows its group in this run
    kept = (jac / others >= GROUP_JACCARD) & (size > 0)
    lab = np.where(kept[ref] & (agree >= GROUP_AGREE * others - 1e-9), ref, -1)
    cnt = np.bincount(lab[lab >= 0], minlength=g)
    if (cnt > 0).sum() < 2:
        return None
    first = [int(np.argmax(lab == t)) for t in range(g)]
    order = sorted(np.flatnonzero(cnt).tolist(), key=lambda t: (-cnt[t], first[t]))
    rank = np.full(g + 1, -1)
    rank[order] = np.arange(len(order))
    return rank[lab]


def _groups(v: np.ndarray, key: str) -> np.ndarray | None:
    """A lobe's groups of its unit rows `v`: it splits in two where `_stable(v, 2, key)` holds,
    then each half of GROUP_MIN+ pages the same way (seeded `key/0`, `key/1`, ...), breadth
    first, up to GROUP_MAX groups; a page a split left out gets -1. Groups numbered largest
    first (ties by their first row); None when the lobe stays whole."""
    leaves, queue = [], [(np.arange(len(v)), key)]
    while queue:
        idx, k = queue.pop(0)
        got = (
            _stable(v[idx], 2, k)
            if len(idx) >= GROUP_MIN and len(leaves) + len(queue) + 2 <= GROUP_MAX
            else None
        )
        if got is None:
            leaves.append(idx)
        else:
            queue += [(idx[got == t], f"{k}/{t}") for t in (0, 1)]
    if len(leaves) < 2:
        return None
    lab = np.full(len(v), -1)
    for t, a in enumerate(sorted(leaves, key=lambda a: (-len(a), int(a[0])))):
        lab[a] = t
    return lab


def _words(title: str) -> set[str]:
    """A title's words as the index splits them, lower case: no stopword, none shorter than 3
    characters, no pure number."""
    return {
        w
        for w in WORD_RE.findall(str(title).casefold())
        if len(w) >= 3 and not w.isdigit() and w not in STOPWORDS
    }


def _labels(docs: list[list[str]]) -> list[str]:
    """Each group's label from `docs` (its pages' titles): its top 2 words by class TF-IDF (a
    group's titles are one document; smoothed idf), "word1, word2"."""
    bags = [Counter(w for t in titles for w in _words(t)) for titles in docs]
    df = Counter(w for b in bags for w in b)
    idf = {w: math.log((1 + len(bags)) / (1 + c)) + 1 for w, c in df.items()}
    return [", ".join(sorted(b, key=lambda w: (-b[w] * idf[w], w))[:2]) for b in bags]


def page_groups(t, ring: np.ndarray, memo: dict | None) -> np.ndarray:
    """Each page's group inside its lobe (-1: none), by meaning; ring and small lobes get none.

    A page with no vector joins the group of its most linked embedded neighbour in the lobe.
    `memo` keeps each lobe's groups by its id and its rows' vectors: an embedding saved in one
    lobe redoes only that lobe's seeded runs."""
    pl, has, vec, lid = t.pl, t.has, t.vec, t.lid
    grp = np.full(t.n, -1, np.int64)
    was_g, by_g = (memo.get("groups", {}) if memo is not None else {}), {}
    for k in range(t.nl):
        rows = np.flatnonzero((pl == k) & has)
        if ring[k] or len(rows) < GROUP_MIN:
            continue
        gk = (lid[k], hashlib.blake2b(vec[rows].tobytes(), digest_size=16).digest())
        got = by_g[gk] = was_g[gk] if gk in was_g else _groups(vec[rows], lid[k])
        if got is None:
            continue
        grp[rows] = got
        _join_neighbours(t, k, grp)
    if memo is not None:
        memo["groups"] = by_g
    return grp


def _join_neighbours(t, k: int, grp: np.ndarray) -> None:
    """Each page of lobe `k` with no vector takes the group of its most linked embedded
    neighbour in the lobe (if it has one)."""
    for r in np.flatnonzero((t.pl == k) & ~t.has).tolist():
        nb = [x for x in t.nbrs[r] if t.pl[x] == k and t.has[x]]
        if nb:
            grp[r] = grp[max(nb, key=lambda x: (t.deg[x], -x))]
