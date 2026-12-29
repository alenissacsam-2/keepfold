"""What an import hands back: the report keys every importer returns, `report_line` (the
sentence the CLI prints) and the tier an import runs at.
"""

from __future__ import annotations

from keepfold import sources

__all__ = [
    "REPORT",
    "report_line",
    "_tier",
]


REPORT = (
    "read",
    "imported",
    "private",
    "duplicate",
    "reasons",
    "unreadable",
    "capped",
)  # report_line's


# How the caps line says to keep what it left out: the app has no flags to offer.
_KEEP_HINT = {
    "cli": "(--all, --since DATE and --keep-thin keep them)",
    "app": "(run keepfold import with --all, --since DATE or --keep-thin to keep them)",
}


def report_line(label: str, r: dict, reader: str = "cli") -> str:
    """The line every import ends with: counts read, imported, private, duplicate and
    skipped, with the reason for each skip; then the items the quality gate kept out
    (sources.unreadable), when any: ". Skipped 3 as unreadable (2 garbled, 1 link list)"; then
    the items the caps left out, worded for the reader (`reader` is "cli" or "app": the app has
    no flags to pass); then a notes import's loops (loops.from_notes), when any: "; 3 open
    loops from TODO lines; 7 more TODO lines were not made loops"."""
    why = {k: n for k, n in r.get("reasons", {}).items() if n}
    reasons = f" ({', '.join(f'{n:,} {k}' for k, n in why.items())})" if why else ""
    updated = f", updated {r['updated']:,}" if r.get("updated") else ""
    gone = (
        f", {r['gone']:,} earlier page{'s' * (r['gone'] != 1)} not in the folder (kept)"
        if r.get("gone")
        else ""
    )
    bad = {k: r["unreadable"][k] for k in sources.UNREADABLE if r.get("unreadable", {}).get(k)}
    gate = (
        (
            f". Skipped {sum(bad.values()):,} as unreadable ("
            f"{', '.join(f'{n:,} {k}' for k, n in bad.items())})"
        )
        if bad
        else ""
    )
    old, thin = (r.get("capped") or {}).get("old", 0), (r.get("capped") or {}).get("thin", 0)
    left = (
        f". Left out: {old:,} older than {sources.CAP_DAYS // 30} months, {thin:,} too short "
        + _KEEP_HINT[reader]
        if old or thin
        else ""
    )
    made, over = r.get("loops", 0), r.get("loops_over", 0)
    todo = (f"; {made:,} open loop{'s' * (made != 1)} from TODO lines" if made else "") + (
        f"; {over:,} more TODO line{'s were' if over != 1 else ' was'} not made "
        f"{'loops' if over != 1 else 'a loop'}"
        if over
        else ""
    )
    return (
        f"{label}: read {r['read']:,}, imported {r['imported']:,}{updated}, private "
        f"{r['private']:,}, duplicate {r['duplicate']:,}{gone}, skipped "
        f"{sum(why.values()):,}{reasons}{gate}{left}{todo}"
    )


def _tier(private: bool, tier: str | None) -> sources.Audience:
    return sources.tier(tier or ("private" if private else "normal"))
