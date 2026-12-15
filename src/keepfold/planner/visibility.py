"""Which pages generated views must not show: private subjects and what hangs under them.

Every view that reaches an AI app or a snapshot (Today, the week summary, the dashboard) asks
`hidden` for the ids to leave out, so the rule is written once.
"""

from __future__ import annotations

from keepfold import levels
from keepfold.vault import is_private, read_notes


def hidden(vault, catalog, private: set[str] | None = None, mistakes=None, snap=None) -> set[str]:
    """Ids generated views must not show: private domains, areas and concepts, and every
    catalog entry under a private domain or area (as the dashboard hides them). `private`, the
    flagged domain/area/concept ids, saves the vault walk when the caller already has them.
    Also every mistake note that is private or about a hidden concept (a mistake is a study
    item, `access.audience_of_study`); `mistakes`, those notes (the index's), saves that walk
    too. `snap`: index.snapshot_lookup's, for the walks of a cold process."""
    share = levels.shared()  # a rebuild asks for the same ids again and again (levels.sharing)
    if share is None or private is not None or mistakes is not None or snap is not None:
        return _hidden(vault, catalog, private, mistakes, snap)
    hit = share.get("hidden")
    if hit is None or hit[0] is not catalog or hit[1] is not vault:
        hit = share["hidden"] = (catalog, vault, _hidden(vault, catalog))
    return set(hit[2])  # a copy: a caller adds to it


def _hidden(vault, catalog, private=None, mistakes=None, snap=None) -> set[str]:
    """`hidden` without the shared cache."""
    from keepfold import access
    from keepfold.index import _edge_targets  # index imports planner

    # home's and dashboard's served vaults take no `snap`
    walk = (lambda k: vault.iter_notes(k, snap)) if snap else (lambda k: read_notes(vault, k))
    if private is None:
        private = {n.id for k in ("domain", "area", "concept") for n in walk(k) if is_private(n)}
    out = private | {
        e.id
        for e in catalog.entries.values()
        if e.parent in private or e.domain in private or any(a in private for a in e.areas)
    }
    if mistakes is None:
        mistakes = walk("mistake")
    return out | {
        n.id
        for n in mistakes
        if access.audience_of_study(
            _edge_targets(n.fields.get("concepts") or []), out, note_private=is_private(n)
        )
        is access.Audience.LOCAL
    }


def hidden_mistakes(mistakes: dict, hide: set[str]) -> set[str]:
    """The folded mistakes (levels.fold) a view must not name: hidden ones (`hidden`) and any
    graded under a hidden concept, even with no note linking it."""
    return {m.id for m in mistakes.values() if m.id in hide or any(c in hide for c in m.concepts)}
