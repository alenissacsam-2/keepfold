"""Kind-keyed memos of the folds in this package (keepfold.foldcache). Each `cached_*` wrapper
equals its reference function over the whole log (tests/test_fold_kinds.py) and returns one shared
result: callers must not mutate it. `ctx` carries `vault`, `today` and `index.gen` (see
claims.keyed)."""

from __future__ import annotations

import sys
from pathlib import Path

from keepfold import claims, foldcache, vault_format

from . import claim_rows, guarded, repeats

__all__ = (
    "SOURCES",
    "_MODULES",
    "KNOWN_SPEC",
    "REINFORCED_SPEC",
    "OUTSIDE_SPEC",
    "UNSAFE_SPEC",
    "USE_KINDS",
    "guard_ctx",
    "warm_key",
    "cached_known_texts",
    "cached_reinforced",
    "cached_outside_lines",
    "cached_unsafe_lines",
    "cached_use",
)


# foldcache hashes one file per module name, and a package's name is only its __init__.py, so every
# submodule is named: a change to any of them changes the code hash that keys the stored memos
SOURCES = (
    "keepfold.review",
    *(f"keepfold.review.{p.stem}" for p in sorted(Path(__file__).parent.glob("[a-z]*.py"))),
)
_MODULES = (*SOURCES, "keepfold.claims")
KNOWN_SPEC = foldcache.Spec("review.known_texts", _MODULES, frozenset(), "none", True)
REINFORCED_SPEC = foldcache.Spec(
    "review.reinforced", _MODULES, frozenset({"change", "open", "void"}), "none", True
)
OUTSIDE_SPEC = foldcache.Spec(
    "review.outside_lines",
    (*_MODULES, "keepfold.vault_format"),
    frozenset({"change", "void"}),
    "none",
    True,
)
UNSAFE_SPEC = foldcache.Spec(
    "review.unsafe_lines", _MODULES, frozenset({"change", "log:reconfirm", "void"}), "none", True
)
USE_KINDS = frozenset({"log:reconfirm", "void"})  # `use` itself; its `back` is `reinforced`


def guard_ctx(ctx, *extra):
    """`ctx` keyed on the baseline file and the format stamp `guard` reads besides the log and
    the pages, plus `extra`."""
    root = ctx.vault.root
    return claims.keyed(
        ctx,
        claims.stat_key(root / guarded.GUARD_FILE),
        claims.stat_key(root / vault_format.STAMP),
        *extra,
    )


def warm_key() -> bool:
    """Is a model in memory? `still_guessed` (so `prime.held`) answers by meaning only then."""
    sem = sys.modules.get("keepfold.semantic")
    return sem is not None and sem.loaded_embedder() is not None


foldcache.memo(KNOWN_SPEC, lambda evs, ctx: claim_rows.known_texts(ctx.vault))
foldcache.memo(
    REINFORCED_SPEC,
    lambda evs, ctx: repeats.reinforced(
        evs, claim_rows.known_texts(ctx.vault), repeats.served_first(ctx.vault)
    ),
)
foldcache.memo(OUTSIDE_SPEC, lambda evs, ctx: guarded.outside_lines(ctx.vault, evs))
foldcache.memo(UNSAFE_SPEC, lambda evs, ctx: guarded.unsafe_lines(ctx.vault, evs))


def cached_known_texts(view, ctx) -> dict:
    """`known_texts(vault)`."""
    return foldcache.get(view, KNOWN_SPEC, ctx)


def cached_reinforced(view, ctx) -> dict[str, dict]:
    """`reinforced(events, known_texts(vault))`."""
    return foldcache.get(view, REINFORCED_SPEC, ctx)


def cached_outside_lines(view, ctx) -> list[dict]:
    """`outside_lines(vault, events)`, keyed also on the baseline file and the format stamp."""
    return foldcache.get(view, OUTSIDE_SPEC, guard_ctx(ctx))


def cached_unsafe_lines(view, ctx) -> list[dict]:
    """`unsafe_lines(vault, events)`."""
    return foldcache.get(view, UNSAFE_SPEC, ctx)


def cached_use(view, ctx, before: str | None = None) -> dict[str, dict]:
    """`use(vault, events, before)` over the events it reads only (yes reconfirms, voids) and
    the memoised `reinforced`. Not a memo: it also reads the X-ray ring, a file outside the
    key, and `before`; the cost left is the ring and the filtered events."""
    return repeats.use(
        ctx.vault, view.of_kinds(USE_KINDS), before, back=cached_reinforced(view, ctx)
    )
