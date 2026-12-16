"""The Mind Mirror: what the person changed their mind about, as chains of versions.

`changes` folds pages and events into chains, each oldest version first: a me/ line and the
lines that replaced it, or a decision and the decisions that superseded it. Nothing is stored;
a page that is private or hidden never shows. Called by `dashboard.data` for the blob's
`you.changes`.
"""

from __future__ import annotations

from datetime import datetime
from typing import NamedTuple

from keepfold import chat_pages, claims, topics
from keepfold.dashboard.rows import _title
from keepfold.events import local_day
from keepfold.render import plain
from keepfold.vault import is_private


class _Lines(NamedTuple):
    """What the line chains read: the claim rows, where each past line points, the first day an
    event wrote each (page, claim id), and the claim ids of private or hidden lines."""

    rows: dict
    link: dict
    wrote: dict
    first: dict
    closed: set


def _claim_rows(notes: dict, shut: set) -> tuple[dict, set]:
    """({(page, claim id): row} of the live and past claims of every shown me/ page, the claim
    ids of the private or hidden ones)."""
    rows, closed = {}, set()
    for n in notes["me"]:
        got = claims.parse(n.id, n.body)
        if n.id in shut or is_private(n):
            closed |= {r["id"] for r in got}
            continue
        rows |= {(n.id, r["id"]): r for r in got if r["status"] in ("live", "past")}
    return rows, closed


def _chain(start, nxt: dict) -> list:
    """`start` and what it points to in `nxt`, in turn; a loop in the pointers ends the chain."""
    out, seen = [], set()
    while start is not None and start not in seen:
        seen.add(start)
        out.append(start)
        start = nxt.get(start)
    return out


def _file_day(n) -> str:
    """The Keepfold day a page's file was last saved: the only day an undated decision has."""
    return local_day(datetime.fromtimestamp(n.path.stat().st_mtime).astimezone())


def _claim_ids(change: dict) -> list:
    """The claim id or ids a change event names (one, or a list)."""
    claim = change.get("claim")
    return claim if isinstance(claim, list) else [claim]


def _first_writes(events: list) -> tuple[dict, dict]:
    """({(page, claim id): the first day a change event wrote it}, {page: its earliest day
    seen}); an event that was voided, or has no day, counts for nothing."""
    voided = {e.get("ref") for e in events if e.get("kind") == "void"}
    wrote, first = {}, {}
    for e in events:
        payload = e.get("payload") if e.get("kind") == "change" else None
        change = payload.get("change") if isinstance(payload, dict) else None
        day = str(e.get("day") or "")
        if not isinstance(change, dict) or e.get("id") in voided or not day:
            continue
        page = str(change.get("id"))
        first[page] = min(first.get(page, day), day)
        for claim_id in _claim_ids(change):
            if isinstance(claim_id, str):
                wrote[(page, claim_id)] = min(wrote.get((page, claim_id), day), day)
    return wrote, first


def _link_target(key: tuple, to, rows: dict, by_id: dict) -> tuple | None:
    """The key of the line a past line points to (`to` is its id): on its own page first, else
    on another; None when it points to nothing found."""
    target = (key[0], to) if (key[0], to) in rows else by_id.get(to)
    return target if to and target else None


def _past_links(rows: dict, first: dict) -> tuple[dict, dict]:
    """(link, next): for each past line, (the day it ended, the line it points to), and the key
    of the line it points to (on its own page first, else on another). A day a line says it
    started, or ended, also lowers its page's earliest day in `first`."""
    by_id = {}
    for key in rows:
        by_id.setdefault(key[1], key)
    link, nxt = {}, {}
    for key, row in rows.items():
        if row["status"] == "past":
            link[key] = until, to = claims.past_link(row["text"])
            if target := _link_target(key, to, rows, by_id):
                nxt[key] = target
        for day in (claims.since(row["text"]), link.get(key, (None,))[0]):
            if day:
                first[key[0]] = min(first.get(key[0], day), day)
    return link, nxt


def _line_status(row: dict, is_last: bool, points_to_closed: bool) -> str:
    """live; past when a later line replaced it (or went on to a private one); else retired."""
    if row["status"] == "live":
        return "live"
    return "past" if not is_last or points_to_closed else "retired"


def _line_versions(keys: list, lines: _Lines, today: str) -> list[dict]:
    """The versions of one line chain, oldest first. A line starts on its `(since ...)` day, else
    the day of the first change event that wrote its id, else when the one before it ended, else
    at its page's earliest known day (`open_start` says it was none of the first three)."""
    versions, previous_end = [], None
    for n, key in enumerate(keys):
        row, (until, to) = lines.rows[key], lines.link.get(key, (None, None))
        start = claims.since(row["text"]) or lines.wrote.get(key) or previous_end
        status = _line_status(row, n == len(keys) - 1, to in lines.closed)
        begins = start or lines.first.get(key[0]) or until or today
        ends = None if status == "live" else max(until or begins, begins)
        versions.append(
            {
                "id": key[1],
                "page": key[0],
                "text": plain(claims.bare(row["text"]), 300),
                "from": begins,
                "open_start": start is None,
                "status": status,
                "until": ends,
            }
        )
        previous_end = ends
    return versions


def _newest_first(change: dict) -> tuple:
    """Sort key of a chain: the last day any of its versions moved, then its page and first id."""
    last_day = max(v["until"] or v["from"] for v in change["versions"])
    return (last_day, change["page"], change["versions"][0]["id"])


def changes(notes: dict, events: list, shut: set, today: str) -> list[dict]:
    """The Mind Mirror: each chain of versions, newest change first: {kind: line|decision,
    page, versions: [{id, page, text, from, until, open_start, status}]}, oldest version first.
    A line chain is a me/ claim and every line its `## Past` line points to (`→ ^id`, on its own
    page first, else on another); a decision chain is a decision and the ones that replaced it
    (chat_pages.replaced_by). Only chains with a past or retired version. A line starts on its
    `(since …)` day, else the day of the first change event that wrote its id, else when the
    one before it ended, else at its page's earliest known day (`open_start`). A pure fold over
    pages and events; pages in `shut` and private pages never show, and a line that went on to
    one ends as past, never retired."""
    wrote, first = _first_writes(events)
    rows, closed = _claim_rows(notes, shut)
    link, nxt = _past_links(rows, first)
    lines = _Lines(rows, link, wrote, first, closed)
    out = []
    for head in rows.keys() - set(nxt.values()):
        keys = _chain(head, nxt)
        if len(keys) == 1 and rows[head]["status"] == "live":
            continue
        out.append(
            {"kind": "line", "page": keys[-1][0], "versions": _line_versions(keys, lines, today)}
        )
    out += _decision_changes(notes, shut)
    out.sort(key=_newest_first, reverse=True)
    return out


def _decision_status(is_last: bool, is_gone: bool) -> str:
    """past when a later decision replaced it; the last one is retired if it holds no more."""
    if not is_last:
        return "past"
    return "retired" if is_gone else "live"


def _decision_versions(ids: list, decs: dict, dates: dict, gone: set) -> list[dict]:
    """The versions of one decision chain, oldest first: each starts on its own day (never
    before the one it replaced), and ends where the next starts; a last one that holds no more
    is retired, on its file's day."""
    versions = []
    for n, page_id in enumerate(ids):
        known = dates[page_id] or None
        previous_start = versions[-1]["from"] if versions else ""
        start = max(known or _file_day(decs[page_id]), previous_start)
        versions.append(
            {
                "id": page_id,
                "page": page_id,
                "text": _title(decs[page_id]),
                "from": start,
                "open_start": known is None,
                "until": None,
                "status": _decision_status(n == len(ids) - 1, page_id in gone),
            }
        )
    for version, later in zip(versions, versions[1:], strict=False):
        version["until"] = later["from"]
    if versions[-1]["status"] == "retired":
        versions[-1]["until"] = max(_file_day(decs[ids[-1]]), versions[-1]["from"])
    return versions


def _decision_changes(notes: dict, shut: set) -> list[dict]:
    """`changes`' decision chains: a superseded or retired decision and the later shown one
    that replaced it, in turn; a last one that holds no more is retired, on its file's day."""
    decs = {n.id: n for n in notes["decision"] if n.id not in shut and not is_private(n)}
    dates = {i: topics.page_date(i, n.fields, n.body) for i, n in decs.items()}
    bodies = sorted((dates[i], i, n.body) for i, n in decs.items())
    gone = {i for i, n in decs.items() if str(n.fields.get("status")) in ("superseded", "retired")}
    nxt = {i: by for i in gone if (by := chat_pages.replaced_by(i, dates[i], decs[i].body, bodies))}
    out = []
    for head in gone - set(nxt.values()):
        ids = _chain(head, nxt)
        out.append(
            {
                "kind": "decision",
                "page": ids[-1],
                "versions": _decision_versions(ids, decs, dates, gone),
            }
        )
    return out
