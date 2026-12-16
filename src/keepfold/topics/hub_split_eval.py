"""Measure automatic splits against the hand splits already in the vault. Read-only.

`evaluate_splits` compares, per hub that was split by hand, browse cost, cohesion and agreement
(ARI) of the manual and the automatic split."""

from __future__ import annotations

from keepfold._lazynp import lazy_np
from keepfold.index import Index

from .hub_attach import heads
from .hub_split import _proposal, _silhouette
from .hub_tree import Tree, members

np = lazy_np(globals())  # numpy loads on first use

__all__ = (
    "_hand_labels",
    "_hand_row",
    "_auto_columns",
    "_compare_hub",
    "_median",
    "_browse",
    "_cohesion",
    "_ari",
    "evaluate_splits",
)


def _browse(sizes: list[int], left: int, n: int) -> float:
    """Share of the flat list's scan saved: a page costs the child list plus its child's list
    (or the parent's leftover list), against n."""
    nc = len(sizes)
    cost = (sum(s * (nc + s) for s in sizes) + left * (nc + left)) / n
    return 1.0 - cost / n


def _cohesion(X: np.ndarray, groups: list[list[int]]) -> float:
    """Mean pairwise cosine within each group, weighted by group size."""
    num = den = 0.0
    for g in groups:
        m = len(g)
        if m >= 2:
            s = X[g].sum(axis=0)
            num += m * (float(s @ s) - m) / (m * (m - 1))
            den += m
    return num / den if den else 0.0


def _ari(a, b) -> float:
    """Adjusted Rand index of two labelings."""
    _, ai = np.unique(a, return_inverse=True)
    _, bi = np.unique(b, return_inverse=True)
    M = np.zeros((ai.max() + 1, bi.max() + 1))
    np.add.at(M, (ai, bi), 1)

    def c2(x):
        return float((x * (x - 1) / 2).sum())

    s, sa, sb = c2(M), c2(M.sum(axis=1)), c2(M.sum(axis=0))
    exp = sa * sb / c2(np.array([len(ai)]))
    top = (sa + sb) / 2
    return (s - exp) / (top - exp) if abs(top - exp) > 1e-12 else 1.0


def _hand_labels(t: Tree, h: str, hv: dict, mem: dict) -> dict[str, int]:
    """page -> index of the child hub it was filed under by hand; -1 for the pages the parent
    kept. Empty when the hub has no hand-made children holding pages."""
    label: dict[str, int] = {}
    for j, kid in enumerate(t.kids.get(h, [])):
        for p in sorted(mem.get(kid, ())):
            if p in hv:
                label.setdefault(p, j)
    if not label:
        return label
    for p in mem.get(h, ()):
        if p in hv:
            label.setdefault(p, -1)  # the parent's leftover list
    return label


def _hand_row(h: str, ids: list[str], X, man) -> dict:
    """The manual split's silhouette, browse cost and cohesion."""
    inside = man >= 0
    msil = (
        float(_silhouette(X[inside], man[inside]).mean())
        if len(set(man[inside].tolist())) > 1
        else 0.0
    )
    mgroups = [np.flatnonzero(man == j).tolist() for j in sorted(set(man[inside].tolist()))]
    return {
        "hub": h,
        "n": len(ids),
        "manual_sil": msil,
        "manual_browse": _browse([len(g) for g in mgroups], int((~inside).sum()), len(ids)),
        "manual_cohesion": _cohesion(X, mgroups),
    }


def _auto_columns(prop: dict, ids: list[str], man, X) -> dict:
    """The automatic split's silhouette, browse cost, cohesion and ARI against the hand split."""
    pos = {p: i for i, p in enumerate(ids)}
    agroups = [[pos[p] for p in c["members"]] for c in prop["clusters"]]
    auto = np.full(len(ids), -1)
    for j, g in enumerate(agroups):
        auto[g] = j
    return {
        "auto_sil": prop["silhouette"],
        "k": prop["k"],
        "auto_browse": _browse([len(g) for g in agroups], len(prop["stay"]), len(ids)),
        "auto_cohesion": _cohesion(X, agroups),
        "ari": _ari(man, auto),
    }


def _compare_hub(index: Index, t: Tree, h: str, hv: dict, mem: dict, *, seed: int) -> dict | None:
    """One hand-split hub's row, or None when it has too few pages to compare."""
    label = _hand_labels(t, h, hv, mem)
    ids = sorted(label)
    if not label or len(ids) < 10:
        return None
    X = np.stack([hv[p] for p in ids])
    man = np.array([label[p] for p in ids])
    row = _hand_row(h, ids, X, man)
    prop = _proposal(index, h, ids, hv, seed=seed, gate=False)
    if prop is not None:
        row.update(_auto_columns(prop, ids, man, X))
    return row


def _median(key: str, rows: list[dict]) -> float:
    return float(np.median([r[key] for r in rows])) if rows else 0.0


def evaluate_splits(index: Index, t: Tree, stack, seed: int = 0) -> dict:
    """The hand-split hubs (children holding pages, at least 10 pages in
    all): the manual split's silhouette (its p25 calibrates SIL_MIN), browse-cost reduction
    manual vs automatic, cohesion, and ARI at the chosen k. Read-only."""
    hv, mem = heads(stack), members(index, t)
    rows = [
        row
        for h in sorted(t.parent)
        if (row := _compare_hub(index, t, h, hv, mem, seed=seed)) is not None
    ]
    done = [r for r in rows if "auto_browse" in r]
    man_b, auto_b = _median("manual_browse", done), _median("auto_browse", done)
    return {
        "hubs": len(rows),
        "compared": len(done),
        "manual_sil_p25": float(np.percentile([r["manual_sil"] for r in rows], 25))
        if rows
        else 0.0,
        "manual_sil_median": _median("manual_sil", rows),
        "manual_browse": man_b,
        "auto_browse": auto_b,
        "browse_ratio": auto_b / man_b if man_b > 0 else 0.0,
        "manual_cohesion": _median("manual_cohesion", done),
        "auto_cohesion": _median("auto_cohesion", done),
        "ari": _median("ari", done),
        "rows": rows,
    }
