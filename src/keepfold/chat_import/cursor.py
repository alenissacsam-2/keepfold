"""The reader of Cursor's chats, which live in SQLite databases (state.vscdb), many chats to a file.

What is read, as Cursor's undocumented storage has been seen to keep it (community write-ups of
state.vscdb, e.g. https://stackcone.com/blog/posts/export-cursor-chat-history-vscdb/; it can change
with any Cursor release, so every row is read defensively and a row of a shape this reader does
not know is skipped and counted):
- globalStorage/state.vscdb, table cursorDiskKV: `composerData:<id>` (a chat:
  `fullConversationHeadersOnly` lists its bubbles in order, older Cursors keep them inline in
  `conversation`) and
  `bubbleId:<id>:<bubble id>` (one message: `type` 1 is the user's, 2 the AI's; `text`).
- workspaceStorage/<hash>/state.vscdb, table ItemTable, key workbench.panel.aichat.view.aichat.
  chatdata: older chat tabs {tabs: [{tabId, lastSendTime, bubbles: [{type: "user"|"ai", text}]}]}.

Only the user's own turns are kept, as for `keepfold import hermes`: each chat goes through
`landing.one_chat`, so the ledger, the tombstone, the //off mark and the category rules are the
ones every other chat has. A database is opened read-only (immutable when Cursor holds it
locked), never copied or written, and is left alone while it was touched in the last
chats.LIVE_SECONDS.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from keepfold.chat_import import landing, vscode
from keepfold.chat_import.summary import _when

KV = "cursorDiskKV"
LEGACY_KEY = "workbench.panel.aichat.view.aichat.chatdata"
MAX_VALUE = 4 << 20  # a longer row (a chat with its pasted files inline) is skipped unread
USER_BUBBLE = 1  # a bubble's `type`; 2 is the AI's


def _connect(db: Path) -> sqlite3.Connection:
    """`db` read-only; a locked one (Cursor writing) is read as it was last checkpointed
    (immutable), which can miss the newest turns until Cursor closes."""
    uri = db.resolve().as_uri()
    try:
        con = sqlite3.connect(f"{uri}?mode=ro", uri=True, timeout=1)
        con.execute("SELECT 1 FROM sqlite_master LIMIT 1")
    except sqlite3.Error:
        con = sqlite3.connect(f"{uri}?mode=ro&immutable=1", uri=True)
    return con


def _json(value):
    """A stored value (bytes or text) as parsed JSON; None when it is not JSON."""
    try:
        return json.loads(value)
    except TypeError, ValueError:
        return None


def _time(value) -> str:
    """A Cursor timestamp (epoch milliseconds or an ISO string) as an ISO time; "" otherwise."""
    if isinstance(value, str):
        return value if _when(value) else ""
    return vscode.iso(value)


def _text(bubble) -> str:
    text = bubble.get("text") if isinstance(bubble, dict) else None
    return text.strip() if isinstance(text, str) else ""


def _bubbles(con: sqlite3.Connection, cid: str, data: dict):
    """The user's bubbles of a chat: from its ordered headers, else its inline `conversation`."""
    heads, inline = data.get("fullConversationHeadersOnly"), data.get("conversation")
    if isinstance(heads, list) and heads:
        for h in heads:
            if isinstance(h, dict) and h.get("type") == USER_BUBBLE and h.get("bubbleId"):
                row = con.execute(
                    f"SELECT value FROM {KV} WHERE key = ? AND length(value) <= ?",
                    (f"bubbleId:{cid}:{h['bubbleId']}", MAX_VALUE),
                ).fetchone()
                yield _json(row[0]) if row else None
    elif isinstance(inline, list):
        yield from (b for b in inline if isinstance(b, dict) and b.get("type") == USER_BUBBLE)


def _composers(con: sqlite3.Connection, fallback: str) -> tuple[list, int]:
    """([(chat id, [(time, text)])], rows skipped) of the cursorDiskKV chats."""
    chats, bad = [], 0
    rows = con.execute(
        f"SELECT key, value FROM {KV} WHERE key LIKE 'composerData:%' AND length(value) <= ?",
        (MAX_VALUE,),
    ).fetchall()
    for key, value in rows:
        data = _json(value)
        if not isinstance(data, dict):
            bad += 1
            continue
        cid = key.partition(":")[2]
        base = _time(data.get("createdAt")) or _time(data.get("lastUpdatedAt")) or fallback
        turns = [
            (_time(b.get("createdAt")) or base, text)
            for b in _bubbles(con, cid, data)
            if isinstance(b, dict) and (text := _text(b))
        ]
        if turns:
            chats.append((cid, turns))
    return chats, bad


def _legacy(con: sqlite3.Connection, fallback: str) -> tuple[list, int]:
    """The older chat tabs of a workspace database, as `_composers` returns chats."""
    row = con.execute("SELECT value FROM ItemTable WHERE key = ?", (LEGACY_KEY,)).fetchone()
    if row is None:
        return [], 0
    data = _json(row[0])
    tabs = data.get("tabs") if isinstance(data, dict) else None
    if not isinstance(tabs, list):
        return [], 1
    chats, bad = [], 0
    for tab in tabs:
        if not isinstance(tab, dict) or not isinstance(tab.get("tabId"), str):
            bad += 1
            continue
        ts = _time(tab.get("lastSendTime")) or fallback
        bubbles = tab.get("bubbles") if isinstance(tab.get("bubbles"), list) else []
        turns = [
            (ts, text)
            for b in bubbles
            if isinstance(b, dict) and b.get("type") == "user" and (text := _text(b))
        ]
        if turns:
            chats.append((tab["tabId"], turns))
    return chats, bad


def conversations(db: Path) -> tuple[list, int]:
    """([(chat id, [(ISO time, the user's text)])], things skipped as unrecognised) of one
    Cursor database. A file that is no database, or has neither table, counts as one skip."""
    fallback = datetime.fromtimestamp(db.stat().st_mtime, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        with closing(_connect(db)) as con:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master")}
            if not tables & {KV, "ItemTable"}:
                return [], 1
            found, bad = _composers(con, fallback) if KV in tables else ([], 0)
            if "ItemTable" in tables:
                more, worse = _legacy(con, fallback)
                found, bad = found + more, bad + worse
    except sqlite3.Error:
        return [], 1
    return found, bad


def import_db(writer: landing.Writer, db: Path, pace: Callable[[], None]) -> Counter:
    """Each chat of `db` as a page (`landing.one_chat`); the counts by what happened. A chat
    whose turns did not change since its page was written is "unchanged"."""
    found, bad = conversations(db)
    counts: Counter = Counter({"unrecognised": bad} if bad else {})
    for cid, turns in found:
        pace()
        path = Path("cursor") / re.sub(r"[^\w-]", "_", cid)
        counts[
            landing.one_chat(
                writer.vault,
                writer.evlog,
                writer.ctx,
                writer.ledger,
                "cursor",
                path,
                turns,
                writer.dry_run,
            )
        ] += 1
    return counts
