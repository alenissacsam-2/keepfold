"""Derivation links: what a derived item (an about-me line a chat gave, a rollup page) rests on.

When Keepfold derives an item from pages it writes one `log` event `{kind: derived_from, item,
what, sources}`: ids only, never text, so the link itself leaks nothing. A forget reads them
(`orphans`, a dry run) and, before it removes anything, writes a `derived_flag` event for each item
whose source goes (`flag`), so the item is never served as a fact it no longer has the basis for
without the owner seeing it. Nothing derived is deleted: the owner reviews a flagged item. An item
written again (a rollup rebuilt without the forgotten page) clears its own flag: `fold` reads the
log in order.

Item ids: a page's `<folder>/<id>` (`rollups/rollup-2026-11`) or a claim line's `me/<page>^<id>`.
Source ids: a page's id, or a claim line's `me/<page>^<id>`. Light: imports only the event log."""

from __future__ import annotations

import re
from collections.abc import Iterable

from keepfold.events import EventLog
from keepfold.vault import Vault

LINK, FLAG = "derived_from", "derived_flag"
_LISTED = re.compile(r"\[\[([^\]|#\n]+)")
SELF_LINKED = ("rollup",)  # page kinds that list their sources as [[id]] links: no event needed


def listed(text: str) -> list[str]:
    """The page ids a page links to."""
    return _LISTED.findall(text)


def _log(vault: Vault, payload: dict) -> None:
    EventLog(vault).append(session="cli", kind="log", source="self", fields={"payload": payload})


def link(vault: Vault, item: str, sources: Iterable[str], what: str) -> None:
    """Record that `item` (a `what`: claim, rollup, ...) rests on `sources`; nothing for none."""
    if found := sorted({s for s in sources if s and s != item}):
        _log(vault, {"kind": LINK, "item": item, "what": what, "sources": found})


def fold(events: Iterable[dict]) -> dict[str, dict]:
    """item -> {what, sources, flagged}, the latest link of each item; a flag after it sets
    `flagged`, a newer link clears it."""
    items: dict[str, dict] = {}
    for e in events:
        p = e.get("payload") if e.get("kind") == "log" else None
        if not isinstance(p, dict) or not isinstance(item := p.get("item"), str):
            continue
        if p.get("kind") == LINK:
            srcs = [s for s in p.get("sources") or [] if isinstance(s, str)]
            items[item] = {"what": p.get("what"), "sources": srcs, "flagged": False}
        elif p.get("kind") == FLAG:
            items.setdefault(item, {"what": None, "sources": [], "flagged": False})["flagged"] = (
                True
            )
    return items


def _self_linked(vault: Vault) -> dict[str, dict]:
    """item -> {what, sources} of the pages that list their own sources (the rollups)."""
    out = {}
    for kind in SELF_LINKED:
        for d in vault.dirs(kind):
            for p in sorted((vault.root / d).glob("*.md")):
                try:
                    srcs = listed(p.read_text(encoding="utf-8"))
                except OSError, UnicodeDecodeError:
                    continue
                out[f"{d}/{p.stem}"] = {"what": kind, "sources": srcs, "flagged": False}
    return out


def _alive(vault: Vault, item: str, claim_ids: set[str]) -> bool:
    """Does the item still exist (a rebuilt rollup that dropped its page, a retired line: no)?"""
    if "^" in item:
        return item in claim_ids
    folder, _, stem = item.rpartition("/")
    return any(
        (vault.root / d / f"{stem}.md").is_file()
        for kind in vault.KIND_DIRS
        for d in vault.dirs(kind)
        if folder in ("", d)
    )


def orphans(vault: Vault, gone: set[str]) -> list[dict]:
    """The live, not yet flagged items resting on any of `gone`: [{item, what, gone (the sources
    of it that go), all (nothing else is left under it)}], by item. Reads only; the dry run. A
    rollup's sources are the pages it lists now."""
    from keepfold import claims

    state = fold(EventLog(vault).iter_events())
    pages = {
        i: {**d, "flagged": state.get(i, {}).get("flagged", False)}
        for i, d in _self_linked(vault).items()
    }
    hit = {
        item: d
        for item, d in {**state, **pages}.items()
        if gone.intersection(d["sources"]) and not d["flagged"] and item not in gone
    }
    claim_ids = {f"me/{r['page']}^{r['id']}" for r in claims.rows(vault)} if hit else set()
    return [
        {
            "item": item,
            "what": d["what"],
            "gone": sorted(gone.intersection(d["sources"])),
            "all": gone.issuperset(d["sources"]),
        }
        for item, d in sorted(hit.items())
        if _alive(vault, item, claim_ids)
    ]


def flag(vault: Vault, found: list[dict]) -> list[str]:
    """One `derived_flag` event per orphan (the item id and how many sources went); the item ids."""
    for o in found:
        _log(vault, {"kind": FLAG, "item": o["item"], "gone": len(o["gone"])})
    return [o["item"] for o in found]


def flagged(events: Iterable[dict]) -> list[str]:
    """The items flagged and not written again since, by id (the owner's review list)."""
    return sorted(i for i, d in fold(events).items() if d["flagged"])
