"""The `chat_saved` ledger in the event log: which chats were written, and to which page.

Every page the import writes gets one `chat_saved` event (payload `auto: true` and the body's
`hash`). Reading the log back (`_ledger`) tells a later pass whether a chat is new, unchanged,
edited by its owner, saved by hand or undone, so nothing is rewritten that should be left alone.
"""

from __future__ import annotations

import hashlib

from keepfold.events import EventLog

UNDONE = {"undone": True}  # _ledger's entry for a chat whose latest chat_saved was voided


def _pid(e) -> str | None:
    """The page of a ledger entry."""
    pages = e.get("pages") if isinstance(e, dict) else None
    return pages[0] if isinstance(pages, list) and pages and isinstance(pages[0], str) else None


def _ledger(events) -> dict:
    """(source, chat id) -> the payload of its latest chat_saved event, or UNDONE when that
    event was voided (`keepfold undo`): the chat is not imported again."""
    evs = list(events)
    voided = {e.get("ref") for e in evs if e.get("kind") == "void"}
    out = {}
    for e in evs:
        p = e.get("payload")
        if e.get("kind") == "log" and isinstance(p, dict) and p.get("kind") == "chat_saved":
            out[(p.get("source"), p.get("chat_id"))] = UNDONE if e.get("id") in voided else p
    return out


def _event(
    evlog: EventLog,
    ledger: dict,
    chat: tuple[str, str],
    *,
    title: str,
    pid: str,
    h: str,
    category: str | None = None,
) -> None:
    """The chat_saved ledger line for `chat`, a (source, chat id) pair. The key makes a retry
    after a crash a no-op; `ledger` is kept current for this pass. `category`: the sensitive
    category that made the page private (`made_private` lists it)."""
    source, cid = chat
    key = "chat-import:" + hashlib.sha1(f"{source}:{cid}".encode()).hexdigest()[:16] + f":{h}"
    payload = {
        "kind": "chat_saved",
        "source": source,
        "chat_id": cid,
        "title": title,
        "pages": [pid],
        "auto": True,
        "hash": h,
        **({"category": category} if category else {}),
    }
    evlog.append(
        session="import", kind="log", source="imported", key=key, fields={"payload": payload}
    )
    ledger[chat] = payload
