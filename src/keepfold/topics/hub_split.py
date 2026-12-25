"""Split proposals for a big hub: cluster its pages, label the clusters, create the child hubs.

`propose_split` is read-only and returns clusters with a hash of its inputs; `apply_split`
recomputes it, checks the hash and validates everything before its first write."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from collections import Counter

from keepfold._lazynp import lazy_np
from keepfold.catalog import page_slug
from keepfold.index import Index
from keepfold.vault import Vault, VaultError, invalid, scan_secrets

from . import consts
from .consts import (
    ITERS,
    LABEL_STOP,
    MAX_DEPTH,
    MAX_HUBS,
    MAX_K,
    MAX_SHARE,
    MIN_CHILD,
    RESTARTS,
)
from .hub_attach import head_stack, heads
from .hub_build import build
from .hub_place import place
from .hub_tree import Tree, members, page_hubs, tree

np = lazy_np(globals())  # numpy loads on first use
log = logging.getLogger(__name__)

__all__ = (
    "_kmeans",
    "_silhouette",
    "_cluster",
    "_terms",
    "_proposal",
    "propose_split",
    "split_candidates",
    "proposal_path",
    "write_proposal",
    "auto_children",
    "_check_children",
    "_child_spec",
    "_id_taken",
    "_child_ids",
    "_moves",
    "_write_split",
    "apply_split",
)


def _kmeans(X: np.ndarray, k: int, seed: int) -> np.ndarray:
    """Spherical k-means with k-means++ starts: labels of the best of RESTARTS seeded runs by
    total cosine to the centroids. A cluster that empties keeps its old centroid."""
    rng = np.random.default_rng([seed, k])
    best, best_score = None, -np.inf
    for _ in range(RESTARTS):
        C = [X[rng.integers(len(X))]]
        for _ in range(k - 1):
            w = np.clip(1.0 - np.max(X @ np.asarray(C).T, axis=1), 0.0, None).astype(float) ** 2
            C.append(
                X[rng.choice(len(X), p=w / w.sum())] if w.sum() > 1e-12 else X[rng.integers(len(X))]
            )
        C = np.asarray(C)
        for _ in range(ITERS):
            lab = np.argmax(X @ C.T, axis=1)
            S = np.zeros_like(C)
            np.add.at(S, lab, X)
            norm = np.linalg.norm(S, axis=1)
            new = np.where((norm > 1e-9)[:, None], S / np.maximum(norm, 1e-9)[:, None], C)
            if np.allclose(new, C):
                break
            C = new
        sims = X @ C.T
        lab = np.argmax(sims, axis=1)
        score = float(sims[np.arange(len(X)), lab].sum())
        if score > best_score + 1e-9:
            best, best_score = lab, score
    return best


def _silhouette(X: np.ndarray, lab: np.ndarray) -> np.ndarray:
    """Per-point cosine silhouette; 0 for a point alone in its cluster or with one cluster."""
    ks, own = np.unique(lab, return_inverse=True)
    n = len(X)
    if len(ks) < 2:
        return np.zeros(n)
    D = np.clip(1.0 - X @ X.T, 0.0, None)
    np.fill_diagonal(D, 0.0)
    sums = np.stack([D[:, own == j].sum(axis=1) for j in range(len(ks))], axis=1)
    sizes = np.bincount(own)
    alone = sizes[own] == 1
    a = sums[np.arange(n), own] / np.maximum(sizes[own] - 1, 1)
    mean = sums / sizes
    mean[np.arange(n), own] = np.inf
    b = mean.min(axis=1)
    s = (b - a) / np.maximum(np.maximum(a, b), 1e-12)
    s[alone] = 0.0
    return s


def _cluster(X: np.ndarray, seed: int):
    """(k, labels, per-point silhouette, mean silhouette, note) for the k in 3..min(MAX_K,
    n // MIN_CHILD) with the best mean silhouette, else None. A cluster over MAX_SHARE gets one
    k+1 retry, kept when it fixes that and still clears SIL_MIN."""
    n = len(X)
    best = None
    for k in range(3, min(MAX_K, n // MIN_CHILD) + 1):
        lab = _kmeans(X, k, seed)
        s = _silhouette(X, lab)
        if best is None or s.mean() > best[3] + 1e-9:
            best = (k, lab, s, float(s.mean()))
    if best is None:
        return None
    k, lab, s, sil = best
    note = ""
    if np.bincount(lab).max() > MAX_SHARE * n:
        lab2 = _kmeans(X, k + 1, seed) if k + 1 <= min(MAX_K, n) else None
        s2 = _silhouette(X, lab2) if lab2 is not None else None
        if (
            lab2 is not None
            and np.bincount(lab2).max() <= MAX_SHARE * n
            and s2.mean() >= consts.SIL_MIN
        ):
            k, lab, s, sil = k + 1, lab2, s2, float(s2.mean())
        else:
            note = (
                f"one cluster holds {np.bincount(lab).max() / n:.0%} of the pages; k+1 did not "
                "split it"
            )
    return k, lab, s, sil, note


def _terms(titles: list[list[str]]) -> list[list[str]]:
    """c-TF-IDF: per cluster the top 3 title words by tf x log(1 + mean cluster words / the
    word's count over all clusters); stopwords and digits never count."""
    tf = [
        Counter(
            w
            for t in ts
            for w in re.findall(r"[a-z]+", t.lower())
            if len(w) > 1 and w not in LABEL_STOP
        )
        for ts in titles
    ]
    total: Counter = Counter()
    for c in tf:
        total.update(c)
    avg = sum(total.values()) / max(len(tf), 1)
    return [
        [
            w
            for w, _ in sorted(
                c.items(), key=lambda x: (-x[1] * math.log(1 + avg / total[x[0]]), x[0])
            )[:3]
        ]
        for c in tf
    ]


def _proposal(
    index: Index, hub: str, ids: list[str], hv: dict, *, seed: int = 0, gate: bool = True
) -> dict | None:
    """The split proposal over pages `ids` (sorted): clusters of at least MIN_CHILD pages with a
    non-negative silhouette, the rest in `stay`. None under SIL_MIN or with fewer than 2
    clusters, unless `gate` is off (the eval)."""
    if len(ids) < 3 * MIN_CHILD:
        return None
    X = np.stack([hv[p] for p in ids])
    c = _cluster(X, seed)
    if c is None or (gate and c[3] < consts.SIL_MIN):
        return None
    k, lab, s, sil, note = c
    stay = [i for i in range(len(ids)) if s[i] < 0]
    groups = []
    for j in range(k):
        g = [i for i in range(len(ids)) if lab[i] == j and s[i] >= 0]
        if len(g) >= MIN_CHILD:
            groups.append(g)
        else:
            stay += g
    if gate and len(groups) < 2:
        return None
    groups.sort(key=lambda g: (-len(g), g[0]))
    title = {p: str(index._notes[p]["title"]) for p in ids}
    terms = _terms([[title[ids[i]] for i in g] for g in groups])
    clusters = []
    for g, words in zip(groups, terms, strict=True):
        cen = X[g].sum(axis=0)
        near = sorted(g, key=lambda i: (-float(X[i] @ cen), ids[i]))[:5]
        clusters.append(
            {
                "members": [ids[i] for i in g],
                "terms": words,
                "sample_titles": [title[ids[i]] for i in near],
            }
        )
    digest = hashlib.sha256(json.dumps([hub, ids, k, seed]).encode()).hexdigest()[:16]
    return {
        "hub": hub,
        "hash": digest,
        "k": k,
        "silhouette": round(sil, 4),
        "clusters": clusters,
        "stay": sorted(ids[i] for i in stay),
        **({"note": note} if note else {}),
    }


def propose_split(index: Index, t: Tree, stack, hub: str, seed: int = 0) -> dict | None:
    """{hub, hash, k, silhouette, clusters[{members, terms, sample_titles}], stay[], note?} for
    the hub's direct non-private pages, or None (no such hub, depth >= MAX_DEPTH, too few pages,
    silhouette under SIL_MIN). The hash covers the hub, the sorted member ids, k and the seed."""
    if hub not in t.parent or t.depth(hub) >= MAX_DEPTH:
        return None
    hv = heads(stack)
    ids = sorted(p for p in members(index, t).get(hub, ()) if p in hv)
    return _proposal(index, hub, ids, hv, seed=seed)


def split_candidates(index: Index, t: Tree) -> list[tuple[str, int]]:
    """(hub, direct pages): hubs over SPLIT_N above MAX_DEPTH, biggest first, then parents of
    children still marked `names: provisional`."""
    mem = members(index, t)
    over = sorted(
        (h for h, ps in mem.items() if len(ps) > consts.SPLIT_N and t.depth(h) < MAX_DEPTH),
        key=lambda h: (-len(mem[h]), h),
    )
    prov = sorted(
        {
            p
            for h, p in t.parent.items()
            if p is not None
            and p not in over
            and index._notes[h]["fields"].get("names") == "provisional"
        }
    )
    return [(h, len(mem.get(h, ()))) for h in over + prov]


def proposal_path(vault: Vault, hub: str):
    """Where a hub's split proposal is kept."""
    return vault.root / ".keepfold" / "proposals" / f"split-{hub}.json"


def write_proposal(vault: Vault, prop: dict) -> None:
    """`.keepfold/proposals/split-<hub>.json` (git-ignored); a failure only logs."""
    path = proposal_path(vault, prop["hub"])
    try:
        vault.write_text(path, json.dumps(prop, indent=1, ensure_ascii=False) + "\n")
    except (VaultError, OSError) as e:
        log.warning("split proposal not saved: %s", e)


def auto_children(prop: dict) -> list[dict]:
    """Offline names for `--apply --auto-names`: the c-TF-IDF terms."""
    return [
        {
            "title": " ".join(c["terms"]).title() or f"Group {k + 1}",
            "desc": "Provisional name from the page titles: "
            + (", ".join(c["terms"]) or "none")
            + ".",
        }
        for k, c in enumerate(prop["clusters"])
    ]


def _check_children(prop: dict, children) -> None:
    """The children are a list of 1 to MAX_K objects: one per cluster, or all with members."""
    if not isinstance(children, list) or not children or len(children) > MAX_K:
        raise invalid(f"children must be a list of 1 to {MAX_K} {{title, desc, members?}}.")
    if not all(isinstance(c, dict) for c in children):
        raise invalid("Each child is an object {title, desc, members?}.")
    own = all(c.get("members") is not None for c in children)
    if not own and len(children) != len(prop["clusters"]):
        raise invalid(
            f"Give {len(prop['clusters'])} children, one per cluster in order, or a "
            "members list on every child."
        )


def _child_spec(k: int, child: dict, prop: dict, hub: str, direct: set) -> tuple[str, str, list]:
    """(title, desc, members) of child `k`, checked: members are direct pages of the hub."""
    title, desc = (" ".join(str(child.get(f) or "").split()) for f in ("title", "desc"))
    if not page_slug(title) or not desc:
        raise invalid("Each child needs a title (with a letter or digit) and a desc.")
    ms = child.get("members")
    if ms is None:
        ms = prop["clusters"][k]["members"]
    if not isinstance(ms, list) or not ms:
        raise invalid("members must be a non-empty list of page ids.")
    ms = list(dict.fromkeys(str(m) for m in ms))
    if bad := [m for m in ms if m not in direct]:
        raise invalid(f"Not direct pages of {hub}: {', '.join(bad[:5])}.")
    scan_secrets(f"{title}\n{desc}")
    return title, desc, ms


def _id_taken(vault: Vault, cid: str) -> bool:
    return any(
        (vault.root / d / f"{cid}.md").exists() for k in vault.KIND_DIRS for d in vault.dirs(k)
    )


def _child_ids(vault: Vault, hub: str, plan: list[tuple[str, str, list]]) -> list[str]:
    """A free note id for each child: the hub and the title's slug, a number added on a clash."""
    ids: list[str] = []
    for title, _, _ in plan:
        base = f"{hub}-{page_slug(title)}"[:70].rstrip("-.")
        cid, n = base, 2
        while cid in ids or _id_taken(vault, cid):
            cid = f"{base[:66].rstrip('-.')}-{n}"
            n += 1
        ids.append(cid)
    return ids


def _moves(index: Index, t: Tree, hub: str, kids: list[tuple]) -> dict[str, tuple[list, str]]:
    """page -> (its new hubs, its kind): the hubs it keeps besides `hub`, then its new children."""
    moves = {}
    for m in sorted({m for *_, ms in kids for m in ms}):
        hs = [h for h in page_hubs(index._notes[m], t.parent) if h != hub]
        hs += [cid for cid, _, _, ms in kids if m in ms]
        if len(hs) > MAX_HUBS:
            raise invalid(f"'{m}' would have more than {MAX_HUBS} topics.")
        moves[m] = (hs, index._notes[m]["kind"])
    return moves


def _write_split(
    vault: Vault, index: Index, hub: str, kids: list[tuple], moves: dict, *, provisional: bool
) -> None:
    """Create the child hubs, file their pages under them and rebuild the parts `build` owns."""
    with vault.transaction():
        for cid, title, desc, _ in kids:
            fields = {
                "title": title,
                "kind": "note",
                "note_type": "structure",
                "tags": ["topic"],
                "related": [f"[[{hub}]]"],
                "summary": desc,
            }
            if provisional:
                fields["names"] = "provisional"
            vault.create_note("note", cid, fields, f"# {title}\n\n{desc}\n")
        for m, (hs, kind) in moves.items():
            place(vault, m, hs, kind)
        index.refresh()
        build(vault, index, only={hub, *(cid for cid, *_ in kids)})


def apply_split(
    vault: Vault, index: Index, embed, hub: str, hash: str, children, provisional: bool = False
) -> dict:
    """Create the named child hubs of `hub` and move their pages there, after recomputing the
    proposal and checking its hash. Everything is validated before the first write. Returns
    {children[{id, title, n}], stayed, moved}."""
    index.refresh()
    t = tree(index)
    if hub not in t.parent:
        raise invalid(f"'{hub}' is not a topic hub.")
    prop = propose_split(index, t, head_stack(index, embed), hub)
    if prop is None or prop["hash"] != hash:
        raise invalid(
            "The split proposal no longer matches: pages changed; run keepfold_reflect again."
        )
    _check_children(prop, children)
    direct = set(members(index, t).get(hub, ()))
    plan = [_child_spec(k, c, prop, hub, direct) for k, c in enumerate(children)]
    uses = Counter(m for _, _, ms in plan for m in ms)
    if over := sorted(m for m, n in uses.items() if n > 2):
        raise invalid(f"A page goes in at most 2 children: {', '.join(over[:5])}.")
    ids = _child_ids(vault, hub, plan)
    kids = [(cid, title, desc, ms) for cid, (title, desc, ms) in zip(ids, plan, strict=True)]
    _write_split(vault, index, hub, kids, _moves(index, t, hub, kids), provisional=provisional)
    return {
        "children": [{"id": cid, "title": title, "n": len(ms)} for cid, title, _, ms in kids],
        "stayed": len(direct - set(uses)),
        "moved": len(uses),
    }
