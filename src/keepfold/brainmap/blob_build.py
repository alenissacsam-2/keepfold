"""The dashboard's `brain` blob: lays the pages out and returns the JSON-ready dict.

`build` runs the steps in order: the page table, the stored layout, groups, lobe geometry,
placement of the pages that have no place, fibres, room and overlap passes, then the blob.
Each step lives in its own module; this one only wires them and keeps `memo`'s shortcuts.

With a `memo`, the same inputs give the same blob object, and the vector cache, the parsed
layout, the lobe geometry, each lobe's groups and the nearest-page search are reused while their
inputs stay the same. The blob is also stored in BLOB under a digest of its inputs
(`store._blob_key`), and a process's first build returns the stored one when the digests match;
the memo's geometry, groups and nearest-page search go to MEMO with it, and come back for the
next build of the process that read the blob.
"""

from __future__ import annotations

import json

from keepfold import cachedir, semantic

from . import (
    blob_out,
    bridges,
    lobe_geometry,
    lobe_groups,
    page_table,
    placement,
    settling,
    store,
    stored_layout,
    vectors,
)

__all__ = ["build"]


def build(
    vault,
    pages: list[dict],
    clusters: list[dict],
    *,
    relayout: bool = False,
    auto_relayout: bool = True,
    memo: dict | None = None,
) -> dict:
    """The dashboard's `brain` key for build_data's pages and lobes; reads and, when it changed,
    rewrites `.keepfold/brain-layout.json`. `auto_relayout=False` (the app's live home) never
    lays the brain out again by itself, however much changed: placed pages keep their place and
    new ones join their neighbours; `relayout` still does. `memo` is the dict the caller keeps
    between builds (see the module docstring)."""
    root = vault.root
    inputs = None
    if memo is not None and not relayout:
        inputs = _memo_inputs(root, pages, clusters, auto_relayout)
        if (stored := _stored_blob(root, memo, inputs, pages)) is not None:
            return stored
    _restore_memo(root, memo)
    t = page_table.read_table(root, pages, clusters, memo)
    old = stored_layout.read_old(root, memo)
    st, full, ring = stored_layout.start_layout(
        t, old, relayout=relayout, auto_relayout=auto_relayout
    )
    grp = lobe_groups.page_groups(t, ring, memo)
    geo = lobe_geometry.cached_geometry(st["lobes"], t.lid, [c["kind"] for c in clusters], memo)
    placer = placement.Placer(t, st, ring, geo)
    placer.place_new()
    near, ends = _fibres(t, ring, memo)
    weight = blob_out.node_weight(t, ends[0][ends[2] == 1], ends[1][ends[2] == 1])
    moved = settling.room_pass(placer, grp, st, full=full)
    settling.apart_pass(placer, st, weight, moved, full=full)
    born = stored_layout.save_layout(vault, t, old, st, pos=placer.pos, moved=moved, memo=memo)
    out = blob_out.assemble(
        t,
        placer,
        geo=geo,
        st=st,
        grp=grp,
        ends=ends,
        near=near,
        weight=weight,
        born=born,
        full=full,
    )
    if inputs is not None and memo is not None:  # inputs are only set with a memo
        _keep_blob(vault, memo, inputs, pages, out=out, st=st)
    return out


def _fibres(t, ring, memo: dict | None):
    """The nearest-pages table and the fibres drawn: (near, (row a, row b, kind))."""
    near = bridges.near_table(t, memo)
    similar = bridges.similar_pairs(t, near)
    bridge = bridges.cached_bridges(t, ring, near, memo)
    return near, bridges.pick_fibres(t.n, bridge, similar)


def _memo_inputs(root, pages: list[dict], clusters: list[dict], auto_relayout: bool) -> tuple:
    """What the blob depends on, compared with the last build's to reuse it."""
    return (
        auto_relayout,
        json.dumps(clusters, sort_keys=True),
        [(p["id"], p["cluster"], p["updated"], p["links"]) for p in pages],
        semantic.stamp(root),
        vectors._stamp(cachedir.at(root, store.LAYOUT)),
    )


def _stored_blob(root, memo: dict, inputs: tuple, pages: list[dict]) -> dict | None:
    """The blob when `memo` holds one for these inputs, or when this process's first build finds
    it stored under their digest; None otherwise."""
    if memo.get("inputs") == inputs:
        return memo["out"]
    if "out" not in memo:  # this process's first build: the stored blob, if it is this one
        key = store._blob_key(inputs, pages)
        if (got := store._read_blob(root, key)) is not None:
            memo["inputs"], memo["out"], memo["blob"] = inputs, got, key
            memo["restore"] = True  # MEMO, read by the next build that needs it
            return got
    return None


def _restore_memo(root, memo: dict | None) -> None:
    """Read back what the stored blob's build kept in `memo` (the lobe geometry, groups and the
    nearest-page table), whole after a stored blob was used, else just the table."""
    if memo is not None and memo.pop("restore", False):
        store._read_memo(root, memo)
    elif memo is not None and "knn" not in memo:  # a stale blob's table still serves
        store._read_memo(root, memo, knn_only=True)


def _keep_blob(vault, memo: dict, inputs: tuple, pages: list[dict], *, out: dict, st: dict) -> None:
    """Remember this build's blob in `memo` and store it (and the memo) under its digest."""
    # the layout as it is now on disk: this build may have written it
    memo["inputs"], memo["out"] = (
        (*inputs[:4], vectors._stamp(cachedir.at(vault.root, store.LAYOUT))),
        out,
    )
    key = store._blob_key(memo["inputs"], pages)
    if memo.get("blob") != key and store._if_current(
        vault,
        inputs[3],
        lambda: store._write_blob(vault, key, out, st["added"]),
        lambda: store._write_memo(vault, key, memo),
    ):
        memo["blob"] = key
