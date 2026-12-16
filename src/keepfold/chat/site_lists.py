"""Answers to "which sites did I visit": the browsing store's sites, counted by code, no model."""

from __future__ import annotations

import re
from datetime import date

from keepfold.dates import _when
from keepfold.vault import Vault

from . import follow_ups, turn_context

__all__ = [
    "_SITES_Q",
    "_LIST_Q",
    "_BROWSER",
    "_SUGGEST",
    "_LIST_WORDS",
    "NOTES_OFF",
    "SITES_SHOWN",
    "_MD",
    "_count",
    "_site_counts",
    "asks_sites",
    "site_list",
]

# "which sites did I visit in the past 4 months?": answered from the stored day counts, every
# site in the range, never from a few passages (a small model lists some and repeats them)
_SITES_Q = re.compile(r"\b(?:sites?|websites?|domains?)\b", re.IGNORECASE)

# "which sites did I visit", "sites I've been on", "my most visited sites": the person's own
# browsing, never "the domain of every function" or "the binding sites used by hemoglobin"
_LIST_Q = re.compile(
    r"\b(?:i|i've|ive|me|my)\b[\w\s',-]{0,40}?\b(?:visit\w*|went|go|gone|been"
    r"|open\w*|brows\w*|use[ds]?|surf\w*)\b",
    re.IGNORECASE,
)

# a browser filter only as "in Comet", "on Edge": "sites to learn edge detection" is no browser
_BROWSER = re.compile(
    r"\b(?:in|on|using|from|with)\s+(?:the\s+)?(?:google\s+|microsoft\s+)?"
    r"(chrome|edge|brave|comet|firefox|opera|vivaldi|arc)\b",
    re.IGNORECASE,
)

# "what's a good site to practise SQL?", "can you suggest websites I could use?": advice
_SUGGEST = re.compile(
    r"\b(?:good|best|better|suggest\w*|recommend\w*|should\s+i\s+use"
    r"|could\s+use)\b",
    re.IGNORECASE,
)

# words a plain "list my sites" question holds besides its date and browser; any other word is
# a topic ("which sites do I use for DSA?"), for the passages
_LIST_WORDS = frozenset(
    "list all unique distinct every most top many often frequently usually "
    "visits use used using been ve s go gone surf surfed browser".split()
)

NOTES_OFF = "Notes and mistakes are switched off in Chat settings, so I can't read your study plan."

SITES_SHOWN = 2000  # "all the sites": every one, short of a runaway answer

_MD = re.compile(r"[*_`\[\]<>#|]")  # a model-written description stays plain text


def _count(x) -> int | None:
    """A stored count as an int (missing: 0), or None when it is not a number."""
    try:
        return int(x or 0)
    except TypeError, ValueError, OverflowError:
        return None


def _visits(a: dict, browser: str | None) -> tuple[int | None, int]:
    """(the visits a stored entry counts, None to skip it; the visits it leaves out for want of
    a stored browser) for `browser` (None: any)."""
    n = a.get("n", 0)
    if type(n) is not int and (n := _count(n)) is None:
        return None, 0  # a malformed entry is skipped, never the whole answer
    if not browser:
        return n, 0
    w = a.get("w")
    if not isinstance(w, dict):
        return None, n
    # ids are source keys ("comet/Default"); a bare browser name is accepted too
    per = [_count(c) for k, c in w.items() if isinstance(k, str) and k.split("/")[0] == browser]
    if None in per:
        return None, 0
    n = min(n, sum(per))  # a forget lowers "n" only
    return (n if n > 0 else None), 0


def _allowed_side(side, day: str, key: str, a, sources: dict) -> bool | None:
    """Whether a stored entry is private (`sides`), or None when it is malformed or its Chat
    switch (`private` or `browsing`) is off."""
    h = side(day, key) if isinstance(a, dict) else None
    if h is None or not sources.get("private" if h else "browsing"):
        return None
    return h


class _Tally:
    """The sites' visit counts, added up one stored entry at a time."""

    def __init__(self, sites_module, category_of):
        self.sites, self.category_of = sites_module, category_of
        self.seen: dict[str, dict] = {}
        self.meta: dict[str, tuple[str, str]] = {}  # key -> (site, category)

    def add(self, key: str, day: str, n: int, hidden: bool) -> None:
        if (m := self.meta.get(key)) is None:
            site, cat, _pd = self.sites._split(key)
            m = self.meta[key] = (site, cat or self.category_of(site))
        if (e := self.seen.get(m[0])) is None:
            e = self.seen[m[0]] = {"n": 0, "days": set(), "hidden": False, "cat": m[1]}
        e["n"] += n
        e["days"].add(day)
        e["hidden"] |= bool(hidden)


def _site_counts(vault: Vault, got, sources: dict, browser: str | None = None):
    """(seen {site: {n, days, hidden, cat}}, visits left out for want of a stored browser,
    days, llm cache, browse settings) for `got`'s days (None: all days), under Chat's
    `browsing` and `private` switches and the browsing settings (`sites._sides`): the one count
    behind the site list and the digest."""
    from keepfold.browse import load_settings, sites

    days = sites.lean_days(vault)
    llm = sites.load_cache(vault)["llm"]
    settings = load_settings()
    side, scat = sites._sides(settings, llm, days)
    lo, hi = (got[0].isoformat(), got[1].isoformat()) if got else ("", "9999")
    tally = _Tally(sites, scat)
    unknown = 0  # visits of a named browser's range stored before Keepfold kept the browser
    for day, keys in days.items():
        if not lo <= day <= hi or not isinstance(keys, dict):
            continue
        for key, a in keys.items():
            h = _allowed_side(side, day, key, a, sources)
            if h is None:
                continue
            n, left_out = _visits(a, browser)
            unknown += left_out
            if n is not None:
                tally.add(key, day, n, h)
    return tally.seen, unknown, days, llm, settings


def asks_sites(text: str, today: date | None = None) -> bool:
    """Whether `text` asks for a list of the sites the person visited (`site_list`): their own
    browsing, not a suggestion ("a good site for SQL") and no topic beyond dates and a browser."""
    if not (_SITES_Q.search(text) and _LIST_Q.search(text)) or _SUGGEST.search(text):
        return False
    b = _BROWSER.search(text)
    rest = text[: b.start()] + " " + text[b.end() :] if b else text
    dated = _when(rest, today or turn_context._today())
    words = {
        w for w in follow_ups.topic(rest, dated[2] if dated else (0, 0)).split() if not w.isdigit()
    }
    return not words - _LIST_WORDS  # "top 3 sites": a number is no topic


def site_list(
    vault: Vault, text: str, got, sources: dict, today: date | None = None, *, force: bool = False
) -> str | None:
    """The answer to a question asking for a list of sites (`asks_sites`, or `force`), or None
    for any other question:
    every site visited in `got`'s days (None: all days), most visits first, with its category
    and the local model's one-line description, under Chat's own source switches (`browsing`,
    `private`) and the browsing settings (a denied or Don't save site is never stored)."""
    today = today or turn_context._today()
    if not force and not asks_sites(text, today):
        return None
    b = _BROWSER.search(text)
    if not (sources.get("browsing") or sources.get("private")):
        return "Browsing is switched off in Chat settings, so I cannot list sites."
    browser = b[1].lower() if b else None
    seen, unknown, days, llm, settings = _site_counts(vault, got, sources, browser)
    when = _range_phrase(got, today, browser)
    notes = _site_notes(unknown, days, got, settings)
    if not seen:
        return " ".join([f"No sites are stored {when}."] + notes)
    order = sorted(seen.items(), key=lambda kv: (-kv[1]["n"], kv[0]))
    lines = [f"**{len(order)} site{'s' * (len(order) != 1)}** {when}, most visits first:", ""]
    lines += [_site_line(site, e, llm) for site, e in order[:SITES_SHOWN]]
    if len(order) > SITES_SHOWN:
        lines.append(f"- and {len(order) - SITES_SHOWN} more with fewer visits")
    return "\n".join(lines + ([""] + notes if notes else []))


def _range_phrase(got, today: date, browser: str | None) -> str:
    """ "from <the dates>" (or "in everything Keepfold has stored"), with the browser's name."""
    when = (
        f"from {turn_context._span(got[0], got[1], today)}"
        if got
        else "in everything Keepfold has stored"
    )
    return f"in {browser.title()} {when}" if browser else when


def _site_notes(unknown: int, days: dict, got, settings) -> list[str]:
    """The caveats under a site list: what the range leaves out and why."""
    notes = []
    if unknown:
        notes.append(
            f"{unknown} visit{'s' * (unknown != 1)} in this range were imported "
            "before Keepfold kept which browser they came from, so they are left out. "
            "Days your browsers no longer fully hold cannot get it back."
        )
    stored = min((d for d in days if isinstance(days[d], dict)), default=None)
    if stored and (got[0].isoformat() if got else "") < stored:
        notes.append(
            f"Keepfold has browsing from {stored} on; browsers keep about 90 days of "
            "history, so older days are here only if they were imported then."
        )
    if skipped := sorted(settings.skip_categories):
        notes.append(
            f"Categories set to Don't save ({', '.join(skipped)}) are never stored, so "
            "they cannot be listed; change that under Browsing in the app."
        )
    return notes


def _site_line(site: str, e: dict, llm: dict) -> str:
    """One site's bullet: category, visits, days and the local model's one-line description."""
    entry = llm.get(site) if isinstance(llm.get(site), dict) else {}
    # a visible site never shows what the model wrote from private titles ("h")
    said = (entry.get("h") or entry.get("v")) if e["hidden"] else entry.get("v")
    said = said if isinstance(said, dict) else {}
    desc = _MD.sub("", str(said.get("desc") or "")).strip()
    cat = "" if e["cat"] in ("", "other") else f" · {e['cat']}"
    nd = len(e["days"])
    return (
        f"- **{site}**{cat} · {e['n']} visit{'s' * (e['n'] != 1)} on {nd} "
        f"day{'s' * (nd != 1)}" + (f": {desc}" if desc else "")
    )
