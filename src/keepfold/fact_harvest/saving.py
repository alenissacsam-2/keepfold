"""Write the facts of a pass as inferred about-me lines in one background session.

In: (chat id, page, fact, held) tuples. Out: counts and the session id. A line holding a phrase
the owner forgot is never saved; a held line waits in the Review. The writes go through the
tool core's keepfold_patch, so near-copies and clashes are handled there."""

from __future__ import annotations

from collections import Counter

from keepfold import derived, review, tombstone
from keepfold.events import local_day
from keepfold.vault import Vault, VaultError

from .clauses import _style
from .consts import PAGES, PRODUCER
from .patterns import STYLE

__all__ = ("_propose_for_review", "_append_line", "_save_one", "_save")


def _propose_for_review(core, page: str, fact: str, section: str) -> None:
    """Leave the line waiting in the Review, as tags.act proposes."""
    core._propose(
        f"- {section}: {fact} (proposed {local_day(core._now())}, me/{page})",
        page=page,
    )
    core.sessions.note(
        "patched",
        change={
            "tool": "propose",
            "id": page,
            "kind": "me",
            "op": "append_to_section",
            "target": section,
            "hash": review.text_hash(fact),
        },
    )


def _append_line(core, page: str, fact: str, section: str, day: str | None) -> dict:
    """Write the line as keepfold_patch writes an about-me guess; its result."""
    core._ensure_section(page, section)
    out = core.keepfold_patch(f"me/{page}", "append_to_section", section, fact)
    if day and isinstance(out.get("claim"), str):
        core._stamp_since({"page": page, "id": out["claim"]}, day)
    return out


def _save_one(core, chat: str, page: str, fact: str, *, held: bool, since: dict | None) -> str:
    """Save or hold one line; the count it goes under: saved, review or not_saved."""
    section = STYLE if page == "preferences" and _style(fact) else PAGES[page]
    try:
        if held:
            _propose_for_review(core, page, fact, section)
            return "review"
        out = _append_line(core, page, fact, section, (since or {}).get(chat))
        if out.get("changed") and isinstance(
            out.get("claim"), str
        ):  # a forget of the chat flags it
            derived.link(core.vault, f"me/{page}^{out['claim']}", [chat], "claim")
    except VaultError:
        out = {}
    return "saved" if out.get("changed") else "not_saved"


def _save(
    vault: Vault,
    found: list[tuple[str, str, str, bool]],
    *,
    producer: str = PRODUCER,
    stamp: dict | None = None,
    since: dict | None = None,
) -> tuple[Counter, str | None]:
    """Write each (chat id, page, fact, review) as an inferred about-me line in one background
    session, or with `review` as a line waiting in the Review, as tags.act proposes;
    (counts saved / review / not_saved, the session id or None). The night's extract pass
    passes its `producer`, `stamp` (more change fields: its `ext`) and `since` ({chat id: day}:
    a saved line gets `(since day)`, claims.stamp_since)."""
    from keepfold.tools.keepfold import Keepfold  # only when there is something to write

    counts: Counter = Counter()
    tomb = tombstone.read(vault)  # A line holding a phrase the owner forgot is never saved
    core = Keepfold(vault, build=False)  # me/ pages only: no index (as tags.apply_in)
    core._ready.set()
    core.session = core.sessions.start("harvest")
    core._reset()
    sid = core.session.id
    try:
        for chat, page, fact, held in found:
            if tomb and tomb.redact(fact) != fact:
                counts["forgotten"] += 1
                continue
            core.sessions.stamp = {"producer": producer, "chat": chat, **(stamp or {})}
            counts[_save_one(core, chat, page, fact, held=held, since=since)] += 1
    finally:
        core.sessions.stamp = {}
        if core.sessions.current is not None:
            core.sessions.close(summary="Keepfold saved lines about you from your chats")
    return counts, sid
