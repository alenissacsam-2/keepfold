"""The clock a new event is stamped with (the server's clock; callers never give a time).

Sync merges events from devices whose clocks differ. A new event is stamped `max(now, the newest
ts in the log)`, so it is never ordered before an event already here (which sync's cursor would
also skip sending). The newest only counts when it is at most `FUTURE_LIMIT` ahead of the clock: a
log dated further ahead is another clock's mistake and is ignored, and an incoming event that far
ahead is held back (`keepfold.sync.apply`).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

FUTURE_LIMIT = timedelta(hours=24)


def ahead(ts: str, now: datetime | None = None) -> datetime | None:
    """The time of event stamp `ts` (`YYYY-MM-DDTHH:MM:SSZ`) when it is later than `now` (the
    clock by default), else None."""
    now = now or datetime.now(UTC)
    when = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    return when if when > now else None


def too_far(ts: str) -> bool:
    """Whether `ts` is more than `FUTURE_LIMIT` ahead of the clock."""
    return (when := ahead(ts)) is not None and when > datetime.now(UTC) + FUTURE_LIMIT


def server_now(events: list[dict]) -> datetime:
    """The clock's time, or the time of the newest of `events` (sorted by ts) when that is later
    and within `FUTURE_LIMIT`."""
    now = datetime.now(UTC)
    newest = ahead(events[-1]["ts"], now) if events else None
    return newest if newest is not None and newest <= now + FUTURE_LIMIT else now
