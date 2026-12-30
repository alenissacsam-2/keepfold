"""Page rows and brain lobes of the dashboard blob.

`_pages` turns every shown note into a row (title, summary, tags, props, capped body, links,
dates) and files it under a brain lobe (`_lobes`). Note text is untrusted: `plain` strips links,
images and tags before text reaches a row. With a `memo` from the app's home, a note object seen
before keeps its row, so a rebuild only reads what changed. Used by `dashboard.data`.
"""

from __future__ import annotations

import operator
import os
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

from keepfold import topics
from keepfold.catalog import Catalog
from keepfold.events import local_day
from keepfold.index import _edge_targets, link_targets
from keepfold.render import plain
from keepfold.titles import display_title
from keepfold.vault import TOOL_PROPS, Vault, is_private

BODY_MAX = 20 * 1024
TRUNCATED = "\n\n*… truncated here; open the note in Obsidian for the rest.*\n"
SHOWN_PROPS = 30  # list items and characters below are capped too, to keep the blob small

# an import's header (doctor._IMPORT_HEAD): `Source: <label> · Date:`, maybe on a Timeline line
_IMPORTED = re.compile(r"^(?:Timeline: [^\n]*?)?Source: ([^·\n]+?) · Date: ", re.MULTILINE)

UNFILED = "unfiled"
GROUP_TITLES = {
    "journal": "Journal",
    "you": "About you",
    "sessions": "Study sessions",
    "placements": "Tests and applications",
    "tracks": "Study paths",
    "projects": "Projects, decisions and loops",
    "people": "People",
    "media": "YouTube and NotebookLM",
    "chats": "Unsorted chats",
    "browsing": "Browsing",
}
GROUPS = {
    "journal": "journal",
    "me": "you",
    "session": "sessions",  # page kind -> group lobe
    "browse": "browsing",  # private browse pages are never read
    "rollup": "journal",  # generated week, month and year pages: time, like the journal
    **dict.fromkeys(("assessment", "application"), "placements"),
    "track": "tracks",
}
NO_HUB = {"project": "projects", "decision": "projects", "loop": "projects", "person": "people"}
MEDIA = {"youtube", "notebooklm"}
CHATS = topics.CHATS  # page_source, lowercased: the sources the night filing pass sorts as chats

_SESSION_ID = re.compile(r"(\d{4}-\d{2}-\d{2})-([\w-]+)-\w{8}")
_STARTED = re.compile(r"^- Started: \d{4}-\d{2}-\d{2} (\d{1,2}:\d{2})\s*$", re.MULTILINE)
# a receipt session's kind (the middle of `<day>-<kind>-<8>`) -> what its untitled page says
_RECEIPT_KINDS = {
    "ambient": "Chat with an AI app",
    "tidy": "Keepfold tidied lines about you",
    "harvest": "Keepfold saved lines about you from your chats",
}


class _PageEntry(NamedTuple):
    """One note's part of a build: the note object, its row without `links` and `cluster`, every
    link target its text names, its `_facts`, and the finished row (None until linked)."""

    note: object
    base: dict
    raw_links: list[str]
    facts: tuple
    row: dict | None


def _is_ambient(kind: str, nid: str) -> bool:
    """A receipt session.py saved when an AI chat wrote to the vault (`<day>-ambient-<8>`)
    or when Keepfold tidied the about-me lines (`<day>-tidy-<8>`) or saved some from imported
    chats (`<day>-harvest-<8>`)."""
    m = _SESSION_ID.fullmatch(nid)
    return kind == "session" and bool(m) and m[2] in _RECEIPT_KINDS


def _receipt_title(note, session_id: re.Match) -> str:
    """The title of a session receipt, which has none of its own: say what it was and when."""
    started = _STARTED.search(note.body)
    when = started[1] if started else session_id[1]
    kind = session_id[2]
    if kind in _RECEIPT_KINDS:
        return f"{_RECEIPT_KINDS[kind]}, {when}"
    return f"Study session ({kind}), {when}"


def _title(note) -> str:
    """A note's display title: its `title` field, else its id (a me/ page's id as words, a
    session receipt's what it was), cleaned for display (`titles.display_title`)."""
    has_title = bool(note.fields.get("title"))
    if note.kind == "me" and not has_title:  # me/teaching-contract -> words
        return note.id.replace("-", " ").capitalize()
    if note.kind == "session" and not has_title and (m := _SESSION_ID.fullmatch(note.id)):
        return _receipt_title(note, m)
    return display_title(note.fields.get("title") or note.id, note.body, note.id)


def _tag_list(fields: dict) -> list:
    """A note's `tags` field as a list: the list itself, or a comma or space separated string."""
    tags = fields.get("tags")
    return tags if isinstance(tags, list) else str(tags or "").replace(",", " ").split()


def _open_notes(flat: list, hidden: set) -> dict:
    """The notes the reader view and the brain show, by id (an id clash keeps the first kind, as
    wikilinks do)."""
    keep = {}
    for n in flat:
        if n.id not in hidden and not is_private(n):
            keep.setdefault(n.id, n)
    return keep


# ---- brain lobes ------------------------------------------------------------------------


class _Lobes:
    """The rules that file each page under a brain lobe (see `_lobes`)."""

    def __init__(self, idx: dict, catalog: Catalog, hidden: set, pc: dict, facts: dict):
        self.idx, self.catalog, self.hidden, self.pc, self.facts = idx, catalog, hidden, pc, facts
        # tree reads only `_notes`; no search index
        self.tree = topics.tree(SimpleNamespace(_notes=idx))
        # a group's lobe id gets a suffix when a hub already uses the group's name
        self.group_id = {g: g + "-group" if g in self.tree.parent else g for g in GROUP_TITLES}
        self.group_title = {self.group_id[g]: title for g, title in GROUP_TITLES.items()}

    def top(self, hub: str) -> str:
        """The top hub a hub sits under: the topic map's child, else the root of its own path."""
        path = self.tree.path(hub)
        return path[1] if path[0] == topics.ROOT and len(path) > 1 else path[0]

    def domain(self, page_id: str, fields: dict | None = None) -> str | None:
        """`domain:<id>` of a page's catalog domain, or None when it has none or it is hidden."""
        entry = self.catalog.entries.get(page_id)
        domain_id = (entry.domain if entry else "") or str((fields or {}).get("domain") or "")
        shut = {domain_id, page_id} & self.hidden
        return f"domain:{domain_id}" if domain_id in self.catalog.entries and not shut else None

    def _first_concept_domain(self, page_id: str, kind: str, fields: dict) -> str | None:
        """A problem's or mistake's lobe: the domain of its first concept that has one."""
        if kind == "problem":
            concepts = self.pc.get(page_id, [])
        else:
            concepts = _edge_targets(fields.get("concepts") or [])
        return next(filter(None, map(self.domain, concepts)), None)

    def _hub_lobe(self, page_id: str) -> str | None:
        """Any other page: the lobe of its first hub under a top hub, else the group it joins."""
        _title_text, related, group = self.facts[page_id]
        hubs = (h for h in dict.fromkeys(related) if h in self.tree.parent)
        under_top = next((x for x in map(self.top, hubs) if x != topics.ROOT), None)
        return under_top or self.group_id.get(group)

    def assign(self, page_id: str) -> str | None:
        """The lobe a page's kind and links point to; None when no rule files it."""
        page = self.idx[page_id]
        kind, fields = page["kind"], page["fields"]
        if page_id in self.tree.parent:
            return self.top(page_id)
        if kind in ("concept", "area", "domain"):
            return self.domain(page_id, fields)
        if kind in ("problem", "mistake"):
            return self._first_concept_domain(page_id, kind, fields)
        if kind in GROUPS:
            return self.group_id[GROUPS[kind]]
        return self._hub_lobe(page_id)

    def settle(self, page_id: str, aside: frozenset) -> str:
        """The page's lobe, `unfiled` when none applies. A chat the owner set aside leaves the
        Unsorted chats ring."""
        lobe = self.assign(page_id)
        if lobe in (None, topics.ROOT):
            return UNFILED
        if lobe == self.group_id["chats"] and page_id in aside:
            return UNFILED
        return lobe

    def row(self, lobe_id: str, count: int) -> dict:
        """One lobe's entry in the `clusters` list."""
        if lobe_id == UNFILED:
            return {"id": lobe_id, "title": "Unfiled", "kind": UNFILED, "count": count}
        if lobe_id in self.group_title and lobe_id not in self.tree.parent:
            title = self.group_title[lobe_id]
            return {"id": lobe_id, "title": title, "kind": "group", "count": count}
        if lobe_id.startswith("domain:"):
            domain_id = lobe_id[len("domain:") :]
            title = plain(self.catalog.entries[domain_id].title) or domain_id
            return {"id": lobe_id, "title": title, "kind": "domain", "count": count}
        return {"id": lobe_id, "title": self.idx[lobe_id]["title"], "kind": "topic", "count": count}


def _lobes(
    keep: dict,
    catalog: Catalog,
    hidden: set,
    pc: dict,
    *,
    facts: dict | None = None,
    aside: frozenset = frozenset(),
) -> tuple[dict[str, str], list[dict]]:
    """Page id -> its brain lobe id, and the lobes [{id, title, kind, count}], biggest first.
    A lobe is a top hub (no parent, or a child of the topic map; never the map itself) under its
    hub id, a catalog domain as `domain:<id>`, a GROUPS lobe, or `unfiled`. A hub sits in its
    top hub's lobe; a concept, area or domain page in its domain's; a problem or mistake in the
    domain of its first visible concept; journal, me, session, placement and browse pages in
    their group; any other page in the lobe of its first hub under a top hub, else (projects,
    decisions, loops, people, media and chat resources) in a group; the rest are unfiled.
    A group lobe id that a hub already uses gets a `-group` suffix. `facts`: each page's
    `_facts`, when the caller kept them. `aside`: chats a Review card set aside (night.cards),
    unfiled rather than in the Unsorted chats group."""
    facts = facts or {i: _facts(n) for i, n in keep.items()}
    idx = {i: {"kind": n.kind, "title": facts[i][0], "fields": n.fields} for i, n in keep.items()}
    lobes = _Lobes(idx, catalog, hidden, pc, facts)
    lobe = {i: lobes.settle(i, aside) for i in idx}
    count = Counter(lobe.values())
    biggest_first = sorted(count.items(), key=lambda x: (-x[1], x[0]))
    return lobe, [lobes.row(lobe_id, n) for lobe_id, n in biggest_first]


def _ring(pages: list[dict], clusters: list[dict], pending: list[dict]) -> dict:
    """The Unsorted chats ring's count in two parts that add up to it: `waiting` (a pending
    filing card lists the chat) and `no_topic` (the rest). `coding` is apart, not in the ring:
    coding sessions in the Projects group (see `_facts`)."""
    ids = {
        c["id"] for c in clusters if c["kind"] == "group" and c["title"] == GROUP_TITLES["chats"]
    }
    ring = {p["id"] for p in pages if p["cluster"] in ids}
    wait = {i for c in pending for i in c["pages"]} & ring
    return {
        "waiting": len(wait),
        "no_topic": len(ring) - len(wait),
        "coding": sum(
            1
            for p in pages
            if p["cluster"] in ("projects", "projects-group")
            and (p["source"] or "").lower() in topics.CODING
        ),
    }


def _resource_group(note) -> str | None:
    """The group a resource joins when no hub files it. A coding-agent session is project work:
    the Projects group until a Projects hub files it (night.file), never the Unsorted chats
    ring it would sit in for ever."""
    source = topics.page_source(note.body).lower()
    tags = {str(tag).lstrip("#").lower() for tag in _tag_list(note.fields)}
    if source in MEDIA or MEDIA & tags:
        return "media"
    if source in topics.CODING:
        return "projects"
    return "chats" if source in CHATS else None


def _facts(n) -> tuple[str, list[str], str | None]:
    """What `_lobes` reads of one note: its title, its `related` targets and the group it
    joins when it has no hub."""
    group = _resource_group(n) if n.kind == "resource" else NO_HUB.get(n.kind)
    return _title(n), _edge_targets(n.fields.get("related") or []), group


# ---- page rows --------------------------------------------------------------------------


def _prop(value):
    """A front-matter value as the blob shows it: text cut to 300 characters, a list capped."""
    if isinstance(value, list):
        return [str(x)[:300] for x in value[:SHOWN_PROPS]]
    return str(value)[:300]


def _folder_mtimes(folder: str) -> dict[str, float]:
    """name -> mtime of each file in a folder, from one listing; what could not be listed or
    stamped is left out (the caller falls back to `stat`)."""
    names: dict[str, float] = {}
    try:
        with os.scandir(folder) as listing:
            for entry in listing:
                try:
                    names[entry.name] = entry.stat().st_mtime
                except OSError:
                    continue  # the caller stats this one itself
    except OSError:
        pass  # an unreadable folder: every file in it takes its own stat
    return names


def _mtime(path: Path, listed: dict) -> float:
    """`path.stat().st_mtime`, from its folder's listing (`listed` keeps one per folder): Windows
    hands the stamps over with the names, so a folder costs one listing, not a `stat` a page. A
    file the listing lacks, or one it cannot stamp, takes its own `stat`."""
    folder, name = os.path.split(os.fspath(path))
    names = listed.get(folder)
    if names is None:
        names = listed[folder] = _folder_mtimes(folder)
    got = names.get(name)
    return path.stat().st_mtime if got is None else got


def _capped_body(body: str) -> str:
    """A note's text, cut to BODY_MAX bytes with a pointer to the note when it was longer."""
    encoded = body.encode()
    if len(encoded) > BODY_MAX:
        return encoded[:BODY_MAX].decode(errors="ignore") + TRUNCATED
    return body


def _props(fields: dict) -> dict:
    """The front-matter values worth showing: everything but the tool's own and the ones the row
    already has as fields."""
    return {
        str(k): _prop(v)
        for k, v in fields.items()
        if k not in TOOL_PROPS | {"id", "title", "summary", "private"}
    }


def _row(vault: Vault, n, listed: dict) -> tuple[dict, list[str], tuple]:
    """A page's row without `links` and `cluster`, every link target its text names, and its
    `_facts`; `listed`, `_mtime`'s."""
    f = n.fields
    text = " ".join(str(v) for v in f.values()) + n.body
    facts = _facts(n)
    row = {
        "id": n.id,
        "kind": n.kind,
        "title": facts[0],
        "summary": plain(f.get("summary") or "", 300) or None,
        "tags": [str(t).lstrip("#") for t in _tag_list(f) if str(t).strip("#")][:SHOWN_PROPS],
        "props": _props(f),
        "body": _capped_body(n.body),
        "links": None,
        "path": _rel(n.path, vault.root),
        # the 04:00 Keepfold day, so a page saved at 1 a.m. counts as that night's Today
        "updated": local_day(datetime.fromtimestamp(_mtime(n.path, listed)).astimezone()),
        "date": topics.page_date(n.id, f, n.body) or None,
        "source": plain(topics.page_source(n.body)) or None,
        "cluster": None,
    }
    return row, list(dict.fromkeys(link_targets(text))), facts


def _rel(path: Path, root: Path) -> str:
    """path.relative_to(root).as_posix(), by string slicing when `path` starts with `root`
    as spelled (relative_to took a fifth of a page row's time)."""
    s, r = str(path), str(root)
    if s.startswith(r) and s[len(r) : len(r) + 1] == os.sep:
        return s[len(r) + 1 :].replace(os.sep, "/")
    return path.relative_to(root).as_posix()


# ---- the page list ----------------------------------------------------------------------


def _cached_pages(
    memo: dict | None, flat: list, catalog: Catalog, hidden: set, aside
) -> tuple | None:
    """The last build's (pages, clusters) when its notes (the same objects), catalog, hidden set
    and `aside` are all unchanged; None when a build has to run."""
    hit = memo.get("pages") if memo is not None else None
    same = (
        hit
        and hit[1] == catalog.entries
        and hit[2] == hidden
        and hit[4] == aside
        and len(hit[0]) == len(flat)
        and all(map(operator.is_, hit[0], flat, strict=True))
    )
    return hit[3] if same else None


def _fresh_entries(vault: Vault, keep: dict, old: dict) -> dict[str, _PageEntry]:
    """Each kept note's entry: last build's when the note object is the same (a changed file is
    a new object), else read again."""
    entries, listed = {}, {}
    for page_id, n in keep.items():
        hit = old.get(n.path)
        if hit is not None and hit[0] is n:
            entries[page_id] = hit
        else:
            entries[page_id] = _PageEntry(n, *_row(vault, n, listed), None)
    return entries


def _linked_entries(keep: dict, entries: dict, lobe: dict) -> list[_PageEntry]:
    """The entries with their finished rows: links to shown pages only (never itself) and the
    lobe; the last build's row is kept when both are the same."""
    linked = []
    for page_id, entry in entries.items():
        links = [x for x in entry.raw_links if x in keep and x != page_id]
        last = entry.row
        if last and last["links"] == links and last["cluster"] == lobe[page_id]:
            row = last
        else:
            row = {**entry.base, "links": links, "cluster": lobe[page_id]}
        linked.append(entry._replace(row=row))
    return linked


def _pages(
    vault: Vault,
    notes: dict,
    hidden: set,
    catalog: Catalog,
    pc: dict,
    *,
    memo: dict | None = None,
    aside: frozenset = frozenset(),
) -> tuple[list[dict], list[dict]]:
    """Every non-private note for the reader view (`raw/` is not a kind), and
    the brain lobes (`_lobes`; `aside` as there). With `memo`, the same note objects, catalog
    and `aside` give the same result, and a note object seen before keeps its row (the app's
    home reuses unchanged notes; a changed file is a new object)."""
    flat = [n for ns in notes.values() for n in ns]
    if (cached := _cached_pages(memo, flat, catalog, hidden, aside)) is not None:
        return cached
    keep = _open_notes(flat, hidden)
    entries = _fresh_entries(vault, keep, memo.get("rows", {}) if memo is not None else {})
    facts = {page_id: entry.facts for page_id, entry in entries.items()}
    lobe, clusters = _lobes(keep, catalog, hidden, pc, facts=facts, aside=aside)
    linked = _linked_entries(keep, entries, lobe)
    pages = [entry.row for entry in linked]
    if memo is not None:
        memo["rows"] = {entry.note.path: entry for entry in linked}
        memo["pages"] = (flat, catalog.entries, hidden, (pages, clusters), aside)
    return pages, clusters


def _today_ids(pages: list[dict], notes: list, day: str) -> list[str]:
    """The shown pages the owner worked on today, not ones a Keepfold job rewrote: never a
    rollup or a topic hub (Keepfold builds and rewrites those); an imported page (a `Source:`
    line) or a browse page only when its own item is dated today, since an import rewrites
    the file; any other page by the Keepfold day it was last saved."""
    hubs = {n.id for n in notes if topics.is_hub({"kind": n.kind, "fields": n.fields})}
    # an AI chat's session receipt neither: the pages it changed are in Today already
    return [
        p["id"]
        for p in pages
        if p["kind"] != "rollup"
        and p["id"] not in hubs
        and not _is_ambient(p["kind"], p["id"])
        and (p["date"] if _imported(p) else p["updated"]) == day
    ]


def _imported(p: dict) -> bool:
    """A page row an import wrote: a `Source:` line (an AI chat, notes, calendar) or browsing."""
    return bool(p["source"] or p["kind"] == "browse" or _IMPORTED.search(p["body"]))
