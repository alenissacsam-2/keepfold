"""Measure automatic splits against the hand splits already in the vault. Read-only."""

from __future__ import annotations

from keepfold._lazynp import lazy_np
from keepfold.index import Index

from .hub_attach import heads
from .hub_split import _proposal, _silhouette
from .hub_tree import Tree, members

np = lazy_np(globals())  # numpy loads on first use

__all__ = (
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


def evaluate_splits(index: Index, t: Tree, stack, seed: int = 0) -> dict:
    """REVIEW-1005 §6.4 on the hand-split hubs (children holding pages, at least 10 pages in
    all): the manual split's silhouette (its p25 calibrates SIL_MIN), browse-cost reduction
    manual vs automatic, cohesion, and ARI at the chosen k. Read-only."""
    hv, mem = heads(stack), members(index, t)
    rows = []
    for h in sorted(t.parent):
        label: dict[str, int] = {}
        for j, kid in enumerate(t.kids.get(h, [])):
            for p in sorted(mem.get(kid, ())):
                if p in hv:
                    label.setdefault(p, j)
        if not label:
            continue
        for p in mem.get(h, ()):
            if p in hv:
                label.setdefault(p, -1)  # the parent's leftover list
        ids = sorted(label)
        if len(ids) < 10:
            continue
        X = np.stack([hv[p] for p in ids])
        man = np.array([label[p] for p in ids])
        inside = man >= 0
        msil = (
            float(_silhouette(X[inside], man[inside]).mean())
            if len(set(man[inside].tolist())) > 1
            else 0.0
        )
        mgroups = [np.flatnonzero(man == j).tolist() for j in sorted(set(man[inside].tolist()))]
        row = {
            "hub": h,
            "n": len(ids),
            "manual_sil": msil,
            "manual_browse": _browse([len(g) for g in mgroups], int((~inside).sum()), len(ids)),
            "manual_cohesion": _cohesion(X, mgroups),
        }
        prop = _proposal(index, h, ids, hv, seed, gate=False)
        if prop is not None:
            pos = {p: i for i, p in enumerate(ids)}
            agroups = [[pos[p] for p in c["members"]] for c in prop["clusters"]]
            auto = np.full(len(ids), -1)
            for j, g in enumerate(agroups):
                auto[g] = j
            row.update(
                auto_sil=prop["silhouette"],
                k=prop["k"],
                auto_browse=_browse([len(g) for g in agroups], len(prop["stay"]), len(ids)),
                auto_cohesion=_cohesion(X, agroups),
                ari=_ari(man, auto),
            )
        rows.append(row)
    done = [r for r in rows if "auto_browse" in r]

    def med(key, rs):
        return float(np.median([r[key] for r in rs])) if rs else 0.0

    man_b, auto_b = med("manual_browse", done), med("auto_browse", done)
    return {
        "hubs": len(rows),
        "compared": len(done),
        "manual_sil_p25": float(np.percentile([r["manual_sil"] for r in rows], 25))
        if rows
        else 0.0,
        "manual_sil_median": med("manual_sil", rows),
        "manual_browse": man_b,
        "auto_browse": auto_b,
        "browse_ratio": auto_b / man_b if man_b > 0 else 0.0,
        "manual_cohesion": med("manual_cohesion", done),
        "auto_cohesion": med("auto_cohesion", done),
        "ari": med("ari", done),
        "rows": rows,
    }
