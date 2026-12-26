"""Build all of a preset's stores while search keeps using another, and report progress.

`build` runs as background work (never a download) and marks the notes' store complete, so
`presets.active` serves the new preset from its next call. `progress` is read only."""

from __future__ import annotations

import json
from contextlib import closing

from keepfold import cachedir, vecstore
from keepfold.index import Index
from keepfold.vault import VaultError

from . import embedder, model_memory, presets, vector_cache, vector_fill

__all__ = [
    "BUILD_SAVE_S",
    "build",
    "progress",
]

# ---- building a preset's stores while search uses another -------------------------------------

BUILD_SAVE_S = 0.0  # seconds between saves of the notes' first chunks: every batch


def build(vault, preset: str | None = None, say=None) -> dict:
    """Build `preset`'s stores (default: the chosen one) as background work (`background()`:
    half the cores, below-normal priority, never a download): the notes' chunk 0 newest first,
    a short transaction per batch (`vectors(newest=True)`: search keeps reading the store it
    uses, and a stopped build goes on from the saved rows), then the private browse vectors
    and the visit items; then the notes' store is marked complete, so `active()` serves it
    from its next call, and the notes' other chunks follow (as `keepfold model build`).
    VaultError not_set_up when the model is not downloaded. Counts only: {preset, pages,
    complete, chunks}."""
    from keepfold.browse import items
    from keepfold.browse import vectors as browse_vectors
    from keepfold.catalog import Catalog

    p = preset or presets.chosen()
    say = say or (lambda s: None)
    with model_memory.background():
        embed = embedder.embedder_for(p)
        if embed is None:
            raise VaultError("not_set_up", embedder.NOT_SET_UP)
        dim = vector_fill._embed(embed, ["keepfold"]).shape[1]
        idx = Index(vault, Catalog.load(vault))
        say(f"{p}: the notes' first chunks, newest first")
        ids = vector_fill.vectors(
            idx, embed, dim, budget=0.0, save_every=BUILD_SAVE_S, newest=True
        )[0]
        browse_vectors.update(vault, say, embed=embed)
        items.update_vectors(vault, say, embed=embed)
        done = len(ids) >= len(vector_cache._pages(idx))
        if done:
            with (
                closing(
                    vector_cache._connect(
                        vault.root, dim, vault=vault, model=presets.model_of(embed, dim)
                    )
                ) as conn,
                vecstore.tx(conn),
            ):
                vecstore.set_meta(conn, "complete", True)
            say(f"{p}: complete; search uses it from now on")
        say(f"{p}: the notes' other chunks")
        rows = vector_fill.vectors(idx, embed, dim, save_every=60.0)[1]
    return {"preset": p, "pages": len(ids), "complete": done, "chunks": len(rows)}


def progress(vault, preset: str) -> dict:
    """How far `preset`'s stores for `vault` are built, read only: {pages: (with chunk 0,
    notes), browse: (stored, browse pages), items: (stored, visit items), complete}."""
    from keepfold.browse import items
    from keepfold.browse import vectors as browse_vectors
    from keepfold.catalog import Catalog

    model, root = presets.PRESETS[preset]["model"], vault.root

    def stored(rel: str) -> dict:
        p = cachedir.at(root, presets.store_rel(rel, model))
        if not p.is_file():
            return {}
        with closing(vecstore.connect(p, create=False)) as conn:
            ok = (vecstore.get_meta(conn, "settings") or {}).get("model") == model
            return vecstore.manifests(conn) if ok else {}

    pages = vector_cache._pages(Index(vault, Catalog.load(vault)))
    have = stored(presets.CACHE)
    top = root / "browse"
    return {
        "pages": (
            sum(vector_cache.same(pages.get(i), tuple(json.loads(m))) for i, m in have.items()),
            len(pages),
        ),
        "browse": (
            len(stored(browse_vectors.CACHE)),
            sum(1 for _ in top.rglob("*.md")) if top.is_dir() else 0,
        ),
        "items": (len(stored(items.CACHE)), len(items._texts(vault))),
        "complete": presets.complete(preset, root),
    }
