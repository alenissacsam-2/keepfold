"""Placing visits under the owner's topic hubs: which section of a day page each belongs to.

`hubs` reads the owner's topic hubs from the vault; `place` gives each (URL, private) pair a
section: ("hub", id) when it is close enough to a hub, else ("other", label) from a cluster of
the far pages, else ("site", host) with no embedder. `public` says whether a visit may show on
a public page: only when it is not private and sits under a hub. `keepfold.browse.build` runs
this inside phase 4 of an import and re-exports these names.
"""

from __future__ import annotations

import time
from collections import Counter
from typing import TYPE_CHECKING

import numpy as np

from keepfold import topics
from keepfold.vault import Vault

if TYPE_CHECKING:
    from keepfold.browse.daypages import Item

# a page goes under its nearest hub only from this cosine: the floor calibrated for short text
# (prime's prompt vector) against the same member centroids; below it, an "Other" cluster
HUB_FLOOR = topics.TOUCH_FLOOR
JOIN = 0.75  # far pages join a cluster at this cosine to its centroid

EMBED_BATCH = 256  # texts embedded per call
PROGRESS_S = 5.0  # a phase longer than this says how far it got (counts only)


def hubs(vault: Vault, embed, save: bool = True) -> tuple[list[str], np.ndarray, dict[str, str]]:
    """(hub ids, unit member centroids, hub titles) for hubs with enough members; the root
    topic map is left out (it is not a topic). `save=False` (a dry run) keeps the embedded
    heads out of the vault's vector cache."""
    from keepfold import semantic
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    idx = Index(vault, Catalog.load(vault))
    t = topics.tree(idx)
    dim = len(semantic._embed(embed, ["topic"])[0])
    # only the hub members' heads: the import never pays for embedding every page it wrote
    need = set().union(*topics.members(idx, t).values())
    ids, sums, _ = topics.centroids(
        idx, t, semantic.vectors(idx, embed, dim, budget=0.0, only=need, save=save)
    )
    keep = [n for n, h in enumerate(ids) if h != topics.ROOT]
    sums = sums[keep]
    unit = sums / np.maximum(np.linalg.norm(sums, axis=1, keepdims=True), 1e-9)
    return [ids[n] for n in keep], unit, {ids[n]: t.title.get(ids[n], ids[n]) for n in keep}


def _text(it: Item) -> str:
    """The text a visit is placed by: its search term, title or host, and a start of its excerpt."""
    return " ".join(f"{it.k.search or it.k.title or it.k.host} {it.excerpt[:500]}".split())


def _embed_all(embed, texts: list[str], say=None) -> np.ndarray:
    """`texts` embedded in batches, saying how far it got (`say`, counts only)."""
    from keepfold import semantic

    return semantic.embed_all(
        embed, texts, EMBED_BATCH, say and (lambda s: say(f"topics: {s}")), "page titles"
    )


def _label(titles: list[str], hosts: list[str]) -> str:
    from keepfold.topics import _terms

    words = _terms([titles])[0]
    return " ".join(words) or Counter(hosts).most_common(1)[0][0]


def _clusters(vec: np.ndarray, far: list[int], say=None) -> list[list[int]]:
    """Greedy "Other" clusters of rows `far` of `vec`, in order: a row joins the group whose
    member-sum centroid is nearest at cosine >= JOIN, else starts its own. One matvec per row
    over running sums and norms (a Python loop over the groups was O(far x groups))."""
    groups: list[list[int]] = []
    cents = np.zeros((len(far), vec.shape[1]), vec.dtype)
    norms = np.zeros(len(far), vec.dtype)
    last = time.monotonic()
    for k, n in enumerate(far):
        if say and time.monotonic() - last >= PROGRESS_S:
            say(f"topics: grouped {k} of {len(far)} pages")
            last = time.monotonic()
        g = len(groups)
        sims = cents[:g] @ vec[n] / np.where(norms[:g] > 0, norms[:g], 1.0)
        j = int(np.argmax(sims)) if g else -1
        if j >= 0 and sims[j] >= JOIN:
            groups[j].append(n)
            cents[j] += vec[n]
        else:
            j = g
            groups.append([n])
            cents[j] = vec[n]
        norms[j] = np.linalg.norm(cents[j])
    return groups


def place(
    items: list[Item], embed, hub_ids: list[str], unit: np.ndarray, say=None
) -> dict[tuple[str, bool], tuple]:
    """Section per (scrubbed URL, private), so a private title never shapes a public one:
    ("hub", id) at cosine >= HUB_FLOOR to its nearest hub (searches by their term). Anything
    else is private (`public`) and keyed (url, True): ("other", label) of its cluster, or
    ("site", host) with no embedder or no hubs."""
    first: dict[tuple[str, bool], Item] = {}
    for i in items:
        first.setdefault((i.k.url, i.k.private), i)
    if embed is None or not hub_ids or not first:
        return {(u, True): ("site", i.k.host) for (u, _), i in first.items()}
    keys = list(first)
    texts = [_text(first[k]) for k in keys]
    uniq = list(dict.fromkeys(texts))  # one title on many URLs is embedded once
    at = {t: n for n, t in enumerate(uniq)}
    vec = _embed_all(embed, uniq, say)[[at[t] for t in texts]]
    cos = vec @ unit.T
    best = cos.argmax(axis=1)
    out: dict[tuple[str, bool], tuple] = {}
    far: list[int] = []
    for n, key in enumerate(keys):
        if cos[n, best[n]] >= HUB_FLOOR:
            out[key] = ("hub", hub_ids[best[n]])
        else:
            far.append(n)
    if say:
        say(f"topics: grouping {len(far)} pages under no topic hub")
    groups = _clusters(vec, far, say)
    for g in groups:
        ks = [first[keys[n]].k for n in g]
        label = _label([k.search or k.title for k in ks], [k.host for k in ks])
        for n in g:
            out.setdefault((keys[n][0], True), ("other", label))
    return out


def public(i: Item, where: dict) -> bool:
    """Public is the exception: no sensitive category, maybe or private domain, and placed
    under an existing topic hub. Everything else goes to the private page."""
    return not i.k.private and (where.get((i.k.url, False)) or ("",))[0] == "hub"
