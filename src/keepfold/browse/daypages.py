"""The browse brain's day pages and index pages: their text and their writing.

`write_day` rebuilds one day's pages from all its items: the public page (the owner's topic
hubs with time and counts, never a site, a title or a search) and the private page (every kept
item). `write_index` rebuilds the two index pages from the day pages on disk. The public pages
and the public index exist only with `browse.visible_to_claude`; the private pages sit in
`browse/private/`, which the index, the dashboard and the chats never list. Every write goes
through `keepfold.vault`, and text from the browser goes through `render.esc`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo

from keepfold.browse.placement import public
from keepfold.browse.privacy import Kept
from keepfold.render import esc
from keepfold.vault import PRIVATE_BROWSE_DIR, Vault, VaultError, _dump_fm, _to_yaml, secret_pattern

log = logging.getLogger(__name__)

DIR, PRIVATE_DIR = "browse", PRIVATE_BROWSE_DIR
INDEX_ID, PRIVATE_INDEX_ID = "browse-index", "browse-private-index"
SHOWN, SITES, INDEX_SITES, SEARCHES = 20, 10, 30, 50  # lines a page or an index lists per part
SUMMARY_TITLES = 15  # hub names a public page's one-line summary may hear
DAY_TITLES = 60  # page titles a private summary may hear
SESSION_GAP = 30 * 60  # a browsing session ends after this long with no visit
SUMMARY_HEAD = "What I was into: "

_DUR = re.compile(r"^(?:(\d+) h)?\s*(?:(\d+) min)?$")
_SITE = re.compile(r"^- ([a-z0-9.-]+) · (.+)$")
_DAY_FILE = re.compile(r"^browse-(\d{4}-\d{2}-\d{2})\.md$")
_PDAY_FILE = re.compile(r"^browse-private-(\d{4}-\d{2}-\d{2})\.md$")
_HUB_LINE = re.compile(r"^- \[\[([^\]|]+)\]\] · ([^·]+?)(?: · |$)")


@dataclass
class Item:
    """One kept visit, as the day pages read it."""

    day: str
    start: datetime
    secs: float
    k: Kept
    excerpt: str = ""
    channel: str = ""
    browser: str = ""  # the Visit's source: a browser, "extension" or "takeout/…"


def _dur(secs: float) -> str:
    """Seconds as "5 min", "2 h" or "1 h 5 min" (at least a minute)."""
    minutes = max(1, round(secs / 60))
    hours, minutes = divmod(minutes, 60)
    return (
        f"{minutes} min" if not hours else f"{hours} h {minutes} min" if minutes else f"{hours} h"
    )


def _secs(text: str) -> float:
    """`_dur`'s text back to seconds; 0 when it is not one."""
    m = _DUR.match(text.strip())
    return (int(m.group(1) or 0) * 60 + int(m.group(2) or 0)) * 60.0 if m else 0.0


# ---- the public page ----------------------------------------------------------------------


def _hub_rows(items: list[Item], where: dict) -> list[tuple[str, float, int, int, int]]:
    """[(hub id, seconds, pages, videos, searches)] over the public items, longest first.
    Searches add no time."""
    rows: dict[str, list] = {}
    for item in items:
        if not public(item, where):
            continue
        row = rows.setdefault(where[(item.k.url, False)][1], [0.0, set(), set(), set()])
        if item.k.search:
            row[3].add(item.k.search)
        else:
            row[0] += item.secs
            (row[2] if item.k.video else row[1]).add(item.k.video or item.k.url)
    out = [
        (hub, secs, len(pages), len(videos), len(terms))
        for hub, (secs, pages, videos, terms) in rows.items()
    ]
    return sorted(out, key=lambda r: (-r[1], r[0]))


def _counts(pages: int, videos: int, searches: int) -> str:
    """ "3 pages, 1 video": the non-zero counts, each with its noun."""
    return ", ".join(
        f"{n} {w if n == 1 else pl}"
        for n, w, pl in (
            (pages, "page", "pages"),
            (videos, "video", "videos"),
            (searches, "search", "searches"),
        )
        if n
    )


def _hub_lines(rows: list, others: int) -> list[str]:
    """One line per hub (link, time, counts), then how many pages sat under no hub."""
    out = [
        f"- [[{hub}]] · " + (f"{_dur(secs)} · " if secs else "") + _counts(pages, videos, terms)
        for hub, secs, pages, videos, terms in rows
    ]
    return out + ([f"- {others} other page{'s' if others > 1 else ''}"] if others else [])


def public_body(day: str, rows: list, others: int, summary: str) -> str:
    """The public day page: the owner's own topic hubs as links with time and counts, the
    number of other pages, and nothing a site, a title or a search wrote."""
    out = [
        f"# Browsing {day}",
        "",
        f"Up: [[{INDEX_ID}]]",
        "",
        SUMMARY_HEAD + summary,
        "",
        "## Topics",
        *_hub_lines(rows, others),
        "",
        "Details are on the private page in Obsidian.",
    ]
    return "\n".join(out) + "\n"


# ---- the private page ---------------------------------------------------------------------


def _visited_pages(items: list[Item]) -> dict[tuple[str, bool], list]:
    """{(url, private): [title, host, seconds, visits]} over the non-search items, so a public
    and a private visit of one URL stay apart."""
    pages: dict[tuple[str, bool], list] = {}
    for item in items:
        if item.k.search:
            continue
        page = pages.setdefault((item.k.url, item.k.private), [item.k.title, item.k.host, 0.0, 0])
        page[0] = item.k.title or page[0]
        page[2] += item.secs
        page[3] += 1
    return pages


def _heading(kind: str, value: str, titles: dict[str, str]) -> str:
    """A section's heading: the hub's title, "Other: <label>", or the site without `www.`."""
    if kind == "hub":
        return titles.get(value, value)
    if kind == "other":
        return f"Other: {value}"
    return value.removeprefix("www.")


def _sections(items: list[Item], where: dict, titles: dict[str, str]):
    """[(heading, seconds, [(title, host, seconds, visits)])], longest first; a public and a
    private visit of one URL stay apart."""
    by_place: dict[tuple, list] = defaultdict(list)
    for (url, private), page in _visited_pages(items).items():
        by_place[where.get((url, private)) or where.get((url, True)) or ("site", page[1])].append(
            page
        )
    out = []
    for (kind, value), pages in by_place.items():
        pages.sort(key=lambda p: (-p[2], p[0], p[1]))
        out.append((_heading(kind, value, titles), sum(p[2] for p in pages), pages))
    out.sort(key=lambda s: (-s[1], s[0]))
    return out


def _summary_line(summary: str | None, sections: list) -> str:
    """What follows SUMMARY_HEAD on the private page: the model's `summary`, else the three
    longest headings."""
    if summary:
        return esc(summary, 200)
    top = ", ".join(
        f"{esc(head, 60) or 'untitled'} ({_dur(secs)})" for head, secs, _ in sections[:3]
    )
    return top or "nothing kept"


def _session_lines(sessions: list, tz: tzinfo | None) -> list[str]:
    """The "## Sessions" part: one heading per session, with the model's line when it has one."""
    out = ["## Sessions"]
    for start, end, line in sessions:
        out += ["", f"### {start.astimezone(tz):%H:%M}–{end.astimezone(tz):%H:%M}"]
        if line:
            out.append(esc(line, 200))
    return [*out, ""]


def _topic_lines(sections: list) -> list[str]:
    """The "## Topics" part: each section's pages, at most SHOWN, then how many more."""
    out = ["## Topics"]
    for head, secs, pages in sections:
        out += ["", f"### {esc(head, 80) or 'untitled'} · {_dur(secs)}"]
        for title, host, page_secs, visits in pages[:SHOWN]:
            site = host.removeprefix("www.")
            out.append(
                f"- {esc(title) or site} · {site} · {_dur(page_secs)}"
                + (f" · {visits} visits" if visits > 1 else "")
            )
        if len(pages) > SHOWN:
            out.append(f"- and {len(pages) - SHOWN} more")
    return out


def _search_lines(items: list[Item], tz: tzinfo | None) -> list[str]:
    """The "## Searches" part: each search once per engine, in order, at most SEARCHES."""
    lines, seen = [], set()
    for item in items:
        if item.k.search and (item.k.search, item.k.engine) not in seen:
            seen.add((item.k.search, item.k.engine))
            lines.append(
                f"- {item.start.astimezone(tz):%H:%M} · {esc(item.k.search)} · {item.k.engine}"
            )
    return ["", "## Searches", *(lines[:SEARCHES] or ["- none"])]


def _video_lines(items: list[Item], tz: tzinfo | None) -> list[str]:
    """The "## Videos" part: each video once, with its channel when it has a clean one."""
    videos: dict[str, list] = {}
    for item in items:
        if item.k.video:
            video = videos.setdefault(item.k.video, [item.start, item.k.title, 0.0, ""])
            video[1] = item.k.title or video[1]
            video[2] += item.secs
            video[3] = item.channel or video[3]
    lines = []
    for start, title, secs, channel in videos.values():
        channel = esc(channel, 60)
        lines.append(
            f"- {start.astimezone(tz):%H:%M} · {esc(title) or 'untitled'}"
            + (f" · {channel}" if channel else "")
            + f" · {_dur(secs)}"
        )
    return ["", "## Videos", *(lines or ["- none"])]


def _top_site_lines(items: list[Item]) -> list[str]:
    """The "## Top sites" part: the SITES with the most time."""
    time_on: Counter = Counter()
    for item in items:
        time_on[item.k.host.removeprefix("www.")] += item.secs
    top = sorted(time_on.items(), key=lambda x: (-x[1], x[0]))[:SITES]
    return ["", "## Top sites", *[f"- {host} · {_dur(secs)}" for host, secs in top]]


def private_body(
    day: str,
    items: list[Item],
    where: dict,
    titles: dict[str, str],
    tz: tzinfo | None = None,
    *,
    hub_lines: list[str] | None = None,
    summary: str | None = None,
    sessions: list | None = None,
) -> str:
    """The private day page: every kept item of the day, sensitive or not, as topics (by hub
    title, with no link), searches, videos and top sites. Text from the browser goes through
    `render.esc`. The one-line summary is the local LLM's `summary` when there is one, else
    rule-made from the headings; `sessions` [(start, end, LLM line or None)] go under
    "## Sessions". `hub_lines` (when no public page is written) go on top under "## Hubs"."""
    sections = _sections(items, where, titles)
    out = [
        "# Browsing " + day + " (private)",
        "",
        SUMMARY_HEAD + _summary_line(summary, sections),
        "",
    ]
    if hub_lines:
        out += ["## Hubs", *hub_lines, ""]
    if sessions:
        out += _session_lines(sessions, tz)
    out += _topic_lines(sections)
    out += _search_lines(items, tz)
    out += _video_lines(items, tz)
    out += _top_site_lines(items)
    return "\n".join(out) + "\n"


# ---- writing a day ------------------------------------------------------------------------


def _page_text(fields: dict, body: str) -> str:
    """A page's file text: front matter from `fields`, then `body`."""
    from ruamel.yaml.comments import CommentedMap

    fm = CommentedMap((k, _to_yaml(v)) for k, v in fields.items())
    return "---\n" + _dump_fm(fm, "\n") + "---\n" + body


def _old_summary(vault: Vault, path, inputs: str) -> str | None:
    """The local LLM's summary on the page as it stands when it was made from the same hubs,
    so a rebuild does not ask the LLM again (and stays the same)."""
    try:
        n = vault.read_path(path)
    except VaultError:
        return None
    if n.fields.get("browse_inputs") != inputs or n.fields.get("browse_llm") is not True:
        return None
    line = next((ln for ln in n.body.splitlines() if ln.startswith(SUMMARY_HEAD)), None)
    return line[len(SUMMARY_HEAD) :] if line else None


def _summary(
    runner, budget, names: list[str], cap: int = SUMMARY_TITLES, *, escape: bool = True
) -> str | None:
    """The local LLM's one line from `names`: the owner's own hub names for a public page
    (never a page title); page titles only for a private page."""
    if runner is None or not names or (budget is not None and not budget.ok()):
        return None
    got = runner.summarise(names[:cap], budget=budget)
    return (esc(got, 200) if escape else got) if got else None


def _sessions(items: list[Item]) -> list[list[Item]]:
    """The day's items split where nothing happened for SESSION_GAP (a visit's time counts)."""
    out: list[list[Item]] = []
    end = None
    for item in sorted(items, key=lambda i: i.start):
        if end is None or (item.start - end).total_seconds() >= SESSION_GAP:
            out.append([])
        out[-1].append(item)
        item_end = item.start + timedelta(seconds=item.secs)
        end = item_end if end is None or item_end > end else end
    return out


def _private_summaries(vault: Vault, path, items: list[Item], runner, budget):
    """The local LLM's private lines, from the page titles of the kept items (at most
    DAY_TITLES): (day line, [(session start, end, line)], {inputs hash: line}). Lines already
    on the page for the same titles are reused, so a rebuild does not ask again. Nothing at all
    when no line exists."""
    try:
        old = vault.read_path(path).fields.get("browse_llm")
    except VaultError:
        old = None
    old = old if isinstance(old, dict) else {}
    cache: dict[str, str] = {}

    def line(its: list[Item]) -> str | None:
        names = list(dict.fromkeys(i.k.title for i in its if i.k.title and not i.k.search))
        if not names:
            return None
        names = names[:DAY_TITLES]
        key = hashlib.sha256(json.dumps(names).encode()).hexdigest()[:16]
        got = old.get(key) if isinstance(old.get(key), str) else None
        got = got or _summary(runner, budget, names, DAY_TITLES, escape=False)
        if got:
            cache[key] = got
        return got

    day = line(items)
    sessions = [
        (s[0].start, max(i.start + timedelta(seconds=i.secs) for i in s), line(s))
        for s in _sessions(items)
    ]
    return (day, sessions, cache) if cache else (None, [], {})


def _put(vault: Vault, path, pid: str, fields: dict, body: str) -> str:
    """Write a page unless it is the same; a line that looks like a secret is left out, and a
    page the vault refuses is skipped ("failed"), never the run."""
    body = "\n".join(ln for ln in body.split("\n") if not secret_pattern(ln))
    text = _page_text(fields, body)
    old = path.read_bytes().decode("utf-8") if path.is_file() else None
    if old == text:
        return "same"
    try:
        vault.write_text(path, text)
    except VaultError as e:
        log.warning("browse: %s not written: %s", pid, e.code)
        return "failed"
    return "written"


def _write_public_day(
    vault: Vault,
    day: str,
    rows: list,
    others: int,
    titles: dict[str, str],
    *,
    runner,
    budget,
    visible: bool,
) -> str:
    """The day's public page: written, or removed when there is nothing to show or the owner
    has not made browsing visible. Returns `_put`'s word, or "removed" / "none"."""
    pid = f"browse-{day}"
    path = vault.root / DIR / f"{pid}.md"
    if not rows or not visible:
        return "removed" if vault.remove(path) else "none"
    inputs = hashlib.sha256(json.dumps([rows, others]).encode()).hexdigest()[:16]
    names = [titles.get(hub, hub) for hub, *_ in rows]
    summary = _old_summary(vault, path, inputs) or _summary(runner, budget, names)
    fields = {
        "id": pid,
        "title": f"Browsing {day}",
        "kind": "browse",
        "date": day,
        "browse_inputs": inputs,
    }
    if summary:
        fields["browse_llm"] = True
    fallback = ", ".join(
        esc(titles.get(hub, hub), 60) + (f" ({_dur(secs)})" if secs else "")
        for hub, secs, *_ in rows[:3]
    )
    return _put(vault, path, pid, fields, public_body(day, rows, others, summary or fallback))


def _write_private_day(
    vault: Vault,
    day: str,
    items: list[Item],
    where: dict,
    titles: dict[str, str],
    *,
    tz: tzinfo | None,
    runner,
    budget,
    hub_lines: list[str] | None,
) -> str:
    """The day's private page, removed when the day holds no item. Never shown to Claude, so
    it is the only page whose titles the local LLM hears."""
    pid = f"browse-private-{day}"
    path = vault.root / PRIVATE_DIR / f"{pid}.md"
    if not items:
        return "removed" if vault.remove(path) else "none"
    summary, sessions, cache = _private_summaries(vault, path, items, runner, budget)
    fields = {
        "id": pid,
        "title": f"Browsing {day} (private)",
        "kind": "browse",
        "date": day,
        "private": True,
    }
    if cache:
        fields["browse_llm"] = cache
    body = private_body(
        day, items, where, titles, tz, hub_lines=hub_lines, summary=summary, sessions=sessions
    )
    return _put(vault, path, pid, fields, body)


def write_day(
    vault: Vault,
    day: str,
    items: list[Item],
    where: dict,
    titles: dict[str, str],
    *,
    runner=None,
    budget=None,
    tz: tzinfo | None = None,
    visible: bool = False,
) -> dict[str, str]:
    """Rebuild the day's public and private pages from all its items; a page with nothing to
    show is removed. Public: topic hubs, time and counts only, and only when `visible`
    (browse.visible_to_claude); otherwise those lines top the private page and any public page
    goes. Private: every item. Returns
    {"public"/"private": "written"|"same"|"removed"|"none"|"failed"}."""
    rows = _hub_rows(items, where)
    others = len({i.k.url for i in items if not i.k.private and not public(i, where)})
    return {
        "public": _write_public_day(
            vault, day, rows, others, titles, runner=runner, budget=budget, visible=visible
        ),
        "private": _write_private_day(
            vault,
            day,
            items,
            where,
            titles,
            tz=tz,
            runner=runner,
            budget=budget,
            hub_lines=None if visible else _hub_lines(rows, others),
        ),
    }


# ---- the index pages ----------------------------------------------------------------------


def _days(folder, pattern: re.Pattern) -> list[tuple[str, str]]:
    """[(day, text)] of the day pages in `folder` whose file name matches `pattern`."""
    out = []
    for p in sorted(folder.glob("*.md")):
        if m := pattern.match(p.name):
            out.append((m.group(1), p.read_bytes().decode("utf-8", "replace")))
    return out


def _section_lines(text: str, heading: str) -> list[str]:
    """The lines of `text` under the `## ` heading `heading`, up to the next heading."""
    inside, out = False, []
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line == heading
        elif inside:
            out.append(line)
    return out


def _put_index(vault: Vault, path, fields: dict, lines: list[str]) -> bool:
    """Write an index page unless it is the same; True if it changed."""
    text = _page_text(fields, "\n".join(lines) + "\n")
    if path.is_file() and path.read_bytes().decode("utf-8") == text:
        return False
    vault.write_text(path, text)
    return True


def _days_and_hubs(pages: list[tuple[str, str]], heading: str, prefix: str) -> list[str]:
    """Index lines: months and days (newest first, linked by `prefix`), and the hubs by time
    summed from each page's hub lines under `heading`."""
    hub = defaultdict(lambda: [0, 0.0])
    for _, text in pages:
        for line in _section_lines(text, heading):
            if m := _HUB_LINE.match(line):
                hub[m.group(1)][0] += 1
                hub[m.group(1)][1] += _secs(m.group(2))
    days = sorted((d for d, _ in pages), reverse=True)
    out = ["## Days"]
    for month in sorted({d[:7] for d in days}, reverse=True):
        out += ["", f"### {month}", *[f"- [[{prefix}{d}]]" for d in days if d.startswith(month)]]
    top = sorted(hub.items(), key=lambda x: (-x[1][1], -x[1][0], x[0]))[:INDEX_SITES]
    return out + [
        "",
        "## Topics by time",
        *[f"- [[{h}]] · {n} day{'s' if n > 1 else ''} · {_dur(s)}" for h, (n, s) in top],
    ]


def _sites_returned_to(private_pages: list[tuple[str, str]]) -> list[str]:
    """The "## Sites I return to" lines: the sites on most days (then most time), summed from
    each private page's "## Top sites"."""
    site = defaultdict(lambda: [0, 0.0])
    for _, text in private_pages:
        for line in _section_lines(text, "## Top sites"):
            if m := _SITE.match(line):
                site[m.group(1)][0] += 1
                site[m.group(1)][1] += _secs(m.group(2))
    top = sorted(site.items(), key=lambda x: (-x[1][0], -x[1][1], x[0]))[:INDEX_SITES]
    return [
        "## Sites I return to",
        *[f"- {h} · {n} day{'s' if n > 1 else ''} · {_dur(s)}" for h, (n, s) in top],
    ]


def _write_public_index(vault: Vault, pages: list[tuple[str, str]], visible: bool) -> bool:
    """`browse/browse-index.md`; with no public day page, or when not `visible`, an old one goes."""
    path = vault.root / DIR / f"{INDEX_ID}.md"
    if not pages or not visible:
        return vault.remove(path)
    fields = {"id": INDEX_ID, "title": "Browsing", "kind": "browse"}
    return _put_index(
        vault, path, fields, ["# Browsing", "", *_days_and_hubs(pages, "## Topics", "browse-")]
    )


def _write_private_index(vault: Vault, pages: list[tuple[str, str]], visible: bool) -> bool:
    """`browse/private/browse-private-index.md`; with no private day page it goes. Not
    `visible`: it also holds the days and hubs, as there is no public index."""
    path = vault.root / PRIVATE_DIR / f"{PRIVATE_INDEX_ID}.md"
    if not pages:
        return vault.remove(path)
    lines = ["# Browsing (private)", ""]
    if not visible:
        lines += [*_days_and_hubs(pages, "## Hubs", "browse-private-"), ""]
    lines += _sites_returned_to(pages)
    fields = {
        "id": PRIVATE_INDEX_ID,
        "title": "Browsing (private)",
        "kind": "browse",
        "private": True,
    }
    return _put_index(vault, path, fields, lines)


def write_index(vault: Vault, *, visible: bool = False) -> bool:
    """`browse/browse-index.md` from the public day pages on disk: months and days, newest
    first, and the topic hubs by time (no site, no title). The sites returned to most go to
    the private index, `browse/private/browse-private-index.md`. Not `visible`: no public
    index (an old one goes) and the private index also gets the days and hubs. True if either
    changed."""
    public_days = _days(vault.root / DIR, _DAY_FILE)
    private_days = _days(vault.root / PRIVATE_DIR, _PDAY_FILE)
    changed = _write_public_index(vault, public_days, visible)
    return _write_private_index(vault, private_days, visible) or changed
