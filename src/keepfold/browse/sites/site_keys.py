"""Which website a host belongs to and how a site is named: `site_of`, `host_of`, the page
id, the category of a site (`site_category`) and the `site|category|private` keys the per-day counts
use. Pure functions over the built-in word and domain lists; nothing here reads a file."""

from __future__ import annotations

import functools
import hashlib
import re
from urllib.parse import urlsplit

from keepfold.browse import lists, privacy

__all__ = [
    "LABELS",
    "_HOSTS",
    "_IP",
    "_h",
    "_host_category",
    "_key",
    "_key_site",
    "_split",
    "_urls",
    "host_of",
    "page_id",
    "site_category",
    "site_of",
    "url_host",
]


LABELS = (*lists.SITE_CATEGORIES, *lists.CATEGORIES)


_IP = re.compile(r"^[0-9.]+$|:")


def site_of(host: str, path: str = "/") -> str:
    """The website a host belongs to: its registrable domain ("en.m.wikipedia.org" ->
    wikipedia.org), a listed host as itself ("docs.google.com"), the user's own subdomain on a
    multi-tenant host ("ana.github.io"), or "medium.com/@user"."""
    h = host.lower().rstrip(".")
    if _IP.search(h):
        return h
    for p in ("www.", "m.", "mobile."):
        if h.startswith(p) and h.count(".") > 1:
            h = h[len(p) :]
    if h == "medium.com":
        seg = path.strip("/").split("/")[0].lower()
        return f"medium.com/{seg}" if re.fullmatch(r"@[a-z0-9._-]{1,60}", seg) else h
    for t in lists.MULTI_TENANT:
        if h.endswith("." + t):
            return h[: -len(t) - 1].rsplit(".", 1)[-1] + "." + t
    if h in lists.SITE_HOSTS or h in lists.WEBMAIL_HOSTS:
        return h
    labels = h.split(".")
    n = 3 if len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in lists.SECOND_LEVEL else 2
    return ".".join(labels[-n:])


def host_of(site: str) -> str:
    """The host part of a site (`medium.com/@user` is on `medium.com`)."""
    return site.split("/", 1)[0]


def page_id(site: str, hidden: bool) -> str:
    """`browse-<site>` (`browse-private-<site>` for a hidden page): a valid, prefixed id."""
    s = re.sub(r"[^a-z0-9.-]+", "-", site.lower()).strip("-.")
    pid = ("browse-private-" if hidden else "browse-") + s
    if len(pid) > 81:
        pid = pid[:74].rstrip("-.") + "-" + hashlib.sha1(site.encode()).hexdigest()[:6]
    return pid


@functools.lru_cache(maxsize=1 << 16)
def _host_category(host: str) -> str | None:
    """`site_category` from the built-in lists alone (constants, so cached across calls: the
    word check took ~0.4 ms a host, seconds over a heavy user's sites)."""
    sens, _ = privacy.category(host, "/", "")
    if sens:
        return sens
    labels = host.split(".")
    for i in range(len(labels) - 1):  # the most specific listed host first
        if c := lists.SITE_HOSTS.get(".".join(labels[i:])):
            return c
    if labels[-1] == "edu" or "ac" in labels[-2:-1] or "edu" in labels[-2:-1]:
        return "learning"
    return None


def site_category(site: str, llm: dict) -> str:
    """A sensitive category of the host wins; then the built-in table; then the local LLM's
    (validated) label; else "other"."""
    if c := _host_category(host_of(site)):
        return c
    e = llm.get(site)
    c = e.get("category") if isinstance(e, dict) else None
    return c if c in LABELS else "other"


def _key(site: str, cat: str | None, pd: bool) -> str:
    """The key of a site's counts: `site|category|private`."""
    return f"{site}|{cat or ''}|{int(pd)}"


def _split(key: str) -> tuple[str, str, bool]:
    """A counts key as (site, category, private)."""
    site, cat, pd = key.rsplit("|", 2)
    return site, cat, pd == "1"


def _key_site(key: str) -> str:
    """The site of a counts key."""
    return key.rsplit("|", 2)[0]


_HOSTS: dict[tuple, str] = {}  # a URL's text up to its third "/" -> url_host; ~one per host


def url_host(url: str) -> str:
    """`(urlsplit(url).hostname or "").rstrip(".")`, memoized by the URL's text up to its third
    "/" (scheme and authority: all the hostname depends on), as urlsplit took most of a heavy
    user's answer."""
    k = tuple(url.split("/", 3)[:3])
    if (h := _HOSTS.get(k)) is None:
        h = _HOSTS[k] = (urlsplit(url).hostname or "").rstrip(".")
    return h


def _urls(p) -> list:
    """The URLs of a stored page map; anything malformed is skipped."""
    return [u for u in p if isinstance(u, str)] if isinstance(p, dict | list) else []


def _h(text: str) -> str:
    """A short hash of a title or search term, as the cache's `fed` lists name them."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]
