"""The small tables beside the visits: the days whose pages must be made again (`dirty`),
the days made without the local model (`unsummarised`), the local model's verdicts per text hash,
and the public time per topic hub and day. Also the counts per day the store holds."""

from __future__ import annotations

import logging
import re
import sqlite3
from contextlib import closing
from datetime import date, timedelta

from keepfold.browse import privacy
from keepfold.browse.privacy import Settings
from keepfold.vault import Vault

from . import database
from .database import _chunks, exists, get_meta, rows_in

log = logging.getLogger(__name__)

__all__ = [
    "_DAY",
    "browsing_days",
    "by_day",
    "clean",
    "day_ok",
    "days",
    "dirty",
    "first_fill_partial",
    "hub_weeks",
    "mark",
    "mark_unsummarised",
    "partial",
    "pending",
    "put_hub_days",
    "put_verdicts",
    "unsummarised",
    "verdicts",
]


def mark(con: sqlite3.Connection, days) -> None:
    """Mark `days` dirty: the next run makes their pages again."""
    con.executemany("INSERT OR IGNORE INTO dirty VALUES (?)", [(d,) for d in days])


def dirty(con: sqlite3.Connection) -> set[str]:
    """The days whose pages must be made again."""
    return {d for (d,) in con.execute("SELECT day FROM dirty")}


def clean(con: sqlite3.Connection, days) -> None:
    """Mark `days` clean: their pages and site counts are saved."""
    with con:
        con.executemany("DELETE FROM dirty WHERE day = ?", [(d,) for d in days])


def days(con: sqlite3.Connection) -> set[str]:
    """Every day the store holds a visit of."""
    return {d for (d,) in con.execute("SELECT DISTINCT day FROM visits")}


def browsing_days(con: sqlite3.Connection) -> set[str]:
    """Days a browser or the extension holds a visit of (Google activity counts on others)."""
    return {
        d
        for (d,) in con.execute("SELECT DISTINCT day FROM visits WHERE source NOT LIKE 'takeout%'")
    }


def partial(con: sqlite3.Connection) -> set[str]:
    """Days the store holds only part of (a browser had expired their first hours before the
    store first read it): their pages, made earlier, keep what they had."""
    return set(get_meta(con, "partial", []) or [])


def mark_unsummarised(con: sqlite3.Connection, days, on: bool) -> None:
    """Record (`on`) or clear that `days` were made without the local model's lines."""
    with con:
        if on:
            con.executemany("INSERT OR IGNORE INTO unsummarised VALUES (?)", [(d,) for d in days])
        else:
            con.executemany("DELETE FROM unsummarised WHERE day = ?", [(d,) for d in days])


def unsummarised(con: sqlite3.Connection, limit: int) -> list[str]:
    """Days made without the local model's lines, newest first."""
    return [
        d
        for (d,) in con.execute("SELECT day FROM unsummarised ORDER BY day DESC LIMIT ?", (limit,))
    ]


def verdicts(vault: Vault) -> dict[str, str]:
    """{text hash: label} the store holds; {} when there is no store."""
    if not exists(vault):
        return {}
    try:
        with closing(database.connect(vault)) as con:
            return dict(con.execute("SELECT h, label FROM verdicts"))
    except sqlite3.Error as e:
        log.warning("browse: verdicts not read from the store: %s", type(e).__name__)
        return {}


def put_verdicts(con: sqlite3.Connection, got: dict[str, str]) -> None:
    """Save labels and mark the days whose texts they are dirty (a title cleared as ordinary
    may now show on a visible page, a sensitive one moves to its category)."""
    if not got:
        return
    with con:
        con.executemany("INSERT OR REPLACE INTO verdicts VALUES (?, ?)", got.items())
        for chunk in _chunks(list(got), 500):
            con.execute(
                "INSERT OR IGNORE INTO dirty SELECT DISTINCT day FROM visits WHERE tkey "
                f"IN ({', '.join('?' * len(chunk))})",
                chunk,
            )


def pending(
    con: sqlite3.Connection, settings: Settings, have: dict[str, str], limit: int
) -> dict[str, str]:
    """Up to `limit` texts the local model has not labelled yet, newest visit first:
    {text hash: text}. Only texts vet would ask about: no category, no private domain."""
    out: dict[str, str] = {}
    for h, search, title, host, _ in con.execute(
        "SELECT tkey, search, title, host, MAX(ts) AS m FROM visits WHERE tkey IS NOT NULL "
        "AND category IS NULL GROUP BY tkey ORDER BY m DESC"
    ):
        if h in have or h in out or privacy.in_domains(host, settings.private):
            continue
        out[h] = search or title
        if len(out) >= limit:
            break
    return out


def put_hub_days(con: sqlite3.Connection, days_: set[str], rows: dict) -> None:
    """Replace the public time per hub of `days_`: rows {(day, hub): (secs, last ts)}."""
    with con:
        con.executemany("DELETE FROM hub_days WHERE day = ?", [(d,) for d in days_])
        con.executemany(
            "INSERT INTO hub_days VALUES (?, ?, ?, ?)",
            [(d, h, s, t) for (d, h), (s, t) in rows.items()],
        )


def hub_weeks(con: sqlite3.Connection, mondays: set[str]) -> dict:
    """{(hub, monday): (secs, days, last day, last ts)} over the weeks of `mondays`."""
    out = {}
    for m in mondays:
        end = (date.fromisoformat(m) + timedelta(days=6)).isoformat()
        for hub, secs, n, last in con.execute(
            "SELECT hub, SUM(secs), COUNT(DISTINCT day), MAX(last) FROM hub_days "
            "WHERE day BETWEEN ? AND ? GROUP BY hub",
            (m, end),
        ):
            day = con.execute(
                "SELECT day FROM hub_days WHERE hub = ? AND last = ? AND day BETWEEN ? AND ?",
                (hub, last, m, end),
            ).fetchone()[0]
            out[(hub, m)] = (secs, n, day, last)
    return out


def by_day(con: sqlite3.Connection, days_: set[str] | None = None) -> dict[str, int]:
    """{day: visits} the store holds (of `days_` only, when given)."""
    if days_ is None:
        return dict(con.execute("SELECT day, COUNT(*) FROM visits GROUP BY day"))
    query = "SELECT day, COUNT(*) FROM visits WHERE day IN ({}) GROUP BY day"
    return dict(rows_in(con, query, sorted(days_)))


_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def day_ok(day) -> bool:
    """Whether `day` is a `YYYY-MM-DD` string."""
    return isinstance(day, str) and bool(_DAY.fullmatch(day))


def first_fill_partial(days_: dict[str, list], site_days: set[str], expiring: str) -> list:
    """The days a first read leaves partial for a vault imported before the store: up to the
    newest of the sources' oldest days (`days_`: per source, its days) that is old enough to be
    expiring; only days the counts already hold (they have pages)."""
    oldest = [min(ds) for ds in days_.values() if ds and min(ds) <= expiring]
    if not oldest:
        return []
    until = max(oldest)
    return sorted(d for d in site_days if day_ok(d) and d <= until)
