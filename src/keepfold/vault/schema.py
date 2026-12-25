"""What a page may hold: ids, field whitelists, enums and heading patterns."""

from __future__ import annotations

import re
from datetime import date, datetime

from keepfold.rooms import ROOM_DIR

from .errors import invalid

__all__ = [
    "ID_RE",
    "PRIVATE_BROWSE_DIR",
    "CHAT_ARCHIVE",
    "ROOM_CHATS",
    "SET_FIELD_WHITELIST",
    "TOOL_PROPS",
    "CUED_KINDS",
    "ENUMS",
    "HEADING_RE",
    "UNCHECKED_RE",
    "CHECKED_RE",
    "check_day",
    "parse_minute",
    "check_minute",
]


ID_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,80}$")
# The private browse folder, vault-relative: kept from Claude, git and the index.
PRIVATE_BROWSE_DIR = "browse/private"
# C5: imported AI chat pages (resources), vault-relative; git-ignored, read like resources/
CHAT_ARCHIVE = "archive/chats"
# the same pages in the rooms layout (keepfold.rooms): Episodes/chats
ROOM_CHATS = f"{ROOM_DIR['episodes']}/chats"  # 8-episodes/chats

# The fields a tool may set, per kind. TOOL_PROPS are written only by set_tool_props.
SET_FIELD_WHITELIST = {
    "problem": {"status", "solved_on"},
    "assessment": {"date", "outcome", "score", "summary", "course"},
    "application": {"status", "min_cgpa", "branches", "max_backlogs"},
    "track": {
        "current_day",
        "status",
        "deadline",
        "summary",
        "subject",
        "path",
        "credits",
        "grade",
        "classes_held",
        "classes_attended",
    },
    "resource": {"status", "summary", "url"},
    "note": {"summary"},
    "project": {"status", "summary"},
    "decision": {"status", "summary", "review_on"},
    # "" clears a blocker (an intention's) or a remind_at
    "loop": {"status", "due", "summary", "blocker", "remind_at"},
}
TOOL_PROPS = {"keepfold_status", "keepfold_next"}
# kinds whose page may hold `cues`: a frontmatter list of words that bring it up in a chat
# (text the writer chose, not a derived number); a plain loop or proposed decision is cued
CUED_KINDS = ("loop", "decision")
ENUMS = {
    ("problem", "status"): {"todo", "attempted", "solved"},
    # taken: the test is done and the result is not out yet; only pending counts as coming up
    ("assessment", "outcome"): {"pending", "taken", "pass", "fail", "unknown"},
    # planner.STAGES in order (interview: the rounds), then the two that end an application
    ("application", "status"): {
        "applied",
        "oa",
        "interview",
        "offer",
        "accepted",
        "joining_letter",
        "rejected",
        "withdrawn",
    },
    # the vocabulary of resource and note pages
    ("resource", "resource_type"): {"book", "paper", "course", "video", "repo", "article", "other"},
    ("resource", "status"): {"queued", "reading", "done", "reference"},
    ("note", "note_type"): {"fleeting", "literature", "permanent", "structure"},
    ("note", "maturity"): {
        "seedling",
        "budding",
        "evergreen",
    },  # keepfold_add starts a note a seedling
    ("project", "status"): {"idea", "active", "paused", "shipped", "archived"},
    ("decision", "status"): {"proposed", "accepted", "superseded", "retired"},
    ("loop", "status"): {"open", "done", "dropped"},
    ("loop", "loop_type"): {"commitment", "question", "idea"},
    # a study plan or sprint; done or dropped leaves the plans and the deadlines
    ("track", "status"): {"active", "done", "dropped"},
}

HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*$")
UNCHECKED_RE = re.compile(r"^\s*[-*] \[ \] ")
CHECKED_RE = re.compile(r"^\s*[-*] \[[xX]\] ")


def check_day(name: str, value) -> None:
    """YYYY-MM-DD and a real day, or the exam clock silently skips the note."""
    try:
        ok = bool(
            isinstance(value, str)
            and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)
            and date.fromisoformat(value)
        )
    except ValueError:
        ok = False
    if not ok:
        raise invalid(f"{name} must be a date like 2026-11-30.")


def parse_minute(value) -> datetime | None:
    """A local `YYYY-MM-DDTHH:MM` (24 hours, no zone) as a naive datetime, or None."""
    try:
        ok = isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", value)
        return datetime.fromisoformat(value) if ok else None
    except ValueError:
        return None


def check_minute(name: str, value) -> None:
    """A reminder time must read as `parse_minute`; the refusal states the form and who works out
    a relative time ("" is no time: the caller clears the field)."""
    if value != "" and parse_minute(value) is None:
        raise invalid(
            f"{name} must be a local time like 2026-11-30T09:00 (YYYY-MM-DDTHH:MM, 24 hours, no "
            "zone); work a relative time out from today's date first."
        )
