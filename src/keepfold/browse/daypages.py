"""Day pages and indexes of the browse brain"""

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

SHOWN, SITES, INDEX_SITES, SEARCHES = 20, 10, 30, 50
SUMMARY_TITLES = 15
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
    day: str
    start: datetime
    secs: float
    k: Kept
    excerpt: str = ""
    channel: str = ""
    browser: str = ""  # the Visit's source: a browser, "extension" or "takeout/…"


def _dur(secs: float) -> str:
    m = max(1, round(secs / 60))
    h, m = divmod(m, 60)
    return f"{m} min" if not h else f"{h} h {m} min" if m else f"{h} h"


def _secs(text: str) -> float:
    m = _DUR.match(text.strip())
    return (int(m.group(1) or 0) * 60 + int(m.group(2) or 0)) * 60.0 if m else 0.0


# ---- pages --------------------------------------------------------------------------------


def _hub_rows(items: list[Item], where: dict) -> list[tuple[str, float, int, int, int]]:
    """[(hub id, seconds, pages, videos, searches)] over the public items, longest first.
    Searches add no time."""
    rows: dict[str, list] = {}
    for i in items:
        if not public(i, where):
            continue
        r = rows.setdefault(where[(i.k.url, False)][1], [0.0, set(), set(), set()])
        if i.k.search:
            r[3].add(i.k.search)
        else:
            r[0] += i.secs
            (r[2] if i.k.video else r[1]).add(i.k.video or i.k.url)
    out = [(h, s, len(p), len(v), len(t)) for h, (s, p, v, t) in rows.items()]
    return sorted(out, key=lambda r: (-r[1], r[0]))


def _counts(pages: int, videos: int, searches: int) -> str:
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
    out = [
        f"- [[{h}]] · " + (f"{_dur(s)} · " if s else "") + _counts(p, v, t)
        for h, s, p, v, t in rows
    ]
    return out + ([f"- {others} other page{'s' if others > 1 else ''}"] if others else [])


def public_body(day: str, rows: list, others: int, summary: str) -> str:
    """The public day page (second privacy review): the owner's own topic hubs as links with
    time and counts, the number of other pages, and nothing a site, a title or a search wrote."""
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


def _sections(items: list[Item], where: dict, titles: dict[str, str]):
    """[(heading, seconds, [(title, host, seconds, visits)])], longest first; a public and a
    private visit of one URL stay apart."""
    pages: dict[tuple[str, bool], list] = {}
    for i in items:
        if i.k.search:
            continue
        p = pages.setdefault((i.k.url, i.k.private), [i.k.title, i.k.host, 0.0, 0])
        p[0] = i.k.title or p[0]
        p[2] += i.secs
        p[3] += 1
    secs: dict[tuple, list] = defaultdict(list)
    for (u, priv), p in pages.items():
        secs[where.get((u, priv)) or where.get((u, True)) or ("site", p[1])].append(p)
    out = []
    for (kind, val), ps in secs.items():
        head = (
            titles.get(val, val)
            if kind == "hub"
            else f"Other: {val}"
            if kind == "other"
            else val.removeprefix("www.")
        )
        ps.sort(key=lambda p: (-p[2], p[0], p[1]))
        out.append((head, sum(p[2] for p in ps), ps))
    out.sort(key=lambda s: (-s[1], s[0]))
    return out


def private_body(
    day: str,
    items: list[Item],
    where: dict,
    titles: dict[str, str],
    tz: tzinfo | None,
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
        f"# Browsing {day} (private)",
        "",
        SUMMARY_HEAD
        + (
            esc(summary, 200)
            if summary
            else ", ".join(f"{esc(h, 60) or 'untitled'} ({_dur(s)})" for h, s, _ in sections[:3])
            or "nothing kept"
        ),
        "",
    ]
    if hub_lines:
        out += ["## Hubs", *hub_lines, ""]
    if sessions:
        out.append("## Sessions")
        for a, b, line in sessions:
            out += ["", f"### {a.astimezone(tz):%H:%M}–{b.astimezone(tz):%H:%M}"]
            if line:
                out.append(esc(line, 200))
        out.append("")
    out.append("## Topics")
    for head, secs, ps in sections:
        out += ["", f"### {esc(head, 80) or 'untitled'} · {_dur(secs)}"]
        for t, host, s, n in ps[:SHOWN]:
            out.append(
                f"- {esc(t) or host.removeprefix('www.')} · {host.removeprefix('www.')}"
                f" · {_dur(s)}" + (f" · {n} visits" if n > 1 else "")
            )
        if len(ps) > SHOWN:
            out.append(f"- and {len(ps) - SHOWN} more")
    searches, seen = [], set()
    for i in items:
        if i.k.search and (i.k.search, i.k.engine) not in seen:
            seen.add((i.k.search, i.k.engine))
            searches.append(f"- {i.start.astimezone(tz):%H:%M} · {esc(i.k.search)} · {i.k.engine}")
    out += ["", "## Searches", *(searches[:SEARCHES] or ["- none"])]
    videos: dict[str, list] = {}
    for i in items:
        if i.k.video:
            v = videos.setdefault(i.k.video, [i.start, i.k.title, 0.0, ""])
            v[1] = i.k.title or v[1]
            v[2] += i.secs
            v[3] = i.channel or v[3]
    out += [
        "",
        "## Videos",
        *(
            [
                f"- {s.astimezone(tz):%H:%M} · {esc(t) or 'untitled'}"
                + (f" · {esc(ch, 60)}" if esc(ch, 60) else "")
                + f" · {_dur(x)}"
                for s, t, x, ch in videos.values()
            ]
            or ["- none"]
        ),
    ]
    site: Counter = Counter()
    for i in items:
        site[i.k.host.removeprefix("www.")] += i.secs
    top = sorted(site.items(), key=lambda x: (-x[1], x[0]))[:SITES]
    out += ["", "## Top sites", *[f"- {h} · {_dur(s)}" for h, s in top]]
    return "\n".join(out) + "\n"


def _page_text(fields: dict, body: str) -> str:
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
    for i in sorted(items, key=lambda i: i.start):
        if end is None or (i.start - end).total_seconds() >= SESSION_GAP:
            out.append([])
        out[-1].append(i)
        e = i.start + timedelta(seconds=i.secs)
        end = e if end is None or e > end else end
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


def write_day(
    vault: Vault,
    day: str,
    items: list[Item],
    where: dict,
    titles: dict[str, str],
    runner=None,
    budget=None,
    tz: tzinfo | None = None,
    *,
    visible: bool = False,
) -> dict[str, str]:
    """Rebuild the day's public and private pages from all its items; a page with nothing to
    show is removed. Public: topic hubs, time and counts only, and only when `visible`
    (browse.visible_to_claude); otherwise those lines top the private page and any public page
    goes. Private: every item. Returns
    {"public"/"private": "written"|"same"|"removed"|"none"|"failed"}."""
    res = {}
    rows = _hub_rows(items, where)
    others = len({i.k.url for i in items if not i.k.private and not public(i, where)})
    pid, path = f"browse-{day}", vault.root / DIR / f"browse-{day}.md"
    if not rows or not visible:
        res["public"] = "removed" if vault.remove(path) else "none"
    else:
        inputs = hashlib.sha256(json.dumps([rows, others]).encode()).hexdigest()[:16]
        names = [titles.get(h, h) for h, *_ in rows]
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
            esc(titles.get(h, h), 60) + (f" ({_dur(s)})" if s else "") for h, s, *_ in rows[:3]
        )
        res["public"] = _put(
            vault, path, pid, fields, public_body(day, rows, others, summary or fallback)
        )
    pid = f"browse-private-{day}"
    path = vault.root / PRIVATE_DIR / f"{pid}.md"
    if not items:
        res["private"] = "removed" if vault.remove(path) else "none"
    else:
        # the private page, never shown to Claude, is the only one whose titles the LLM hears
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
        res["private"] = _put(
            vault,
            path,
            pid,
            fields,
            private_body(
                day,
                items,
                where,
                titles,
                tz,
                None if visible else _hub_lines(rows, others),
                summary,
                sessions,
            ),
        )
    return res


def _days(folder, pattern: re.Pattern) -> list[tuple[str, str]]:
    """[(day, text)] of the day pages in `folder` whose file name matches `pattern`."""
    out = []
    for p in sorted(folder.glob("*.md")):
        if m := pattern.match(p.name):
            out.append((m.group(1), p.read_bytes().decode("utf-8", "replace")))
    return out


def _section_lines(text: str, heading: str) -> list[str]:
    inside, out = False, []
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line == heading
        elif inside:
            out.append(line)
    return out


def _put_index(vault: Vault, path, fields: dict, lines: list[str]) -> bool:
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


def write_index(vault: Vault, *, visible: bool = False) -> bool:
    """`browse/browse-index.md` from the public day pages on disk: months and days, newest
    first, and the topic hubs by time (no site, no title). The sites returned to most go to
    the private index, `browse/private/browse-private-index.md`. Not `visible`: no public
    index (an old one goes) and the private index also gets the days and hubs. True if either
    changed."""
    pub, priv = _days(vault.root / DIR, _DAY_FILE), _days(vault.root / PRIVATE_DIR, _PDAY_FILE)
    changed = False
    path = vault.root / DIR / f"{INDEX_ID}.md"
    if not pub or not visible:
        changed |= vault.remove(path)
    else:
        changed |= _put_index(
            vault,
            path,
            {"id": INDEX_ID, "title": "Browsing", "kind": "browse"},
            ["# Browsing", "", *_days_and_hubs(pub, "## Topics", "browse-")],
        )
    path = vault.root / PRIVATE_DIR / f"{PRIVATE_INDEX_ID}.md"
    if not priv:
        return vault.remove(path) or changed
    sites = defaultdict(lambda: [0, 0.0])
    for _, text in priv:
        for line in _section_lines(text, "## Top sites"):
            if s := _SITE.match(line):
                sites[s.group(1)][0] += 1
                sites[s.group(1)][1] += _secs(s.group(2))
    top = sorted(sites.items(), key=lambda x: (-x[1][0], -x[1][1], x[0]))[:INDEX_SITES]
    out = ["# Browsing (private)", ""]
    if not visible:
        out += [*_days_and_hubs(priv, "## Hubs", "browse-private-"), ""]
    out += [
        "## Sites I return to",
        *[f"- {h} · {n} day{'s' if n > 1 else ''} · {_dur(s)}" for h, (n, s) in top],
    ]
    return (
        _put_index(
            vault,
            path,
            {
                "id": PRIVATE_INDEX_ID,
                "title": "Browsing (private)",
                "kind": "browse",
                "private": True,
            },
            out,
        )
        or changed
    )
