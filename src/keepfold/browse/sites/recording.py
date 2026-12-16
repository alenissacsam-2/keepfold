"""Folding a run's filtered items into per-day, per-site counts (`record`) and saving them
(`save_days`). A day a source still holds is replaced; a day only the counts hold keeps its
counts."""

from __future__ import annotations

from collections import Counter, defaultdict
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
    for d in list(days):
        if not isinstance(days[d], dict) or (d >= start and (held is None or d in held)):
            days[d] = {}
    last: tuple | None = None  # the last search: (time, term, key)
    sessions: dict[str, list[list[str]]] = defaultdict(list)
    end = None
    for it in sorted(items, key=lambda i: (i.start, i.k.url)):
        k = it.k
        site = site_of(k.host, urlsplit(k.url).path)
        # a record kept local for want of a verdict (C1) stays on the hidden side, like a
        # private domain's
        key = _key(site, k.category, privacy.in_domains(k.host, settings.private) or k.local)
        ts = int(it.start.timestamp())
        a = days.setdefault(it.day, {}).setdefault(key, {"n": 0, "s": 0, "a": ts, "b": ts})
        a["n"] += 1
        a["a"], a["b"] = min(a["a"], ts), max(a["b"], ts)
        if it.browser:  # visits per source ("w"); a forget lowers "n" only, so "n" caps these
            w = a.setdefault("w", {})
            w[it.browser] = w.get(it.browser, 0) + 1
        hr = a.setdefault("hr", {})
        h = str(it.start.astimezone(tz).hour)
        hr[h] = hr.get(h, 0) + 1
        if k.search:
            q = a.setdefault("q", {})
            q[k.search] = q.get(k.search, 0) + 1
            last = (it.start, k.search, key)
        else:
            a["s"] += round(it.secs)
            p = a.setdefault("p", {}).setdefault(k.url, ["", 0, 0])
            p[0], p[1], p[2] = k.title or p[0], p[1] + 1, p[2] + round(it.secs)
            if (
                last
                and _split(last[2])[0] != site
                and 0 <= (it.start - last[0]).total_seconds() <= LED_S
            ):
                r = a.setdefault("r", {}).setdefault(last[2], {})
                r[last[1]] = r.get(last[1], 0) + 1
                last = None  # one search leads to one site
        w = where.get((k.url, k.private))
        if w and w[0] == "hub":
            t = a.setdefault("t", {})
            t[w[1]] = t.get(w[1], 0) + 1
        if end is None or (it.start - end).total_seconds() >= SESSION_GAP or not sessions[it.day]:
            sessions[it.day].append([])
        sessions[it.day][-1].append(key)
        end = it.start if end is None or it.start > end else end
    for day, ss in sessions.items():
        for s in ss:
            keys = [k for k, _ in Counter(s).most_common(CO_KEYS)]
            for a in keys:
                co = days[day][a].setdefault("co", {})
                for b in keys:
                    if _split(b)[0] != _split(a)[0]:
                        co[b] = co.get(b, 0) + 1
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
