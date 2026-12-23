"""Served versus used: how often each skill was shown to an AI app, and how often the owner's
apps then ran it. Read-only; the two counts come from different places on purpose (the X-ray
ring holds what prime served, the `skill_use` log what was used), so a skill that is served and
never used, or never recorded at all, shows. A skill with no recorded run is "unmeasured": it is
not healthy and not used, only unknown (a client with no hook logs nothing)."""

from __future__ import annotations

from collections import Counter

from keepfold import xray
from keepfold.toolkit import match
from keepfold.vault import Vault


def served_vs_used(vault: Vault, runs, today: str) -> list[dict]:
    """[{name, served, used, status}] for each skill ever served, most served first. `used`:
    runs in the last procedures.WINDOW_DAYS that named it; `status`: "used" or "unmeasured"."""
    served = Counter(
        n
        for r in xray.rows(vault)
        for n in (r.get("toolkit") if isinstance(r.get("toolkit"), list) else ())
        if isinstance(n, str)
    )
    used = match.use_counts(runs, today, ())[1]
    rows = [
        {
            "name": n,
            "served": k,
            "used": used[match._leaf(n)],
            "status": "used" if used[match._leaf(n)] else "unmeasured",
        }
        for n, k in served.items()
    ]
    return sorted(rows, key=lambda r: (-r["served"], r["name"]))
