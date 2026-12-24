"""The clock a new event is stamped with (the server's clock; callers never give a time).

Sync merges events from devices whose clocks differ. A new event is stamped `max(now, the newest
ts at the end of the log)`, so it is never ordered before an event already here (which sync's
cursor would also skip sending). The newest only counts when it is at most `FUTURE_LIMIT` ahead of
the clock: a log dated further ahead is another clock's mistake and is ignored (a new event then
sorts before it by `(ts, id)`; voids and refs are read by id, so that order does not matter), and an
incoming event that far ahead is held back (`keepfold.sync.apply`).
"""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

FUTURE_LIMIT = timedelta(hours=1)  # a peer's clock can move this device's stamps, days and
# forget grace by at most this
TAIL_BYTES = (
    64 << 10
)  # most events fit several times; one over it (up to 256 KB) is skipped: no read
_TS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


def ahead(ts: str, now: datetime | None = None) -> datetime | None:
    """The time of event stamp `ts` (`YYYY-MM-DDTHH:MM:SSZ`) when it is later than `now` (the
    clock by default), else None."""
    now = now or datetime.now(UTC)
    when = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    return when if when > now else None


def too_far(ts: str) -> bool:
    """Whether `ts` is more than `FUTURE_LIMIT` ahead of the clock."""
    return (when := ahead(ts)) is not None and when > datetime.now(UTC) + FUTURE_LIMIT


def _newest_file(events: Path) -> Path | None:
    """The event file written to last (by mtime) among the two newest month folders; the second
    covers a month that has only just started. A file is `events/<year>/<month>/<session>.jsonl`."""
    months = sorted(m for y in events.glob("[0-9]*") for m in y.glob("[0-9]*") if m.is_dir())[-2:]
    best, best_at = None, -1
    for month in months:
        for entry in os.scandir(month):
            if entry.name.endswith(".jsonl") and (at := entry.stat().st_mtime_ns) > best_at:
                best, best_at = Path(entry.path), at
    return best


def newest_ts(events: Path) -> str | None:
    """The latest `ts` among the last lines of the file written to last (its final TAIL_BYTES), or
    None when there is none to read. The log is append-only and a sync merge appends too, so an
    older line further up cannot be newer than the latest of the lines at the end (each new event
    is stamped no earlier than the newest one here, which is what this module's clock keeps)."""
    path = _newest_file(events)
    if path is None:
        return None
    try:
        with open(path, "rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - TAIL_BYTES))
            tail = f.read()
    except OSError:
        return None
    lines = tail.split(b"\n")
    if size > TAIL_BYTES:
        lines = lines[1:]  # the first one may be cut
    best = None
    for line in lines:
        try:
            ts = json.loads(line)["ts"]
        except ValueError, KeyError, TypeError:
            continue  # blank, torn or not an event
        if isinstance(ts, str) and _TS.fullmatch(ts) and (best is None or ts > best):
            best = ts
    return best


def server_now(events: Path) -> datetime:
    """The clock's time, or the newest ts of the event log under `events` (`newest_ts`) when that
    is later and within `FUTURE_LIMIT`. Reads the end of one file, never the whole log."""
    now = datetime.now(UTC)
    newest = ahead(ts, now) if (ts := newest_ts(events)) else None
    return newest if newest is not None and newest <= now + FUTURE_LIMIT else now
