"""The change events of claim lines that a reader's view of the log may lack yet.

A claim line is written after its change event (keepfold.vault.pending), but a reader may have
read its events before the event landed and the page after the line did. `claims.tiers` then asks
`late_events`, which looks in the newest event files with a real stat of each, not in a cached view
or a folder listing. A hand-typed line has no event there and stays typed.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from keepfold import events
from keepfold.vault import MARKER, page_file

RECENT_S = 120  # a page changed longer ago than this costs no poll: its events were read long ago
POLL_EDGE = timedelta(hours=48)  # the previous month's folder is read this long after an edge
_MONTH_MTIME: dict[str, int] = {}  # month folder -> its mtime at the last poll


def _months(root: Path, now: datetime) -> list[Path]:
    """The month folders to read: the current month's, and the previous month's within POLL_EDGE
    of the month edge (a writer's day may be a month behind this reader's clock) or when its
    folder's mtime moved since the last poll."""
    here, before = events.local_day(now)[:7], events.local_day(now - POLL_EDGE)[:7]
    first = datetime(int(here[:4]), int(here[5:]), 1, tzinfo=UTC)
    prev = events.local_day(first - timedelta(days=1))[:7]
    base = root / "events"
    out = [base / here[:4] / here[5:]]
    folder = base / prev[:4] / prev[5:]
    try:
        moved = _MONTH_MTIME.get(str(folder)) != (at := folder.stat().st_mtime_ns)
    except OSError:
        return out
    _MONTH_MTIME[str(folder)] = at
    return [*out, folder] if before != here or moved else out


def pending_event(root: Path) -> str | None:
    """The id of the event the vault's claim-write marker names (a write in flight, or one a
    crash cut short and the next lock has not settled), else None."""
    try:
        got = json.loads((root / MARKER).read_bytes())["event_id"]
    except OSError, ValueError, KeyError, TypeError:
        return None
    return got if isinstance(got, str) else None


def _names(event: dict, wanted: set) -> bool:
    """Does change event `event` carry the `claim_id` of one of `wanted`?"""
    pl = event.get("payload")
    ids = pl.get("claim_id") if event.get("kind") == "change" and isinstance(pl, dict) else None
    return bool(
        wanted & {i for i in (ids if isinstance(ids, list) else [ids]) if isinstance(i, str)}
    )


def poll(root: Path, claim_ids: Iterable[str], now: datetime | None = None) -> list[dict]:
    """The change events that name one of `claim_ids`, read from the event files of the current
    month's folder (and the previous month's, see `_months`); sorted by (ts, id). The file cache
    of `keepfold.events` learns what is read here."""
    wanted, found = set(claim_ids), []
    for month in _months(root, now or datetime.now(UTC)):
        for f in events._scan(month):
            if f.name.endswith(".jsonl"):
                found += [ev for ev in _read(f.path) if _names(ev, wanted)]
    return sorted(found, key=lambda e: (e["ts"], e["id"]))


def _read(path: str) -> list[dict]:
    """The events of one file as it is now (a real stat), through the cache of `events`; none
    for a file that cannot be read."""
    try:
        key = events._stat_key(os.stat(path))
        with events._PARSE_LOCK:
            hit = events._PARSED.get(path)
            if hit is None or hit.key != key:
                hit = events._PARSED[path] = events._parse_file(path, key, hit)
            return list(hit.view)
    except OSError as e:
        events.log.warning("skipping %s: %s", path, e)
        return []


def _changed_lately(root: Path, pages: Iterable[str]) -> bool:
    """Was one of the me/ `pages` written in the last RECENT_S seconds?"""
    for page in pages:
        try:
            if time.time() - page_file(root, "me", page).stat().st_mtime < RECENT_S:
                return True
        except OSError:
            continue
    return False


def late_events(root: Path, rows: list[dict], wrote: dict, base: dict, seen: list) -> list[dict]:
    """The change events of the claim `rows` that read typed in a fold of `seen` (no event in it
    and not in the baseline `base`) on a page changed in the last RECENT_S seconds, which `seen`
    does not hold: found in the newest event files by `poll`. `wrote`: the fold's deciders."""
    typed = [r for r in rows if (r["page"], r["id"]) not in wrote]
    typed = [r for r in typed if r["id"] not in base.get(r["page"], ())]
    if not typed or not _changed_lately(root, {r["page"] for r in typed}):
        return []
    have = {e.get("id") for e in seen}
    return [e for e in poll(root, {r["id"] for r in typed}) if e["id"] not in have]
