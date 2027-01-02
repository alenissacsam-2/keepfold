"""The digest of a day, week or month: what the notes, journal and chats say happened.

Built by code from the pages' dates, so a model never has to guess a span."""

from __future__ import annotations

import bisect
import os
import re
import threading
import time
from datetime import date

from keepfold import ask, chat_study, claims, seams, semantic
from keepfold.dates import _monday
from keepfold.events import EventLog
from keepfold.index import aliases
from keepfold.vault import PRIVATE_BROWSE_DIR, Vault

from . import evidence, site_lists, turn_context

__all__ = [
    "DIGEST_SHOWN",
    "_plural",
    "_NOTE_KINDS",
    "_JOURNAL_LINE",
    "_INDEX",
    "_INDEX_LOCK",
    "_DAYS",
    "_capped",
    "FRESH",
    "_REFRESHED",
    "_index",
    "_page_days",
    "_pages_in",
    "_HORIZON",
    "_private_names",
    "has_private",
    "_horizon_days",
    "horizon",
    "_horizon",
    "_month_name",
    "_nothing",
    "claim_held",
    "digest",
]

DIGEST_SHOWN = 10  # lines per digest section

_plural = chat_study._plural

_NOTE_KINDS = ("note", "resource", "decision", "project", "loop")  # resource: chats too

_JOURNAL_LINE = re.compile(r"- (?:\d\d:\d\d|—) ")  # as reflect.portrait; — is back-dated

_INDEX: dict = {}  # vault root -> the digest's Index, kept between answers

_INDEX_LOCK = threading.Lock()  # two chat streams may digest at once

_DAYS: dict = {}  # vault root -> {(path, its stat): (ask._note_day, semantic.is_chat)}


def _capped(head: str, items: list, more: str = "more") -> list:
    return [
        head,
        "",
        *[f"- {x}" for x in items[:DIGEST_SHOWN]],
        *([f"- and {len(items) - DIGEST_SHOWN} {more}"] if len(items) > DIGEST_SHOWN else []),
    ]


FRESH = 5.0  # UX-B: seconds the "#" list and Review's related lines reuse an unrefreshed index

_REFRESHED: dict = {}  # vault root -> time.monotonic() of its index's last refresh


def _index(vault: Vault, max_age: float = 0.0):
    """The kept Index of `vault` (the pages ask._passages searches), refreshed, not rebuilt
    (~3 s a build). `max_age`: skip the refresh (~90 ms at 5k) when the last one is that
    recent. Call it under _INDEX_LOCK."""
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    if not seams.allowed(vault.root, "read"):  # a closed vault: keep none of its pages
        _INDEX.pop(vault.root, None)
    idx, now = _INDEX.get(vault.root), time.monotonic()
    if idx is not None and now - _REFRESHED.get(vault.root, -1e9) < max_age:
        return idx
    catalog = Catalog.load(vault)
    if idx is None:
        idx = _INDEX[vault.root] = Index(vault, catalog)
    else:
        idx.catalog = catalog
        idx.refresh()
    _REFRESHED[vault.root] = time.monotonic()
    return idx


def _page_days(vault: Vault, sources: dict) -> list:
    """[(day, id, page, is_chat, is_private, switches)] of every page the index holds and,
    under the `private` switch, every private one (`ask.private_pages`), each dated as
    `ask._passages(between=…)` dates it (`ask._note_day`; '' undated), with the switches its
    passages fall under there (`ask._switch`; any one on lets the search return it)."""
    with _INDEX_LOCK:
        idx = _index(vault)
        paths = {i: p for p, i in idx._ids.items()}
        stats = dict(idx._stats)
        private = (
            {i: n for i, (_, n) in ask.private_pages(vault, idx).items()}
            if sources.get("private")
            else {}
        )
        pages = [*idx._notes.items(), *private.items()]  # chat.list shadows the builtin
    # (day, is_chat) per file version: both read the whole body (~1 ms a note), so they are
    # kept between answers for the files that did not change
    old, memo = _DAYS.get(vault.root, {}), {}
    out = []
    for i, n in pages:
        if i not in paths:
            continue
        k = (paths[i], stats.get(paths[i]))
        d, is_chat = memo[k] = old.get(k) or (
            ask._note_day(vault, i, n, paths[i]),
            semantic.is_chat(n),
        )
        own = "private" if i in private else "chats" if is_chat else "notes"
        # a browse/ page is a browse passage as a search hit, a note or chat as `ask._dated`'s
        switches = (
            (own, "browsing")
            if own != "private" and idx._rel(paths[i]).startswith("browse/")
            else (own,)
        )
        out.append((d, i, n, is_chat, i in private, switches))
    _DAYS[vault.root] = memo
    return out


def _pages_in(vault: Vault, lo: str, hi: str, sources: dict) -> list:
    """[(day, kind, id, title, body, is_chat, is_private, aliases)] of notes, saved AI chats and
    journal pages dated in [lo, hi] (`ask._note_day`: a date, else a note's last change), under
    Chat's `notes` and `chats` switches. Private pages (`ask.private_pages`: their own
    `private: true`, or under a private subject) come under the `private` switch instead: the
    local model may read them (owner's decision, 19 Nov 2026). `aliases`: index.aliases."""
    out = [
        (
            d,
            n["kind"],
            i,
            chat_study._title(n["title"]) or i,
            n["body"],
            is_chat,
            priv,
            aliases(n["fields"]),
        )
        for d, i, n, is_chat, priv, _ in _page_days(vault, sources)
        if n["kind"] in (*_NOTE_KINDS, "journal")
        and lo <= d <= hi
        and (priv or sources.get("chats" if is_chat else "notes"))
    ]
    return sorted(out, key=lambda p: (p[0], p[3]))


_HORIZON: dict = {}  # vault root -> (stamp, sorted days): `_horizon_days`


def _private_names(vault: Vault) -> tuple:
    """The files under browse/private/ (home.version leaves them out): their days are their
    names, so names alone stamp them."""
    top = vault.root / PRIVATE_BROWSE_DIR
    return tuple(sorted(os.path.join(d, f) for d, _, fs in os.walk(top) for f in fs))


def has_private(vault: Vault) -> bool:
    """Whether Chat's private switch could show anything: a private page the kept index
    leaves out (`ask.private_pages`) or a file under browse/private/."""
    with _INDEX_LOCK:
        if _index(vault, FRESH)._private:
            return True
    return bool(_private_names(vault))


def _horizon_days(vault: Vault, sources: dict) -> list[str]:
    """Every day (sorted, unique) that holds a page `ask._passages(between=…)` could return
    under `sources`: indexed and private pages as `_page_days` dates them, and browse pages by
    their file name (`ask._browse_day`; vectors.search embeds every browse/**/*.md first). Kept
    per home.version (its listings: browse/sites/ site pages are left out, but they are
    undated), the private browse names and the switches."""
    from keepfold import home  # lazy: home pulls in the dashboard

    key = (
        home.version(vault),
        _private_names(vault) if sources.get("private") else (),
        tuple(sorted((k, bool(v)) for k, v in sources.items())),
    )
    hit = _HORIZON.get(vault.root)
    if hit and hit[0] == key:
        return hit[1]
    days = {
        d
        for d, _, _, _, _, switches in _page_days(vault, sources)
        if d and any(sources.get(k) for k in switches)
    }
    top = vault.root / "browse"
    hidden = os.path.normcase(str(vault.root / PRIVATE_BROWSE_DIR))
    for folder, _, files in os.walk(top):
        nc = os.path.normcase(folder)
        if sources.get("private" if nc == hidden or nc.startswith(hidden + os.sep) else "browsing"):
            days |= {d for f in files if f.endswith(".md") and (d := ask._browse_day(f))}
    days = sorted(days)
    _HORIZON[vault.root] = (key, days)
    return days


def horizon(vault: Vault, sources: dict) -> dict | None:
    """{first, last, months: ["YYYY-MM", ...]}: the months holding any page Chat's search could
    read under `sources` (`_horizon_days`), or None when it could read none."""
    return _horizon(_horizon_days(vault, sources))


def _horizon(days: list[str]) -> dict | None:
    months = sorted({d[:7] for d in days})
    return {"first": months[0], "last": months[-1], "months": months} if months else None


def _month_name(ym: str) -> str:
    try:
        return f"{date.fromisoformat(ym + '-01'):%b %Y}"
    except ValueError:  # a page id's odd day ("2026-13-40") still counts, as the search's
        return ym


def _nothing(lo: date, hi: date, days: list[str], today: date) -> str | None:
    """Keepfold's own answer when no page `ask._passages(between=(lo, hi))` could return is
    dated in [lo, hi] (`days`: `_horizon_days`), else None. The same day check as the search's
    filter, so it never hides a page the search would find."""
    a, b = lo.isoformat(), hi.isoformat()
    i = bisect.bisect_left(days, a)
    if i < len(days) and days[i] <= b:
        return None
    when = _when_phrase(lo, hi, today)
    out = f"Keepfold has nothing {when}."
    if days and (a > days[-1] or b < days[0]):
        out += f" Your data covers {_month_name(days[0][:7])} – {_month_name(days[-1][:7])}."
    return out


def claim_held(vault: Vault, lo: date, hi: date, sources: dict, today: date) -> bool:
    """Whether a claim line on a me/ page was true at some day in [lo, hi] (`claims.held_pages`,
    as the dated search reads it: a closed line counts for the days it held). No page is dated
    then, yet "what was my rent in March" has its answer; `_nothing` says nothing only when this
    is False too. False with Chat's notes switch off."""
    if not sources.get("notes"):
        return False
    with _INDEX_LOCK:
        notes = _index(vault, FRESH)._notes
    written = claims.written_days(EventLog(vault).iter_events())
    return bool(
        claims.held_pages(notes, written, lo.isoformat(), hi.isoformat(), today.isoformat())
    )


def digest(
    vault: Vault,
    lo: date,
    hi: date,
    sources: dict,
    today: date,
    *,
    unit: str | None = None,
    cite: list | None = None,
) -> str:
    """What Keepfold holds about the days `lo` to `hi`, read from its own data with no model: what
    was studied (chat_study's range answer), the most visited sites (`_site_counts`), notes,
    saved AI chats and private notes written or changed, and journal lines, each section capped
    and only when it has something, then one line on what is left out. `unit`: "day", "week" or
    "days" for the heading (chat_study.digest_days), else by the range. `cite` (Chat's route):
    the notes, saved AI chats and private notes it shows go into it as sources, each
    cited [n], as watch_list's days."""
    when = _when_phrase(lo, hi, today)
    sections = []
    studied = _studied_section(vault, lo, hi, sources, today)
    site_section, skipped = _site_section(vault, lo, hi, sources)
    pages = _pages_in(vault, lo.isoformat(), hi.isoformat(), sources)
    for section in (studied, site_section, *_page_sections(vault, pages, lo, hi, today, cite=cite)):
        if section:
            sections.append(section)
    tail = _left_out(sources, skipped)
    if not sections:
        return " ".join([f"Keepfold has nothing recorded {when}.", *tail])
    out = [f"**Your {_heading_unit(unit, lo, hi, today)}** {when}:"]
    for sec in sections:
        out += ["", *sec]
    return "\n".join([*out, *([""] + tail if tail else [])])


def _when_phrase(lo: date, hi: date, today: date) -> str:
    """ "on <day>" for one day, else "from <the range>"."""
    return (
        f"on {turn_context._span(lo, hi, today)}"
        if lo == hi
        else f"from {turn_context._span(lo, hi, today)}"
    )


def _heading_unit(unit: str | None, lo: date, hi: date, today: date) -> str:
    """The word in the heading: `unit` or by the range; "week so far" for this week's Monday
    to today (on a Monday too, when it is one day so far)."""
    unit = unit or ("day" if lo == hi else "days")
    if unit == "week" and (lo, hi) == (_monday(today), today):
        return "week so far"
    return unit


def _studied_section(vault: Vault, lo: date, hi: date, sources: dict, today: date) -> list | None:
    """What was studied, as lines (chat_study's range answer), when the notes switch is on and
    there was any."""
    studied = (
        chat_study.answer(vault, "range", (lo, hi, None), today, bool(sources.get("private")))
        if sources.get("notes")
        else chat_study.NO_STUDY
    )
    return None if studied.startswith(chat_study.NO_STUDY) else studied.splitlines()


def _site_section(vault: Vault, lo: date, hi: date, sources: dict) -> tuple[list | None, list]:
    """(the most visited sites as lines, or None; the categories set to Don't save)."""
    if not (sources.get("browsing") or sources.get("private")):
        return None, []
    seen, _, _, _, settings = site_lists._site_counts(vault, (lo, hi), sources)
    skipped = sorted(settings.skip_categories)
    if not seen:
        return None, skipped
    order = sorted(seen.items(), key=lambda kv: (-kv[1]["n"], kv[0]))
    visits = sum(e["n"] for e in seen.values())
    return (
        _capped(
            f"**{_plural(len(order), 'site')}** visited ({_plural(visits, 'visit')}), most first:",
            [
                f"**{s}**"
                + ("" if e["cat"] in ("", "other") else f" · {e['cat']}")
                + f" · {_plural(e['n'], 'visit')}"
                for s, e in order
            ],
            "more sites",
        ),
        skipped,
    )


def _marker(vault: Vault, groups: list, cite: list | None):
    """A function giving a page's line with its "[n]" once the page's passage is in `cite` (read
    once for the pages the sections show); with no `cite` a line stays as it is."""
    shown = {}  # id -> its passage
    if cite is not None:
        ids = [p[2] for g in groups for p in g[:DIGEST_SHOWN]]
        shown = {
            q["path"].rsplit("/", 1)[-1].removesuffix(".md"): q  # a page's id is its stem
            for q in evidence._page_passages(vault, ids)
        }
    n: dict = {}

    def mark(p) -> str:
        if (q := shown.get(p[2])) is not None and p[2] not in n:
            cite.append(q)
            n[p[2]] = len(cite)
        return p[3] + (f" [{n[p[2]]}]" if p[2] in n else "")

    return mark


def _page_sections(vault: Vault, pages: list, lo: date, hi: date, today: date, *, cite):
    """The sections of pages written or changed: notes, saved AI chats, private notes, then the
    journal lines; each is None when it has nothing."""
    notes = [p for p in reversed(pages) if p[1] != "journal" and not p[5] and not p[6]]
    chats = [p for p in reversed(pages) if p[5] and not p[6]]
    private = [p for p in reversed(pages) if p[6]]  # any kind: under the private switch only
    mark = _marker(vault, [notes, chats, private], cite)
    notes, chats, private = [[mark(p) for p in g] for g in (notes, chats, private)]
    return [
        notes and _capped(f"**{_plural(len(notes), 'note')}** written or changed:", notes),
        chats and _capped(f"**{_plural(len(chats), 'saved AI chat')}**:", chats),
        private
        and _capped(f"**{_plural(len(private), 'private note')}** written or changed:", private),
        _journal_section(pages, lo, hi, today),
    ]


def _journal_section(pages: list, lo: date, hi: date, today: date) -> list | None:
    """The journal lines of the days, each with its day when the range is more than one."""
    journal = [
        (turn_context._span(d := date.fromisoformat(p[0]), d, today) + " " if lo != hi else "")
        + chat_study._title(ln[2:].strip())
        for p in pages
        if p[1] == "journal" and not p[6]
        for ln in p[4].splitlines()
        if _JOURNAL_LINE.match(ln)
    ]
    return _capped(f"**Journal** ({_plural(len(journal), 'line')}):", journal) if journal else None


def _left_out(sources: dict, skipped: list) -> list[str]:
    """The closing line: what Chat's switches and the Don't-save categories leave out."""
    off = [
        label
        for k, label in (
            ("notes", "notes, studying and journal"),
            ("chats", "saved AI chats"),
            ("browsing", "browsing"),
            ("private", "private notes, subjects and browsing"),
        )
        if not sources.get(k)
    ]
    left = [f"{', '.join(off)} (switched off in Chat settings)"] if off else []
    if skipped:
        left.append(f"site categories set to Don't save ({', '.join(skipped)}), never stored")
    return ["Not included: " + "; ".join(left) + "."] if left else []
