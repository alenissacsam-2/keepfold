"""The app's live home (v8): the dashboard blob plus `feed`, `next_up` and `exams`, kept
between requests by one HomeCache per app server and sent to the page as deltas.

`version(vault)` stamps what the home reads, from directory listings only (no file is opened):
- events/<year>/<month>/*.jsonl: each file's name, size and mtime;
- each kind folder's *.md: each file's name, size and mtime; under browse/ its subfolders too,
  except browse/private/ (never read) and browse/sites/<category>/ (whole-vault walks skip the
  site pages);
- catalog.yaml, inbox.md, .keepfold/brain-layout.json, the vector store search uses
  (.keepfold/vectors.db, or the chosen model's once its index is complete:
  `semantic.active_model`) and its -wal, and .keepfold/recall-log.jsonl: size and mtime;
- the browsing store, .keepfold/browse/store.db and its -wal: size and mtime (the brain's stem of
  websites; `store.version`);
- the Keepfold day (04:00 local), so Today rolls over.
Left out: the time of day (an exam forecast moves with it and is refreshed with any other
change), the search index snapshot (a parse shortcut with the same content) and the shipped
help text. A file rewritten within one mtime tick at the same size is seen at its next change.
The stamp is a hash of these listings, valid within one process (the app server's).
"""

from __future__ import annotations

import base64
import logging
import os
import re
import sqlite3
import statistics
import threading
from collections import OrderedDict
from datetime import UTC, date, datetime, time, timedelta
from itertools import islice
from pathlib import Path
from time import monotonic

import numpy as np

from keepfold import (
    brainmap,
    cachedir,
    dashboard,
    flags,
    goal_board,
    intent,
    localstate,
    planner,
    recall_log,
    said_did,
    seams,
    semantic,
    taint,
    topics,
)
from keepfold.access import Audience, audience_of_note, audience_of_study, may_see
from keepfold.browse import store
from keepfold.catalog import CATALOG
from keepfold.events import DAY_ROLLOVER, STUDY_MODES, live, local_day
from keepfold.home_check import COLD_N, cold_check, cold_due  # noqa: F401  (home.cold_check)
from keepfold.home_pages import BACK_MAX, PageViews, back_line
from keepfold.render import plain, term
from keepfold.vault import ID_RE, PRIVATE_BROWSE_DIR, Vault, VaultError, is_private, parse_error
from keepfold.vault.note import Note

log = logging.getLogger(__name__)

FILES = {
    "catalog": CATALOG,
    "inbox": "inbox.md",
    "layout": brainmap.LAYOUT,
    "recall": recall_log.FILE,
}  # and the vectors search uses (`_scan`)
WEEK_DAYS = 7  # Today plus the six days before it
FEED_CAP = 200  # items in each of Today and This week
PER_GROUP = 20  # items of one kind for one subject on one day (an import adds hundreds)
NEXT_SUBJECTS, NEXT_ITEMS = 8, 5
KEEP_MIN = 3  # concepts with a stability a subject needs before its sharp line shows a number
KEEP = 5  # homes kept per Private setting, for deltas
# seconds a version poll trusts its last per-page listing (a page made or removed is seen at once)
DEEP_S = 4.0
# the brain stem's websites: the STEM_TOP most visited, then up to STEM_RECENT more visited in
# the last STEM_DAYS days (the rest stay in the browsing store; the legend says how many)
STEM_TOP, STEM_RECENT, STEM_DAYS = 1500, 1000, 30
SITE_LIST = 50  # searches of each kind a site's details carry
_JOURNAL = re.compile(r"^- (\d\d:\d\d|—) (.+)$")  # as vault.append_journal writes them
_NOT_ADDED = {"journal", "browse", "session", "rollup"}  # their own items say more than "added"


# ---- the version stamp ---------------------------------------------------------------------


def _md(folder: str) -> list:
    """(name, mtime_ns, size) of the *.md entries directly in `folder`, as glob("*.md") finds
    them, in directory order. DirEntry.stat comes with the listing on Windows: no call per file."""
    try:
        with os.scandir(folder) as it:
            return [
                (e.name, (st := e.stat()).st_mtime_ns, st.st_size)
                for e in it
                if e.name.endswith(".md")
            ]
    except OSError:
        return []


def _kind_md(root: str, kind: str) -> list:
    """(vault-relative path, mtime_ns, size) of a kind's *.md pages in all its folders
    (Vault.dirs: an archived chat page in archive/chats/ too)."""
    out = []
    for d in Vault.dirs(kind):
        rel = os.path.join(*d.split("/")) + os.sep  # one join a folder, not one a file
        out += [(rel + n, m, s) for n, m, s in _md(os.path.join(root, *d.split("/")))]
    return out


def _browse(root: str) -> list:
    """browse/'s *.md files at any depth (paths relative to it), except under browse/private/
    and the site pages in browse/sites/<category>/."""
    base = os.path.join(root, Vault.KIND_DIRS["browse"])
    private = os.path.normcase(os.path.join(root, *PRIVATE_BROWSE_DIR.split("/")))
    sites = os.path.normcase(os.path.join(base, "sites"))
    out, todo = [], [""]
    while todo:
        rel = todo.pop()
        folder = os.path.join(base, rel)
        try:
            with os.scandir(folder) as it:
                entries = list(it)
        except OSError:
            continue
        in_sites = os.path.normcase(folder) == sites  # its subfolders hold the site pages
        for e in entries:
            if e.is_dir():
                if not in_sites and os.path.normcase(e.path) != private:
                    todo.append(os.path.join(rel, e.name))
            elif e.name.endswith(".md"):
                st = e.stat()
                out.append((os.path.join(rel, e.name), st.st_mtime_ns, st.st_size))
    return out


def _events(root: str) -> list:
    """(year/month/name, mtime_ns, size) of events/*/*/*.jsonl, as EventLog globs them."""
    ev = os.path.join(root, "events")
    return [
        row
        for y in _names(ev, dirs=True)
        for m in _names(os.path.join(ev, y), dirs=True)
        for row in _month_files(os.path.join(ev, y, m), f"{y}/{m}")
    ]


def _month_files(folder: str, prefix: str) -> list:
    """(prefix/name, mtime_ns, size) of the *.jsonl files in one month folder."""
    out = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                if e.name.endswith(".jsonl") and not e.name.startswith("."):
                    st = e.stat()
                    out.append((f"{prefix}/{e.name}", st.st_mtime_ns, st.st_size))
    except OSError:
        pass  # a folder that went away mid-listing: its files so far stay
    return out


def _names(folder: str, dirs: bool) -> list[str]:
    try:
        with os.scandir(folder) as it:
            return [e.name for e in it if not e.name.startswith(".") and e.is_dir() == dirs]
    except OSError:
        return []


def _at(root: Path, rel: str) -> Path:
    """Where `rel` is now: this device's state folder or the cache folder, else the vault."""
    own = localstate.is_state(rel.removeprefix(".keepfold/"))
    return localstate.at(root, rel) if own else cachedir.at(root, rel)


def _stat(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _folders(root: Path) -> tuple:
    """The mtimes of every folder a kind's pages sit in: a page made, removed or renamed moves
    one. (A page rewritten in place moves none: the per-file listing finds that.)"""
    out = []
    for kind in Vault.KIND_DIRS:
        for d in Vault.dirs(kind):
            out.append(_stat(os.path.join(str(root), *d.split("/"))))
    return tuple(out)


def _scan(root: Path, day: str, notes: dict | None = None) -> dict:
    """The listings `version` hashes: {"events", "notes": {kind: files}, FILES..., "day"}, in
    directory order (stable while a folder is unchanged). `notes`: the per-file listing of an
    earlier scan, reused (the cheap poll)."""
    r = str(root)
    if notes is None:
        notes = {
            kind: tuple(_browse(r) if kind == "browse" else _kind_md(r, kind))
            for kind in Vault.KIND_DIRS
        }
    db = str(localstate.at(root, store.PATH))
    # the store of the model search uses (a switch moves to another file); saves
    # land in its -wal
    vec = str(cachedir.at(root, semantic.store_rel(semantic.CACHE, semantic.active_model(root))))
    return {
        "events": tuple(_events(r)),
        "notes": notes,
        **{k: _stat(str(_at(root, f))) for k, f in FILES.items()},
        "vectors": _stat(vec),
        "vectors_wal": _stat(vec + "-wal"),
        "browse": (_stat(db), _stat(db + "-wal")),
        "day": day,
        "edition": flags.edition(),
    }  # a switch in Settings rebuilds Home


def _hash(scan: dict) -> str:
    key = tuple((k, tuple(v.items()) if isinstance(v, dict) else v) for k, v in scan.items())
    return format(hash(key) & 0xFFFF_FFFF_FFFF_FFFF, "016x")


def version(vault: Vault, now: datetime | None = None) -> str:
    """A cheap stamp of everything the home reads (see the module doc)."""
    return _hash(_scan(vault.root, local_day(now or datetime.now(UTC))))


# ---- the cache -----------------------------------------------------------------------------


class _Served:
    """The vault for one build: `iter_notes` serves the cache's notes; the rest is the vault's."""

    def __init__(self, vault: Vault, notes: dict[str, list]):
        self._vault, self._served, self.root = vault, notes, vault.root

    def __getattr__(self, name):
        return getattr(self._vault, name)

    def iter_notes(self, kind: str | None = None):
        if kind is not None and kind not in self._served:
            raise VaultError("invalid_argument", f"Unknown kind '{kind}'.")
        return iter(
            self._served[kind] if kind else [n for k in Vault.KIND_DIRS for n in self._served[k]]
        )


class HomeCache:
    """The home for one vault, rebuilt only in the parts whose files changed: unchanged notes
    keep their parsed objects (and so their page rows), the brain is laid out again only when
    the notes, vectors or layout changed and never relaid by itself, and the feed alone follows
    the recall log. Keeps the last KEEP homes per Private setting for `delta`. Thread-safe: one
    build at a time."""

    def __init__(self, vault: Vault, clock=None):
        self.vault = vault
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._reset()

    def _reset(self) -> None:
        # kind -> (its listing, {relpath: ((mtime_ns, size), Note)}, its notes in order)
        self._notes: dict[str, tuple] = {}
        self._memo: dict = {}  # dashboard.build_data's
        self._scan: dict | None = None
        # the last full scan for `version`: (scan, when it was made, the folders' mtimes before it)
        self._seen: tuple[dict, float, tuple] | None = None
        self._data: dict = {}  # empty until the first build; `_current` builds before any read
        self._items: list[dict] = []  # the feed, every audience
        self._homes = {False: OrderedDict(), True: OrderedDict()}
        # the stem's placement, in memory only (no file holds a site name): {site: (first,
        # share of the axis)}; and per Private setting (stamp, page brain, brain with the stem)
        self._placed: dict = {}
        self._stems: dict = {}
        self.views = PageViews()  # the live page rows' excerpts, and the pages' text for search

    def version(self) -> str:
        """The stamp of the home's inputs: `version(vault)`, but the page's poll does not list every
        page each time. Within DEEP_S of the last full listing, with no page folder moved, the
        pages are taken from it and only the folders, the event files and the index files are
        looked at; the full listing then runs again, so a page rewritten in place (an Obsidian
        edit) still shows within DEEP_S."""
        root, day = self.vault.root, local_day(self._clock())
        now, seen, folders = monotonic(), self._seen, _folders(self.vault.root)
        if seen and now - seen[1] < DEEP_S and seen[2] == folders:
            return _hash(_scan(root, day, seen[0]["notes"]))
        scan = _scan(root, day)
        self._seen = (scan, now, folders)
        return _hash(scan)

    def pages_seen(self) -> set[str]:
        """The ids of the pages of the home last built (none before the first), with no listing."""
        return {p["id"] for p in (self._data or {}).get("pages", ())}

    def get(self, private: bool = False, stem: bool = True) -> dict:
        """The whole home: build_data's keys, `feed`, `next_up`, `exams` and its version `v`.
        `stem=False`: the page brain with no website in it (the exported snapshot has no stem)."""
        with self._lock:
            home = self._current(private)
            return home if stem else {**home, "brain": self._data["brain"]}

    def delta(self, since: str | None, private: bool = False) -> dict:
        """What changed since version `since`: {"v", "full": false, "sections": {name: value}}
        with "pages" ({"upsert": rows, "removed": ids}) and "brain" ({"blob", "added",
        "removed", "changed"}) only when they changed. An unknown `since` gets
        {"full": true, ...the whole home}."""
        with self._lock:
            new = self._current(private)
            old = self._homes[private].get(since) if since else None
            if old is None:
                return {**new, "full": True}
            out = {
                "v": new["v"],
                "full": False,
                "sections": {
                    k: v
                    for k, v in new.items()
                    if k not in ("v", "pages", "brain")
                    and (k not in old or (old[k] is not v and old[k] != v))
                },
            }
            if old["pages"] is not new["pages"]:
                was = {p["id"]: p for p in old["pages"]}
                ids = {p["id"] for p in new["pages"]}
                up = [p for p in new["pages"] if (q := was.get(p["id"])) is not p and q != p]
                gone = [i for i in was if i not in ids]
                if up or gone or [p["id"] for p in old["pages"]] != [p["id"] for p in new["pages"]]:
                    out["pages"] = {
                        "upsert": up,
                        "removed": gone,
                        "order": [p["id"] for p in new["pages"]],
                    }
            if old["brain"] is not new["brain"]:
                out["brain"] = {"blob": new["brain"], **_brain_diff(old["brain"], new["brain"])}
            return out

    def slim(self, home: dict) -> dict:
        """`home` (a whole home or a delta) with each page row's `body` swapped for a short
        `excerpt` (home_pages): what the live page is sent. The page's text comes from `page`."""
        pages = home.get("pages")
        if isinstance(pages, list):
            return {**home, "pages": self.views.rows(pages), "mentions": self._mentions(pages)}
        if isinstance(pages, dict):  # a delta's pages: {"upsert", "removed", "order"}
            up = [self.views.row(p) for p in pages["upsert"]]
            return {**home, "pages": {**pages, "upsert": up}, **self._mention_section(home)}
        return home

    def _mentions(self, pages: list[dict]) -> dict[str, list[str]]:
        """The People tile's mentions: which people each recent page names (home_pages)."""
        return self.views.mentions(pages, (self._scan or {}).get("day"))

    def _mention_section(self, delta: dict) -> dict:
        """A delta's `sections` with the mentions, which change when any page or person does."""
        sections = {**delta.get("sections", {}), "mentions": self._mentions(self._shown_pages())}
        return {"sections": sections}

    def _shown_pages(self) -> list[dict]:
        """The page rows of the home last built, with no listing (a first ask, after a restart
        with the page still open, builds it)."""
        seams.check(self.vault.root, "read")
        with self._lock:
            if not self._data:
                self._current(False)
            return self._data["pages"]

    def page(self, page_id: str) -> dict | None:
        """One shown page's text for the reader: {"id", "body", "back": {page id: the line of
        it that links here}}; None for a page the home does not show (private, hidden, gone)."""
        pages = self._shown_pages()
        row = next((p for p in pages if p["id"] == page_id), None)
        if row is None:
            return None
        lines = (
            (p["id"], ln)
            for p in pages
            if page_id in (p["links"] or ()) and (ln := back_line(p["body"], page_id))
        )
        back = dict(islice(lines, BACK_MAX))  # the first BACK_MAX in page order, not every one
        return {"id": page_id, "body": row["body"], "back": back}

    def seek(self, query: str) -> list[dict]:
        """The shown pages a word search finds, best first: [{"id", "snippet"}]."""
        return self.views.seek(self._shown_pages(), query)

    def site(self, site: str, private: bool = False) -> dict | None:
        """One website's details for the brain's side panel, from the browsing store (never a
        vault page): None when the store has no such site for this Private setting, so a
        private site is unknown while the switch is locked. Its topic hubs only as pages the
        home shows."""
        try:
            rows = store.site_rows(self.vault, include_private=private)
            r = next((x for x in rows if x["site"] == site), None)
            if r is None:
                return None
            open_ = not private or any(x["site"] == site for x in store.site_rows(self.vault))
        except sqlite3.Error as e:
            log.warning("browsing store not read: %s", type(e).__name__)
            return None
        with self._lock:
            titles = {p["id"]: p["title"] for p in (self._data or {}).get("pages", [])}

        def text(x):
            return " ".join(term(x).split())[:300]

        return {
            "site": r["site"],
            "category": r["category"] or "other",
            "private": not open_,
            "visits": r["visits"],
            "secs": r["secs"],
            "days": r["days"],
            "titles": [text(t) for t in r["titles"]],
            "searches": [[text(t), n] for t, n in r["searches"][:SITE_LIST]],
            "led": [[text(t), n] for t, n in r["led"][:SITE_LIST]],
            "hubs": [
                {"id": h, "title": titles[h], "visits": n} for h, n in r["hubs"] if h in titles
            ],
            "related": list(r["related"]),
            "description": text(r["description"]),
        }

    # ---- building ----

    def _stem(self, scan: dict, private: bool) -> dict:
        """The page brain with the browsing store's websites as its stem (`brainmap.with_stem`)
        for one Private setting: locked, only the visible side of the store is read
        (`include_private=False`); unlocked, every site, those with no visible side marked
        private. The same object while nothing it shows changed; the page brain itself when
        the store holds no site."""
        brain = self._data["brain"]
        key = (scan["browse"], scan["day"])
        hit = self._stems.get(private)
        if hit is not None and hit[0] == key and hit[1] is brain:
            return hit[2]
        try:
            pub = store.site_rows(self.vault)
            rows = store.site_rows(self.vault, include_private=True) if private else pub
        except sqlite3.Error as e:  # the home goes on without the stem
            log.warning("browsing store not read: %s", type(e).__name__)
            pub = rows = []
        out = brain
        if rows:
            cut = (date.fromisoformat(scan["day"]) - timedelta(days=STEM_DAYS)).isoformat()
            shown = (
                rows[:STEM_TOP]
                + sorted(
                    (r for r in rows[STEM_TOP:] if r["days"] and r["days"][-1] >= cut),
                    key=lambda r: (r["days"][-1], r["site"]),
                    reverse=True,
                )[:STEM_RECENT]
            )
            brainmap.stem_order(pub, self._placed)  # the visible sites first: never placed by
            brainmap.stem_order(shown, self._placed)  # where private ones are
            open_ = {r["site"] for r in pub}
            sites = sorted(
                (
                    {
                        **r,
                        "first_day": (r["days"] or [""])[0],
                        "last_day": (r["days"] or [""])[-1],
                        "private": r["site"] not in open_,
                    }
                    for r in shown
                ),
                key=lambda r: (self._placed[r["site"]][1], r["site"]),
            )
            out = brainmap.with_stem(brain, sites, self._placed, len(rows))
            if hit is not None and hit[1] is brain and hit[2] == out:
                out = hit[2]  # only the store's file moved: no brain change to send
        self._stems[private] = (key, brain, out)
        return out

    def _current(self, private: bool) -> dict:
        try:
            seams.check(self.vault.root, "read")
        except VaultError:
            # a business vault: keep none of its pages. Marking changes no file the scan reads,
            # so without this the kept home would go on being served
            self._reset()
            raise
        now = self._clock()
        folders, at = _folders(self.vault.root), monotonic()
        scan = _scan(self.vault.root, local_day(now))
        v = _hash(scan)
        homes = self._homes[private]
        self._seen = (scan, at, folders)  # a full listing: the poll's next look starts from it
        if v in homes:
            homes.move_to_end(v)
            return homes[v]
        if scan != self._scan:
            self._build(scan, now)
            # the build may have written the layout: stamp what it wrote, so the next poll
            # does not see a change of its own making
            wrote = self._memo.get("brain", {}).get("layout")
            if (
                wrote
                and wrote[0] == _stat(str(cachedir.at(self.vault.root, brainmap.LAYOUT)))
                and wrote[0] != scan["layout"]
            ):
                scan = {**scan, "layout": wrote[0]}
                v = _hash(scan)
                self._seen = (scan, at, folders)
            self._scan = scan
        home = {
            **self._data,
            "brain": self._stem(scan, private),
            "feed": _split(self._items, scan["day"], private),
            "v": v,
        }
        homes[v] = home
        while len(homes) > KEEP:
            homes.popitem(last=False)
        return home

    def _build(self, scan: dict, now: datetime) -> None:
        old = self._scan or {}
        learn = ("events", "notes", "catalog", "inbox", "day", "edition")
        served = _Served(self.vault, self._load(scan["notes"]))
        if not self._data or any(scan[k] != old.get(k) for k in learn):
            data = dashboard.build_data(served, now=now, auto_relayout=False, memo=self._memo)
            parts = self._memo["parts"]
            self._data = {
                **data,
                "next_up": _next_up(data, parts, scan["day"]),
                "exams": [a for a in data["assessments"] if a["date"]],
                "reviewed_today": _reviewed_today(parts, scan["day"]),
                **_commitments(served, parts, scan["day"]),
                "cold_check": bool(
                    cold_due(parts["states"], parts["catalog"], parts["hidden"], scan["day"])
                ),
            }
        elif any(scan[k] != old.get(k) for k in ("vectors", "vectors_wal", "layout")):
            self._data = {
                **self._data,
                "brain": brainmap.build(
                    served,
                    self._data["pages"],
                    self._data["clusters"],
                    auto_relayout=False,
                    memo=self._memo.setdefault("brain", {}),
                ),
            }
        if any(scan[k] != old.get(k) for k in (*learn, "recall")):
            self._items = _feed(self.vault, self._data, self._memo["parts"], scan["day"])

    def _load(self, listing: dict) -> dict[str, list]:
        """Each kind's notes in iter_notes order; a file whose (mtime, size) is unchanged keeps
        its Note object, and an unchanged folder its list. Many to parse (the first build):
        through the search index snapshot."""
        miss = 0
        for kind, files in listing.items():
            had = self._notes.get(kind)
            if had is None or had[0] != files:
                miss += sum(
                    1
                    for f in files
                    if (got := (had or (0, {}))[1].get(f[0])) is None or got[0] != f[1:]
                )
        if miss > 50:
            with dashboard._snapshot_parses(self.vault):
                return self._parse(listing)
        return self._parse(listing)

    def _parse(self, listing: dict) -> dict[str, list]:
        keep = {}
        for kind, files in listing.items():
            had = self._notes.get(kind)
            keep[kind] = (
                had if had is not None and had[0] == files else self._parse_kind(kind, files, had)
            )
        self._notes = keep
        return {kind: k[2] for kind, k in keep.items()}

    def _parse_kind(self, kind: str, files: list, had: tuple | None) -> tuple:
        """(listing, {relpath: ((mtime_ns, size), Note)}, notes in order) of one kind, parsing
        only the files whose (mtime, size) changed."""
        # _browse paths are browse/-relative, _kind_md ones vault-relative
        folder = self.vault.root / (Vault.KIND_DIRS[kind] if kind == "browse" else "")
        ns, old, by = [], (had or (0, {}))[1], {}
        for rel, mtime, size in sorted(
            files, key=lambda f: os.path.normcase(f[0]).split(os.sep)
        ):  # iter_notes' order
            got = old.get(rel)
            if got is None or got[0] != (mtime, size):
                if (note := self._read_note(folder, rel, kind)) is None:
                    continue
                got = ((mtime, size), note)
            by[rel] = got
            ns.append(got[1])
        return files, by, ns

    def _read_note(self, folder: Path, rel: str, kind: str):
        """The parsed note at `folder`/`rel`, None for a file that is no page or does not parse."""
        if not ID_RE.fullmatch(os.path.basename(rel)[:-3]):
            return None
        try:
            note = self.vault._parse(folder / rel, kind)
        except Exception as e:  # noqa: BLE001  as iter_notes: skip, never fail
            log.warning("skipping %s: %s", rel, parse_error(e))
            return None
        note.fields = dict(note.fields)  # only read here; a dict reads ~8x faster
        return note


def prefs(vault: Vault) -> dict:
    """What Home reads from config.yaml and the picks, not from the notes: the pinned layout,
    whether Get started is hidden, the picks' board order, the edition and (student) `studies`.
    One place, so the live `/api/home` and an exported snapshot cannot drift (the live page
    adds `connected` itself)."""
    a = taint.config().get("app")
    a = a if isinstance(a, dict) else {}
    picks = intent.load(vault)
    edition = flags.edition()
    out = {
        "home_layout": dashboard.home_layout({"app": a}),
        "first_run_hidden": a.get("first_run_hidden") is True,
        # the picks order Home's boards and show Study from day one; they stay in
        # this answer (the page's own), never in prime, context or the X-ray
        "pick_order": intent.group_order(picks),
        # Personal and Business get their own Home and no Study
        "edition": edition,
    }
    if edition == "student":  # Student is Personal plus study: Study shows before the first concept
        out["studies"] = True
    return out


def blob(
    vault: Vault,
    cache: HomeCache | None = None,
    *,
    private: bool = False,
    stem: bool = True,
    now: datetime | None = None,
) -> dict:
    """The home the page reads: the cache's home plus `prefs`. `GET /api/home` and the exported
    snapshot both build it here. The snapshot passes the public side with `stem=False`, so it
    holds no private page and no website (and it has no `connected` or `relock`: no live side)."""
    cache = cache or HomeCache(vault, clock=(lambda: now) if now else None)
    return {**cache.get(private, stem), **prefs(vault)}


# ---- feed, next up -------------------------------------------------------------------------


def _split(items: list[dict], day: str, private: bool) -> dict:
    """Today and This week for one Private setting: grouped by subject (the group of the
    newest item first), newest first in a group, FEED_CAP each."""
    seen = [i for i in items if may_see("app_home", i["_aud"], i["_access"], private_flag=private)]
    out = {}
    for name, keep in (("today", lambda d: d == day), ("week", lambda d: d < day)):
        got = [i for i in seen if keep(i["day"])][:FEED_CAP]
        rank: dict = {}
        for i in got:
            rank.setdefault((i["subject"] or {}).get("id"), len(rank))
        got.sort(key=lambda i: rank[(i["subject"] or {}).get("id")])  # stable
        out[name] = [{k: v for k, v in i.items() if not k.startswith("_")} for i in got]
    return out


class _Lookup:
    """Titles, subjects (brain lobes) and audiences of page and catalog ids."""

    def __init__(self, data: dict, parts: dict):
        self.catalog, self.hidden = parts["catalog"], parts["hidden"]
        self.notes: dict[str, Note] = {}
        for ns in parts["notes"].values():
            for n in ns:
                self.notes.setdefault(n.id, n)
        self.lobe = {p["id"]: p["cluster"] for p in data["pages"]}
        self.ltitle = {c["id"]: c["title"] for c in data["clusters"]}

    def title(self, i: str) -> str:
        if (e := self.catalog.entries.get(i)) is not None:
            return plain(e.title) or i
        n = self.notes.get(i)
        return dashboard._title(n) if n is not None else i

    def subject(self, i: str | None) -> dict | None:
        lobe = self.lobe.get(i) if i else None
        if lobe is None and i and (e := self.catalog.entries.get(i)) is not None and e.domain:
            lobe = f"domain:{e.domain}"
        if lobe is None:
            return None
        d = self.catalog.entries.get(lobe.removeprefix("domain:"))
        return {
            "id": lobe,
            "title": self.ltitle.get(lobe)
            or (plain(d.title) if d is not None and lobe.startswith("domain:") else lobe),
        }

    def audience(self, i: str | None) -> Audience:
        if not i:
            return Audience.CLOUD
        n = self.notes.get(i)
        if i in self.catalog.entries:
            return audience_of_study([i], self.hidden, note_private=n is not None and is_private(n))
        return audience_of_note(n, self.hidden) if n is not None else Audience.CLOUD


def _ts(day: str, hhmm: str | None) -> str:
    """A local Keepfold-day time as UTC 'YYYY-MM-DDTHH:MM:SSZ'; no time: the day's start."""
    d = date.fromisoformat(day)
    if hhmm:
        t = time(int(hhmm[:2]), int(hhmm[3:5]))
        at = datetime.combine(d + timedelta(days=t < time(4)), t)  # 01:30 ends the day before
    else:
        at = datetime.combine(d, time()) + DAY_ROLLOVER
    return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _obj(e: dict) -> str | None:
    o = e.get("object")
    return o.split(":", 1)[1] if isinstance(o, str) and ":" in o else None


class _FeedBuilder:
    """The feed items of the last WEEK_DAYS days: the events, the pages dated in them, the
    journal lines and the recall log, each with its audience."""

    def __init__(self, vault: Vault, data: dict, parts: dict, day: str):
        self.vault, self.parts, self.day = vault, parts, day
        self.look = _Lookup(data, parts)
        self.start = (date.fromisoformat(day) - timedelta(days=WEEK_DAYS - 1)).isoformat()
        self.items: list[dict] = []
        self.graded: dict[str, str] = {}  # object id -> its last grade's ts
        self.answered: set = set()
        self.quiz: dict[tuple, dict] = {}  # (day, concept) -> its verdict counts
        self.sessions: dict[str, dict] = {}  # session id -> its open and close events
        self.added: set = set()  # pages an event already added

    def build(self) -> list[dict]:
        """Every item, newest first, at most PER_GROUP of one kind for one subject on one day."""
        evs = live(self.parts["events"])
        for e in evs:
            if e.get("kind") == "grade" and (o := _obj(e)):
                self.graded[o] = max(self.graded.get(o, ""), e["ts"])
                self.answered.add(e.get("ref"))
        for e in evs:
            self._event(e)
        self._quiz_items()
        self._session_items()
        self._recall_items()
        self._journal_items()
        self._dated_page_items()
        self.items.sort(key=lambda i: i["ts"], reverse=True)
        return _cap_per_group(self.items)

    def _add(
        self,
        ts: str,
        day: str,
        kind: str,
        page_id: str | None,
        title: str,
        *,
        detail: str = "",
        access: str = "note",
        aud: Audience | None = None,
        timed: bool = True,
        code: dict | None = None,
    ) -> None:
        # a `code` item carries data, not words: the page words it (title or detail stays empty)
        self.items.append(
            {
                "ts": ts,
                "day": day,
                "timed": timed,
                "kind": kind,
                "subject": self.look.subject(page_id),
                "title": plain(title, 200),
                "detail": plain(detail, 300),
                "id": page_id,
                **({"code": code} if code else {}),
                "_aud": aud or self.look.audience(page_id),
                "_access": access,
            }
        )

    def _audience_of_pages(self, ids: list[str]) -> Audience:
        """Local when any of the pages is not cloud-visible, else cloud."""
        return (
            Audience.LOCAL
            if any(self.look.audience(x) is not Audience.CLOUD for x in ids)
            else Audience.CLOUD
        )

    # ---- one event ----

    def _event(self, e: dict) -> None:
        day = str(e.get("day", ""))
        if day < self.start:
            return
        p = pl if isinstance(pl := e.get("payload"), dict) else {}
        if (handle := self._BY_KIND.get(e.get("kind"))) is not None:
            handle(self, e, day, p)

    def _tally_verdict(self, e: dict, day: str, p: dict, verdict) -> None:
        o = _obj(e) or p.get("concept")
        if o and verdict in ("correct", "partial", "wrong"):
            q = self.quiz.setdefault((day, o), {"ts": "", "correct": 0, "partial": 0, "wrong": 0})
            q["ts"] = max(q["ts"], e["ts"])
            q[verdict] += 1

    def _on_grade(self, e: dict, day: str, p: dict) -> None:
        self._tally_verdict(e, day, p, e.get("verdict"))

    def _on_self_report(self, e: dict, day: str, p: dict) -> None:
        self._tally_verdict(e, day, p, p.get("verdict"))

    def _on_ask(self, e: dict, day: str, p: dict) -> None:
        if (o := _obj(e)) and e.get("id") not in self.answered:
            title = self.look.title(o)
            self._add(
                e["ts"], day, "ask", o, title, detail=str(e.get("question") or ""), access="study"
            )

    def _on_taught(self, e: dict, day: str, p: dict) -> None:
        if (o := _obj(e)) and self.graded.get(o, "") < e["ts"]:
            summary = str(p.get("summary") or "")
            self._add(
                e["ts"],
                day,
                "taught",
                o,
                self.look.title(o),
                detail=summary,
                access="study",
                code=None if summary else {"id": "taught_untested"},
            )

    def _on_session_edge(self, e: dict, day: str, p: dict) -> None:
        if e.get("session"):
            self.sessions.setdefault(e["session"], {})[e["kind"]] = e

    def _from_source(self, page_id: str) -> tuple[str, str]:
        """("chat" or "added", its access) for a page by where it came from."""
        src = topics.page_source(self.look.notes[page_id].body).lower()
        return ("chat", "chat") if src in dashboard.CHATS else ("added", "note")

    def _on_change(self, e: dict, day: str, p: dict) -> None:
        if p.get("note") != "added" or not isinstance(p.get("change"), dict):
            return
        c = p["change"]
        i = str(c.get("id") or "")
        if i and i in self.look.notes and i not in self.added:
            self.added.add(i)
            kind, access = self._from_source(i)
            self._add(
                e["ts"],
                day,
                kind,
                i,
                self.look.title(i),
                detail=str(c.get("kind") or ""),
                access=access,
            )

    def _on_log(self, e: dict, day: str, p: dict) -> None:
        if (handle := self._BY_LOG.get(p.get("kind"))) is not None:
            handle(self, e, day, p)

    def _on_problem_status(self, e: dict, day: str, p: dict) -> None:
        if i := str(p.get("problem") or _obj(e) or ""):
            detail = str(p.get("status") or "")
            self._add(e["ts"], day, "problem", i, self.look.title(i), detail=detail, access="study")

    def _on_assessment_result(self, e: dict, day: str, p: dict) -> None:
        if i := str(p.get("assessment") or _obj(e) or ""):
            detail = " ".join(str(p[k]) for k in ("outcome", "score") if p.get(k) is not None)
            self._add(e["ts"], day, "result", i, self.look.title(i), detail=detail, access="study")

    def _on_chat_saved(self, e: dict, day: str, p: dict) -> None:
        if not p.get("auto"):
            self._on_chat_page(e, day, p)
            return
        for i in p.get("pages") or []:  # the automatic chat import: each page as an added one,
            if isinstance(i, str) and i in self.look.notes and i not in self.added:  # once
                self.added.add(i)
                detail = str(p.get("source") or "")
                self._add(e["ts"], day, "chat", i, self.look.title(i), detail=detail, access="chat")

    def _on_chat_learned(self, e: dict, day: str, p: dict) -> None:
        if not p.get("auto"):
            self._on_chat_page(e, day, p)

    def _on_chat_page(self, e: dict, day: str, p: dict) -> None:
        pages = [x for x in p.get("pages") or [] if isinstance(x, str)]
        title = str(p.get("title") or "")
        self._add(
            e["ts"],
            day,
            "chat",
            pages[0] if pages else None,
            title,
            detail=str(p.get("source") or ""),
            access="chat",
            aud=self._audience_of_pages(pages),
            code=None if title else {"id": "chat_untitled"},
        )

    # kind -> handler; a `log` event goes on by its payload's kind
    _BY_KIND = {
        "grade": _on_grade,
        "ask": _on_ask,
        "taught": _on_taught,
        "open": _on_session_edge,
        "close": _on_session_edge,
        "change": _on_change,
        "log": _on_log,
    }
    _BY_LOG = {
        "self_report": _on_self_report,
        "problem_status": _on_problem_status,
        "assessment_result": _on_assessment_result,
        "chat_saved": _on_chat_saved,
        "chat_learned": _on_chat_learned,
    }

    # ---- what the events gathered, and the other sources ----

    def _quiz_items(self) -> None:
        for (day, o), q in self.quiz.items():
            n = q["correct"] + q["partial"] + q["wrong"]
            code = {"id": "quiz", "right": q["correct"], "of": n, "partial": q["partial"]}
            self._add(q["ts"], day, "quiz", o, self.look.title(o), access="study", code=code)

    def _session_items(self) -> None:
        for s in self.sessions.values():
            e = s.get("close") or s["open"]
            mode = e.get("mode") or (s.get("open") or {}).get("mode")
            kind = (
                "study" if mode in STUDY_MODES else mode if mode in ("tidy", "harvest") else "chat"
            )
            self._add(
                e["ts"],
                str(e["day"]),
                "session",
                None,
                "",
                detail=str((s.get("close") or {}).get("summary") or ""),
                access="study",
                aud=Audience.CLOUD,
                code={"id": "session", "mode": kind},
            )

    def _recall_items(self) -> None:
        try:
            rows = recall_log.rows(self.vault)
        except (OSError, UnicodeDecodeError) as e:  # usage stats: the feed goes on without them
            log.warning("recall log not read: %s", e)
            rows = []
        for row in rows:
            q = row.get("query") if isinstance(row, dict) else None
            if not isinstance(q, str) or not isinstance(row.get("ts"), str):
                continue
            try:
                day = local_day(datetime.fromisoformat(row["ts"].replace("Z", "+00:00")))
            except ValueError:
                continue
            if day < self.start:
                continue
            ids = [x for x in row.get("ids") or [] if isinstance(x, str)]
            self._add(
                row["ts"],
                day,
                "research",
                ids[0] if ids else None,
                q,
                aud=self._audience_of_pages(ids),
                code={"id": "research", "n": len(ids)},
            )

    def _journal_items(self) -> None:
        for n in self.parts["notes"]["journal"]:
            if not self.start <= n.id <= self.day:
                continue
            for ln in n.body.splitlines():
                if m := _JOURNAL.match(ln):
                    hhmm = m.group(1) if m.group(1) != "—" else None
                    self._add(_ts(n.id, hhmm), n.id, "journal", n.id, m.group(2))

    def _dated_page_items(self) -> None:
        """Pages dated this week that no tool event added."""
        for i, n in self.look.notes.items():
            if n.kind in _NOT_ADDED or i in self.added:
                continue
            day = topics.page_date(i, n.fields, n.body)
            if self.start <= day <= self.day:
                kind, access = self._from_source(i)
                title = self.look.title(i)
                self._add(
                    _ts(day, None), day, kind, i, title, detail=n.kind, access=access, timed=False
                )


def _cap_per_group(items: list[dict]) -> list[dict]:
    """`items` with at most PER_GROUP of one kind for one subject, audience and day."""
    count: dict[tuple, int] = {}
    out = []
    for i in items:
        k = (i["day"], i["kind"], (i["subject"] or {}).get("id"), i["_aud"])
        count[k] = count.get(k, 0) + 1
        if count[k] <= PER_GROUP:
            out.append(i)
    return out


def _feed(vault: Vault, data: dict, parts: dict, day: str) -> list[dict]:
    """Every feed item of the last WEEK_DAYS days, newest first, each with its audience."""
    return _FeedBuilder(vault, data, parts, day).build()


def _plan_steps(look: _Lookup, data: dict, states: dict, hidden: set, day: str) -> list[dict]:
    """The plan's items, then the due reviews the plan had no room for."""
    steps = []
    for i in data["today"]:
        title = plain(i["title"], 200)  # note text (a track's or a step's title)
        if i["kind"] == "refresh" and i["why"].startswith("due "):
            steps.append({**i, "title": title, "why": "", "why_code": "due_review"})
        else:  # a why can be note text (a track's title): plain, as Home serves it
            steps.append({**i, "title": title, "why": plain(i["why"], 120)})
    planned = {i["id"] for i in steps}
    for c in sorted(states):
        if (
            c not in planned
            and c not in hidden
            and c in look.catalog.entries
            and look.audience(c) is Audience.CLOUD
            and planner.is_due(states[c], day)
        ):
            steps.append(
                {
                    "kind": "review",
                    "id": c,
                    "title": look.title(c),
                    "state": states[c].state,
                    "why": "",
                    "why_code": "due_review",
                }
            )
    return steps


def _latest_study(look: _Lookup, events: list[dict]) -> dict:
    """Subject id -> its latest study event's ts (taught, asked, graded, self-report)."""
    last: dict = {}
    for e in events:
        p = pl if isinstance(pl := e.get("payload"), dict) else {}
        k = e.get("kind")
        # a page edit or an AI app saving a note is not study: it must not reorder Next up
        study = k in ("taught", "ask", "grade") or (k == "log" and p.get("kind") == "self_report")
        if not study:
            continue
        i = _obj(e) or (str(p["concept"]) if p.get("concept") else None)
        if i and (s := look.subject(i)):
            last[s["id"]] = max(last.get(s["id"], ""), e.get("ts", ""))
    return last


def _stabilities_by_subject(look: _Lookup, states: dict, hidden: set) -> dict:
    """Subject id -> FSRS stabilities (days) of its shown concepts."""
    sharp: dict = {}
    for c, st in states.items():
        if (
            st.stability is not None
            and c not in hidden
            and c in look.catalog.entries
            and look.audience(c) is Audience.CLOUD
            and (subj := look.subject(c))
        ):
            sharp.setdefault(subj["id"], []).append(st.stability)
    return sharp


def _commitments(vault, parts: dict, day: str) -> dict:
    """Home's goal evidence board and said-versus-did rows: folded here from the live events and
    the notes, never stored. A private or missing goals page gives an empty board."""
    evs = live(parts["events"])
    try:
        goals = vault.read("me", "goals")
    except VaultError:  # no goals page yet, or one that does not parse
        goals = None
    text = "" if goals is None or is_private(goals) else goals.body
    return {
        "goal_board": goal_board.board(text, evs, day),
        "said_did": said_did.fold(vault, evs, day),
    }


def _reviewed_today(parts: dict, day: str) -> int:
    """How many concepts were graded today (a fact about today, never a streak): a fold over the
    events, derived at each build and stored nowhere. A private concept is not counted."""
    return len(
        {
            o
            for e in live(parts["events"])
            if e.get("kind") == "grade"
            and e.get("day") == day
            and (o := _obj(e))
            and o not in parts["hidden"]
        }
    )


def _next_up(data: dict, parts: dict, day: str) -> list[dict]:
    """Subjects by their latest activity, each with its next steps: the plan's items, then
    the due reviews the plan had no room for; no dates. Private subjects are left out. Each
    subject's `keep` is its stays-sharp line (`_keep`) over its shown concepts."""
    look = _Lookup(data, parts)
    states, hidden = parts["states"], parts["hidden"]
    steps = _plan_steps(look, data, states, hidden, day)
    last = _latest_study(look, parts["events"])
    sharp = _stabilities_by_subject(look, states, hidden)
    groups: dict = {}
    for s in steps:
        subj = look.subject(s["id"])
        sid = (subj or {}).get("id")
        g = groups.setdefault(
            sid, {"subject": subj, "items": [], "keep": _keep(sharp.get(sid, [])) if subj else None}
        )
        if len(g["items"]) < NEXT_ITEMS:
            g["items"].append(s)
    order = sorted(
        groups.values(), key=lambda g: last.get((g["subject"] or {}).get("id"), ""), reverse=True
    )  # stable: subjects never touched keep the plan's order
    return order[:NEXT_SUBJECTS]


def _keep(stabilities: list[float]) -> dict:
    """A subject's stays-sharp line: the median FSRS stability of its concepts, the days until
    recall falls to 9 in 10 (R(S) = 0.9 by definition), or no number with fewer than KEEP_MIN
    of them. `unit` ("few", "under_day", "days", "weeks", "months") and `v` are what the page
    words; `days` and `n` stay in the data."""
    n = len(stabilities)
    if n < KEEP_MIN:
        return {"n": n, "days": None, "unit": "few", "v": 0}
    d = statistics.median(stabilities)
    if d < 1:
        unit, v = "under_day", 0
    elif d < 14:
        unit, v = "days", round(d)
    elif d < 63:
        unit, v = "weeks", round(d / 7)
    else:
        unit, v = "months", round(d / 30)
    return {"n": n, "days": round(d, 1), "unit": unit, "v": v}


def _brain_diff(old: dict, new: dict) -> dict:
    """Node ids added, removed, and kept but moved or restyled (place, lobe, depth, embedded,
    weight) between two brain blobs."""

    def cols(b):
        n = b["nodes"]
        lobes = [x["id"] for x in b["lobes"]]
        arr = {
            k: np.frombuffer(base64.b64decode(n[k]), t).reshape(-1, w)
            for k, t, w in (
                ("xyz", "<f4", 3),
                ("depth", "<f4", 1),
                ("embedded", "u1", 1),
                ("weight", "<f4", 1),
            )
        }
        lobe = np.frombuffer(base64.b64decode(n["lobe"]), "<u2")  # 65535: a stem site, no lobe
        return (
            {i: k for k, i in enumerate(n["ids"])},
            arr,
            [lobes[k] if k < len(lobes) else None for k in lobe.tolist()],
        )

    (oi, oa, ol), (ni, na, nl) = cols(old), cols(new)
    both = [i for i in ni if i in oi]
    a = np.array([oi[i] for i in both], np.int64)
    b = np.array([ni[i] for i in both], np.int64)
    moved = np.zeros(len(both), bool)
    for k in oa:
        if len(both):
            moved |= (oa[k][a] != na[k][b]).any(1)
    return {
        "added": [i for i in ni if i not in oi],
        "removed": [i for i in oi if i not in ni],
        "changed": [i for k, i in enumerate(both) if moved[k] or ol[a[k]] != nl[b[k]]],
    }
