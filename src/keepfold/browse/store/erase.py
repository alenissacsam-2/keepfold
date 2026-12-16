"""What a forget rule takes out of the store: `forget_rows` deletes the matching visits, site
rows and privacy-memo rows, `forget_zips` the matching pages in the browse-pages backups.
`keepfold.browse.forget.purge` calls both."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import zipfile
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, field
from typing import NamedTuple
from urllib.parse import urlsplit

from keepfold.browse import privacy, sites
from keepfold.browse.privacy import Kept
from keepfold.vault import Vault

from . import database
from .database import BACKUPS, exists
from .marks import mark
from .page_move import _HOST_LINE

__all__ = ["_goes", "forget_rows", "forget_zips"]


_CATEGORY_LINE = re.compile(r'^category: "?([^"\n]+)"?$', re.MULTILINE)


def _zip_page_goes(rule, llm: dict, text: str) -> bool:
    """Whether a site page of a browse-pages zip goes: its site, or a title or search it holds,
    matches the rule. A file that is no site page (no `host:` line) stays."""
    host_line = _HOST_LINE.search(text)
    if not host_line:
        return False
    category = _CATEGORY_LINE.search(text)
    if rule.site(host_line.group(1), category.group(1) if category else "", llm):
        return True
    host = sites.host_of(host_line.group(1))
    return any(
        rule.text(host, ln[2:].rsplit(" · ", 1)[0])
        for ln in text.splitlines()
        if ln.startswith("- ")
    )


def _zip_entries(path) -> list | None:
    """Every (info, data) of the zip at `path`; None when it cannot be read."""
    try:
        with zipfile.ZipFile(path) as z:
            return [(i, z.read(i)) for i in z.infolist()]
    except OSError, zipfile.BadZipFile:
        return None


def _rewrite_zip(path, keep: list) -> None:
    """Replace the zip at `path` by one holding only `keep` (temp file, then `os.replace`)."""
    tmp = path.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for info, data in keep:
                z.writestr(info, data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def forget_zips(vault: Vault, rule) -> Counter:
    """Take the site pages a forget rule matches out of the browse-pages zips too: a page of a
    site the rule names, or holding a title or search it matches, goes whole."""
    c: Counter = Counter()
    llm = rule.llm or {}
    for zp in sorted((vault.root / BACKUPS).glob("browse-pages-*.zip")):
        entries = _zip_entries(zp)
        if entries is None:
            continue
        keep = [
            (info, data)
            for info, data in entries
            if not _zip_page_goes(rule, llm, data.decode("utf-8", "replace"))
        ]
        removed = len(entries) - len(keep)
        if removed:
            c["zip_pages"] += removed
            _rewrite_zip(zp, keep)
    return c


class _Visit(NamedTuple):
    """A stored visit as `_scan_visits` reads it."""

    rowid: int
    day: str
    url: str
    title: str
    host: str
    site: str
    category: str | None
    search: str | None
    channel: str
    excerpt: str
    video: str | None


@dataclass
class _Doomed:
    """What a forget rule found among the stored visits: the rowids to delete, the rowids whose
    excerpt goes, the days they sat on and their (day, item key) pairs."""

    drop: list = field(default_factory=list)
    blank: list = field(default_factory=list)
    days: set = field(default_factory=set)
    pairs: set = field(default_factory=set)


def _doom(doomed: _Doomed, v: _Visit, rule, llm: dict, *, gone, text_sig, hosts) -> None:
    """Note that visit `v` goes: its row, its day and item, and its texts (`gone[day]`); its host
    too when the rule drops the whole site (`hosts`, when not None)."""
    from keepfold.browse import items

    doomed.drop.append(v.rowid)
    if hosts is not None and (rule.host(v.host) or rule.site(v.site, v.category or "", llm)):
        hosts.add(v.host)
    doomed.days.add(v.day)
    doomed.pairs.add((v.day, items.key_of(v.url, v.video)))
    for text in (v.title, v.search):
        if text:
            gone[v.day].add(text_sig(text))


def _scan_visits(con: sqlite3.Connection, rule, llm: dict, *, gone, text_sig, hosts) -> _Doomed:
    """Judge every stored visit by `_goes`. `gone[day]` gets each removed text's `text_sig`;
    `hosts` (when not None) the host of each dropped visit whose whole site the rule drops."""
    doomed = _Doomed()
    for v in map(
        _Visit._make,
        con.execute(
            "SELECT rowid, day, url, title, host, site, category, "
            "search, channel, excerpt, video FROM visits"
        ),
    ):
        goes, kept = _goes(
            rule,
            llm,
            url=v.url,
            title=v.title,
            host=v.host,
            site=v.site,
            cat=v.category,
            search=v.search,
            channel=v.channel,
        )
        if kept is not None and kept.private and v.excerpt:
            doomed.blank.append(v.rowid)
        if goes:
            _doom(doomed, v, rule, llm, gone=gone, text_sig=text_sig, hosts=hosts)
    return doomed


def _memo_row_goes(kept: str, rule, llm: dict) -> bool:
    """Whether a privacy-memo row (the JSON of the record it judged) goes; one that cannot be
    read goes too."""
    try:
        d = json.loads(kept)
        url, host = d["url"], d["host"]
        return _goes(
            rule,
            llm,
            url=url,
            title=d["title"],
            host=host,
            site=sites.site_of(host, urlsplit(url).path),
            cat=d.get("category"),
            search=d.get("search"),
            channel=d.get("channel") or "",
        )[0]
    except ValueError, KeyError, TypeError:  # unreadable: it goes too
        return True


def forget_rows(vault: Vault, rule, gone: dict, text_sig, hosts: set | None = None) -> Counter:
    """Delete the visits a forget rule matches (forget.purge): a host it names or the
    settings' lists drop, a title, search term or site in one of its categories. The days they
    sat on are made again on the next import; `gone[day]` gets each removed text's
    `text_sig`, so the day pages lose those lines now. A row the settings now keep private
    loses its excerpt. `hosts` gets the host of each dropped visit whose whole site the
    rule drops (not one title on a site that stays), for the tombstone."""
    c: Counter = Counter()
    if not exists(vault):
        return c
    from keepfold.browse import items

    llm = rule.llm or {}
    with closing(database.connect(vault)) as con:
        doomed = _scan_visits(con, rule, llm, gone=gone, text_sig=text_sig, hosts=hosts)
        memo = [
            (h,)
            for h, kept in con.execute("SELECT h, kept FROM judged")
            if _memo_row_goes(kept, rule, llm)
        ]
        with con:
            con.executemany("DELETE FROM visits WHERE rowid = ?", [(r,) for r in doomed.drop])
            con.executemany(
                "UPDATE visits SET excerpt = '' WHERE rowid = ?", [(r,) for r in doomed.blank]
            )
            con.executemany("DELETE FROM judged WHERE h = ?", memo)
            c["store_items"] = items.drop(con, doomed.pairs)  # their items' titles go now too
            mark(con, doomed.days)
            sites_gone = [
                (s, h)
                for s, h, cat in con.execute("SELECT site, hidden, category FROM site_pages")
                if rule.site(s, cat or "", llm)
            ]
            con.executemany("DELETE FROM site_pages WHERE site = ? AND hidden = ?", sites_gone)
            c["store_sites"] = len(sites_gone)
        if doomed.drop or doomed.blank or memo or sites_gone:  # the old page images leave the WAL
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c["store_visits"] = len(doomed.drop)
        c["store_excerpts"] = len(doomed.blank)
        c["store_memo"] = len(memo)
    return +c


def _goes(
    rule, llm: dict, *, url: str, title: str, host: str, site: str, cat, search, channel: str
) -> tuple[bool, Kept | None]:
    """`forget_rows`' test of one stored record: (it goes, the record as the rule's settings
    keep it when it stays)."""
    if (
        rule.host(host)
        or rule.site(site, cat or "", llm)
        or rule.text(host, title, search or "", channel, path=urlsplit(url).path)
    ):
        return True, None
    if rule.settings is None:
        return False, None
    k = privacy.filter_record(url, title, settings=rule.settings, channel=channel)  # as
    return k is None, k  # Rule.record judges an inbox line
