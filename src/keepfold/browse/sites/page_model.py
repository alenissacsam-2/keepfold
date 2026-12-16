"""What each site page holds, as the settings of now decide it: `pages` folds the stored
counts into one `Page` per site and side (visible or hidden). `_sides` and `_shown` are the
privacy rules: which side a day's counts belong to, and which titles and search terms a visible
page may show."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from functools import cached_property

from keepfold.browse import lists, privacy
from keepfold.browse.privacy import Settings
from keepfold.vault import Vault

from .day_counts import load_cache, load_days, load_verdicts
from .site_keys import _h, _split, _urls, host_of, page_id, site_category, url_host

__all__ = ["Page", "_deep", "_shown", "_sides", "_valid_desc", "pages"]


@dataclass
class Page:
    site: str
    hidden: bool
    category: str = "other"
    visits: int = 0
    secs: int = 0
    first: int = 0
    last: int = 0
    pages: dict = field(default_factory=dict)  # url -> [title, visits, secs]
    here: Counter = field(default_factory=Counter)  # searches made on this site
    led: Counter = field(default_factory=Counter)  # searches that led here
    hubs: Counter = field(default_factory=Counter)
    co: Counter = field(default_factory=Counter)  # other page ids visited in the same session
    cats: Counter = field(default_factory=Counter)  # item categories, by visits
    hours: Counter = field(default_factory=Counter)
    weekdays: Counter = field(default_factory=Counter)
    months: Counter = field(default_factory=Counter)
    month_secs: Counter = field(default_factory=Counter)
    searches: list = field(default_factory=list)  # [(item category, term, n)] made here
    src: list = field(default_factory=list)  # [(day, key)] its counts came from

    @cached_property
    def id(self) -> str:
        return page_id(self.site, self.hidden)

    def titles(self, n: int) -> list[str]:
        rows = sorted(self.pages.items(), key=lambda x: (-x[1][1], -x[1][2], x[0]))
        return list(dict.fromkeys(t for _, (t, *_) in rows if t))[:n]


def _sides(settings: Settings, llm: dict, days: dict):
    """(side, scat): `side(day, key)` is True when that day's counts of the key are hidden,
    False when visible, None when not shown at all, as `settings` decide it. The domain lists
    are checked against the site and every page URL those counts hold (R2-1): a subdomain made
    private hides the day's whole key and a denied one drops it, since its counts (visits,
    hours) cannot be split by URL."""
    scats: dict[str, str] = {}
    keys: dict[str, bool | None] = {}
    hosts: dict[str, bool | None] = {}
    seen: dict[tuple[str, str], bool | None] = {}
    deep: dict[str, bool] = {}

    def scat(site: str) -> str:
        if site not in scats:
            scats[site] = site_category(site, llm)
        return scats[site]

    def host_side(host: str) -> bool | None:
        if host not in hosts:
            hosts[host] = (
                None
                if privacy.in_domains(host, settings.deny)
                or (settings.allow and not privacy.in_domains(host, settings.allow))
                else privacy.in_domains(host, settings.private)
            )
        return hosts[host]

    def where(key: str) -> bool | None:
        site, cat, pd = _split(key)
        h = host_side(host_of(site))
        # a Don't-save category drops the counts whether the key carries it or only the site's
        # category says so (the local model may file a site under adult after it was stored)
        if h is None or "skip" in (
            privacy.audience(cat or None, settings),
            privacy.audience(scat(site), settings),
        ):
            return None
        return (
            pd
            or h
            or privacy.audience(cat or None, settings) == "local"
            or privacy.audience(scat(site), settings) != "cloud"
        )

    def side(day: str, key: str) -> bool | None:
        if key not in keys:
            ok = isinstance(key, str) and key.count("|") >= 2  # else a malformed key
            keys[key] = where(key) if ok else None
            deep[key] = ok and _deep(settings, key)
        if not deep[key]:
            return keys[key]  # the same every day: no per-day entry to keep
        if (day, key) not in seen:
            h = keys[key]
            a = (days.get(day) or {}).get(key)
            a = a if isinstance(a, dict) else {}
            for host in a["h"] if "h" in a else map(url_host, _urls(a.get("p"))):
                if h is None:
                    break
                u = host_side(host)
                h = None if u is None else h or u
            seen[(day, key)] = h
        return seen[(day, key)]

    return side, scat


def _deep(settings: Settings, key: str) -> bool:
    """Whether `_sides` reads the page URLs' hosts of site key `key`. A page URL's host is its
    site's host or a subdomain of it (`record`), so it can only decide differently from the
    site when a listed domain is a strict subdomain of the site; else they are left unread."""
    host = host_of(_split(key)[0])
    return any(d.endswith("." + host) for d in (*settings.deny, *settings.allow, *settings.private))


def _shown(settings: Settings, verdicts: dict[str, str]):
    """`shown(text, search)`: may a visible page show this title or search term (C1)? Not when
    the word lists (as they are now) or the local model put it in a category that is not
    cloud; a search term only with the local model's "ordinary" verdict."""
    seen: dict[tuple[str, bool], bool] = {}

    def shown(text: str, search: bool = False) -> bool:
        if (text, search) not in seen:
            cat = privacy.category("", "/", text)[0]
            v = verdicts.get(privacy.text_key(text))
            seen[(text, search)] = (
                (cat is None or privacy.audience(cat, settings) == "cloud")
                and v not in lists.CATEGORIES
                and (not search or v == "ordinary")
            )
        return seen[(text, search)]

    return shown


def pages(
    vault: Vault,
    settings: Settings,
    days: dict | None = None,
    llm: dict | None = None,
    verdicts: dict | None = None,
) -> dict[tuple[str, bool], Page]:
    """Every site page as the settings of now decide it: {(site, hidden): Page}. A visible
    page holds only the titles and search terms `_shown` allows."""
    days = load_days(vault)[0] if days is None else days
    llm = load_cache(vault)["llm"] if llm is None else llm
    shown = _shown(settings, load_verdicts(vault) if verdicts is None else verdicts)
    side, scat = _sides(settings, llm, days)
    out: dict[tuple[str, bool], Page] = {}
    for day in sorted(days):
        try:
            d = date.fromisoformat(day)
        except ValueError:
            continue
        for key, a in days[day].items():
            h = side(day, key)
            if h is None:
                continue
            site, cat, _ = _split(key)
            p = out.setdefault((site, h), Page(site, h))
            p.src.append((day, key))
            n, s = int(a.get("n", 0)), int(a.get("s", 0))
            p.visits += n
            p.secs += s
            p.first = min(p.first or a["a"], a["a"])
            p.last = max(p.last, a["b"])
            p.cats[cat] += n
            p.weekdays[d.weekday()] += n
            p.months[day[:7]] += n
            p.month_secs[day[:7]] += s
            for hr, c in (a.get("hr") or {}).items():
                p.hours[int(hr)] += c
            for url, (t, c, x) in (a.get("p") or {}).items():
                if t and not h and not shown(t):
                    continue
                row = p.pages.setdefault(url, ["", 0, 0])
                row[0], row[1], row[2] = t or row[0], row[1] + c, row[2] + x
            for t, c in (a.get("q") or {}).items():
                if not h and not shown(t, True):
                    continue
                p.here[t] += c
                p.searches.append((cat, t, c))
            for skey, terms in (a.get("r") or {}).items():
                # a search shows where its own key may be seen: never a hidden one on a visible page
                if (sh := side(day, skey)) is None or (sh and not h):
                    continue
                for t, c in terms.items():
                    if h or shown(t, True):
                        p.led[t] += c
            for hub, c in (a.get("t") or {}).items():
                p.hubs[hub] += c
            for other, c in (a.get("co") or {}).items():
                if (oh := side(day, other)) is None or (oh and not h):
                    continue
                p.co[page_id(_split(other)[0], oh)] += c
    for p in out.values():
        sc = scat(p.site)
        if p.hidden and sc not in lists.CATEGORIES:
            hidden_cats = Counter({c: n for c, n in p.cats.items() if c})
            sc = hidden_cats.most_common(1)[0][0] if hidden_cats else sc
        p.category = sc
    return out


def _valid_desc(entry: dict | None, p: Page) -> str | None:
    """The cached description, when every title it was made from is still on this page (a
    title that has since become hidden voids it on a visible page)."""
    if not isinstance(entry, dict) or not isinstance(entry.get("desc"), str):
        return None
    have = {_h(t) for t, *_ in p.pages.values() if t}
    return entry["desc"] if set(entry.get("fed") or []) <= have else None
