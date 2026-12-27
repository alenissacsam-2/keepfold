"""Rollup pages: one compact page per ISO week, month and year that holds anything, built by
code only, so the local Chat model and recall answer "what did I do in March / last week / in
2025" from one page instead of hundreds of passages.

Each page counts, per source, what Keepfold holds for its days and lists the top items: notes and
saved AI chats written or changed (`chat._pages_in`, linked as [[id]]), journal lines, study
events per concept with their verdicts (event counts, never levels), and the most visited sites
by days visited (`chat_facts._visits`). Month and year pages also list their weeks or months.
A week page fits WEEK_MAX characters in fixed sections (`render_week`): totals and
hubs; projects and decisions; themes and searches; people (person pages its pages link to) and
calendar (the calendar import's events dated in the week); learning and journal.

Privacy: a public page (`rollups/rollup-2026-11.md`) holds only what non-private surfaces show:
no private notes or journals, no hidden subjects (`planner.hidden`). Private or local-only
browsing never reaches any rollup page (the store's own verdict; Chat reads it live). A period
with private notes, journals or hidden subjects gets a second page, `rollup-2026-11-private.md`
with `private: true`, holding only that material: the index keeps it out, so only the local
model under Chat's private switch reads it.

Writes go through `keepfold.vault`; a page is rewritten only when its text changes, and the text
is a pure function of the items. `run` skips the whole pass when a stamp of the inputs (event,
note and store files, the catalog and the config) and of the rollup pages is unchanged. No model
is ever loaded or called."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from datetime import date, timedelta

from keepfold import chat, chat_facts, chat_study, derived, localstate, planner, render
from keepfold.catalog import CATALOG, Catalog
from keepfold.events import EventLog
from keepfold.vault import Vault, VaultError

KIND = "rollup"
STAMP = ".keepfold/rollups.json"
FORMAT = 2  # part of the stamp (2: the week pages): a new page format rebuilds every page once
TOP = 5  # items listed per section
CUT = 60  # characters of a title or journal line
SOURCES = ("notes", "chats", "journal", "study", "browsing")
NOUN = {
    "notes": "note",
    "chats": "saved AI chat",
    "journal": "journal line",
    "study": "study event",
    "browsing": "visit",
}
HEAD = {
    "notes": "Notes",
    "chats": "Saved AI chats",
    "journal": "Journal",
    "study": "Study",
    "browsing": "Browsing",
}
_INPUT_KINDS = (
    "note",
    "resource",
    "decision",
    "project",
    "loop",
    "journal",
    "domain",
    "area",
    "concept",
    "person",
)  # the pages read, and the ones whose private flag hides
# subjects; a person page's name links the week's people
WEEK_MAX = 1600  # a week page's characters; lists are cut, never padded
WEEK_ROWS = 4  # rows per list on a week page before the cut
_CALENDAR = re.compile(r"^Source: Calendar · Date: ", re.MULTILINE)  # sources' month page header
_EVENT = re.compile(r"^- (\d{4}-\d\d-\d\d)\b.*$", re.MULTILINE)
_LINK = re.compile(r"\[\[([^\]|#]+)")


# ---- the items ---------------------------------------------------------------------------------


def _person_pages(vault: Vault) -> tuple[dict[str, str], dict[str, re.Pattern]]:
    """({id: title} of the person pages, {id: pattern} of those whose title (4+ characters) a
    page can name in its text)."""
    with chat._INDEX_LOCK:  # person pages of the shared index (a private one is not in it)
        people = {
            i: n["title"] for i, n in chat._index(vault)._notes.items() if n["kind"] == "person"
        }
    named = {
        i: re.compile(rf"(?<!\w){re.escape(t)}(?!\w)") for i, t in people.items() if len(t) >= 4
    }
    return people, named


def _people_items(
    day: str, id_: str, body: str, private: bool, *, people: dict, named: dict
) -> list[tuple]:
    """The person pages that `body` links to or names, as items of `day`, not the page itself."""
    met = {m[1].strip() for m in _LINK.finditer(body)} & people.keys()
    return [
        (day, "people", p, people[p], 1, "", private)
        for p in sorted(met | {i for i, rx in named.items() if rx.search(body)})
        if p != id_
    ]


def _page_items(page: tuple, lo: str, hi: str, people: dict, named: dict) -> list[tuple]:
    """The items one page gives: a journal's lines, or the page itself (a calendar page: its
    events, each on its own day, for the week pages); then the people its text links or names."""
    day, kind, id_, title, body, is_chat, private, _ = page
    if kind == "journal":
        lines = [ln for ln in body.splitlines() if chat._JOURNAL_LINE.match(ln)]
        own = [(day, "journal", ln[2:].strip(), "", 1, "", private) for ln in lines]
        return own + _people_items(day, id_, "\n".join(lines), private, people=people, named=named)
    calendar = _CALENDAR.search(body[:2000])  # extra: the kind, "calendar" for a calendar page
    source = "chats" if is_chat else "notes"
    own = [(day, source, id_, title, 1, "calendar" if calendar else kind, private)]
    if calendar:
        return own + [
            (m[1], "calendar", m[0][2:].strip(), "", 1, "", private)
            for m in _EVENT.finditer(body)
            if lo <= m[1] <= hi
        ]
    return own + _people_items(day, id_, body, private, people=people, named=named)


def _browsing_items(vault: Vault, lo: str, hi: str) -> list[tuple]:
    """Visible browsing only: private or local-only sites never reach a page outside the store
    (Chat reads them live under its private switch)."""
    _, visits = chat_facts._visits(vault, lo, hi, {"browsing": True}, [], lambda _h: True)
    return [(d, "browsing", site, site, n, "", False) for d, _ts, _s, _t, n, _m, site in visits]


def _study_concept(event: dict, lo: str, hi: str, voided: set) -> str | None:
    """The concept id a study event is about, or None when it is not a counted study event."""
    obj, day = str(event.get("object") or ""), str(event.get("day") or "")
    if (
        not obj.startswith("concept:")
        or not lo <= day <= hi
        or event.get("id") in voided
        or event.get("kind") in chat_facts.BOOKKEEPING
    ):
        return None
    return obj[8:]


def _study_items(vault: Vault, lo: str, hi: str) -> list[tuple]:
    """One item per study event on a concept in [lo, hi], extra its verdict; private when its
    concept (or one it also touches) is a hidden subject."""
    catalog = Catalog.load(vault)
    hide = planner.hidden(vault, catalog)
    events = list(EventLog(vault).iter_events())
    voided = {e.get("ref") for e in events if e.get("kind") == "void"}
    out = []
    for ev in events:
        concept = _study_concept(ev, lo, hi, voided)
        if concept is None:
            continue
        entry = catalog.entries.get(concept)
        title = chat_study._title(entry.title if entry else concept) or concept
        also = ev.get("also") or []
        private = concept in hide or any(str(a).split(":", 1)[-1] in hide for a in also)
        out.append(
            (
                str(ev.get("day") or ""),
                "study",
                concept,
                title,
                1,
                str(ev.get("verdict") or ""),
                private,
            )
        )
    return out


def _items(vault: Vault, lo: str, hi: str) -> list[tuple]:
    """Every dated item in [lo, hi]: (day, source, key, label, n, extra, private). Notes and
    chats: key the page id; journal: the line; study: the concept id, extra the verdict;
    browsing: key the site, n its visits that day."""
    people, named = _person_pages(vault)
    out = []
    for page in chat._pages_in(vault, lo, hi, {"notes": True, "chats": True, "private": True}):
        out += _page_items(page, lo, hi, people, named)
    out += _browsing_items(vault, lo, hi)
    return out + _study_items(vault, lo, hi)


# ---- the periods -------------------------------------------------------------------------------


def _periods(day: str) -> list[tuple[str, str, str, str]]:
    """(id, unit, first day, last day) of the week, month and year holding `day`."""
    d = date.fromisoformat(day)
    y, w, _ = d.isocalendar()
    mon = d - timedelta(days=d.weekday())
    nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return [
        (f"rollup-{y}-w{w:02d}", "week", mon.isoformat(), (mon + timedelta(days=6)).isoformat()),
        (f"rollup-{day[:7]}", "month", day[:8] + "01", (nxt - timedelta(days=1)).isoformat()),
        (f"rollup-{day[:4]}", "year", day[:4] + "-01-01", day[:4] + "-12-31"),
    ]


def _title(id_: str, unit: str, lo: str, hi: str) -> str:
    a, b = date.fromisoformat(lo), date.fromisoformat(hi)
    if unit == "year":
        return f"{a.year} in review"
    if unit == "month":
        return f"{a:%B %Y}"
    return (
        f"Week {int(id_.rsplit('w', 1)[1])} of {id_.split('-')[1]} "
        f"({a.day} {a:%b} to {b.day} {b:%b %Y})"
    )


# ---- the page ---------------------------------------------------------------------------------


def _esc(text: str) -> str:
    """A title or journal line for a page: escaped and cut to CUT characters."""
    return render.esc(text, CUT)


def _totals(its: list) -> dict:
    """{source: how many items} for the counted SOURCES the items hold, in SOURCES order."""
    by: Counter = Counter()
    for it in its:
        by[it[1]] += it[4]
    return {s: by[s] for s in SOURCES if by[s]}


def _say(by: dict) -> str:
    """The counts of `_totals` as a sentence part: "2 notes, 1 visit"."""
    return ", ".join(chat_study._plural(n, NOUN[s]) for s, n in by.items())


def _section_head(src: str, its: list) -> str:
    """A source's `##` heading with its count; browsing counts visits and distinct sites."""
    n = sum(it[4] for it in its)
    if src != "browsing":
        return f"## {HEAD[src]} ({n})"
    sites = chat_study._plural(len({it[2] for it in its}), "site")
    return f"## {HEAD[src]} ({chat_study._plural(n, 'visit')}, {sites})"


def _section(src: str, its: list) -> list[str]:
    """A source's lines: its top TOP items and how many more."""
    rows, more = _rows(src, its, TOP)
    return [_section_head(src, its), *rows, *([f"- and {more} more"] if more > 0 else []), ""]


def _page_rows(src: str, its: list, top: int) -> tuple[list[str], int]:
    """Notes, chats or people: each page once, at its last day; the newest `top` rows."""
    seen = {}
    for it in sorted(its, key=lambda it: (it[0], it[2])):
        seen[it[2]] = it  # a page once, at its day
    rows = [
        f"- {it[0] + ' ' if src != 'people' else ''}[[{it[2]}]] {_esc(it[3])}"
        for it in list(seen.values())[-top:]
    ]
    return rows, len(seen) - len(rows)


def _line_rows(src: str, its: list, top: int) -> tuple[list[str], int]:
    """Journal lines or calendar events: the last `top` by day."""
    picked = sorted(its, key=lambda it: (it[0], it[2]))[-top:]
    rows = [
        f"- {it[0]} {_esc(chat_study._title(it[2]))}" if src == "journal" else f"- {_esc(it[2])}"
        for it in picked
    ]
    return rows, len(its) - len(rows)


def _study_row(concept: str, name: str, verdicts: Counter, days: int) -> str:
    """One concept's study line: event count, days and the verdicts that were given."""
    said = ", ".join(f"{verdicts[k]} {k}" for k in ("correct", "partial", "wrong") if verdicts[k])
    n = chat_study._plural(sum(verdicts.values()), "event")
    return f"- [[{concept}]] {_esc(name)}: {n} on {chat_study._plural(days, 'day')}" + (
        f" ({said})" if said else ""
    )


def _study_rows(src: str, its: list, top: int) -> tuple[list[str], int]:
    """Concepts by how many study events they had, then by id."""
    per: dict = defaultdict(Counter)
    names, days = {}, defaultdict(set)
    for it in its:
        per[it[2]][it[5] or "other"] += 1
        names[it[2]] = it[3]
        days[it[2]].add(it[0])
    order = sorted(per, key=lambda c: (-sum(per[c].values()), c))
    rows = [_study_row(c, names[c], per[c], len(days[c])) for c in order[:top]]
    return rows, len(order) - len(rows)


def _site_rows(src: str, its: list, top: int) -> tuple[list[str], int]:
    """Browsing: sites by days visited, then visits."""
    visits, days = Counter(), defaultdict(set)
    for it in its:
        visits[it[2]] += it[4]
        days[it[2]].add(it[0])
    order = sorted(visits, key=lambda s: (-len(days[s]), -visits[s], s))
    rows = [
        f"- {_esc(s)}: {chat_study._plural(len(days[s]), 'day')}, "
        f"{chat_study._plural(visits[s], 'visit')}"
        for s in order[:top]
    ]
    return rows, len(order) - len(rows)


# the row builder of each source; browsing is the one left over
_ROW_BUILDERS = {
    "notes": _page_rows,
    "chats": _page_rows,
    "people": _page_rows,
    "journal": _line_rows,
    "calendar": _line_rows,
    "study": _study_rows,
}


def _rows(src: str, its: list, top: int) -> tuple[list[str], int]:
    """A source's top `top` rows and how many more it has."""
    return _ROW_BUILDERS.get(src, _site_rows)(src, its, top)


def _head(period: tuple[str, str, str, str], private: bool, *, up: str | None) -> list[str]:
    """The front matter, title and "Built by" line every rollup page starts with; `period`:
    (id, unit, first day, last day), as `_periods`."""
    id_, unit, lo, hi = period
    title = _title(id_, unit, lo, hi) + (": private items" if private else "")
    fm = [
        f"title: {json.dumps(title)}",
        f"kind: {KIND}",
        f"period: {unit}",
        f"date: {lo}",
        f"end: {hi}",
    ] + (["private: true"] if private else [])
    return [
        "---",
        *fm,
        "---",
        f"# {title}",
        "",
        *([f"Up: [[{up}]]", ""] if up else []),
        "Built by Keepfold from your data: counts and titles only, written by code, no model."
        + (" Private material only; the public page leaves it out." if private else ""),
        "",
    ]


def _active_line(days: list[str]) -> str:
    """ "Active on 3 days, first ..., last ...": `days` sorted, not empty."""
    return f"- Active on {chat_study._plural(len(days), 'day')}, first {days[0]}, last {days[-1]}"


# a week page's fixed sections, each (heading, its lists in order)
WEEK_SECTIONS = (
    ("Totals and hubs", ("browsing",)),
    ("Projects and decisions", ("decisions",)),
    ("Themes and searches", ("notes", "chats")),
    ("People and calendar", ("people", "calendar")),
    ("Learning and journal", ("study", "journal")),
)


def _week_lists(its: list) -> dict[str, list]:
    """{list name: [its rows, how many more]} for every list of WEEK_SECTIONS, WEEK_ROWS each."""
    by = defaultdict(list)
    for it in its:
        src = "decisions" if it[1] == "notes" and it[5] in ("project", "decision") else it[1]
        if not (src == "notes" and it[5] == "calendar"):  # its events are listed instead
            by[src].append(it)
    return {
        src: list(_rows("notes" if src == "decisions" else src, by[src], WEEK_ROWS))
        for _, srcs in WEEK_SECTIONS
        for src in srcs
    }


def _week_text(head: list[str], lists: dict, totals: str, days: list[str]) -> str:
    """The week page for the lists as they stand now."""
    out = list(head)
    for name, srcs in WEEK_SECTIONS:
        out.append(f"## {name}")
        if name == "Totals and hubs":
            out += [f"- {totals or 'nothing counted'}", _active_line(days)]
        rows = [
            r
            for s in srcs
            for r in [*lists[s][0], *([f"- and {lists[s][1]} more"] if lists[s][1] > 0 else [])]
        ]
        out += rows or ([] if name == "Totals and hubs" else ["- none"])
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def render_week(
    id_: str, lo: str, hi: str, its: list, private: bool, *, up: str | None = None
) -> str:
    """A week page in WEEK_SECTIONS, at most WEEK_MAX characters: each list starts at
    WEEK_ROWS rows and the longest loses its last row until the page fits ("- and N more").
    Totals and hubs: the counts, the active days and the most visited sites; projects and
    decisions: project and decision pages; themes and searches: the other notes and saved AI
    chats; people: person pages the week's pages link to; calendar: the events dated in it.
    Every row comes from the items: an empty list says "none", nothing is padded."""
    lists = _week_lists(its)
    head = _head((id_, "week", lo, hi), private, up=up)
    days, totals = sorted({it[0] for it in its}), _say(_totals(its))
    page = _week_text(head, lists, totals, days)
    while len(page) > WEEK_MAX:
        src = max(lists, key=lambda s: len(lists[s][0]))
        if not lists[src][0]:
            break
        lists[src][0].pop(-1 if src in ("study", "browsing") else 0)  # the least or oldest
        lists[src][1] += 1
        page = _week_text(head, lists, totals, days)
    return page


def render_page(
    period: tuple[str, str, str, str],
    its: list,
    private: bool,
    *,
    parts: list | None = None,
    up: str | None = None,
) -> str:
    """The page text for one month or year variant: a pure function of its arguments. `period`:
    (id, unit, first day, last day), as `_periods`; `parts`: (id, items) of the weeks of a
    month or the months of a year, each listed with its totals."""
    id_, unit, lo, hi = period
    days = sorted({it[0] for it in its})
    lines = [
        *_head(period, private, up=up),
        f"- {_say(_totals(its))}",
        _active_line(days),
        "",
    ]
    if parts:
        lines.append("## " + ("Weeks" if unit == "month" else "Months"))
        lines += [f"- [[{pid}]]: {_say(_totals(pits))}" for pid, pits in parts]
        lines.append("")
    by = defaultdict(list)
    for it in its:
        by[it[1]].append(it)
    for src in SOURCES:
        if by[src]:
            lines += _section(src, by[src])
    return "\n".join(lines).rstrip() + "\n"


def _grouped(items: list) -> tuple[dict, dict]:
    """({(page id, private): its items}, {page id: (unit, first day, last day)}) over the
    week, month and year of every item. A month or year page needs a counted source; calendar
    events and people alone make only week pages (an upcoming exam's week)."""
    groups: dict = defaultdict(list)
    meta = {}
    for it in items:
        for pid, unit, lo, hi in _periods(it[0]):
            groups[pid, it[6]].append(it)
            meta[pid] = (unit, lo, hi)
    kept = {
        k: its
        for k, its in groups.items()
        if meta[k[0]][0] == "week" or any(it[1] in SOURCES for it in its)
    }
    return kept, meta


def _up_link(unit: str, lo: str, groups: dict) -> str | None:
    """The public page above a public week or month, when that page exists."""
    if unit == "year":
        return None
    up = _periods(lo)[1 if unit == "week" else 2][0]
    return up if (up, False) in groups else None


def _month_or_year(period: tuple, its: list, private: bool, up) -> str:
    """A month page (its weeks listed) or a year page (its months listed)."""
    unit = period[1]
    sub = 0 if unit == "month" else 1
    its = [it for it in its if it[1] in SOURCES]
    kids: dict = defaultdict(list)
    for it in its:
        kids[_periods(it[0])[sub][0]].append(it)
    return render_page(period, its, private, parts=sorted(kids.items()), up=up)


def build(items: list) -> dict[str, str]:
    """{page id: text} of every period variant that holds items."""
    groups, meta = _grouped(items)
    out = {}
    for (pid, private), its in groups.items():
        unit, lo, hi = meta[pid]
        up = None if private else _up_link(unit, lo, groups)
        name = pid + ("-private" if private else "")
        if unit == "week":
            out[name] = render_week(pid, lo, hi, its, private, up=up)
        else:
            out[name] = _month_or_year((pid, unit, lo, hi), its, private, up)
    return out


# ---- writing ----------------------------------------------------------------------------------


def _listing(vault: Vault, inputs: bool) -> list:
    """The input files (`inputs`), else the rollup pages, as (name, mtime_ns, size) listings,
    as the home's version stamp reads them: cheap, no file is opened."""
    from keepfold import home, taint
    from keepfold.browse import store

    r = str(vault.root)
    if not inputs:
        return sorted(x for d in Vault.dirs(KIND) for x in home._md(os.path.join(r, d)))
    db = str(localstate.at(vault.root, store.PATH))
    return [
        FORMAT,
        sorted(home._events(r)),
        home._stat(os.path.join(r, CATALOG)),
        home._stat(db),
        home._stat(db + "-wal"),
        home._stat(str(taint._config_path())),
        *(
            sorted(x for d in Vault.dirs(k) for x in home._md(os.path.join(r, *d.split("/"))))
            for k in _INPUT_KINDS
        ),
    ]


def _stamp(inputs: list, pages: list) -> str:
    """A short hash of the input listing and the rollup pages listing."""
    return hashlib.sha256(repr([inputs, pages]).encode()).hexdigest()[:32]


def _read_stamp(vault: Vault) -> dict:
    """The saved stamp ({stamp, since}), or {} when it is absent or unreadable."""
    try:
        return json.loads((vault.root / STAMP).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}


def _first_day(since: str | None) -> str:
    """The first day `run` writes for: `since`'s month start, else chat_facts.FIRST_DAY."""
    first = f"{since}-01" if since else chat_facts.FIRST_DAY
    if since:
        try:
            date.fromisoformat(first)
        except ValueError:
            raise VaultError("invalid_argument", "--since must be a month like 2026-03.") from None
    return first


def _write_page(vault: Vault, path, text: str) -> str:
    """Write one page unless it already holds `text`: "kept", "written", or "skipped" for a
    title that looks like a key (that page waits for an edit)."""
    try:
        if path.read_bytes().decode("utf-8") == text:
            return "kept"
    except OSError:
        pass
    try:
        vault.write_text(path, text)
    except VaultError as e:
        if e.code != "secret_detected":
            raise
        return "skipped"
    return "written"


def _write_pages(vault: Vault, folder, pages: dict[str, str], first: str) -> Counter:
    """Write every page of `pages` whose period ends on or after `first`; counts by outcome. A
    page a forget flagged (`derived`) and that is written again rests on its pages anew: a link
    event clears the flag."""
    done: Counter = Counter()
    flagged = set(derived.flagged(EventLog(vault).iter_events()))
    for name, text in sorted(pages.items()):
        if _end(text) >= first:
            done[out := _write_page(vault, folder / f"{name}.md", text)] += 1
            if out == "written" and f"{folder.name}/{name}" in flagged:
                derived.link(vault, f"{folder.name}/{name}", derived.listed(text), "rollup")
    return done


def _remove_stale(vault: Vault, folder, pages: dict[str, str], first: str) -> int:
    """Remove the rollup pages in range whose period holds nothing now; how many."""
    removed = 0
    for path in sorted(folder.glob("rollup-*.md")) if folder.is_dir() else []:
        if path.stem not in pages and _end_of(path) >= first:
            vault.remove(path)
            removed += 1
    return removed


def run(vault: Vault, since: str | None = None) -> dict | None:
    """Write the rollup pages whose text changed and remove the ones whose period holds nothing
    now; `since` ("YYYY-MM") limits both to periods ending on or after that month's first day.
    {written, removed, kept} counts, or None when the stamp says nothing changed."""
    first = _first_day(since)
    old = _read_stamp(vault)
    inputs = _listing(vault, True)  # before reading: a change during the run is seen next time
    covered = old.get("since") is None or bool(since and old["since"] <= since)
    if covered and old.get("stamp") == _stamp(inputs, _listing(vault, False)):
        return None
    # a year page needs the whole year, and a week may start in the year before
    jan = date(int(first[:4]), 1, 1)
    lo = (jan - timedelta(days=jan.weekday())).isoformat() if since else first
    pages = build(_items(vault, lo, "9999-12-31"))

    folder = vault.root / vault.home(KIND)
    done = _write_pages(vault, folder, pages, first)
    removed = _remove_stale(vault, folder, pages, first)
    stamp = _stamp(inputs, _listing(vault, False))
    vault.write_text(vault.root / STAMP, json.dumps({"stamp": stamp, "since": since}))
    return {"written": done["written"], "kept": done["kept"], "removed": removed}


def _end(text: str) -> str:
    """The `end:` day of a rollup page's front matter."""
    return next(ln[5:].strip() for ln in text.splitlines() if ln.startswith("end: "))


def _end_of(path) -> str:
    """The last day of a rollup page's period, from its file; '9999' (always in range) when it
    cannot be read."""
    try:
        return _end(path.read_text(encoding="utf-8"))
    except OSError, StopIteration, UnicodeDecodeError:
        return "9999"
