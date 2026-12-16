"""The site pages once they live in the store: `put_pages` saves one row per site and side
(what `sites.pages` worked out, plus what the CSVs and profiles read); `site_rows` is the read
API the brain and Chat use. A visible reader gets the visible side only; a hidden site never
reaches it."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from contextlib import closing

from keepfold.browse import sites
from keepfold.vault import Vault

from . import database
from .database import exists, version

__all__ = ["_SITES_CACHE", "pages_for_lists", "put_pages", "site_rows", "unprofiled"]


def _page_ids(
    con: sqlite3.Connection, allp: dict, only: set[str] | None
) -> dict[str, tuple[str, bool]]:
    """{page id: (site, hidden)} of the pages `related` may name: those of `allp`, and with
    `only` the rows that stay."""
    ids = (
        {}
        if only is None
        else {  # page id -> (site, hidden) of the rows that stay
            sites.page_id(s, bool(h)): (s, bool(h))
            for s, h in con.execute("SELECT site, hidden FROM site_pages")
            if s not in only
        }
    )
    ids.update({p.id: (p.site, p.hidden) for p in allp.values()})
    return ids


def _may_list(p, pid: str, ids: dict[str, tuple[str, bool]]) -> bool:
    """Whether page `p` may list page `pid`: it exists, and a visible page never lists a hidden
    one."""
    return pid in ids and (p.hidden or not ids[pid][1])


def _related_sites(p, entry: dict | None, ids: dict[str, tuple[str, bool]]) -> list[str]:
    """The sites listed as related to page `p`: the model's first, then those visited in the
    same sessions; a visible page never lists a hidden site."""
    rel: list[str] = []
    for s in (entry or {}).get("related") or []:
        for pid in (sites.page_id(s, False), sites.page_id(s, True)):
            if _may_list(p, pid, ids) and ids[pid][0] not in rel:
                rel.append(ids[pid][0])
    for pid, _ in sorted(p.co.items(), key=lambda x: (-x[1], x[0])):
        if _may_list(p, pid, ids) and ids[pid][0] != p.site and ids[pid][0] not in rel:
            rel.append(ids[pid][0])
    return rel


def _profile_columns(p) -> dict:
    """What the CSVs and profiles read of a page (the `prof` column)."""
    prof = {"hours": p.hours, "weekdays": p.weekdays, "months": p.months, "msecs": p.month_secs}
    if p.hidden:  # only the private profile lists searches, by category
        terms: Counter = Counter()
        for cat, t, n in p.searches:
            terms[(cat, t)] += n
        prof["searches"] = sorted([c, t, n] for (c, t), n in terms.items())
    return prof


def _page_row(p, entry: dict | None, ids: dict[str, tuple[str, bool]]) -> tuple:
    """The `site_pages` row of page `p`."""
    rel = _related_sites(p, entry, ids)
    hubs = Counter(p.hubs)
    for hub in (entry or {}).get("topics") or []:
        hubs.setdefault(hub, 0)
    pages = sorted(p.pages.values(), key=lambda x: (-x[1], -x[2], x[0]))
    return (
        p.site,
        int(p.hidden),
        p.category,
        p.visits,
        p.secs,
        p.first,
        p.last,
        json.dumps(sorted({d for d, _ in p.src})),
        json.dumps([t for t, *_ in pages if t][: sites.TOP_PAGES]),
        json.dumps(sorted(p.here.items(), key=lambda x: (-x[1], x[0]))),
        json.dumps(sorted(p.led.items(), key=lambda x: (-x[1], x[0]))),
        json.dumps(sorted(hubs.items(), key=lambda x: (-x[1], x[0]))),
        json.dumps(rel[: sites.TOP_RELATED]),
        sites._valid_desc(entry, p) or "",
        json.dumps(_profile_columns(p)),
    )


def put_pages(con: sqlite3.Connection, allp: dict, llm: dict, only: set[str] | None = None) -> None:
    """Replace the site page rows with `allp` (sites.pages: {(site, hidden): Page}): all of
    them, or with `only` the rows of those sites (a live read: the sites its days hold). A row
    also keeps what the CSVs and profiles read of its page (`prof`, `pages_for_lists`)."""
    ids = _page_ids(con, allp, only)
    rows = []
    for p in allp.values():
        entry = (llm.get(p.site) or {}).get("h" if p.hidden else "v")
        rows.append(_page_row(p, entry, ids))
    with con:
        if only is None:
            con.execute("DELETE FROM site_pages")
        else:
            con.executemany("DELETE FROM site_pages WHERE site = ?", [(s,) for s in only])
        con.executemany(f"INSERT INTO site_pages VALUES ({', '.join('?' * 15)})", rows)


def unprofiled(con: sqlite3.Connection) -> bool:
    """A site page row saved before rows kept `prof`: the next write makes every row again."""
    return con.execute("SELECT 1 FROM site_pages WHERE prof IS NULL LIMIT 1").fetchone() is not None


def pages_for_lists(con: sqlite3.Connection) -> list:
    """Every site page row as a sites.Page holding what the CSVs and profiles read (no page
    map, titles or co-visits), so they are made without the per-day counts."""
    out = []
    for site, hidden, cat, visits, secs, first, last, hubs, prof in con.execute(
        "SELECT site, hidden, category, visits, secs, first, last, hubs, prof FROM site_pages"
    ):
        pr = json.loads(prof or "{}")
        out.append(
            sites.Page(
                site,
                bool(hidden),
                cat,
                visits,
                secs,
                first,
                last,
                hubs=Counter({h: n for h, n in json.loads(hubs or "[]") if n > 0}),
                hours=Counter({int(k): n for k, n in pr.get("hours", {}).items()}),
                weekdays=Counter({int(k): n for k, n in pr.get("weekdays", {}).items()}),
                months=Counter(pr.get("months", {})),
                month_secs=Counter(pr.get("msecs", {})),
                searches=[tuple(x) for x in pr.get("searches", [])],
            )
        )
    return out


_SITES_CACHE: dict = {}


def _new_record(row: tuple) -> dict:
    """The read API's record of a site, from its first stored side."""
    site, hidden, cat, visits, secs, first, last, days, titles, searches, led, hubs, rel, desc = row
    return {
        "site": site,
        "category": cat,
        "hidden": bool(hidden),
        "audience": "local" if hidden else "cloud",
        "visits": visits,
        "secs": secs,
        "first": first,
        "last": last,
        "days": days,
        "titles": titles,
        "searches": searches,
        "led": led,
        "hubs": hubs,
        "related": rel,
        "description": desc or "",
    }


def _merge_record(r: dict, row: tuple) -> None:
    """Add the other side of a site to its record (`include_private`): one record, hidden when
    any part is."""
    _, hidden, cat, visits, secs, first, last, days, titles, searches, led, hubs, rel, desc = row
    r["hidden"] = r["hidden"] or bool(hidden)
    r["audience"] = "local" if r["hidden"] else "cloud"
    if hidden:
        r["category"] = cat
    r["visits"] += visits
    r["secs"] += secs
    r["first"] = min(r["first"] or first, first)
    r["last"] = max(r["last"], last)
    r["days"] = sorted(set(r["days"]) | set(days))
    r["titles"] = list(dict.fromkeys(r["titles"] + titles))
    for name, extra in (("searches", searches), ("led", led), ("hubs", hubs)):
        c = Counter(dict(map(tuple, r[name])))
        c.update(dict(map(tuple, extra)))
        r[name] = [list(x) for x in sorted(c.items(), key=lambda x: (-x[1], x[0]))]
    r["related"] = list(dict.fromkeys(r["related"] + rel))
    r["description"] = r["description"] or desc or ""


def _stored_sides(vault: Vault, include_private: bool) -> list:
    """The stored site page rows (the visible side only, unless `include_private`), with the
    JSON columns read as one array: one parse a row."""
    with closing(database.connect(vault)) as con:
        return con.execute(
            "SELECT site, hidden, category, visits, secs, first, last, '[' || "
            "days || ',' || titles || ',' || searches || ',' || led || ',' || "
            "hubs || ',' || related || ']', description FROM site_pages"
            + ("" if include_private else " WHERE hidden = 0")
        ).fetchall()


def site_rows(vault: Vault, since: str | None = None, include_private: bool = False) -> list[dict]:
    """The read API for the brain and Chat: one record per site, most visits first.
    `include_private=False` (anything Claude or a cloud model may read): the visible side
    only, with the titles and search terms its page showed (`sites._shown`: a search term only
    with the local model's "ordinary" verdict); a site with no visible side is left out.
    `include_private=True` (the owner's own screens, the local model): both sides as one
    record, `hidden` true when any part is. Each record: site, category, audience ("cloud" or
    "local"), hidden, visits, secs, first and last (epoch seconds), days (visit days, oldest
    first), searches [[term, n]] made on the site, led [[term, n]] searches that led there,
    titles (most visited first), hubs [[hub id, visits]], related (other sites the same
    reader may see), description. `since` (YYYY-MM-DD): sites visited on or after that day.
    Built from the site pages `sites.write` saves (after `migrate`); [] before."""
    if not exists(vault):
        return []
    key = (str(vault.root), version(vault), since)
    # one entry per side, swapped whole: the app reads both while unlocked, from two threads
    if (hit := _SITES_CACHE.get(include_private)) is not None and hit[0] == key:
        return hit[1]
    by: dict[str, dict] = {}
    for site, hidden, cat, visits, secs, first, last, lists, desc in _stored_sides(
        vault, include_private
    ):
        days, titles, searches, led, hubs, rel = json.loads(lists)
        if since and (not days or days[-1] < since):
            continue
        row = (
            site,
            hidden,
            cat,
            visits,
            secs,
            first,
            last,
            days,
            titles,
            searches,
            led,
            hubs,
            rel,
            desc,
        )
        if site in by:
            _merge_record(by[site], row)
        else:
            by[site] = _new_record(row)
    out = sorted(by.values(), key=lambda r: (-r["visits"], r["site"]))
    for r in out:
        r["related"] = [s for s in r["related"] if s != r["site"]][: sites.TOP_RELATED]
    _SITES_CACHE[include_private] = (key, out)
    return out
