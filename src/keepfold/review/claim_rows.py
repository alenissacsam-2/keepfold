"""The claim rows the Review works on and the text it shows for them: none from a private page,
every shown text passed through `plain`. Also the X-ray row ids and `known_texts`, which the
near-copy and repeat folds compare against."""

from __future__ import annotations

from keepfold import claims
from keepfold.render import plain
from keepfold.vault import is_private, read_notes
from keepfold.xray import block_ids as xray_ids

from . import limits

__all__ = (
    "known_texts",
    "xray_ids",
    "_private",
    "_shown",
    "live_rows",
)


def known_texts(vault) -> dict:
    """(page, id) -> text of every claim line, any status: what `kept_cover` compares with."""
    return {(r["page"], r["id"]): r["text"] for r in claims.rows(vault)}


def _private(vault) -> set[str]:
    return {n.id for n in read_notes(vault, "me") if is_private(n)}


def _shown(text: str) -> str:
    """Note text for the page: no `(confirmed …)`-style markers, links, images or HTML."""
    return plain(claims._MARK.sub("", text), limits.SHOWN)


def live_rows(vault, events, today: str) -> list[dict]:
    """The tiered live claim rows the Review works on: none private, none past its until."""
    hidden = _private(vault)
    return [r for r in claims.tiers(vault, events, today=today) if r["page"] not in hidden]
