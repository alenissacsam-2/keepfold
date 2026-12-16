"""Folding a run's filtered items into per-day, per-site counts (`record`) and saving them
(`save_days`). A day a source still holds is replaced; a day only the counts hold keeps its
counts."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from keepfold.browse import privacy
from keepfold.browse.privacy import Settings
from keepfold.vault import Vault

from .day_counts import _put_days, load_days
from .site_keys import _key, _split, site_of

__all__ = ["CO_KEYS", "LED_S", "SESSION_GAP", "record", "save_days"]


LED_S = 10 * 60  # a search this soon before a visit to another site "led there"


SESSION_GAP = 30 * 60


CO_KEYS = 30  # site keys per session counted as visited together


@dataclass
class _Fold:
    """What `record` carries from one item to the next: the time zone of the hours, the last
    search (time, term, key) that may have led to a site, when the last item started, and each
    day's sessions (lists of keys)."""

    tz: Any
    last_search: tuple | None = None
    last_start: datetime | None = None
    sessions: dict[str, list[list[str]]] = field(default_factory=lambda: defaultdict(list))


def _reset_days(days: dict, start: str, held: set[str] | None) -> None:
    """Empty every day from `start` on that a source still holds (and any malformed day)."""
    for day in list(days):
        if not isinstance(days[day], dict) or (day >= start and (held is None or day in held)):
            days[day] = {}


def _count_visit(counts: dict, it, ts: int, tz) -> None:
    """Add one visit to a key's counts: visits, first and last time, visits per browser ("w")
    and per hour of the day."""
    counts["n"] += 1
    counts["a"], counts["b"] = min(counts["a"], ts), max(counts["b"], ts)
    if it.browser:  # a forget lowers "n" only, so "n" caps these
        per_browser = counts.setdefault("w", {})
        per_browser[it.browser] = per_browser.get(it.browser, 0) + 1
    per_hour = counts.setdefault("hr", {})
    hour = str(it.start.astimezone(tz).hour)
    per_hour[hour] = per_hour.get(hour, 0) + 1


def _count_page(counts: dict, it) -> None:
    """Add a page visit: its time on the key and its URL's row (title, visits, time)."""
    counts["s"] += round(it.secs)
    row = counts.setdefault("p", {}).setdefault(it.k.url, ["", 0, 0])
    row[0], row[1], row[2] = it.k.title or row[0], row[1] + 1, row[2] + round(it.secs)


def _note_led(counts: dict, it, site: str, fold: _Fold) -> None:
    """A page visit to another site soon after a search: the search "led there". One search
    leads to one site."""
    last = fold.last_search
    if not last or _split(last[2])[0] == site:
        return
    if 0 <= (it.start - last[0]).total_seconds() <= LED_S:
        led = counts.setdefault("r", {}).setdefault(last[2], {})
        led[last[1]] = led.get(last[1], 0) + 1
        fold.last_search = None


def _note_session(fold: _Fold, it, key: str) -> None:
    """Put the key in the item's session: a new one after SESSION_GAP seconds of quiet."""
    sessions = fold.sessions[it.day]
    if (
        fold.last_start is None
        or (it.start - fold.last_start).total_seconds() >= SESSION_GAP
        or not sessions
    ):
        sessions.append([])
    sessions[-1].append(key)
    if fold.last_start is None or it.start > fold.last_start:
        fold.last_start = it.start


def _fold_item(days: dict, it, where: dict, settings: Settings, fold: _Fold) -> None:
    """Fold one item into the day's counts of its site key."""
    k = it.k
    site = site_of(k.host, urlsplit(k.url).path)
    # a record kept local for want of a verdict stays on the hidden side, like a private
    # domain's
    key = _key(site, k.category, privacy.in_domains(k.host, settings.private) or k.local)
    ts = int(it.start.timestamp())
    counts = days.setdefault(it.day, {}).setdefault(key, {"n": 0, "s": 0, "a": ts, "b": ts})
    _count_visit(counts, it, ts, fold.tz)
    if k.search:
        searches = counts.setdefault("q", {})
        searches[k.search] = searches.get(k.search, 0) + 1
        fold.last_search = (it.start, k.search, key)
    else:
        _count_page(counts, it)
        _note_led(counts, it, site, fold)
    hub = where.get((k.url, k.private))
    if hub and hub[0] == "hub":
        hubs = counts.setdefault("t", {})
        hubs[hub[1]] = hubs.get(hub[1], 0) + 1
    _note_session(fold, it, key)


def _link_session(day_counts: dict, session: list[str]) -> None:
    """Count, for each of a session's CO_KEYS most visited keys, the keys of other sites
    beside it."""
    keys = [k for k, _ in Counter(session).most_common(CO_KEYS)]
    for a in keys:
        co = day_counts[a].setdefault("co", {})
        for b in keys:
            if _split(b)[0] != _split(a)[0]:
                co[b] = co.get(b, 0) + 1


def _link_co_visits(days: dict, sessions: dict[str, list[list[str]]]) -> None:
    """Count the sites visited together: within a session, each pair of its CO_KEYS most
    visited keys that are of different sites."""
    for day, day_sessions in sessions.items():
        for session in day_sessions:
            _link_session(days[day], session)


def record(
    vault: Vault,
    items: list,
    where: dict,
    settings: Settings,
    tz,
    start: str,
    held: set[str] | None,
    days: dict | None = None,
    save: bool = True,
) -> dict:
    """Replace the counts of every day from `start` on that a source still holds (`held`;
    None: every day) with those of `items`; a day no source holds (forgotten by the browser,
    or from Takeout only) keeps its counts, and save (`save_days`; with `save` False the
    caller does). `days`: the counts already loaded (`load_days`; the days it may replace are
    enough). Returns the per-day counts; a day replaced stays in them, empty when nothing is
    left of it (so saving them drops its stored counts)."""
    days = load_days(vault)[0] if days is None else days
    _reset_days(days, start, held)
    fold = _Fold(tz)
    for it in sorted(items, key=lambda i: (i.start, i.k.url)):
        _fold_item(days, it, where, settings, fold)
    _link_co_visits(days, fold.sessions)
    if save:
        save_days(vault, days, settings)
    return days


def save_days(vault: Vault, days: dict, settings: Settings) -> None:
    """Save the counts of every day in `days`, each replacing that day's stored ones (an empty
    day's go), without any key of a category now in skip_categories."""
    skip = set(settings.skip_categories)
    for d in days.values():
        for key in [k for k in d if _split(k)[1] in skip]:
            del d[key]
    _put_days(vault, days)
