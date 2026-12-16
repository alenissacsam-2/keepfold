"""The text of the files `write` makes: a site page, the sites index, the CSV and the browsing
profile, with the file layout (`SITES_DIR`, `HIDDEN_SITES_DIR`, the ids and paths) and `_ours`,
which says whether a file on disk was made by this module. Pure: text in, text out."""

from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter, defaultdict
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
    m = max(1, round(secs / 60))
    h, m = divmod(m, 60)
    return f"{m} min" if not h else f"{h} h {m} min" if m else f"{h} h"


def _day(ts: int, tz) -> str:
    return local_day(datetime.fromtimestamp(ts, UTC), tz)  # the 04:00 study day, as Item.day


def _page_text(p: Page, ids: dict[str, Page], llm: dict, tz) -> tuple[str, str]:
    """(relative path, text) of one site page."""
    entry = (llm.get(p.site) or {}).get("h" if p.hidden else "v")
    up = HIDDEN_INDEX_ID if p.hidden else INDEX_ID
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
    out = [f"# {p.site}", "", f"Up: [[{up}]]", ""]
    if desc := _valid_desc(entry, p):
        out += [esc(desc, 200), ""]
    out += [
        f"Category: {p.category} · {p.visits} visit{'s' if p.visits != 1 else ''} · "
        f"{_dur(p.secs)} · first seen {fields['first_seen']} · last seen "
        f"{fields['last_seen']}"
    ]
    hubs = Counter(p.hubs)
    for hub in (entry or {}).get("topics") or []:
        hubs.setdefault(hub, 0)
    if hubs:
        out += [
            "",
            "## Topics",
            *[
                f"- [[{h}]]" + (f" · {n} visits" if n else "")
                for h, n in sorted(hubs.items(), key=lambda x: (-x[1], x[0]))
            ],
        ]
    rows = sorted(p.pages.items(), key=lambda x: (-x[1][1], -x[1][2], x[0]))
    if rows:
        out += ["", "## Top pages"]
        for url, (t, n, s) in rows[:TOP_PAGES]:
            out.append(
                f"- {esc(t) or esc(urlsplit(url).path, 80) or '/'} · {n} visit"
                f"{'s' if n != 1 else ''} · {_dur(s)}"
            )
        if len(rows) > TOP_PAGES:
            out.append(f"- and {len(rows) - TOP_PAGES} more")
    for head, c in (("## Searches that led here", p.led), ("## Searches on this site", p.here)):
        if c:
            out += [
                "",
                head,
                *[
                    f"- {esc(t)} · {n}"
                    for t, n in sorted(c.items(), key=lambda x: (-x[1], x[0]))[:TOP_SEARCHES]
                ],
            ]
    rel: list[str] = []
    for s in (entry or {}).get("related") or []:  # the LLM's first, then visited together
        for pid in (page_id(s, False), page_id(s, True)):
            if pid in ids and (p.hidden or not ids[pid].hidden) and pid not in rel:
                rel.append(pid)
    for pid, _ in sorted(p.co.items(), key=lambda x: (-x[1], x[0])):
        if pid in ids and pid != p.id and (p.hidden or not ids[pid].hidden) and pid not in rel:
            rel.append(pid)
    rel = [r for r in rel if r != p.id][:TOP_RELATED]
    if rel:
        out += ["", "## Related sites", *[f"- [[{r}]]" for r in rel]]
    root = HIDDEN_SITES_DIR if p.hidden else SITES_DIR
    return f"{root}/{p.category}/{p.id}.md", _fm(fields, "\n".join(out) + "\n")


def _index_text(shown: list[Page], hidden_index: bool) -> str:
    pid = HIDDEN_INDEX_ID if hidden_index else INDEX_ID
    fields = {"id": pid, "title": "Sites (private)" if hidden_index else "Sites", "kind": "browse"}
    if hidden_index:
        fields["private"] = True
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


def _profile_text(
    shown: list[Page], hidden_profile: bool, settings: Settings, linked: bool = True
) -> str:
    pid = HIDDEN_PROFILE_ID if hidden_profile else PROFILE_ID
    fields = {
        "id": pid,
        "title": "Browsing profile" + (" (private)" if hidden_profile else ""),
        "kind": "browse",
    }
    if hidden_profile:
        fields["private"] = True
    hours, weekdays, months, msecs, hubs = Counter(), Counter(), Counter(), Counter(), Counter()
    msites: dict[str, set] = defaultdict(set)
    cats: dict[str, list] = defaultdict(lambda: [0, 0, 0])
    for p in shown:
        hours.update(p.hours)
        weekdays.update(p.weekdays)
        months.update(p.months)
        msecs.update(p.month_secs)
        hubs.update(p.hubs)
        for mo in p.months:
            msites[mo].add(p.id)
        c = cats[p.category]
        c[0], c[1], c[2] = c[0] + p.visits, c[1] + p.secs, c[2] + 1
    total = sum(p.visits for p in shown)
    out = [
        f"# {fields['title']}",
        "",
        *([f"Up: [[{HIDDEN_INDEX_ID if hidden_profile else INDEX_ID}]]", ""] if linked else []),
        f"{total} visits to {len(shown)} sites.",
    ]
    out += [
        "",
        "## When I browse",
        "",
        "### By hour",
        *[f"- {h:02d}:00 · {hours[h]} visits" for h in range(24) if hours[h]],
        "",
        "### By weekday",
        *[f"- {WEEKDAYS[d]} · {weekdays[d]} visits" for d in range(7) if weekdays[d]],
    ]
    out += [
        "",
        "## Top categories",
        *[
            f"- {c} · {v} visits · {_dur(s)} · {n} site{'s' if n != 1 else ''}"
            for c, (v, s, n) in sorted(cats.items(), key=lambda x: (-x[1][0], x[0]))
        ],
    ]
    out += [
        "",
        "## Top sites",
        *[
            f"- {f'[[{p.id}]]' if linked else p.site} · {p.category} · "
            f"{p.visits} visits · "
            f"{_dur(p.secs)}"
            for p in sorted(shown, key=lambda p: (-p.visits, p.site))[:TOP_SITES]
        ],
    ]
    if hubs:
        out += [
            "",
            "## Interests",
            *[
                f"- [[{h}]] · {n} visits"
                for h, n in sorted(hubs.items(), key=lambda x: (-x[1], x[0]))[:20]
            ],
        ]
    out += [
        "",
        "## Months",
        *[
            f"- {mo} · {months[mo]} visits · {_dur(msecs[mo])} · {len(msites[mo])} sites"
            for mo in sorted(months, reverse=True)
        ],
    ]
    if hidden_profile:
        hide = [c for c in lists.CATEGORIES if c in settings.hidden_from_claude]
        rows = []
        for c in hide:
            ps = [p for p in shown if p.hidden and p.category == c]
            terms = Counter()
            for p in shown:
                if p.hidden:
                    for cat, t, n in p.searches:
                        if cat == c:
                            terms[t] += n
            if not ps and not terms:
                continue
            rows += [
                "",
                f"### {c}",
                f"{sum(p.visits for p in ps)} visits · "
                f"{_dur(sum(p.secs for p in ps))} · {len(ps)} sites",
                "",
                "Top sites:",
                *(
                    [
                        f"- [[{p.id}]] · {p.visits} visits · {_dur(p.secs)}"
                        for p in sorted(ps, key=lambda p: (-p.visits, p.site))[:TOP_SITES]
                    ]
                    or ["- none"]
                ),
                "",
                "Top searches:",
                *(
                    [
                        f"- {esc(t)} · {n}"
                        for t, n in sorted(terms.items(), key=lambda x: (-x[1], x[0]))[:TOP_SITES]
                    ]
                    or ["- none"]
                ),
            ]
        if rows:
            out += ["", "## Hidden categories", *rows]
    return _fm(fields, "\n".join(out) + "\n")


_OURS = re.compile(r'\A---\nid: "?(browse-[a-z0-9.-]+)"?\n(?:[^\n]*\n)*?kind: "?browse"?\n')


def _ours(path) -> bool:
    """A file this module made (R2-2): a CSV with its header row, or a `browse-*.md` whose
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
