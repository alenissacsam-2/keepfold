"""The Review card for conflict copies a sync tool left beside pages two computers changed
(`sync_copies`): one card with the count and the first few names, never a private page's copy
named. The app's Review adds it as the `sync_copies` board; its click runs
`sync_resolve.resolve`."""

from __future__ import annotations

from keepfold.render import plain

__all__ = ("COPIES_SHOWN", "sync_cards")

COPIES_SHOWN = 5  # copies named on the card; the rest are counted


def sync_cards(vault) -> list[dict]:
    """[] when no copy waits, else one card {key, n (all copies), private (how many are of private
    pages), rows [{copy, original}] (at most COPIES_SHOWN, the paths through `plain`), more}."""
    from keepfold import sync_copies

    shown, private = sync_copies.find_visible(vault)
    if not shown and not private:
        return []
    rows = [{"copy": plain(c, 90), "original": plain(o, 90)} for c, o in shown[:COPIES_SHOWN]]
    return [
        {
            "key": "sync",
            "n": len(shown) + private,
            "private": private,
            "rows": rows,
            "more": len(shown) - len(rows),
        }
    ]
