"""What a session is: its record, the modes and the tools each mode allows, the idle and budget
limits, and the small checks on session events that every other session module uses."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from keepfold.events import SESSION_RE
from keepfold.vault import VaultError

__all__ = (
    "READS",
    "WRITES",
    "_ALL",
    "_READ_ONLY",
    "ALLOWED",
    "IDLE_CLOSE",
    "LIVE_CLOSE",
    "RESUME_AFTER",
    "EVENT_BUDGET",
    "PATCH_BUDGET",
    "COUNT_KINDS",
    "LEDGER_LOG_KINDS",
    "SUMMARY_MAX",
    "Session",
    "_utc",
    "_no_session",
    "_closed_in",
    "_is_session_id",
    "RECEIPT_KINDS",
    "app_receipt_ids",
    "is_receipt_id",
)


# The kinds of session whose page is a receipt, not a memory (`<day>-<kind>-<8>`): an AI chat's
# writes, Keepfold's tidy of the about-me lines, and the lines it saved from imported chats.
RECEIPT_KINDS = ("ambient", "tidy", "harvest")
_RECEIPT_ID = re.compile(rf"\d{{4}}-\d{{2}}-\d{{2}}-(?:{'|'.join(RECEIPT_KINDS)})-\w{{8}}")


def is_receipt_id(nid: str) -> bool:
    """Is this page id a session receipt's (`2026-12-27-ambient-ab12cd34`)?"""
    return _RECEIPT_ID.fullmatch(nid) is not None


def app_receipt_ids(events, ids) -> set[str]:
    """Of the receipt page ids `ids`, those the app's own clicks left before they stopped writing
    one: an ambient session whose open event the owner wrote (actor "owner", or no actor and the
    app as client; an AI chat's says "agent", or names its own client). A pure fold of the log."""
    app = set()
    for e in events:
        if e.get("kind") != "open" or e.get("mode") != "ambient":
            continue
        client = (e.get("payload") or {}).get("client")
        actor = e.get("actor")
        if actor == "owner" or (actor is None and client == "keepfold-app"):
            app.add(str(e.get("session", ""))[-8:].lower())
    return {i for i in ids if is_receipt_id(i) and "-ambient-" in i and i[-8:] in app}


# Reads never need or open a session; the first write with none opens "ambient".
# Permission names: resurface, lint, split, void and quiz_result are actions of find, reflect,
# log and grade (tools.engine._action) that keep the rights of the tools they replaced.
READS = frozenset(
    {"find", "read", "context", "lint", "reflect", "chats", "resurface", "recall", "as_me", "prime"}
)  # as_me logs access
WRITES = frozenset({"ask", "grade", "quiz_result", "log", "patch", "add", "void", "split"})
_ALL = READS | WRITES | {"start", "end"}
_READ_ONLY = READS | {"start", "end"}
# docs/tools.md "Mode permissions". Review's ban on adding concepts/areas/domains depends on the
# add kind, so the MCP layer checks that; here review allows `add`.
ALLOWED = {
    "home": _ALL,
    "learn": _ALL,
    "short": _ALL,
    "review": _ALL,
    "log": _READ_ONLY | {"log", "patch", "add", "split"},
    "about": _READ_ONLY,
    "week": _READ_ONLY,
    "ambient": _ALL,
    "capture": _ALL,
    "reflect": _ALL,
    "project": _ALL,
    "save": _ALL,
    "history": _ALL,
    "sweep": _ALL,
    "mock": _ALL,
    "tidy": _ALL,
    "harvest": _ALL,
}
IDLE_CLOSE = timedelta(hours=2)
LIVE_CLOSE = timedelta(hours=24)  # a sweep closes a live server's session only this idle
RESUME_AFTER = timedelta(minutes=15)
EVENT_BUDGET, PATCH_BUDGET = 40, 10
COUNT_KINDS = ("asked", "graded", "logged", "patched", "added")
# Ledger `log` kinds: they record that a chat happened (a topic touch, a resurface,
# an act-as-me read), never learning evidence, a change, a note or a grade. A session whose only
# writes are these closes quietly: its close event and commit, no journal, session note,
# Today.md or log.md line. Every other log kind is loud.
LEDGER_LOG_KINDS = frozenset({"touch", "resurfaced", "access", "chat_learned", "revealed"})
SUMMARY_MAX = 600


@dataclass
class Session:
    """One open session: its mode, what it has counted and touched, and its exposure flag."""

    id: str
    mode: str
    topic: str | None
    model: str | None
    started: datetime
    last_activity: datetime
    counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(COUNT_KINDS, 0))
    ledger: int = 0  # how many of counts["logged"] were LEDGER_LOG_KINDS
    touched: set[str] = field(default_factory=set)
    over_events: bool = False  # write budget flags: set when exceeded, never block
    over_patches: bool = False
    changes: list[dict] = field(default_factory=list)  # {tool, id, kind, op, target} per write
    before: dict = field(default_factory=dict, repr=False)  # levels snapshot at start
    exposed: bool = False  # served external text; its claim writes are tier `exposed`
    mark: int = 0  # vault.writes at start: files written after it are this session's to commit


def _utc(t: datetime) -> datetime:
    return t.astimezone(UTC)  # a naive clock value is local time


def _no_session() -> VaultError:
    return VaultError("no_session", "No open Keepfold session to close.")


def _closed_in(events) -> bool:
    """Whether a `close` event is among `events`."""
    return any(e.get("kind") == "close" for e in events)


def _is_session_id(sid) -> bool:
    return isinstance(sid, str) and sid.startswith("s_") and bool(SESSION_RE.fullmatch(sid))
