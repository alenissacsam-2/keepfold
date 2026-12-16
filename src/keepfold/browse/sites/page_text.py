"""The text of the files `write` makes: a site page, the sites index, the CSV and the browsing
profile, with the file layout (`SITES_DIR`, `HIDDEN_SITES_DIR`, the ids and paths) and `_ours`,
which says whether a file on disk was made by this module. Pure: text in, text out."""

from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlsplit

from keepfold.browse import lists
from keepfold.browse.privacy import Settings
from keepfold.events import local_day
from keepfold.render import esc
from keepfold.vault import Vault

from .page_model import Page, _valid_desc
from .site_keys import page_id

__all__ = [
    "CSV_PATH",
    "DIR",
    "HIDDEN",
    "HIDDEN_CSV",
    "HIDDEN_INDEX_ID",
    "HIDDEN_PROFILE_ID",
    "HIDDEN_SITES_DIR",
    "INDEX_ID",
    "PER_CATEGORY",
    "PROFILE_ID",
    "SITES_DIR",
    "TOP_PAGES",
    "TOP_RELATED",
    "TOP_SEARCHES",
    "TOP_SITES",
    "WEEKDAYS",
    "_OURS",
    "_csv",
    "_day",
    "_dur",
    "_fm",
    "_index_text",
    "_ours",
    "_page_text",
    "_profile_text",
    "on_disk",
]


DIR = "browse"


HIDDEN = DIR + "/private"  # never read by the index, the dashboard or any chat


SITES_DIR, HIDDEN_SITES_DIR = DIR + "/sites", HIDDEN + "/sites"


INDEX_ID, HIDDEN_INDEX_ID = "browse-sites", "browse-private-sites"


PROFILE_ID, HIDDEN_PROFILE_ID = "browse-profile", "browse-private-profile"


CSV_PATH, HIDDEN_CSV = DIR + "/sites.csv", HIDDEN + "/sites.csv"


TOP_PAGES, TOP_SEARCHES, TOP_RELATED, TOP_SITES, PER_CATEGORY = 15, 10, 8, 25, 200


WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _fm(fields: dict, body: str) -> str:
    """Frontmatter for flat str/int/bool fields (ruamel took 5 ms a page), then the body."""

    def val(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        return str(v) if isinstance(v, int) else json.dumps(str(v), ensure_ascii=False)

    return "---\n" + "".join(f"{k}: {val(v)}\n" for k, v in fields.items()) + "---\n" + body


def _dur(secs: float) -> str:
    """`secs` as "12 min" or "1 h 5 min"."""
    m = max(1, round(secs / 60))
    h, m = divmod(m, 60)
    return f"{m} min" if not h else f"{h} h {m} min" if m else f"{h} h"


def _day(ts: int, tz) -> str:
    """The study day (04:00 cutoff) of an epoch time, as `Item.day`."""
    return local_day(datetime.fromtimestamp(ts, UTC), tz)  # the 04:00 study day, as Item.day


def _most_first(counts) -> list:
    """The (name, count) pairs of a Counter or dict, most first, ties by name."""
    return sorted(counts.items(), key=lambda x: (-x[1], x[0]))


def _page_fields(p: Page, tz) -> dict:
    """The frontmatter of a site page."""
    fields = {
        "id": p.id,
        "title": p.site,
        "kind": "browse",
        "host": p.site,
        "category": p.category,
        "visits": p.visits,
        "first_seen": _day(p.first, tz),
        "last_seen": _day(p.last, tz),
    }
    if p.hidden:
        fields["private"] = True
    return fields


def _topic_lines(p: Page, entry: dict | None) -> list[str]:
    """The Topics section: the hubs the visits fell under and the ones the local model named."""
    hubs = Counter(p.hubs)
    for hub in (entry or {}).get("topics") or []:
        hubs.setdefault(hub, 0)
    if not hubs:
        return []
    return [
        "",
        "## Topics",
        *[f"- [[{h}]]" + (f" · {n} visits" if n else "") for h, n in _most_first(hubs)],
    ]


def _top_page_lines(p: Page) -> list[str]:
    """The Top pages section: the most visited URLs by title."""
    rows = sorted(p.pages.items(), key=lambda x: (-x[1][1], -x[1][2], x[0]))
    if not rows:
        return []
    out = ["", "## Top pages"]
    for url, (title, n, secs) in rows[:TOP_PAGES]:
        out.append(
            f"- {esc(title) or esc(urlsplit(url).path, 80) or '/'} · {n} visit"
            f"{'s' if n != 1 else ''} · {_dur(secs)}"
        )
    if len(rows) > TOP_PAGES:
        out.append(f"- and {len(rows) - TOP_PAGES} more")
    return out


def _search_lines(p: Page) -> list[str]:
    """The sections of the searches that led here and the ones made on the site."""
    out: list[str] = []
    for head, counts in (
        ("## Searches that led here", p.led),
        ("## Searches on this site", p.here),
    ):
        if counts:
            out += ["", head, *[f"- {esc(t)} · {n}" for t, n in _most_first(counts)[:TOP_SEARCHES]]]
    return out


def _may_list(p: Page, pid: str, ids: dict[str, Page]) -> bool:
    """Whether page `p` may link page `pid`: it exists, and a visible page never links a
    hidden one."""
    return pid in ids and (p.hidden or not ids[pid].hidden)


def _related_ids(p: Page, entry: dict | None, ids: dict[str, Page]) -> list[str]:
    """The pages shown as related: the local model's first, then the ones visited in the same
    sessions; a visible page never links a hidden one."""
    rel: list[str] = []
    for s in (entry or {}).get("related") or []:
        for pid in (page_id(s, False), page_id(s, True)):
            if _may_list(p, pid, ids) and pid not in rel:
                rel.append(pid)
    for pid, _ in _most_first(p.co):
        if pid != p.id and _may_list(p, pid, ids) and pid not in rel:
            rel.append(pid)
    return [r for r in rel if r != p.id][:TOP_RELATED]


def _page_text(p: Page, ids: dict[str, Page], llm: dict, tz) -> tuple[str, str]:
    """(relative path, text) of one site page."""
    entry = (llm.get(p.site) or {}).get("h" if p.hidden else "v")
    up = HIDDEN_INDEX_ID if p.hidden else INDEX_ID
    fields = _page_fields(p, tz)
    out = [f"# {p.site}", "", f"Up: [[{up}]]", ""]
    if desc := _valid_desc(entry, p):
        out += [esc(desc, 200), ""]
    out += [
        f"Category: {p.category} · {p.visits} visit{'s' if p.visits != 1 else ''} · "
        f"{_dur(p.secs)} · first seen {fields['first_seen']} · last seen "
        f"{fields['last_seen']}"
    ]
    out += _topic_lines(p, entry) + _top_page_lines(p) + _search_lines(p)
    if rel := _related_ids(p, entry, ids):
        out += ["", "## Related sites", *[f"- [[{r}]]" for r in rel]]
    root = HIDDEN_SITES_DIR if p.hidden else SITES_DIR
    return f"{root}/{p.category}/{p.id}.md", _fm(fields, "\n".join(out) + "\n")


def _doc_fields(doc_id: str, title: str, private: bool) -> dict:
    """The frontmatter of an index or profile page."""
    fields = {"id": doc_id, "title": title, "kind": "browse"}
    if private:
        fields["private"] = True
    return fields


def _index_text(shown: list[Page], hidden_index: bool) -> str:
    """The sites index page: the sites of `shown`, grouped by category."""
    pid = HIDDEN_INDEX_ID if hidden_index else INDEX_ID
    fields = _doc_fields(pid, "Sites (private)" if hidden_index else "Sites", hidden_index)
    up = HIDDEN_PROFILE_ID if hidden_index else PROFILE_ID
    out = [f"# {fields['title']}", "", f"Up: [[{up}]]"]
    by: dict[str, list[Page]] = defaultdict(list)
    for p in shown:
        by[p.category].append(p)
    for cat in sorted(by, key=lambda c: (-sum(p.visits for p in by[c]), c)):
        ps = sorted(by[cat], key=lambda p: (-p.visits, p.site))
        out += [
            "",
            f"## {cat}",
            *[
                f"- [[{p.id}]] · {p.visits} visits · {_dur(p.secs)}"
                + (" · hidden" if p.hidden and hidden_index else "")
                for p in ps[:PER_CATEGORY]
            ],
        ]
        if len(ps) > PER_CATEGORY:
            out.append(f"- and {len(ps) - PER_CATEGORY} more")
    return _fm(fields, "\n".join(out) + "\n")


def _csv(shown: list[Page], tz, hidden_col: bool) -> str:
    """The sites as CSV (`hidden_col`: with the column that says which are hidden)."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(
        [
            "site",
            "category",
            "visits",
            "minutes",
            "first_seen",
            "last_seen",
            "page",
            *(["hidden"] if hidden_col else []),
        ]
    )
    for p in sorted(shown, key=lambda p: (-p.visits, p.site, p.hidden)):
        w.writerow(
            [
                p.site,
                p.category,
                p.visits,
                round(p.secs / 60),
                _day(p.first, tz),
                _day(p.last, tz),
                p.id,
                *([int(p.hidden)] if hidden_col else []),
            ]
        )
    return buf.getvalue()


@dataclass
class _Totals:
    """What the profile sums over the pages it covers."""

    hours: Counter = field(default_factory=Counter)
    weekdays: Counter = field(default_factory=Counter)
    months: Counter = field(default_factory=Counter)
    month_secs: Counter = field(default_factory=Counter)
    hubs: Counter = field(default_factory=Counter)
    month_sites: dict[str, set] = field(default_factory=lambda: defaultdict(set))
    cats: dict[str, list] = field(default_factory=lambda: defaultdict(lambda: [0, 0, 0]))


def _sum_pages(shown: list[Page]) -> _Totals:
    """The hours, weekdays, months, hubs and per-category visits, time and sites of `shown`."""
    t = _Totals()
    for p in shown:
        t.hours.update(p.hours)
        t.weekdays.update(p.weekdays)
        t.months.update(p.months)
        t.month_secs.update(p.month_secs)
        t.hubs.update(p.hubs)
        for month in p.months:
            t.month_sites[month].add(p.id)
        c = t.cats[p.category]
        c[0], c[1], c[2] = c[0] + p.visits, c[1] + p.secs, c[2] + 1
    return t


def _when_lines(t: _Totals) -> list[str]:
    return [
        "",
        "## When I browse",
        "",
        "### By hour",
        *[f"- {h:02d}:00 · {t.hours[h]} visits" for h in range(24) if t.hours[h]],
        "",
        "### By weekday",
        *[f"- {WEEKDAYS[d]} · {t.weekdays[d]} visits" for d in range(7) if t.weekdays[d]],
    ]


def _category_lines(t: _Totals) -> list[str]:
    return [
        "",
        "## Top categories",
        *[
            f"- {c} · {v} visits · {_dur(s)} · {n} site{'s' if n != 1 else ''}"
            for c, (v, s, n) in sorted(t.cats.items(), key=lambda x: (-x[1][0], x[0]))
        ],
    ]


def _top_site_lines(shown: list[Page], linked: bool) -> list[str]:
    return [
        "",
        "## Top sites",
        *[
            f"- {f'[[{p.id}]]' if linked else p.site} · {p.category} · "
            f"{p.visits} visits · "
            f"{_dur(p.secs)}"
            for p in sorted(shown, key=lambda p: (-p.visits, p.site))[:TOP_SITES]
        ],
    ]


def _interest_lines(t: _Totals) -> list[str]:
    if not t.hubs:
        return []
    return ["", "## Interests", *[f"- [[{h}]] · {n} visits" for h, n in _most_first(t.hubs)[:20]]]


def _month_lines(t: _Totals) -> list[str]:
    return [
        "",
        "## Months",
        *[
            f"- {mo} · {t.months[mo]} visits · {_dur(t.month_secs[mo])} "
            f"· {len(t.month_sites[mo])} sites"
            for mo in sorted(t.months, reverse=True)
        ],
    ]


def _hidden_category_block(category: str, shown: list[Page]) -> list[str]:
    """One hidden category's section of the private profile: its sites and its searches;
    nothing when the profile has neither."""
    ps = [p for p in shown if p.hidden and p.category == category]
    terms: Counter = Counter()
    for p in shown:
        if p.hidden:
            for cat, term, n in p.searches:
                if cat == category:
                    terms[term] += n
    if not ps and not terms:
        return []
    top_sites = [
        f"- [[{p.id}]] · {p.visits} visits · {_dur(p.secs)}"
        for p in sorted(ps, key=lambda p: (-p.visits, p.site))[:TOP_SITES]
    ]
    top_searches = [f"- {esc(t)} · {n}" for t, n in _most_first(terms)[:TOP_SITES]]
    return [
        "",
        f"### {category}",
        f"{sum(p.visits for p in ps)} visits · {_dur(sum(p.secs for p in ps))} · {len(ps)} sites",
        "",
        "Top sites:",
        *(top_sites or ["- none"]),
        "",
        "Top searches:",
        *(top_searches or ["- none"]),
    ]


def _hidden_category_lines(shown: list[Page], settings: Settings) -> list[str]:
    """The private profile's section of the categories hidden from Claude."""
    rows: list[str] = []
    for category in lists.CATEGORIES:
        if category in settings.hidden_from_claude:
            rows += _hidden_category_block(category, shown)
    return ["", "## Hidden categories", *rows] if rows else []


def _profile_text(
    shown: list[Page], hidden_profile: bool, settings: Settings, linked: bool = True
) -> str:
    """The browsing profile page of `shown`: when, categories, sites, interests, months and, for
    the private profile, the hidden categories."""
    pid = HIDDEN_PROFILE_ID if hidden_profile else PROFILE_ID
    title = "Browsing profile" + (" (private)" if hidden_profile else "")
    fields = _doc_fields(pid, title, hidden_profile)
    t = _sum_pages(shown)
    total = sum(p.visits for p in shown)
    out = [
        f"# {fields['title']}",
        "",
        *([f"Up: [[{HIDDEN_INDEX_ID if hidden_profile else INDEX_ID}]]", ""] if linked else []),
        f"{total} visits to {len(shown)} sites.",
    ]
    out += _when_lines(t) + _category_lines(t) + _top_site_lines(shown, linked)
    out += _interest_lines(t) + _month_lines(t)
    if hidden_profile:
        out += _hidden_category_lines(shown, settings)
    return _fm(fields, "\n".join(out) + "\n")


_OURS = re.compile(r'\A---\nid: "?(browse-[a-z0-9.-]+)"?\n(?:[^\n]*\n)*?kind: "?browse"?\n')


def _ours(path) -> bool:
    """A file this module made: a CSV with its header row, or a `browse-*.md` whose
    frontmatter starts with its own id and says kind browse. An owner's own note under
    browse/sites/ is never one."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            head = f.read(1000)
    except OSError:
        return False
    if path.suffix == ".csv":
        return head.startswith("site,category,visits,minutes,first_seen,last_seen,page")
    m = _OURS.match(head)
    return bool(m) and m.group(1) == path.stem


def on_disk(vault: Vault) -> list:
    """Every file this module makes that is on disk now."""
    out = [p for d in (SITES_DIR, HIDDEN_SITES_DIR) for p in (vault.root / d).rglob("*.md")]
    return out + [
        p
        for rel in (
            CSV_PATH,
            HIDDEN_CSV,
            f"{DIR}/{PROFILE_ID}.md",
            f"{HIDDEN}/{HIDDEN_PROFILE_ID}.md",
        )
        if (p := vault.root / rel).is_file()
    ]
