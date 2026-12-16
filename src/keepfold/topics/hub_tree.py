"""The topic tree: which notes are hubs, who is the parent, which pages sit under which hub."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass

from keepfold.index import Index, _edge_targets

from . import consts
from .consts import PAGE_KINDS, ROOT

__all__ = (
    "Tree",
    "is_hub",
    "tree",
    "page_hubs",
    "_pages",
    "members",
    "unfiled",
    "status",
    "_edge_targets",
)


@dataclass
class Tree:
    parent: dict[str, str | None]  # every hub; None at the top
    kids: dict[str, list[str]]
    title: dict[str, str]

    def path(self, id: str) -> list[str]:
        """Top hub .. id."""
        out: list[str] = []
        x: str | None = id
        while x is not None and x not in out:
            out.append(x)
            x = self.parent.get(x)
        return out[::-1]

    def depth(self, id: str) -> int:
        return len(self.path(id)) - 1

    def lca(self, ids) -> str | None:
        out = None
        for level in zip(*(self.path(i) for i in ids), strict=False):
            if len(set(level)) != 1:
                break
            out = level[0]
        return out


def is_hub(n: dict) -> bool:
    tags = n["fields"].get("tags")
    return n["kind"] == "note" and isinstance(tags, list) and "topic" in tags


def tree(index: Index) -> Tree:
    hubs = {i: n for i, n in index._notes.items() if is_hub(n)}
    parent: dict[str, str | None] = {}
    for i, n in hubs.items():
        rel = n["fields"].get("related") or []
        parent[i] = (
            None
            if i == ROOT
            else next((t for t in _edge_targets(rel) if t in hubs and t != i), None)
        )
    for i in sorted(hubs):  # break cycles at the first repeat
        seen, x = [i], parent[i]
        while x is not None:
            if x in seen:
                parent[seen[-1]] = None
                break
            seen.append(x)
            x = parent[x]
    kids: dict[str, list[str]] = defaultdict(list)
    for i in sorted(hubs):
        if parent[i] is not None:
            kids[parent[i]].append(i)
    return Tree(parent, dict(kids), {i: n["title"] for i, n in hubs.items()})


def page_hubs(n: dict, hubs) -> list[str]:
    return list(
        dict.fromkeys(t for t in _edge_targets(n["fields"].get("related") or []) if t in hubs)
    )


def _pages(index: Index):
    """Non-private resources and notes that are not hubs (the index holds no private page)."""
    return (
        (i, n) for i, n in sorted(index._notes.items()) if n["kind"] in PAGE_KINDS and not is_hub(n)
    )


def members(index: Index, t: Tree) -> dict[str, set[str]]:
    out: dict[str, set[str]] = defaultdict(set)
    for i, n in _pages(index):
        for h in page_hubs(n, t.parent):
            out[h].add(i)
    return dict(out)


def unfiled(index: Index, t: Tree) -> list[str]:
    return [i for i, n in _pages(index) if not page_hubs(n, t.parent)]


def status(index: Index, t: Tree) -> dict:
    mem = members(index, t)
    return {
        "hubs": len(t.parent),
        "by_depth": dict(sorted(Counter(t.depth(h) for h in t.parent).items())),
        "over_split": sum(len(ps) > consts.SPLIT_N for ps in mem.values()),
        "pages": sum(1 for _ in _pages(index)),
        "unfiled": len(unfiled(index, t)),
    }
