"""Small readers every connector kind uses on what an upstream answers and on the cursors it stores.

An upstream answer is untrusted: a reader here never returns a value of the wrong shape, it raises
`SyncError("bad_answer")` (a reason word, never any of the text). A stored cursor is ours but may
be damaged or old: `load_cursor` gives `{}` for anything odd, which only restarts the pass.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from keepfold_business.conn_sync import SyncError


def json_value(raw: bytes):
    """The JSON value of an upstream answer, or `SyncError("bad_answer")`."""
    try:
        return json.loads(raw)
    except ValueError:
        raise SyncError("bad_answer") from None


def json_object(raw: bytes) -> dict:
    """The JSON object of an upstream answer; any other JSON value is `bad_answer`."""
    value = json_value(raw)
    if not isinstance(value, dict):
        raise SyncError("bad_answer")
    return value


def rows_of(answer, key: str) -> list[dict]:
    """`answer[key]` as a list of objects; anything else is `bad_answer`."""
    rows = answer.get(key) if isinstance(answer, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise SyncError("bad_answer")
    return rows


def load_cursor(raw) -> dict:
    """A stored cursor (JSON text) as a dict; empty, damaged or not an object gives `{}`."""
    try:
        cursor = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return cursor if isinstance(cursor, dict) else {}


def iso_time(text) -> datetime | None:
    """An ISO 8601 time as an aware datetime (no offset means UTC), or None when it is not one."""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError, TypeError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def utc_stamp(text) -> str:
    """A fixed-width UTC stamp (`2026-12-01T10:00:00.000000Z`), so strings compare as times; ""
    for anything that is not an ISO 8601 time."""
    moment = iso_time(text)
    return "" if moment is None else moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def digest_of(*parts) -> str:
    """A 128-bit hex digest of the parts, for an ACL etag or a change fingerprint."""
    joined = "\0".join(map(str, parts))
    return hashlib.blake2b(joined.encode(), digest_size=16).hexdigest()
