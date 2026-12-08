"""R72 K registrations for the folds that live in prime.py (`held`, `cross_app`, `served_claims`),
kept here so prime.py stays untouched until the wiring task. Each cached_* wrapper equals its
reference function over the whole log (tests/test_fold_kinds.py) and returns one shared result:
callers must not mutate it. `ctx` carries `vault`, `today`, `index.gen` and, for `cross_app`,
`client` (claims.keyed adds what a fold reads beside the log and the indexed pages to the key)."""

from __future__ import annotations

from keepfold import claims, foldcache, prime, review

_MODULES = ("keepfold.prime", "keepfold.review", "keepfold.claims", "keepfold.xray",
            "keepfold.implicit", "keepfold.translit",
            "keepfold.vault_format")
_KINDS = frozenset({"change", "log:reconfirm", "void"})  # tiers' kinds, which hold the rest's

# held: unsafe_lines, outside_lines, recorded_pairs and (an `update` pair) tiers. Pages: the claim
# rows, the privacy of `me/` pages and the guarded lines; files: the baseline and the format
# stamp (review.guard_ctx); a model in memory (review.warm_key) changes `still_guessed`.
HELD_SPEC = foldcache.Spec("prime.held", _MODULES, _KINDS, "day", True)
# cross_app: each `open` event's client, plus tiers; `client` is an argument, so it is in the key.
CROSS_SPEC = foldcache.Spec("prime.cross_app", _MODULES, _KINDS | {"open"}, "none", True)
# served_claims: tiers, half_lived (reconfirm, void), the pages (goal_lines, privacy) and `today`.
SERVED_SPEC = foldcache.Spec("prime.served_claims", (*_MODULES, "keepfold.origin",
                                                     "keepfold.cascade"), _KINDS, "day", True)

foldcache.memo(HELD_SPEC, lambda evs, ctx: prime.held(ctx.vault, evs, ctx.today))
foldcache.memo(CROSS_SPEC, lambda evs, ctx: prime.cross_app(ctx.vault, evs, ctx.client))
foldcache.memo(SERVED_SPEC,
               lambda evs, ctx: prime.served_claims(ctx.vault, evs, today=ctx.today))


def cached_held(view, ctx) -> set[str]:
    """`prime.held(vault, events, ctx.today)`."""
    return foldcache.get(view, HELD_SPEC, review.guard_ctx(ctx, review.warm_key()))


def cached_cross_app(view, ctx) -> set[str]:
    """`prime.cross_app(vault, events, ctx.client)`; a client other than the last call's misses."""
    return foldcache.get(view, CROSS_SPEC, claims.keyed(ctx, prime._app(ctx.client)))


def cached_served_claims(view, ctx) -> dict:
    """`prime.served_claims(vault, events, today=ctx.today)`."""
    return foldcache.get(view, SERVED_SPEC, ctx)
