"""Attach a page to the hub nearest its first chunk vector, backing off to a common ancestor.

In: unit vectors (`heads`), the tree and the hubs' member centroids. Out: an `Attach` (hub,
score, the hubs near it) and, for a chat prompt, the hub it is about. Leave-one-out `evaluate`
measures the rule. No vault writes."""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass

from keepfold._lazynp import lazy_np
from keepfold.index import Index

from .consts import FLOOR, MARGIN, MIN_MEMBERS, ROOT, TOUCH_FLOOR
from .hub_tree import Tree, _pages, is_hub, members, page_hubs, tree, unfiled

np = lazy_np(globals())  # numpy loads on first use

__all__ = (
    "heads",
    "centroids",
    "Attach",
    "attach",
    "head_stack",
    "attach_text",
    "_PRIMED",
    "prompt_hub",
    "attach_unfiled",
    "evaluate",
)


def heads(stack) -> dict[str, np.ndarray]:
    """Page id -> its chunk-0 unit vector (the first row per page in `semantic.vectors`)."""
    ids, page, _, vecs = stack
    first = np.searchsorted(page, np.arange(len(ids)))
    return {i: vecs[r] for i, r in zip(ids, first.tolist(), strict=True)}


def centroids(index: Index, t: Tree, stack):
    """(hub ids, member chunk-0 sums (h x d), member counts) for hubs with MIN_MEMBERS."""
    hv = heads(stack)
    ids, sums, counts = [], [], []
    for h, ps in sorted(members(index, t).items()):
        vs = [hv[p] for p in sorted(ps) if p in hv]
        if len(vs) >= MIN_MEMBERS:
            ids.append(h)
            sums.append(np.sum(vs, axis=0))
            counts.append(len(vs))
    dim = stack[3].shape[1]
    return ids, np.asarray(sums, np.float32).reshape(len(ids), dim), np.asarray(counts)


@dataclass
class Attach:
    """Where a page would go: the hub, the best cosine, the hubs near it and the best three."""

    hub: str | None  # None: not attached
    score: float  # the best hub's cosine
    near: list[tuple[str, float]]  # hubs within margin of the best
    top: list[tuple[str, float]]  # the best 3 hubs, for suggestions


def attach(
    vec, t: Tree, cents, exclude=(), *, margin: float = MARGIN, floor: float = FLOOR
) -> Attach:
    """The hub for unit vector `vec`: the LCA of every hub within `margin` of the best cosine
    to a member centroid; none under `floor` or at the root. A hub in `exclude` (the page's
    own) loses the page's vector first (leave-one-out)."""
    ids, sums, counts = cents
    if not ids:
        return Attach(None, 0.0, [], [])
    if exclude:
        sums, counts = sums.copy(), counts.copy()
        for k, h in enumerate(ids):
            if h in exclude:
                sums[k] -= vec
                counts[k] -= 1
    norms = np.linalg.norm(sums, axis=1)
    ok = (counts >= MIN_MEMBERS) & (norms > 1e-9)
    cos = np.where(ok, sums @ vec / np.where(ok, norms, 1.0), -np.inf)
    order = [k for k in np.argsort(-cos, kind="stable").tolist() if ok[k]]
    if not order:
        return Attach(None, 0.0, [], [])
    best = float(cos[order[0]])
    near = [(ids[k], float(cos[k])) for k in order if cos[k] >= best - margin - 1e-9]
    top = [(ids[k], float(cos[k])) for k in order[:3]]
    hub = t.lca([h for h, _ in near]) if best >= floor else None
    return Attach(None if hub in (None, ROOT) else hub, best, near, top)


def head_stack(index: Index, embed):
    """`semantic.vectors` with every page's chunk 0 and no extra chunks."""
    from keepfold import semantic

    dim = len(semantic._embed(embed, ["topic"])[0])
    return semantic.vectors(index, embed, dim, budget=0.0)


def attach_text(index: Index, embed, text: str) -> Attach:
    """The hub `text` belongs under (also Part 1's hook for linking a topic touch)."""
    from keepfold import semantic

    vec = semantic._embed(embed, [text])[0]
    t = tree(index)
    stack = semantic.vectors(index, embed, len(vec), budget=0.0)
    return attach(vec, t, centroids(index, t, stack))


_PRIMED: tuple = (None, None, None)  # prompt_hub's (vector stack, tree, centroids)


def prompt_hub(index: Index, embed, prompt: str, hits: list[dict], save: bool = True) -> str | None:
    """The hub a chat prompt is about (keepfold_prime's `touch`), or None. Two views must agree:
    `attach` of the prompt's bare vector to the member centroids (floor TOUCH_FLOOR, the same
    margin and LCA back-off) and recall, where a hit that is not a mere graph neighbour must be
    that hub, under it, or filed at or under it. No embedder or no hits, no hub. With `save`
    False (the app's dry run) the vector cache is read, never written."""
    from keepfold import semantic

    global _PRIMED
    if embed is None or not hits:
        return None
    # bare, like the page vectors: the bge query prefix compresses the lead of the best hub
    q = semantic._rows_unit(semantic.query_vector(embed, prompt)[None])[0]
    # the recall that made `hits` just read the vectors: search_vectors returns its stack as it
    # is (no page or store change), embedding nothing; tree + centroids cost another ~60 ms
    stack = semantic.search_vectors(index, embed, len(q), save=save)
    if _PRIMED[0] is not stack:  # any page change re-embeds that page, so a new stack
        t = tree(index)
        _PRIMED = (stack, t, centroids(index, t, stack))
    _, t, cents = _PRIMED
    hub = attach(q, t, cents, floor=TOUCH_FLOOR).hub
    for h in hits if hub else ():
        n = index._notes.get(h["id"])
        if n is None or h.get("match") == "linked":
            continue
        if any(hub in t.path(x) for x in ([h["id"]] if is_hub(n) else page_hubs(n, t.parent))):
            return hub
    return None


def attach_unfiled(
    index: Index, embed, margin: float = MARGIN, floor: float = FLOOR, limit: int | None = None
) -> tuple[int, list[tuple[str, Attach]]]:
    """(pages tried, [(page, Attach)]) over the unfiled pages; `limit` tries a seeded sample."""
    t = tree(index)
    stack = head_stack(index, embed)
    cents, hv = centroids(index, t, stack), heads(stack)
    scope = [p for p in unfiled(index, t) if p in hv]
    if limit is not None:
        random.Random(0).shuffle(scope)
        scope = scope[: max(0, limit)]
    return len(scope), [(p, attach(hv[p], t, cents, (), margin=margin, floor=floor)) for p in scope]


def evaluate(
    index: Index, t: Tree, stack, margins=(0.01, 0.02, 0.03), floor: float = FLOOR
) -> list[dict]:
    """Leave-one-out over pages with hubs : per margin the share attached,
    and of those the share on one of the page's hubs or an ancestor (precision) or exactly
    on one (exact), plus attachments by depth."""
    hv, cents = heads(stack), centroids(index, t, stack)
    pages = [(i, set(hs)) for i, n in _pages(index) if i in hv and (hs := page_hubs(n, t.parent))]
    rows = []
    for m in margins:
        att = ok = exact = 0
        depth: Counter = Counter()
        for i, hs in pages:
            a = attach(hv[i], t, cents, hs, margin=m, floor=floor)
            if a.hub is None:
                continue
            att += 1
            depth[t.depth(a.hub)] += 1
            exact += a.hub in hs
            ok += any(a.hub in t.path(h) for h in hs)
        rows.append(
            {
                "margin": m,
                "pages": len(pages),
                "attached": att / len(pages) if pages else 0.0,
                "precision": ok / att if att else 0.0,
                "exact": exact / att if att else 0.0,
                "depth": dict(sorted(depth.items())),
            }
        )
    return rows
