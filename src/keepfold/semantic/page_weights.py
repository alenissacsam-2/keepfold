"""How much a page counts in a ranking: stale, recent, current and chat pages.

`_factors` returns the multipliers other than 1 for a page, `_weight` their product, `_plain`
the cheap check for a page with none. Called by `rank` and `explain`. Chat pages weigh less than
notes, so a chat cannot outrank the note it came from."""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime

from keepfold import reconsolidate
from keepfold.events import EventLog, local_day
from keepfold.index import Index
from keepfold.topics import is_hub, page_date, page_source

from . import fusion_table

__all__ = [
    "STALE_WEIGHT",
    "STALE",
    "HUB_WEIGHT",
    "OVERDUE_WEIGHT",
    "FADED_WEIGHT",
    "RECENT_BOOST",
    "RECENT_DAYS",
    "CURRENT_BOOST",
    "CURRENT_DAYS",
    "_CURRENT",
    "is_current",
    "is_chat",
    "_chat_page",
    "_today",
    "Older",
    "older_versions",
    "_import_header",
    "_older_versions",
    "_older_versions_walk",
    "_factors",
    "_plain",
    "_weight",
    "_w_max",
]

# a page whose status says it no longer holds, so an old decision never outranks its successor
STALE_WEIGHT = 0.5
STALE = {
    ("decision", "superseded"),
    ("decision", "retired"),
    ("project", "archived"),
    ("loop", "dropped"),
}
# a topic hub lists pages and says little itself, so it must not outrank the pages it lists
HUB_WEIGHT = 0.6
OVERDUE_WEIGHT = 0.8  # a decision still proposed after its review day: nobody confirmed it
# a decision that said what a line in the user's chat has since been revised away from
# (retrieval-induced fading: reconsolidate.fade_targets)
FADED_WEIGHT = 0.8
RECENT_BOOST, RECENT_DAYS = 0.12, 180  # a dated journal or chat page: up to +12%, fading
# a query asking how things are now: any dated page, up to +30%, fading faster
CURRENT_BOOST, CURRENT_DAYS = 0.3, 90
_CURRENT = re.compile(
    r"\b(?:current|currently|now|still|latest|nowadays|anymore|these days"
    r"|at the moment)\b",
    re.IGNORECASE,
)


def is_current(query: str) -> bool:
    """Whether `query` asks how things stand now (`_factors`' stronger recency)."""
    return bool(_CURRENT.search(query or ""))


def is_chat(n: dict) -> bool:
    """An imported chat page: a resource whose `Timeline:` line names its `Source:` app."""
    return n["kind"] == "resource" and bool(page_source(n["body"]))


def _chat_page(index: Index, id: str, n: dict) -> bool:
    """`is_chat(n)`; remembered per page until a page changes (a lazy index keeps it in the store,
    its bodies being store reads; another keeps it per index generation), so ranking a few
    thousand resource candidates reads each body once, not per query."""
    if n["kind"] != "resource":
        return is_chat(n)
    seen = index._store._memo("is_chat", dict) if index.lazy_bodies else index.memo("is_chat", dict)
    if id not in seen:
        seen[id] = is_chat(n)
    return seen[id]


def _today() -> str:
    """The local day recency counts from (tests patch it)."""
    return local_day(datetime.now(UTC))


class Older(frozenset):
    """The pages `_factors` weighs for being replaced by a newer one: `versions`, older versions
    of an imported page (STALE_WEIGHT), and `faded`, decisions a revise in the user's chat faded
    (FADED_WEIGHT). It is the union of both, so `page in older` still means "weighed down"."""

    versions: frozenset[str]
    faded: frozenset[str]

    def __new__(cls, versions: frozenset[str], faded: frozenset[str] = frozenset()):
        self = super().__new__(cls, versions | faded)
        self.versions, self.faded = versions, faded
        return self


def older_versions(index: Index) -> Older:
    """The pages that score lower for a newer page replacing them. Older versions of an imported
    page: pages a newer import of the same file replaced: the same `Source:` label, `From:` origin
    and title on the header line (sources.HEADER) and an older Date (`x-2` is newer than `x` on the
    same day). A read-time fold, kept while no page changes (`Index.memo`) and, across changes,
    per page (`Index.folded` parses a page that was added or changed, not every resource body).
    Faded decisions: a read of the log's change events (`reconsolidate.faded`). Nothing is
    stored."""
    versions = index.memo("older_versions", lambda: _older_versions(index))
    faded = reconsolidate.faded(EventLog(index.vault).view())
    last = vars(index).get("_older")  # the same object while neither part changed
    if last is None or last.versions is not versions or last.faded is not faded:
        last = vars(index)["_older"] = Older(versions, faded)
    return last


def _import_header(title: str, body: str):
    """((source label, origin, title), date) of a resource whose header line names its origin."""
    from keepfold.sources import HEADER  # lazy: sources pulls in the import machinery

    if (m := HEADER.search(body[:2000])) and m.group(3):
        return (m.group(1), m.group(3), title), m.group(2)
    return None


def _older_versions(index: Index) -> frozenset[str]:
    groups: dict[tuple, list] = {}
    for id, (key, day) in index.folded("older_versions", "resource", _import_header).items():
        groups.setdefault(key, []).append((day, len(id), id))
    return frozenset(i for g in groups.values() for *_, i in sorted(g)[:-1])


def _older_versions_walk(index: Index) -> frozenset[str]:
    """`_older_versions` by the plain walk over every resource body: what the tests compare to."""
    groups: dict[tuple, list] = {}
    for id, n in index.iter_notes(("resource",)):
        if (h := _import_header(n["title"], n["body"])) is not None:
            groups.setdefault(h[0], []).append((h[1], len(id), id))
    return frozenset(i for g in groups.values() for *_, i in sorted(g)[:-1])


def _factors(
    index: Index,
    id: str,
    chats: bool,
    quiet: dict[str, float] | None,
    current: bool = False,
    older: frozenset[str] = frozenset(),
) -> dict:
    """A page's score factors other than 1 after the floors: `quiet`, its harvest.quiet weight
    (0 hides a folded copy even with `chats`), else `chat`, `fusion().chat` for a chat page (`chats`
    lifts both but 0); `status`, STALE_WEIGHT for a STALE status; `older_version`, STALE_WEIGHT
    for a page in `older` (`older_versions`); `faded`, FADED_WEIGHT for a decision a revise in the
    user's chat faded (`older.faded`); `hub`, HUB_WEIGHT for a topic hub; `overdue`,
    OVERDUE_WEIGHT for a proposed decision whose `review_on` is past; `recency`, up to
    1 + RECENT_BOOST for a journal or chat page dated in the last months, or with `current`
    (`is_current` query) up to 1 + CURRENT_BOOST for any dated page."""
    q = (quiet or {}).get(id)
    if q == 0:
        return {"quiet": 0.0}
    n = index._notes[id]
    chat = _chat_page(index, id, n)
    f = {}
    if q is not None:
        if not chats:
            f["quiet"] = q
    elif chat and not chats:
        f["chat"] = fusion_table.fusion().chat
    if (n["kind"], str(n["fields"].get("status"))) in STALE:  # str: a YAML list is unhashable
        f["status"] = STALE_WEIGHT
    f.update(_replaced(id, older))
    if is_hub(n):
        f["hub"] = HUB_WEIGHT
    if _overdue(n):
        f["overdue"] = OVERDUE_WEIGHT
    if (
        (current or chat or n["kind"] == "journal")
        and (d := page_date(id, n["fields"], n["body"]))
        and (recency := _recency(d, current)) is not None
    ):
        f["recency"] = recency
    return f


def _replaced(id: str, older: frozenset[str]) -> dict:
    """The `older_version` and `faded` factors of a page `older_versions` names: a plain frozenset
    holds older versions only."""
    f = {}
    if id in getattr(older, "versions", older):
        f["older_version"] = STALE_WEIGHT
    if id in getattr(older, "faded", ()):
        f["faded"] = FADED_WEIGHT
    return f


def _proposed(n: dict) -> bool:
    return n["kind"] == "decision" and n["fields"].get("status") == "proposed"


def _overdue(n: dict) -> bool:
    """A proposed decision whose `review_on` day has passed."""
    day = str(n["fields"].get("review_on") or "")[:10]
    return _proposed(n) and bool(day) and day < _today()


def _recency(day: str, current: bool) -> float | None:
    """The recency factor of a page dated `day`: up to 1 + RECENT_BOOST, fading over RECENT_DAYS
    (a `current` query: 1 + CURRENT_BOOST over CURRENT_DAYS). None for a malformed day."""
    boost, days = (CURRENT_BOOST, CURRENT_DAYS) if current else (RECENT_BOOST, RECENT_DAYS)
    try:
        age = max(0, (date.fromisoformat(_today()) - date.fromisoformat(day)).days)
        return 1 + boost * math.exp(-age / days)
    except ValueError:  # a malformed day (2026-13-45) gets no boost
        return None


def _plain(index: Index, id: str, seen: dict[str, bool]) -> bool:
    """A page `_factors` gives nothing on its own: no chat, no STALE status, not a journal (its
    recency), hub or proposed decision (its overdue test reads today's date, so it is never
    kept). Kept in `seen` (`Index.memo`: one entry per page until a page changes), so a broad
    query that weighs thousands of keyword hits reads each page once."""
    if (p := seen.get(id)) is None:
        n = index._notes[id]
        p = seen[id] = (
            n["kind"] != "journal"
            and not _chat_page(index, id, n)
            and (n["kind"], str(n["fields"].get("status"))) not in STALE
            and not is_hub(n)
            and not _proposed(n)
        )
    return p


def _weight(
    index: Index,
    id: str,
    chats: bool,
    quiet: dict[str, float] | None,
    current: bool = False,
    older: frozenset[str] = frozenset(),
) -> float:
    """The product of the page's `_factors`; 0 drops it."""
    return math.prod(_factors(index, id, chats, quiet, current, older).values(), start=1.0)


def _w_max(quiet: dict[str, float] | None, current: bool) -> float:
    """The largest product `_factors` can give: the best of a quiet weight and the chat weight
    (only one applies), x the two STALE_WEIGHTs, x the recency boost; STALE_WEIGHT can only
    lower a page, so under 1 it counts as 1."""
    stale = max(1.0, STALE_WEIGHT) ** 2
    return (
        max(1.0, fusion_table.fusion().chat, *(quiet or {}).values())
        * stale
        * (1 + (CURRENT_BOOST if current else RECENT_BOOST))
    )
