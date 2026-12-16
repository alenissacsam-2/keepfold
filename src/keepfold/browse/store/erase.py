"""What a forget rule takes out of the store: `forget_rows` deletes the matching visits, site
rows and privacy-memo rows, `forget_zips` the matching pages in the browse-pages backups.
`keepfold.browse.forget.purge` calls both."""

from __future__ import annotations

import json
import os
import re
import zipfile
from collections import Counter
from contextlib import closing
from urllib.parse import urlsplit

from keepfold.browse import privacy, sites
from keepfold.browse.privacy import Kept
from keepfold.vault import Vault

from . import database
from .database import BACKUPS, exists
from .marks import mark

__all__ = ["_goes", "forget_rows", "forget_zips"]


def forget_zips(vault: Vault, rule) -> Counter:
    """Take the site pages a forget rule matches out of the browse-pages zips too: a page of a
    site the rule names, or holding a title or search it matches, goes whole."""
    c: Counter = Counter()
    llm = rule.llm or {}
    for zp in sorted((vault.root / BACKUPS).glob("browse-pages-*.zip")):
        try:
            with zipfile.ZipFile(zp) as z:
                entries = [(i, z.read(i)) for i in z.infolist()]
        except OSError, zipfile.BadZipFile:
            continue
        keep = []
        for info, data in entries:
            text = data.decode("utf-8", "replace")
            m = re.search(r'^host: "?([^"\n]+)"?$', text, re.MULTILINE)
            cat = re.search(r'^category: "?([^"\n]+)"?$', text, re.MULTILINE)
            goes = bool(m) and rule.site(m.group(1), cat.group(1) if cat else "", llm)
            if m and not goes:
                host = sites.host_of(m.group(1))
                goes = any(
                    rule.text(host, ln[2:].rsplit(" · ", 1)[0])
                    for ln in text.splitlines()
                    if ln.startswith("- ")
                )
            if goes:
                c["zip_pages"] += 1
            else:
                keep.append((info, data))
        if len(keep) == len(entries):
            continue
        tmp = zp.with_suffix(".zip.tmp")
        try:
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
                for info, data in keep:
                    z.writestr(info, data)
            os.replace(tmp, zp)
        finally:
            tmp.unlink(missing_ok=True)
    return c


def forget_rows(vault: Vault, rule, gone: dict, text_sig, hosts: set | None = None) -> Counter:
    """Delete the visits a forget rule matches (forget.purge): a host it names or the
    settings' lists drop, a title, search term or site in one of its categories. The days they
    sat on are made again on the next import; `gone[day]` gets each removed text's
    `text_sig`, so the day pages lose those lines now. A row the settings now keep private
    loses its excerpt. `hosts` (R17) gets the host of each dropped visit whose whole site the
    rule drops (not one title on a site that stays), for the tombstone."""
    c: Counter = Counter()
    if not exists(vault):
        return c
    from keepfold.browse import items

    llm = rule.llm or {}
    with closing(database.connect(vault)) as con:
        drop, blank, days_, pairs = [], [], set(), set()
        for rid, day, url, title, host, site, cat, search, channel, excerpt, video in con.execute(
            "SELECT rowid, day, url, title, host, site, category, "
            "search, channel, excerpt, video FROM visits"
        ):
            goes, k = _goes(rule, llm, url, title, host, site, cat, search, channel)
            if k is not None and k.private and excerpt:
                blank.append(rid)
            if goes:
                drop.append(rid)
                if hosts is not None and (rule.host(host) or rule.site(site, cat or "", llm)):
                    hosts.add(host)
                days_.add(day)
                pairs.add((day, items.key_of(url, video)))
                for t in (title, search):
                    if t:
                        gone[day].add(text_sig(t))
        memo = []
        for h, kept in con.execute("SELECT h, kept FROM judged"):
            try:
                d = json.loads(kept)
                url, host = d["url"], d["host"]
                goes = _goes(
                    rule,
                    llm,
                    url,
                    d["title"],
                    host,
                    sites.site_of(host, urlsplit(url).path),
                    d.get("category"),
                    d.get("search"),
                    d.get("channel") or "",
                )[0]
            except ValueError, KeyError, TypeError:  # unreadable: it goes too
                goes = True
            if goes:
                memo.append((h,))
        with con:
            con.executemany("DELETE FROM visits WHERE rowid = ?", [(r,) for r in drop])
            con.executemany("UPDATE visits SET excerpt = '' WHERE rowid = ?", [(r,) for r in blank])
            con.executemany("DELETE FROM judged WHERE h = ?", memo)
            c["store_items"] = items.drop(con, pairs)  # their items' titles go now too
            mark(con, days_)
            sites_gone = [
                (s, h)
                for s, h, cat in con.execute("SELECT site, hidden, category FROM site_pages")
                if rule.site(s, cat or "", llm)
            ]
            con.executemany("DELETE FROM site_pages WHERE site = ? AND hidden = ?", sites_gone)
            c["store_sites"] = len(sites_gone)
        if drop or blank or memo or sites_gone:  # the old page images leave the WAL too
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c["store_visits"] = len(drop)
        c["store_excerpts"] = len(blank)
        c["store_memo"] = len(memo)
    return +c


def _goes(
    rule, llm: dict, url: str, title: str, host: str, site: str, cat, search, channel: str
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
