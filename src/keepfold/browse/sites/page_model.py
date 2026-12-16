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
    """One site page as the settings decide it: its totals, the titles, searches and related sites
    it may show, and the (day, key) counts it came from."""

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


def _category_cache(llm: dict):
    """`scat(site)`: the site's category (`site_category` under the local model's labels),
    worked out once per site."""
    cache: dict[str, str] = {}

    def scat(site: str) -> str:
        if site not in cache:
            cache[site] = site_category(site, llm)
        return cache[site]

    return scat


def _host_sides(settings: Settings):
    """`host_side(host)`: None when the settings drop the host (deny list, or off the allow
    list), else whether it is a private domain; worked out once per host."""
    cache: dict[str, bool | None] = {}

    def host_side(host: str) -> bool | None:
        if host not in cache:
            cache[host] = (
                None
                if privacy.in_domains(host, settings.deny)
                or (settings.allow and not privacy.in_domains(host, settings.allow))
                else privacy.in_domains(host, settings.private)
            )
        return cache[host]

    return host_side


def _key_sides(settings: Settings, scat, host_side):
    """`where(key)`: True when the counts of a site key are hidden, False when visible, None
    when not shown at all, judged by the key and its site alone."""

    def where(key: str) -> bool | None:
        site, cat, is_private = _split(key)
        h = host_side(host_of(site))
        # a Don't-save category drops the counts whether the key carries it or only the site's
        # category says so (the local model may file a site under adult after it was stored)
        if h is None or "skip" in (
            privacy.audience(cat or None, settings),
            privacy.audience(scat(site), settings),
        ):
            return None
        return (
            is_private
            or h
            or privacy.audience(cat or None, settings) == "local"
            or privacy.audience(scat(site), settings) != "cloud"
        )

    return where


def _url_side(side: bool | None, counts: dict, host_side) -> bool | None:
    """A key's side after its page URLs' hosts: a private subdomain makes it hidden, a denied
    one drops it."""
    hosts = counts["h"] if "h" in counts else map(url_host, _urls(counts.get("p")))
    for host in hosts:
        if side is None:
            break
        url_side = host_side(host)
        side = None if url_side is None else side or url_side
    return side


def _sides(settings: Settings, llm: dict, days: dict):
    """(side, scat): `side(day, key)` is True when that day's counts of the key are hidden,
    False when visible, None when not shown at all, as `settings` decide it. The domain lists
    are checked against the site and every page URL those counts hold: a subdomain made
    private hides the day's whole key and a denied one drops it, since its counts (visits,
    hours) cannot be split by URL."""
    scat = _category_cache(llm)
    host_side = _host_sides(settings)
    where = _key_sides(settings, scat, host_side)
    keys: dict[str, bool | None] = {}
    seen: dict[tuple[str, str], bool | None] = {}
    deep: dict[str, bool] = {}

    def side(day: str, key: str) -> bool | None:
        if key not in keys:
            ok = isinstance(key, str) and key.count("|") >= 2  # else a malformed key
            keys[key] = where(key) if ok else None
            deep[key] = ok and _deep(settings, key)
        if not deep[key]:
            return keys[key]  # the same every day: no per-day entry to keep
        if (day, key) not in seen:
            counts = (days.get(day) or {}).get(key)
            counts = counts if isinstance(counts, dict) else {}
            seen[(day, key)] = _url_side(keys[key], counts, host_side)
        return seen[(day, key)]

    return side, scat


def _deep(settings: Settings, key: str) -> bool:
    """Whether `_sides` reads the page URLs' hosts of site key `key`. A page URL's host is its
    site's host or a subdomain of it (`record`), so it can only decide differently from the
    site when a listed domain is a strict subdomain of the site; else they are left unread."""
    host = host_of(_split(key)[0])
    return any(d.endswith("." + host) for d in (*settings.deny, *settings.allow, *settings.private))


def _shown(settings: Settings, verdicts: dict[str, str]):
    """`shown(text, search)`: may a visible page show this title or search term? Not when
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


def _fold_totals(p: Page, day: str, weekday: int, cat: str, counts: dict) -> None:
    """Add one day's visits, time, first and last time and hours of a key to its page."""
    visits, secs = int(counts.get("n", 0)), int(counts.get("s", 0))
    p.visits += visits
    p.secs += secs
    p.first = min(p.first or counts["a"], counts["a"])
    p.last = max(p.last, counts["b"])
    p.cats[cat] += visits
    p.weekdays[weekday] += visits
    p.months[day[:7]] += visits
    p.month_secs[day[:7]] += secs
    for hour, n in (counts.get("hr") or {}).items():
        p.hours[int(hour)] += n


def _fold_titles(p: Page, counts: dict, shown) -> None:
    """Add the page rows of a key; a visible page takes only the titles `shown` allows."""
    for url, (title, n, secs) in (counts.get("p") or {}).items():
        if title and not p.hidden and not shown(title):
            continue
        row = p.pages.setdefault(url, ["", 0, 0])
        row[0], row[1], row[2] = title or row[0], row[1] + n, row[2] + secs


def _fold_searches(p: Page, cat: str, counts: dict, shown) -> None:
    """Add the search terms made on the site; a visible page takes only the cleared ones."""
    for term, n in (counts.get("q") or {}).items():
        if not p.hidden and not shown(term, True):
            continue
        p.here[term] += n
        p.searches.append((cat, term, n))


def _fold_led(p: Page, day: str, counts: dict, side, shown) -> None:
    """Add the searches that led here: shown where the key they were made under may be seen,
    never a hidden one on a visible page."""
    for from_key, terms in (counts.get("r") or {}).items():
        from_side = side(day, from_key)
        if from_side is None or (from_side and not p.hidden):
            continue
        for term, n in terms.items():
            if p.hidden or shown(term, True):
                p.led[term] += n


def _fold_co_visits(p: Page, day: str, counts: dict, side) -> None:
    """Add the sites visited in the same session, under the same rule as the led-by searches."""
    for other, n in (counts.get("co") or {}).items():
        other_side = side(day, other)
        if other_side is None or (other_side and not p.hidden):
            continue
        p.co[page_id(_split(other)[0], other_side)] += n


def _fold_key(p: Page, day: str, weekday: int, cat: str, counts: dict, *, side, shown) -> None:
    """Add one day's counts of one site key to its page."""
    _fold_totals(p, day, weekday, cat, counts)
    _fold_titles(p, counts, shown)
    _fold_searches(p, cat, counts, shown)
    _fold_led(p, day, counts, side, shown)
    for hub, n in (counts.get("t") or {}).items():
        p.hubs[hub] += n
    _fold_co_visits(p, day, counts, side)


def _set_categories(out: dict[tuple[str, bool], Page], scat) -> None:
    """Each page's category: its site's, and for a hidden page of an ordinary site the
    hidden category most of its visits were filed under."""
    for p in out.values():
        category = scat(p.site)
        if p.hidden and category not in lists.CATEGORIES:
            hidden_cats = Counter({c: n for c, n in p.cats.items() if c})
            category = hidden_cats.most_common(1)[0][0] if hidden_cats else category
        p.category = category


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
            weekday = date.fromisoformat(day).weekday()
        except ValueError:
            continue
        for key, counts in days[day].items():
            hidden = side(day, key)
            if hidden is None:
                continue
            site, cat, _ = _split(key)
            p = out.setdefault((site, hidden), Page(site, hidden))
            p.src.append((day, key))
            _fold_key(p, day, weekday, cat, counts, side=side, shown=shown)
    _set_categories(out, scat)
    return out


def _valid_desc(entry: dict | None, p: Page) -> str | None:
    """The cached description, when every title it was made from is still on this page (a
    title that has since become hidden voids it on a visible page)."""
    if not isinstance(entry, dict) or not isinstance(entry.get("desc"), str):
        return None
    have = {_h(t) for t, *_ in p.pages.values() if t}
    return entry["desc"] if set(entry.get("fed") or []) <= have else None
