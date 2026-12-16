"""Page rows and brain lobes: each shown note as a blob row, and the lobe it sits in."""

from __future__ import annotations

import operator
import os
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from keepfold import (
    topics,
)
from keepfold.catalog import Catalog
from keepfold.events import local_day
from keepfold.index import _edge_targets, link_targets
from keepfold.render import plain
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
    **dict.fromkeys(("assessment", "application", "track"), "placements"),
}
NO_HUB = {"project": "projects", "decision": "projects", "loop": "projects", "person": "people"}
MEDIA = {"youtube", "notebooklm"}
CHATS = topics.CHATS  # page_source, lowercased: the night file pass's own (CHAT-SORTING §8.5)

_SESSION_ID = re.compile(r"(\d{4}-\d{2}-\d{2})-([\w-]+)-\w{8}")
_STARTED = re.compile(r"^- Started: \d{4}-\d{2}-\d{2} (\d{1,2}:\d{2})\s*$", re.MULTILINE)


def _is_ambient(kind: str, nid: str) -> bool:
    """A receipt session.py saved when an AI chat wrote to the vault (`<day>-ambient-<8>`)
    or when Keepfold tidied the about-me lines (`<day>-tidy-<8>`) or saved some from imported
    chats (`<day>-harvest-<8>`)."""
    m = _SESSION_ID.fullmatch(nid)
    return kind == "session" and bool(m) and m[2] in ("ambient", "tidy", "harvest")


def _title(note) -> str:
    if note.kind == "me" and not note.fields.get("title"):  # me/teaching-contract -> words
        return note.id.replace("-", " ").capitalize()
    if (
        note.kind == "session"
        and not note.fields.get("title")
        and (m := _SESSION_ID.fullmatch(note.id))
    ):  # a receipt has no title: say what it was
        t = _STARTED.search(note.body)
        when = t[1] if t else m[1]
        return (
            f"Chat with an AI app, {when}"
            if m[2] == "ambient"
            else f"Keepfold tidied lines about you, {when}"
            if m[2] == "tidy"
            else f"Keepfold saved lines about you from your chats, {when}"
            if m[2] == "harvest"
            else f"Study session ({m[2]}), {when}"
        )
    return plain(note.fields.get("title") or note.id) or note.id


def _open_notes(flat: list, hidden: set) -> dict:
    """The notes the reader view and the brain show, by id (an id clash keeps the first kind, as
    wikilinks do)."""
    keep = {}
    for n in flat:
        if n.id not in hidden and not is_private(n):
            keep.setdefault(n.id, n)
    return keep


def _lobes(
    keep: dict,
    catalog: Catalog,
    hidden: set,
    pc: dict,
    facts: dict | None = None,
    aside=frozenset(),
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
    t = topics.tree(SimpleNamespace(_notes=idx))  # tree reads only `_notes`; no search index

    def top(h):
        p = t.path(h)
        return p[1] if p[0] == topics.ROOT and len(p) > 1 else p[0]

    def domain(i, fields=None):
        e = catalog.entries.get(i)
        d = (e.domain if e else "") or str((fields or {}).get("domain") or "")
        return f"domain:{d}" if d in catalog.entries and not {d, i} & hidden else None

    gid = {g: g + "-group" if g in t.parent else g for g in GROUP_TITLES}

    lobe = {}
    for i, n in idx.items():
        k, f = n["kind"], n["fields"]
        if i in t.parent:
            lobe[i] = top(i)
        elif k in ("concept", "area", "domain"):
            lobe[i] = domain(i, f)
        elif k in ("problem", "mistake"):
            cs = pc.get(i, []) if k == "problem" else _edge_targets(f.get("concepts") or [])
            lobe[i] = next(filter(None, map(domain, cs)), None)
        elif k in GROUPS:
            lobe[i] = gid[GROUPS[k]]
        else:
            hubs = (h for h in dict.fromkeys(facts[i][1]) if h in t.parent)  # page_hubs
            lobe[i] = next((x for x in map(top, hubs) if x != topics.ROOT), None) or gid.get(
                facts[i][2]
            )
        if lobe[i] in (None, topics.ROOT) or (lobe[i] == gid["chats"] and i in aside):
            lobe[i] = UNFILED  # a chat the owner set aside leaves the Unsorted chats ring

    titles = {gid[g]: title for g, title in GROUP_TITLES.items()}

    def row(c, k):
        if c == UNFILED:
            return {"id": c, "title": "Unfiled", "kind": UNFILED, "count": k}
        if c in titles and c not in t.parent:
            return {"id": c, "title": titles[c], "kind": "group", "count": k}
        if c.startswith("domain:"):
            return {
                "id": c,
                "title": plain(catalog.entries[c[7:]].title) or c[7:],
                "kind": "domain",
                "count": k,
            }
        return {"id": c, "title": idx[c]["title"], "kind": "topic", "count": k}

    count = Counter(lobe.values())
    return lobe, [row(c, k) for c, k in sorted(count.items(), key=lambda x: (-x[1], x[0]))]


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


def _facts(n) -> tuple[str, list[str], str | None]:
    """What `_lobes` reads of one note: its title, its `related` targets and the group it
    joins when it has no hub."""
    f = n.fields
    if n.kind != "resource":
        group = NO_HUB.get(n.kind)
    else:
        src = topics.page_source(n.body).lower()
        tags = f.get("tags")
        tags = tags if isinstance(tags, list) else str(tags or "").replace(",", " ").split()
        # a coding-agent session is project work: the Projects group until a Projects hub
        # files it (night.file), never the "Unsorted chats" ring it would sit in for ever
        group = (
            "media"
            if src in MEDIA or MEDIA & {str(x).lstrip("#").lower() for x in tags}
            else "projects"
            if src in topics.CODING
            else "chats"
            if src in CHATS
            else None
        )
    return _title(n), _edge_targets(f.get("related") or []), group


def _prop(v):
    if isinstance(v, list):
        return [str(x)[:300] for x in v[:SHOWN_PROPS]]
    return str(v)[:300]


def _pages(
    vault: Vault,
    notes: dict,
    hidden: set,
    catalog: Catalog,
    pc: dict,
    memo: dict | None = None,
    aside=frozenset(),
) -> tuple[list[dict], list[dict]]:
    """Every non-private note for the reader view (`raw/` is not a kind), and
    the brain lobes (`_lobes`; `aside` as there). With `memo`, the same note objects, catalog
    and `aside` give the same result, and a note object seen before keeps its row (the app's
    home reuses unchanged notes; a changed file is a new object)."""
    flat = [n for ns in notes.values() for n in ns]
    hit = memo.get("pages") if memo is not None else None
    if (
        hit
        and hit[1] == catalog.entries
        and hit[2] == hidden
        and hit[4] == aside
        and len(hit[0]) == len(flat)
        and all(map(operator.is_, hit[0], flat, strict=True))
    ):
        return hit[3]
    keep = _open_notes(flat, hidden)
    old = memo.get("rows", {}) if memo is not None else {}
    got, listed = {}, {}
    for i, n in keep.items():
        hit = old.get(n.path)
        got[i] = hit if hit is not None and hit[0] is n else (n, *_row(vault, n, listed), None)
    lobe, clusters = _lobes(keep, catalog, hidden, pc, {i: g[3] for i, g in got.items()}, aside)
    rows, pages = {}, []
    for i, (n, base, raw, facts, last) in got.items():
        links = [x for x in raw if x in keep and x != i]
        row = (
            last
            if last and last["links"] == links and last["cluster"] == lobe[i]
            else {**base, "links": links, "cluster": lobe[i]}
        )
        rows[n.path] = (n, base, raw, facts, row)
        pages.append(row)
    if memo is not None:
        memo["rows"] = rows
        memo["pages"] = (flat, catalog.entries, hidden, (pages, clusters), aside)
    return pages, clusters


def _mtime(path: Path, listed: dict) -> float:
    """`path.stat().st_mtime`, from its folder's listing (`listed` keeps one per folder): Windows
    hands the stamps over with the names, so a folder costs one listing, not a `stat` a page. A
    file the listing lacks, or one it cannot stamp, takes its own `stat`."""
    folder, name = os.path.split(os.fspath(path))
    names = listed.get(folder)
    if names is None:
        names = listed[folder] = {}
        try:
            with os.scandir(folder) as it:
                for e in it:
                    try:
                        names[e.name] = e.stat().st_mtime
                    except OSError:
                        pass
        except OSError:
            pass
    got = names.get(name)
    return path.stat().st_mtime if got is None else got


def _row(vault: Vault, n, listed: dict) -> tuple[dict, list[str], tuple]:
    """A page's row without `links` and `cluster`, every link target its text names, and its
    `_facts`; `listed`, `_mtime`'s."""
    f = n.fields
    tags = f.get("tags")
    tags = tags if isinstance(tags, list) else str(tags or "").replace(",", " ").split()
    body = n.body
    if len(body.encode()) > BODY_MAX:
        body = body.encode()[:BODY_MAX].decode(errors="ignore") + TRUNCATED
    text = " ".join(str(v) for v in f.values()) + n.body
    facts = _facts(n)
    return (
        {
            "id": n.id,
            "kind": n.kind,
            "title": facts[0],
            "summary": plain(f.get("summary") or "", 300) or None,
            "tags": [str(t).lstrip("#") for t in tags if str(t).strip("#")][:SHOWN_PROPS],
            "props": {
                str(k): _prop(v)
                for k, v in f.items()
                if k not in TOOL_PROPS | {"id", "title", "summary", "private"}
            },
            "body": body,
            "links": None,
            "path": _rel(n.path, vault.root),
            # the 04:00 Keepfold day, so a page saved at 1 a.m. counts as that night's Today
            "updated": local_day(datetime.fromtimestamp(_mtime(n.path, listed)).astimezone()),
            "date": topics.page_date(n.id, f, n.body) or None,
            "source": plain(topics.page_source(n.body)) or None,
            "cluster": None,
        },
        list(dict.fromkeys(link_targets(text))),
        facts,
    )


def _rel(path: Path, root: Path) -> str:
    """path.relative_to(root).as_posix(), by string slicing when `path` starts with `root`
    as spelled (relative_to took a fifth of a page row's time)."""
    s, r = str(path), str(root)
    if s.startswith(r) and s[len(r) : len(r) + 1] == os.sep:
        return s[len(r) + 1 :].replace(os.sep, "/")
    return path.relative_to(root).as_posix()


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
