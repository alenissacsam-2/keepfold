"""Write the facts of a pass as inferred about-me lines in one background session."""

from __future__ import annotations

from collections import Counter

from keepfold import review, tombstone
from keepfold.events import local_day
from keepfold.vault import Vault, VaultError

from .clauses import _style
from .consts import PAGES, PRODUCER
from .patterns import STYLE

__all__ = ("_save",)


def _save(
    vault: Vault,
    found: list[tuple[str, str, str, bool]],
    *,
    producer: str = PRODUCER,
    stamp: dict | None = None,
    since: dict | None = None,
) -> tuple[Counter, str | None]:
    """Write each (chat id, page, fact, review) as an inferred about-me line in one background
    session, or with `review` (G-Q9-14) as a line waiting in the Review, as tags.act proposes;
    (counts saved / review / not_saved, the session id or None). The night's extract pass
    passes its `producer`, `stamp` (more change fields: its `ext`) and `since` ({chat id: day}:
    a saved line gets `(since day)`, claims.stamp_since)."""
    from keepfold.tools.keepfold import Keepfold  # only when there is something to write

    counts: Counter = Counter()
    tomb = tombstone.read(vault)  # R17: a line holding a phrase the owner forgot is never saved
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
            section = STYLE if page == "preferences" and _style(fact) else PAGES[page]
            try:
                if held:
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
                    counts["review"] += 1
                    continue
                core._ensure_section(page, section)
                out = core.keepfold_patch(f"me/{page}", "append_to_section", section, fact)
                if (day := (since or {}).get(chat)) and isinstance(out.get("claim"), str):
                    core._stamp_since({"page": page, "id": out["claim"]}, day)
            except VaultError:
                out = {}
            counts["saved" if out.get("changed") else "not_saved"] += 1
    finally:
        core.sessions.stamp = {}
        if core.sessions.current is not None:
            core.sessions.close(summary="Keepfold saved lines about you from your chats")
    return counts, sid
