"""Does the brain know this subject? Two numbers from the cosine arm, read by `keepfold_prime`.

Peakedness (the best page's cosine minus the fifth best's, over the brain's own pages, not its
imported chats): low means no page stands out, so the pages a prime would list are mostly noise.
Familiarity (the best cosine, with a keyword hit as a second vote): low means new ground, where
the chat should save what it teaches. The cuts are per embedding model (`fusion_table.Fusion.peak`
and `.fam`). Nothing is stored and no model is called: the query vector is the one the search
just made (`vector_fill.query_vector` keeps it)."""

from __future__ import annotations

from typing import NamedTuple

from keepfold._lazynp import lazy_np
from keepfold.index import Index
from keepfold.topics.hub_tree import is_hub

from . import fusion_table, page_weights

np = lazy_np(globals())  # numpy loads on first use

MIN_WORDS = 4  # a shorter prompt ("hi", "help me with this") scores low without being new ground
TOP = 5  # peakedness compares the best page with this one
POOL = 400  # best pages read: enough that TOP of them are not chats or hubs


class Ground(NamedTuple):
    """What the gate decided: serve no Related block, and treat the prompt as new ground."""

    drop_related: bool = False
    new_ground: bool = False


def signals(index: Index, embed, query: str, save: bool = True) -> tuple[float, float] | None:
    """(top cosine, top minus TOP-th cosine) over the pages this index shows other than imported
    chats, best chunk of each; None when the cosine means nothing for `query` (no model, a
    non-Latin question under an English-only model) or fewer than TOP such pages have a vector.
    Chats are left out because they repeat one another: five chats on one subject make the
    scores look flat, and a chat's nearest neighbour is another chat, not what the brain knows."""
    if embed is None or not fusion_table.cosine_counts(query, embed):
        return None
    from .rank import _cosine_arm

    arm = _cosine_arm(index, query, embed, save)
    best = arm.best_cos
    if len(best) < TOP:
        return None
    notes = index._notes
    cos: list[float] = []
    for r in np.argsort(-best)[:POOL].tolist():
        n = notes.get(arm.ids[r])
        if n is not None and not page_weights._chat_page(index, arm.ids[r], n) and not is_hub(n):
            cos.append(float(best[r]))
    return (cos[0], cos[0] - cos[TOP - 1]) if len(cos) >= TOP else None


def gate(index: Index, embed, query: str, hits: list[dict], save: bool = True) -> Ground:
    """The gate for `query`, whose recall `hits` are the keyword vote: a page that matched most of
    its words means the brain has something, whatever the cosines say. Open (nothing dropped)
    for a model with no cuts."""
    cuts = fusion_table.gate_cuts(embed)
    got = cuts and signals(index, embed, query, save)
    if not got:
        return Ground()
    (peak, fam), (top, gap) = cuts, got
    new = top < fam and not any(h.get("match") == "keyword" for h in hits)
    return Ground(drop_related=new or gap < peak, new_ground=new)
