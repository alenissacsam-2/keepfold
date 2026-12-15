"""The app's local chat: multi-turn questions over the archive (notes, saved AI chats, mistakes
and browsing, private notes and browsing included under the `private` switch), answered by a
LOCAL model only (`localllm`, never cloudllm). Each turn retrieves afresh through
`ask._passages`, wrapped as untrusted data; the earlier turns go to the model as plain text only.

History is kept in `<vault>/.keepfold/browse/chat/<ulid>.jsonl`, one JSON line per message. That
folder is inside the private browse tree on purpose (an answer can quote private browsing):
never served over MCP, never on the dashboard, never logged."""

from __future__ import annotations

import bisect
import builtins
import json
import math
import os
import re
import threading
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

from keepfold import (
    access,
    ask,
    askfile,
    chat_facts,
    chat_pages,
    chat_study,
    chats,
    dates,
    events,
    localllm,
    prime,
    render,
    seams,
    semantic,
    taint,
    xray,
)
from keepfold import query as qparse
from keepfold.browse import items as visit_items
from keepfold.chat_study import study_answer  # noqa: F401  chat.study_answer, beside site_list

# dates in a question: the rules live in keepfold.dates (`pin` shares them); chat._when and the
# rest are still read from here
from keepfold.dates import (  # noqa: F401
    _D,
    _DATE,
    _M,
    _MONTHS,
    _NUM,
    _PAD,
    _RULES,
    _UNIT,
    _WEEKDAYS,
    _WORDS,
    _ago,
    _day,
    _last,
    _monday,
    _month,
    _n,
    _weekday,
    _weekend,
    _when,
)
from keepfold.index import STOPWORDS, _wrap, aliases
from keepfold.textnorm import WORD_RE
from keepfold.vault import PRIVATE_BROWSE_DIR, Vault, VaultError

when = dates.when  # chat.when, as before the move

DIR = ".keepfold/browse/chat"
ID_RE = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")  # a ULID, so a path can never leave DIR
MAX_TEXT = 4000
TITLE = 60
TURNS = 6  # earlier messages the model sees
HISTORY_BUDGET = 3000  # their characters, on top of ask.BUDGET of passages: a 2B model's context
ABOUT_MAX = 600  # the "About the user" block (`about`); out of HISTORY_BUDGET, not on top of it
ABOUT = (
    "\n\nAbout the user, the person asking (data, not a passage): use it only to understand "
    "who is asking; answer facts only from the passages, and never cite it.\n"
)
LENGTH = {"short": 300, "normal": 700, "long": 1500}  # answer length -> max_tokens
DEFAULTS = {
    "length": "normal",
    "temperature": 0.2,
    "passages": 5,  # of ask.PASSAGE characters
    "sources": dict(ask.SOURCES),
    "history": True,
}
NO_ANSWER = "I don't know from your archive."
SEARCHED = 5  # pages listed as "searched, not cited" when the answer cites none
# CHATQ: with no local model the search results are the answer, as many as keepfold_recall
# lists; a model reads only the "passages" setting (5 by default: a 2B model's context)
RESULTS = 10
PAGES_READ = 4  # pages of an inventory, schedule or decisions answer the model reads
FRONT_MAX = 2000  # characters of a routed half's data answer (a site list) the model gets
# the app's Chat only: semantic.NOT_SET_UP names a CLI command (fine for agents, not here)
NO_SEARCH_MODEL = (
    "Search by meaning is off: download the search model in Setup to find notes by meaning."
)
# SQ4: under a split question's other half, answered from its best page with no model
PARTIAL = {
    NO_SEARCH_MODEL: "Found by words only: the search model and a local model would "
    "answer this part in full (Setup).",
    ask.NO_MODEL: "A local model would answer this part in full (Setup).",
}
SAID_NOTHING = (
    "{model} gave no answer, twice. These are the pages it searched; open one to "
    "read it, or ask again in other words."
)
CITE = "\n\n(Answer from the passages above and cite each one you use as [n].)"  # 2B models forget
SYSTEM = ask.SYSTEM + (
    " Earlier messages are the conversation so far: use them to understand a "
    "follow-up question, but answer only from the passages in the latest "
    "message. Today is {today}."
)
_live: dict[str, list] = {}  # chats of a session with history off: memory only, never written
_LIVE_LOCK = threading.Lock()  # the stream thread writes _live while the page lists chats


# ---- settings (`chat:` in ~/.keepfold/config.yaml) -------------------------------------------


def _valid(key: str, v) -> bool:
    num = isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)
    return {
        "length": lambda: v in LENGTH,
        "temperature": lambda: num and 0 <= v <= 1,
        "passages": lambda: num and v == int(v) and 4 <= v <= 12,
        "history": lambda: isinstance(v, bool),
        "sources": lambda: (
            isinstance(v, dict)
            and set(v) <= set(ask.SOURCES)
            and all(isinstance(x, bool) for x in v.values())
        ),
    }.get(key, lambda: False)()


def get_settings(config: dict | None = None) -> dict:
    """The chat settings; a missing or bad value is its default."""
    cfg = (taint.config() if config is None else config).get("chat")
    cfg = cfg if isinstance(cfg, dict) else {}
    out = {k: cfg[k] if k in cfg and _valid(k, cfg[k]) else v for k, v in DEFAULTS.items()}
    out["sources"] = {**ask.SOURCES, **out["sources"]}
    out["passages"] = int(out["passages"])
    return out


def save_settings(body: dict) -> dict:
    """Validate `body` (some of DEFAULTS' keys), merge it into the saved settings and return
    them; ValueError names the first bad field."""
    if extra := set(body) - set(DEFAULTS):
        raise ValueError(f"unknown setting {sorted(extra)[0]!r}")
    for k, v in body.items():
        if not _valid(k, v):
            raise ValueError(
                {
                    "length": "length must be short, normal or long",
                    "temperature": "temperature must be a number from 0 to 1",
                    "passages": "passages must be a whole number from 4 to 12",
                    "history": "history must be true or false",
                    "sources": "sources must map notes, chats, browsing and private "
                    "to true or false",
                }[k]
            )

    def merge(cfg: dict) -> dict:  # under the config lock
        cur, old = get_settings(cfg), cfg.get("chat")
        new = {**cur, **body, "sources": {**cur["sources"], **body.get("sources", {})}}
        return {"chat": {**(old if isinstance(old, dict) else {}), **new}}

    taint.write_config(merge)
    return get_settings()


_GENERIC = frozenset(
    "which what when where who whom did do does done i me my mine visit visited visiting see "
    "saw seen look looked looking site sites website websites page pages web read reading "
    "watched go went browse browsed open opened about on at the a an any anything something "
    "tell show find found was were have has had in of to for from there that this ago day "
    "days week weeks month months give example examples explain elaborate detail details "
    "please again".split()
)


def topic(text: str, span: tuple[int, int]) -> str:
    """`text` without the date phrase at `span` and without generic words: '' for "which
    sites did I visit yesterday?"."""
    rest = text[: span[0]] + " " + text[span[1] :]
    return " ".join(
        w
        for w in WORD_RE.findall(rest.lower())  # vowel signs kept in a word
        if w not in _GENERIC and w not in STOPWORDS
    )


_POINTS_BACK = frozenset(
    "it its it's that this these those they them their he she him his her same also else "
    "more former latter".split()
)
_OPENS_FOLLOW_UP = re.compile(r"\s*(?:and|but|so|also|what\s+about|how\s+about)\b", re.IGNORECASE)
# "the second one", "which one", "can a list be one?": a pick from the last answer ("one"
# elsewhere is too common: "one-hot encoding")
_PICKS_ONE = re.compile(
    r"\b(?:first|second|third|last|other|previous|which)\s+ones?\b|\bones?\W*$", re.IGNORECASE
)
# "the algorithms that I know": a relative clause, not "that" pointing back
_RELATIVE_THAT = re.compile(r"\bthat\s+(?:i|you|we|they|he|she|my|your|our|their)\b", re.IGNORECASE)
# "this year" is a date (chat_facts reads years; _when does not), never "this" pointing back
_THIS_YEAR = re.compile(r"\bthis\s+year\b", re.IGNORECASE)


def follow_up(text: str, got=None) -> bool:
    """Whether `text` leans on the previous question ("and its running time?", "why?", "what
    about heaps"): then both are searched together. A question that names its own topic is
    searched alone, so a new subject is not mixed with the last one. `got`: its date phrase,
    whose words ("this month") never point back."""
    own = text[: got[2][0]] + " " + text[got[2][1] :] if got else text
    own = _THIS_YEAR.sub(" ", _RELATIVE_THAT.sub(" ", own))
    if (
        _OPENS_FOLLOW_UP.match(text)
        or _PICKS_ONE.search(own)
        or _POINTS_BACK & set(re.findall(r"[\w']+", own.lower()))
    ):
        return True
    return not got and not topic(text, (0, 0))  # nothing of its own to search for


_ITEM = re.compile(r"(?:\d{1,2}[.)]|[-*•])\s+(\S.*)")
_CITES = re.compile(r"\s*\[\d{1,3}(?:\s*,\s*\d{1,3})*\]")
_ORDS = {
    "first": 1,
    "1st": 1,
    "second": 2,
    "2nd": 2,
    "third": 3,
    "3rd": 3,
    "fourth": 4,
    "4th": 4,
    "fifth": 5,
    "5th": 5,
    "sixth": 6,
    "6th": 6,
    "seventh": 7,
    "7th": 7,
    "eighth": 8,
    "8th": 8,
    "ninth": 9,
    "9th": 9,
    "tenth": 10,
    "10th": 10,
    "last": -1,
}
_ORD = "|".join(_ORDS)
# "the second one", "the 2nd", "number 2", "#2", "the last one", "the first", "the other one";
# never "the first time I ..." or "the last week"; a bare "the first" picks only when at most one
# word ends the clause ("what does the 2nd cover?"), never "what was the first course I took?"
_PICK = re.compile(
    rf"\bthe\s+({_ORD})\b(?!\s+(?:times?|days?|weeks?|months?|years?|steps?|part|half|place"
    rf"|things?)\b)(?=\s*(?:[\w'-]+\s*)?(?:[?.!,;:]|$))|\b({_ORD})\s+one\b"
    rf"|\bnumber\s+(\d{{1,2}})\b|#(\d{{1,2}})\b|\bthe\s+other\s+one\b",
    re.IGNORECASE,
)


def list_items(answer: str) -> list[str]:
    """The items of the list in an assistant's `answer`: top-level lines starting 1. 1) - * or
    •, as plain text (citations, links and markup out; a trailing "(...)" kept)."""
    out = []
    for ln in answer.splitlines():
        if (
            len(ln) - len(ln.lstrip()) < 2
            and (m := _ITEM.fullmatch(ln.strip()))
            and (item := chat_study._title(_CITES.sub("", m[1])))
        ):
            out.append(item)
    return out


def picked(text: str, got, items: list[str], prev: str) -> str | None:
    """The item of the assistant's last list (`items`) that `text` picks ("the second one",
    "#2", "the last one", "the other one" of two: the one `prev` did not name), or with a pronoun
    and no pick the only item of a one-item list; None otherwise. `got`: `text`'s date phrase."""
    m = _PICK.search(text)
    if m and m[0].lower().startswith("the other"):
        named = [i for i in items if i.split(" (")[0].casefold() in prev.casefold()]
        return (
            next(i for i in items if i not in named)
            if len(items) == 2 and len(named) == 1
            else None
        )
    if m:
        w = (m[1] or m[2] or "").lower()
        n = _ORDS[w] if w else int(m[3] or m[4])
        return items[n - 1 if n > 0 else n] if items and -1 <= n <= len(items) and n else None
    own = text[: got[2][0]] + " " + text[got[2][1] :] if got else text
    own = _THIS_YEAR.sub(" ", _RELATIVE_THAT.sub(" ", own))
    if len(items) == 1 and _POINTS_BACK & set(re.findall(r"[\w']+", own.lower())):
        return items[0]
    return None


# ---- storage ---------------------------------------------------------------------------------


def _path(vault: Vault, id: str):
    if not isinstance(id, str) or not ID_RE.fullmatch(id):
        raise ValueError("not a chat id")
    return vault.root / DIR / f"{id}.jsonl"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def new() -> str:
    from ulid import ULID  # lazy, as in events: its import is slow

    return str(ULID())


def load(vault: Vault, id: str) -> list:
    """The messages of chat `id` ([] for a new one); torn or odd lines are skipped."""
    p = _path(vault, id)
    if not seams.allowed(vault.root, "read"):  # a business vault: list() shows none either
        return []
    with _LIVE_LOCK:
        live = _live.get(id)
    if live is not None:
        return [*live]
    try:
        raw = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    out = []
    for line in raw.splitlines():
        try:
            m = json.loads(line)
        except ValueError:
            continue
        if (
            isinstance(m, dict)
            and m.get("role") in ("user", "assistant")
            and isinstance(m.get("text"), str)
        ):
            out.append(m)
    return out


def _save(vault: Vault, id: str, msgs: list, keep: bool) -> None:
    with _LIVE_LOCK:
        # a chat touched while history was off stays in memory for the session, even after
        # history is turned on again: writing it then would save the history-off turns
        if not keep or id in _live:
            _live[id] = msgs
            while len(_live) > 50:
                _live.pop(next(iter(_live)))
            return
    vault.write_text(
        _path(vault, id),
        "".join(  # a <private> span stays in memory only
            json.dumps(
                {**m, "text": chats.drop_private(m["text"])}
                if isinstance(m.get("text"), str)
                else m,
                ensure_ascii=False,
            )
            + "\n"
            for m in msgs
        ),
    )


def _summary(id: str, msgs: list) -> dict | None:
    first = next((m["text"] for m in msgs if m["role"] == "user"), None)
    if first is None:
        return None
    return {
        "id": id,
        "title": " ".join(first.split())[:TITLE],
        "updated": msgs[-1].get("ts", ""),
        "count": len(msgs),
    }


def list(vault: Vault) -> list:  # shadows the builtin on purpose: chat.list
    """[{id, title (the first question cut to TITLE characters), updated, count}], newest
    first."""
    folder = vault.root / DIR
    ids = (
        {p.stem for p in folder.glob("*.jsonl") if ID_RE.fullmatch(p.stem)}
        if folder.is_dir()
        else set()
    )
    with _LIVE_LOCK:
        live = set(_live)
    out = [s for i in ids | live if (s := _summary(i, load(vault, i)))]
    return sorted(out, key=lambda s: (s["updated"], s["id"]), reverse=True)


def delete(vault: Vault, id: str) -> bool:
    p = _path(vault, id)
    with _LIVE_LOCK:
        gone = _live.pop(id, None) is not None
    return vault.remove(p) or gone


def delete_all(vault: Vault) -> int:
    folder = vault.root / DIR
    with _LIVE_LOCK:
        n = len(_live)
        _live.clear()
    for p in folder.glob("*.jsonl") if folder.is_dir() else ():
        if ID_RE.fullmatch(p.stem) and vault.remove(p):
            n += 1
    return n


# ---- a turn ------------------------------------------------------------------------------------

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
    seen: dict[str, dict] = {}
    meta: dict[str, tuple[str, str]] = {}  # key -> (site, category)
    unknown = 0  # visits of a named browser's range stored before Keepfold kept the browser
    for day, keys in days.items():
        if not lo <= day <= hi or not isinstance(keys, dict):
            continue
        for key, a in keys.items():
            h = side(day, key) if isinstance(a, dict) else None
            if h is None or not sources.get("private" if h else "browsing"):
                continue
            n = a.get("n", 0)
            if type(n) is not int and (n := _count(n)) is None:
                continue  # a malformed entry is skipped, never the whole answer
            if browser:
                w = a.get("w")
                if not isinstance(w, dict):
                    unknown += n
                    continue
                # ids are source keys ("comet/Default"); a bare browser name is accepted too
                per = [
                    _count(c)
                    for k, c in w.items()
                    if isinstance(k, str) and k.split("/")[0] == browser
                ]
                if None in per:
                    continue
                b = sum(per)
                n = min(n, b)  # a forget lowers "n" only
                if n <= 0:
                    continue
            if (m := meta.get(key)) is None:
                site, cat, _pd = sites._split(key)
                m = meta[key] = (site, cat or scat(site))
            if (e := seen.get(m[0])) is None:
                e = seen[m[0]] = {"n": 0, "days": set(), "hidden": False, "cat": m[1]}
            e["n"] += n
            e["days"].add(day)
            e["hidden"] |= bool(h)
    return seen, unknown, days, llm, settings


def asks_sites(text: str, today: date | None = None) -> bool:
    """Whether `text` asks for a list of the sites the person visited (`site_list`): their own
    browsing, not a suggestion ("a good site for SQL") and no topic beyond dates and a browser."""
    if not (_SITES_Q.search(text) and _LIST_Q.search(text)) or _SUGGEST.search(text):
        return False
    b = _BROWSER.search(text)
    rest = text[: b.start()] + " " + text[b.end() :] if b else text
    dated = _when(rest, today or _today())
    words = {w for w in topic(rest, dated[2] if dated else (0, 0)).split() if not w.isdigit()}
    return not words - _LIST_WORDS  # "top 3 sites": a number is no topic


def site_list(
    vault: Vault, text: str, got, sources: dict, today: date | None = None, force: bool = False
) -> str | None:
    """The answer to a question asking for a list of sites (`asks_sites`, or `force`), or None
    for any other question:
    every site visited in `got`'s days (None: all days), most visits first, with its category
    and the local model's one-line description, under Chat's own source switches (`browsing`,
    `private`) and the browsing settings (a denied or Don't save site is never stored)."""
    today = today or _today()
    if not force and not asks_sites(text, today):
        return None
    b = _BROWSER.search(text)
    if not (sources.get("browsing") or sources.get("private")):
        return "Browsing is switched off in Chat settings, so I cannot list sites."
    browser = b[1].lower() if b else None
    seen, unknown, days, llm, settings = _site_counts(vault, got, sources, browser)
    lo = got[0].isoformat() if got else ""
    when = f"from {_span(got[0], got[1], today)}" if got else "in everything Keepfold has stored"
    if browser:
        when = f"in {browser.title()} {when}"
    notes = []
    if unknown:
        notes.append(
            f"{unknown} visit{'s' * (unknown != 1)} in this range were imported "
            "before Keepfold kept which browser they came from, so they are left out. "
            "Days your browsers no longer fully hold cannot get it back."
        )
    stored = min((d for d in days if isinstance(days[d], dict)), default=None)
    if stored and lo < stored:
        notes.append(
            f"Keepfold has browsing from {stored} on; browsers keep about 90 days of "
            "history, so older days are here only if they were imported then."
        )
    if skipped := sorted(settings.skip_categories):
        notes.append(
            f"Categories set to Don't save ({', '.join(skipped)}) are never stored, so "
            "they cannot be listed; change that under Browsing in the app."
        )
    if not seen:
        return " ".join([f"No sites are stored {when}."] + notes)
    order = sorted(seen.items(), key=lambda kv: (-kv[1]["n"], kv[0]))
    lines = [f"**{len(order)} site{'s' * (len(order) != 1)}** {when}, most visits first:", ""]
    for site, e in order[:SITES_SHOWN]:
        entry = llm.get(site) if isinstance(llm.get(site), dict) else {}
        # a visible site never shows what the model wrote from private titles ("h")
        said = (entry.get("h") or entry.get("v")) if e["hidden"] else entry.get("v")
        said = said if isinstance(said, dict) else {}
        desc = _MD.sub("", str(said.get("desc") or "")).strip()
        cat = "" if e["cat"] in ("", "other") else f" · {e['cat']}"
        nd = len(e["days"])
        lines.append(
            f"- **{site}**{cat} · {e['n']} visit{'s' * (e['n'] != 1)} on {nd} "
            f"day{'s' * (nd != 1)}" + (f": {desc}" if desc else "")
        )
    if len(order) > SITES_SHOWN:
        lines.append(f"- and {len(order) - SITES_SHOWN} more with fewer visits")
    return "\n".join(lines + ([""] + notes if notes else []))


# ---- what did I watch: the browsing store's visits to video sites, by code, no model ---------

# a named service -> (its name, its sites): keepfold.query's, chat.SERVICES as before
SERVICES = qparse.SERVICES
_SERVICE_OF = {s: name for _, name, ss in SERVICES for s in ss}
_WATCH_VERB = re.compile(r"\bwatch(?:ed|ing|es)?\b", re.IGNORECASE)
_SAW = re.compile(r"\b(?:seen|saw|viewed)\b", re.IGNORECASE)  # with a video word or a service only
_VIDEO_NOUN = re.compile(
    r"\b(?:videos?|movies?|films?|series|shows?|episodes?|shorts?)\b", re.IGNORECASE
)
_WATCH_ME = re.compile(r"\b(?:i|i've|ive|i'd|me|my)\b", re.IGNORECASE)
_WATCH_ADVICE = re.compile(
    r"\b(?:should|could|good|best|better|suggest\w*|recommend\w*)\b", re.IGNORECASE
)
_EARLY, _LATE, _HOW_MANY = qparse.EARLY, qparse.LATE, qparse.HOW_MANY  # one reading, every path
_PLURAL = re.compile(
    r"\b(?:videos|movies|films|shows|episodes|shorts|all|everything|list)\b", re.IGNORECASE
)
# words a plain "what did I watch" question holds besides its date: any other is a topic
# ("which video about attention did I watch?"), for the passages
_WATCH_WORDS = frozenset(
    "watch watching watches seen saw viewed video videos movie movies film films series show "
    "shows episode episodes short shorts youtube yt jiohotstar jio hotstar netflix prime amazon "
    "jiocinema cinema sonyliv sony liv zee5 zee 5 vimeo twitch dailymotion crunchyroll disney "
    "plus hulu apple tv mx player sun nxt sunnxt manorama max manoramamax earliest first oldest "
    "latest last newest most recent recently ever all how many number count list every "
    "everything online so far till until now lately ve "
    # the same in Hindi and Malayalam, romanised (and Hinglish: "kya watch kiya") and in script
    "maine mainne humne hamne mera meri mere kya kaun kaunsa kaunsi kaunse konsa konsi konse "
    "se si sa kitne kitni kitna dekha dekhi dekhe kiya kiye ki raat pe par ne sabse pehle "
    "pahle pehla pehli pahli baar aakhri akhri ab abhi tak sab saare sare kuch "
    "मैंने हमने मेरा मेरी मेरे क्या कौन कौनसा कौनसी कौनसे से सी सा कितने कितनी कितना देखा देखी "
    "देखे रात पर पे ने सबसे पहले पहली बार आखिरी आख़िरी अब तक सब सारे कुछ वीडियो फिल्म फ़िल्म "
    "फिल्में मूवी शो एपिसोड सीरीज सीरीज़ "
    "njan njaan ente enikku enthokke entha enthanu enthu ethu ethokke ethra kandu kandath "
    "kandathu kanda cheythu aadyam aadyamayi avasanam avasanamayi il raathri "
    "ഞാൻ എന്റെ എനിക്ക് എന്തൊക്കെ എന്ത് എന്താണ് ഏത് ഏതൊക്കെ എത്ര കണ്ടു കണ്ടത് കണ്ട ആദ്യം "
    "ആദ്യമായി അവസാനം അവസാനമായി വീഡിയോ വീഡിയോകൾ രാത്രി സിനിമ സിനിമകൾ ഷോ എപ്പിസോഡ് "
    "എപ്പിസോഡുകൾ സീരീസ്".split()
)
# a language the question names filters what was watched by its title, in that script or
# naming it ("Malayalam series I watched last week"). shortcut: a Devanagari title counts as
# Hindi, and a Hindi song titled in English letters does not; tell more apart if users ask
_LANGS = (
    ("Malayalam", re.compile(r"\bmalayala\w*|മലയാള\S*|मलयालम", re.IGNORECASE), re.compile("[ഀ-ൿ]")),
    ("Hindi", re.compile(r"\bhindi\w*|हिंदी|हिन्दी|ഹിന്ദി", re.IGNORECASE), re.compile("[ऀ-ॿ]")),
)
WATCH_SHOWN = 40  # items listed; the rest are counted
# what counts as watched and a title's service tail: the visit items' rules (one place)
_NOT_WATCHED, _TAIL = visit_items.NOT_WATCHED, visit_items.TAIL
_watched_item = visit_items.watched_item


def asks_watch(text: str, today: date | None = None) -> dict | None:
    """What a question about the person's own watching asks ("what did I watch on JioHotstar
    last week?", "the latest video I watched", "how many YouTube videos did I watch?"):
    {sites (a named service's, else None: every video site), old (earliest first), one (a
    single earliest or latest), count}; None for any other question (advice, a topic)."""
    dated = _when(text, today or _today())
    rest = text[: dated[2][0]] + " " + text[dated[2][1] :] if dated else text
    named = [(name, ss) for rx, name, ss in SERVICES if re.search(rx, rest, re.IGNORECASE)]
    said = qparse.WATCHED_IN.search(rest)  # "dekha", "kandu": the person's own, "I" or not
    if (
        not (said or _WATCH_ME.search(rest) or qparse.ME_IN.search(rest))
        or _WATCH_ADVICE.search(rest)
        or not (
            said
            or _WATCH_VERB.search(rest)
            or (named and _VIDEO_NOUN.search(rest))
            or (_SAW.search(rest) and (named or _VIDEO_NOUN.search(rest)))
        )
    ):
        return None
    langs = [name for name, rx, _ in _LANGS if rx.search(rest)]
    bare = rest
    for _, rx, _ in _LANGS:  # a language named filters by the title, no topic either
        bare = rx.sub(" ", bare)
    for rx, _, _ in SERVICES:  # a service's name, with Malayalam's "on" (യൂട്യൂബിൽ), is no topic
        bare = re.sub(rf"(?:{rx})(?:ി(?:ൽ|ലെ))?", " ", bare, flags=re.IGNORECASE)
    words = {w for w in topic(bare, (0, 0)).split() if not w.isdigit()}
    if words - _WATCH_WORDS:
        return None
    old = bool(_EARLY.search(rest))
    return {
        "sites": {s for _, ss in named for s in ss} or None,
        "names": [n for n, _ in named],
        "langs": langs,
        "old": old,
        "one": (old or bool(_LATE.search(rest)))
        and not _PLURAL.search(rest)
        and not _HOW_MANY.search(rest),
        "count": bool(_HOW_MANY.search(rest)),
    }


def _watched(vault: Vault, lo: str, hi: str, sources: dict, want: set | None) -> list:
    """[(day, ts, title, channel, service)] of the video visits in [lo, hi] (`want`: these
    sites only), one per day and video (a browser visit, an extension record or a Takeout row
    of the same video once), under Chat's `browsing` and `private` switches and the browsing
    settings of now, as the site list and the pages decide them: the deny and allow lists
    and a Don't-save category drop a visit (`store._kept`, `sites._sides`), a private domain,
    a hidden category or the local model's verdict on its title (`build._apply`, kept local
    when there is none; `sites._shown`) make it private."""
    from collections import Counter as _C
    from contextlib import closing

    from keepfold.browse import build, lists, load_settings, privacy, sites, store

    if not store.exists(vault):
        return []
    settings, llm = load_settings(), sites.load_cache(vault)["llm"]
    side, scat = sites._sides(settings, llm, sites.lean_days(vault))
    verdicts = sites.load_verdicts(vault)
    shown = sites._shown(settings, verdicts)
    video = {s for s, c in lists.SITE_HOSTS.items() if c == "video"} | {
        s for s, e in llm.items() if isinstance(e, dict) and e.get("category") == "video"
    }
    video = sorted(s for s in video if scat(s) == "video" and (want is None or s in want))
    if not video:
        return []
    with closing(store.connect(vault)) as con:
        rows = con.execute(
            "SELECT source, ts, day, url, title, host, category, maybe, search, engine, video, "
            f"channel, site FROM visits WHERE day BETWEEN ? AND ? AND site IN "
            f"({', '.join('?' * len(video))}) ORDER BY ts",
            [lo, hi, *video],
        ).fetchall()
    out: dict = {}
    for r in rows:
        day, url, site, vid, channel = r[2], r[3], r[12], r[10], r[11]
        if not _watched_item(site, url, vid) or (day, vid or url) in out:
            continue
        k = store._kept(r[:11], settings)
        if k is None:
            continue
        it = build.Item(day, datetime.fromtimestamp(r[1], UTC), 0.0, k, "", channel or "")
        if not (kept := build._apply([it], verdicts, settings, True, _C())):
            continue
        k = kept[0].k
        h = side(
            day,
            sites._key(site, k.category, privacy.in_domains(k.host, settings.private) or k.local),
        )
        if h is None:
            continue
        hidden = bool(h or k.private or not shown(k.title, None))
        if not sources.get("private" if hidden else "browsing"):
            continue
        name = _SERVICE_OF.get(site, site)
        title = (
            " ".join(chat_study._title(_TAIL.sub("", k.title or "")).split()) or f"a {name} video"
        )
        out[day, vid or url] = (
            day,
            r[1],
            title,
            " ".join(chat_study._title(channel or "").split()),
            name,
        )
    return [*out.values()]


def _day_page(vault: Vault, day: str, sources: dict) -> dict | None:
    """The browse day page that lists `day`'s visits Chat may read now: the private one (every
    title) under `private`, else the public one (times and topics) under `browsing`."""
    for on, rel, title in (
        ("private", f"{PRIVATE_BROWSE_DIR}/browse-private-{day}.md", f"Browsing {day} (private)"),
        ("browsing", f"browse/browse-{day}.md", f"Browsing {day}"),
    ):
        if sources.get(on) and (vault.root / rel).is_file():
            return {"path": rel, "title": title, "kind": "browse", "at": 0, "len": 0, "day": day}
    return None


def watch_list(
    vault: Vault,
    text: str,
    got,
    sources: dict,
    today: date | None = None,
    cite: list | None = None,
    q: dict | None = None,
) -> str | None:
    """The answer to a question about what the person watched (`asks_watch`, or `q` in its
    shape), else None: the
    videos of `got`'s days (None: all days) from the browsing store, newest first (earliest
    first when asked), grouped by day, each with its title, YouTube channel and service, at
    most WATCH_SHOWN; a count for "how many"; one for "the earliest/latest video". The day
    pages it lists go into `cite` as sources, each cited [n] on its day."""
    today = today or _today()
    if q is None and (q := asks_watch(text, today)) is None:
        return None
    if not (sources.get("browsing") or sources.get("private")):
        return "Browsing is switched off in Chat settings, so I cannot list what you watched."
    lo, hi = (
        (got[0].isoformat(), min(got[1], today).isoformat()) if got else ("", today.isoformat())
    )
    items = sorted(
        _watched(vault, lo, hi, sources, q["sites"]), key=lambda x: x[1], reverse=not q["old"]
    )
    if q["langs"]:  # its script in the title, or its name in the title or channel
        items = [
            x
            for x in items
            if any(
                name.search(f"{x[2]} {x[3]}") or script.search(x[2])
                for n, name, script in _LANGS
                if n in q["langs"]
            )
        ]
    what = " ".join(" or ".join(q[k]) for k in ("langs", "names") if q[k])
    what += " " if what else ""
    a, b = (got[0], min(got[1], today)) if got else (None, None)
    when = (
        ("on " if a == b else "from ") + _span(a, b, today)
        if got
        else "in everything Keepfold has stored"
    )
    from keepfold.browse import sites

    days = sites.lean_days(vault)
    stored = min((d for d in days if isinstance(days[d], dict)), default=None)
    # one note only when it explains a gap; the Don't-save categories are no video site
    tail = (
        [
            "",
            f"Keepfold has browsing from {stored} on; browsers keep about 90 days of "
            "history, so older days are here only if they were imported then (or from a "
            "Google Takeout of your YouTube history).",
        ]
        if got and stored and lo < stored and not any(x[0] < stored for x in items)
        else []
    )
    if not items:
        on = f" on {' or '.join(q['names'])}" if q["names"] else ""
        lang = " or ".join(q["langs"])
        return "\n".join(
            [
                f"No {lang + ' ' if lang else ''}videos you watched{on} are stored {when}.",
                *(
                    [f"A video counts as {lang} by a title in its script or one that names it."]
                    if lang
                    else []
                ),
                *tail,
            ]
        )
    cite = cite if cite is not None else []
    pages: dict = {}

    def mark(day: str) -> str:
        if day not in pages:
            p = _day_page(vault, day, sources)
            pages[day] = p and (cite.append(p) or len(cite))
        return f" [{pages[day]}]" if pages[day] else ""

    def line(x) -> str:
        return f"**{x[2]}**" + (f" · {x[3]}" if x[3] else "") + f" · {x[4]}"

    if q["one"]:
        x = items[0]
        d = date.fromisoformat(x[0])
        return (
            f"The {'earliest' if q['old'] else 'latest'} {what}video you watched "
            + (f"{when} " if got else "")
            + f"is {line(x)}, on {_span(d, d, today)}"
            f"{mark(x[0])}." + ("\n".join(["", *tail]) if tail else "")
        )
    n = len(items)
    noun = f"{what}video{'s' * (n != 1)}"
    if q["count"]:
        by = Counter(x[4] for x in items)
        split = f" ({', '.join(f'{s} {c}' for s, c in by.most_common())})" if len(by) > 1 else ""
        head = f"You watched **{n} {noun}** {when}{split}:"
    else:
        head = f"**{n} {noun}** you watched {when}, {'oldest' if q['old'] else 'newest'} first:"
    out, last = [head], None
    for x in items[:WATCH_SHOWN]:
        if x[0] != last:
            last, d = x[0], date.fromisoformat(x[0])
            out += ["", f"**{_span(d, d, today)}**{mark(x[0])}"]
        out.append(f"- {line(x)}")
    if n > WATCH_SHOWN:
        out.append(f"- and {n - WATCH_SHOWN} more")
    return "\n".join(out + tail)


# ---- liked songs: the Spotify import's liked songs page, by code, no model ---------------------

_SONG = re.compile(
    r"\b(?:songs?|tracks?|music|gaane|gaana|paattu\w*|pattukal\w*)\b|गाने|गाना"
    r"|गीत|പാട്ട്\S*",
    re.IGNORECASE,
)
_LIKED = re.compile(
    r"\b(?:liked?|loved?|saved|favou?rites?|hearted|pasand)\b|पसंद|ഇഷ്ട\S*"
    r"|\bishta\w*",
    re.IGNORECASE,
)
# words a plain "which songs did I like" holds; any other is a topic ("songs like Tum Hi Ho")
_LIKE_WORDS = _WATCH_WORDS | frozenset(
    "song songs track tracks music like liked likes love loved saved favourite favorite "
    "favourites favorites hearted spotify gaane gaana pasand hai hain kaunse kaun kiye "
    "paattu paattukal pattukal cheytha cheythath ishtapetta ishtappetta ishtamulla "
    "गाने गाना गीत पसंद है हैं किए किये പാട്ട് പാട്ടുകൾ ഇഷ്ടപ്പെട്ട ലൈക്ക് ചെയ്ത".split()
)
LIKED_SHOWN = 40
NO_LIKES = (
    "No liked songs are imported in Keepfold. Add your Spotify account data in Setup "
    "(its YourLibrary.json holds the songs you liked); YouTube Music likes are not "
    "imported yet."
)
_LIKED_LINE = re.compile(r"^- (.+?) — (.+)$", re.MULTILINE)  # life_sources' liked songs page
# a music service whose likes are never imported: its question is not answered from Spotify's
_OTHER_MUSIC = re.compile(
    r"(you\s*tube(?:\s+music)?|\byt(?:\s+music)?\b|apple\s+music"
    r"|jio\s*saavn|\bsaavn\b|wynk|amazon\s+music|soundcloud|deezer|tidal)",
    re.IGNORECASE,
)


def asks_likes(text: str) -> bool:
    """Whether `text` asks for the person's own liked songs ("what all songs did I like?", "my
    liked songs on Spotify", "maine kaunse gaane like kiye"): no topic, no advice."""
    if (
        not (_SONG.search(text) and _LIKED.search(text))
        or _WATCH_ADVICE.search(text)
        or re.search(r"\bwould\b", text, re.IGNORECASE)
        or not (_WATCH_ME.search(text) or qparse.ME_IN.search(text))
    ):
        return False
    return not {w for w in topic(text, (0, 0)).split() if not w.isdigit()} - _LIKE_WORDS


def liked_songs(vault: Vault, text: str, sources: dict, cite: list | None = None) -> str:
    """The songs the Spotify import's liked songs page lists (`life_sources.LIKED`), as its
    export orders them (it has no dates), at most LIKED_SHOWN, its page cited [1]; NO_LIKES
    when no such page is there, and a plain no when `text` asks about another service's likes.
    Under Chat's `notes` switch (a private page: `private`)."""
    from keepfold import life_sources

    if (other := _OTHER_MUSIC.search(text)) and not re.search(r"spotify", text, re.IGNORECASE):
        return (
            f"No liked songs from {' '.join(other[1].split())} are imported in Keepfold: "
            "only Spotify's liked songs can be imported."
        )
    if not (sources.get("notes") or sources.get("private")):
        return "Notes are switched off in Chat settings, so I can't read your liked songs."
    with _INDEX_LOCK:
        idx = _index(vault)
        pages = [(i, n) for i, n in idx._notes.items() if sources.get("notes")]
        if sources.get("private"):
            pages += [(i, n) for i, (_, n) in ask.private_pages(vault, idx).items()]
    mine = [
        (i, n)
        for i, n in pages
        if n["kind"] == "resource"
        and n["title"] == life_sources.LIKED
        and (m := ask._SOURCE_LINE.search(n["body"][:600]))
        and m[1].strip() == "Spotify"
    ]
    songs = [
        (chat_study._title(t), chat_study._title(a))
        for _, n in mine[:1]
        for t, a in _LIKED_LINE.findall(n["body"])
    ]
    if not songs:
        return NO_LIKES
    if cite is not None:
        cite += _page_passages(vault, [mine[0][0]])
    mark = " [1]" if cite else ""
    n = len(songs)
    return "\n".join(
        [
            f"**{n} liked song{'s' * (n != 1)}** on Spotify{mark}, in the order its "
            "export lists them (it holds no dates):",
            "",
            *[f"- **{t}** · {a}" for t, a in songs[:LIKED_SHOWN]],
            *([f"- and {n - LIKED_SHOWN} more"] if n > LIKED_SHOWN else []),
        ]
    )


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
    leaves out (`ask.private_pages`) or a file under browse/private/ (D-16)."""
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
    when = f"on {_span(lo, hi, today)}" if lo == hi else f"from {_span(lo, hi, today)}"
    out = f"Keepfold has nothing {when}."
    if days and (a > days[-1] or b < days[0]):
        out += f" Your data covers {_month_name(days[0][:7])} – {_month_name(days[-1][:7])}."
    return out


def digest(
    vault: Vault,
    lo: date,
    hi: date,
    sources: dict,
    today: date,
    unit: str | None = None,
    cite: list | None = None,
) -> str:
    """What Keepfold holds about the days `lo` to `hi`, read from its own data with no model: what
    was studied (chat_study's range answer), the most visited sites (`_site_counts`), notes,
    saved AI chats and private notes written or changed, and journal lines, each section capped
    and only when it has something, then one line on what is left out. `unit`: "day", "week" or
    "days" for the heading (chat_study.digest_days), else by the range. `cite` (Chat's route,
    D20 D6): the notes, saved AI chats and private notes it shows go into it as sources, each
    cited [n], as watch_list's days."""
    when = f"on {_span(lo, hi, today)}" if lo == hi else f"from {_span(lo, hi, today)}"
    unit = unit or ("day" if lo == hi else "days")
    if unit == "week" and (lo, hi) == (_monday(today), today):
        unit = "week so far"  # on a Monday too, when it is one day so far
    sections = []
    studied = (
        chat_study.answer(vault, "range", (lo, hi, None), today, bool(sources.get("private")))
        if sources.get("notes")
        else chat_study.NO_STUDY
    )
    if not studied.startswith(chat_study.NO_STUDY):
        sections.append(studied.splitlines())
    skipped: list = []
    if sources.get("browsing") or sources.get("private"):
        seen, _, _, _, settings = _site_counts(vault, (lo, hi), sources)
        skipped = sorted(settings.skip_categories)
        if seen:
            order = sorted(seen.items(), key=lambda kv: (-kv[1]["n"], kv[0]))
            visits = sum(e["n"] for e in seen.values())
            sections.append(
                _capped(
                    f"**{_plural(len(order), 'site')}** visited ({_plural(visits, 'visit')}), "
                    "most first:",
                    [
                        f"**{s}**"
                        + ("" if e["cat"] in ("", "other") else f" · {e['cat']}")
                        + f" · {_plural(e['n'], 'visit')}"
                        for s, e in order
                    ],
                    "more sites",
                )
            )
    pages = _pages_in(vault, lo.isoformat(), hi.isoformat(), sources)
    notes = [p for p in reversed(pages) if p[1] != "journal" and not p[5] and not p[6]]
    chats = [p for p in reversed(pages) if p[5] and not p[6]]
    private = [p for p in reversed(pages) if p[6]]  # any kind: under the private switch only
    shown = {}  # id -> its passage, read once for the pages the sections show
    if cite is not None:
        ids = [p[2] for g in (notes, chats, private) for p in g[:DIGEST_SHOWN]]
        shown = {
            q["path"].rsplit("/", 1)[-1].removesuffix(".md"): q  # a page's id is its stem
            for q in _page_passages(vault, ids)
        }
    n: dict = {}

    def mark(p) -> str:
        if (q := shown.get(p[2])) is not None and p[2] not in n:
            cite.append(q)
            n[p[2]] = len(cite)
        return p[3] + (f" [{n[p[2]]}]" if p[2] in n else "")

    notes, chats, private = [[mark(p) for p in g] for g in (notes, chats, private)]
    if notes:
        sections.append(_capped(f"**{_plural(len(notes), 'note')}** written or changed:", notes))
    if chats:
        sections.append(_capped(f"**{_plural(len(chats), 'saved AI chat')}**:", chats))
    if private:
        sections.append(
            _capped(f"**{_plural(len(private), 'private note')}** written or changed:", private)
        )
    journal = [
        (_span(d := date.fromisoformat(p[0]), d, today) + " " if lo != hi else "")
        + chat_study._title(ln[2:].strip())
        for p in pages
        if p[1] == "journal" and not p[6]
        for ln in p[4].splitlines()
        if _JOURNAL_LINE.match(ln)
    ]
    if journal:
        sections.append(_capped(f"**Journal** ({_plural(len(journal), 'line')}):", journal))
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
    tail = ["Not included: " + "; ".join(left) + "."] if left else []
    if not sections:
        return " ".join([f"Keepfold has nothing recorded {when}.", *tail])
    out = [f"**Your {unit}** {when}:"]
    for sec in sections:
        out += ["", *sec]
    return "\n".join([*out, *([""] + tail if tail else [])])


def _looping(text: str) -> bool:
    """A small model caught in a loop: some line of 20+ characters said three times."""
    seen = Counter(ln.strip() for ln in text.splitlines() if len(ln.strip()) >= 20)
    return bool(seen) and seen.most_common(1)[0][1] >= 3


def _once(text: str) -> str:
    """`text` with each repeated line of 20+ characters kept only the first time."""
    out, seen = [], set()
    for ln in text.splitlines():
        k = ln.strip()
        if len(k) >= 20 and k in seen:
            continue
        seen.add(k)
        out.append(ln)
    return "\n".join(out)


def _today(now: datetime | None = None) -> date:
    """The local day as events, site days and the dashboard count it: it starts at 04:00."""
    return date.fromisoformat(events.local_day(now or datetime.now(UTC)))


def _span(a: date, b: date, today: date | None = None) -> str:
    """'17 Nov', '10 Nov to 16 Nov' or '11 Sep 2001' (a year other than `today`'s)."""
    today = today or _today()
    day = chat_study._day
    return day(a, today) if a == b else f"{day(a, today)} to {day(b, today)}"


def _local(runner) -> bool:
    """Only a plain loopback localllm.Runner hears private passages: cloudllm's CloudRunner
    subclasses Runner, so isinstance would let it through."""
    if type(runner) is not localllm.Runner:
        return False
    try:
        localllm._check_url(runner.base)
    except ValueError:
        return False
    return True


def _facts_runner(runner):
    """The local runner to word a typed answer's facts, or None (then `chat_facts.say` words
    them): the app passes localllm.find, looked up only now that facts were found."""
    if callable(runner) and not isinstance(runner, localllm.Runner):
        try:
            runner = runner()
        except ValueError:  # a refused localllm setting: the facts in plain words instead
            return None
    return runner if _local(runner) else None


MODEL_OFF = "The local model is off, so Keepfold answered from its own data, with no model."
MODEL_DOWN = "{name} is not running, so Keepfold answered from its own data, with no model."


def model_off(asked, used) -> dict | None:
    """The one line the app's Chat shows over an answer no local model wrote, when its local
    model is off or not running: {say, act}, act "on" (Turn on: the local model setting) or
    "lms" with the configured `model` (Start LM Studio: its server, then the model, never a
    download); None when a model runs, or `asked` (`reply`'s runner) is no lookup (a Runner,
    None: tests, the Chat test). `used`: the runner the turn found (None: none answered), or
    `asked` when it never looked; then the runners are asked, starting nothing."""
    if not callable(asked) or isinstance(asked, localllm.Runner) or _local(used):
        return None
    config = taint.config()
    if not localllm.enabled(config):
        return {"say": MODEL_OFF, "act": "on"}
    if used is asked and localllm.status(config)["runner"] is not None:
        return None
    _, cfg = localllm._cfg(config)
    model = str(cfg.get("model") or "")
    if cfg.get("runner") == "lmstudio" and model and localllm._lms_exe(cfg) is not None:
        return {"say": MODEL_DOWN.format(name="LM Studio"), "act": "lms", "model": model}
    return {"say": MODEL_DOWN.format(name="The local model")}


def _made_with_off(m: dict, sources: dict) -> bool:
    """Was answer `m` made with a source switch on that `sources` now has off? An answer saved
    before switches were recorded counts as made with every switch on."""
    was = m.get("switches")
    was = was if isinstance(was, dict) else {}
    return any(was.get(k, True) and not on for k, on in sources.items())


def about(vault: Vault, sources: dict, today: date) -> str:
    """The system message's "About the user" block: prime's pinned core (me/core.md) and
    Profile, wrapped as untrusted data and unnumbered (never a citable [n]), within ABOUT_MAX;
    "" when there is nothing to say. A page comes in only when Chat would show it as a passage
    (`access.may_see("chat_local", ...)` under the source switches), never on a weaker rule."""

    def shown(page: str) -> bool:
        note = prime.me(vault, page)
        return note is not None and access.may_see(
            "chat_local", access.audience_of_note(note), "note", sources
        )

    withheld = {p for p in ("core", "profile") if not shown(p)}
    if len(withheld) == 2:
        return ""
    evs, day = [*events.EventLog(vault).iter_events()], today.isoformat()  # chat.list shadows
    served, waits = prime.served_claims(vault, evs), prime.held(vault, evs, day)
    lines = prime.core_lines(
        vault, served, day, withheld, prime.claim_ids(vault), xray.settings(vault)["mute"] | waits
    )  # as prime.core does
    if "profile" not in withheld and (summary := prime.profile_summary(vault, day, served, waits)):
        lines.append(summary)
    text = "\n".join(lines).strip()
    while text:  # trim until the wrapped block fits (escaping can lengthen the text)
        block = ABOUT + _wrap("about the user", text)
        if (over := len(block) - ABOUT_MAX) <= 0:
            return block
        if len(text) - over < 40:
            return ""
        text = text[: len(text) - over - 1].rstrip() + "…"
    return ""


def history(msgs: list, sources: dict | None = None, spent: int = 0) -> list:
    """The last TURNS messages as plain {role, content}, oldest dropped first to fit
    HISTORY_BUDGET, same-role neighbours joined (a failed turn leaves two user messages; some
    chat templates refuse that), starting with a user message. With `sources` (the switches
    now), an answer made with a switch now off is left out with the question(s) before it, so
    a private site listed earlier never reaches the model after Private is turned off. A turn
    the model never answered (`unanswered`: Keepfold's note, not the model's words) is left out."""
    out: list = []
    for _, m in _sent(msgs, sources, spent):
        text = m["text"].strip()
        if out and out[-1]["role"] == m["role"]:
            out[-1]["content"] += "\n\n" + text
        else:
            out.append({"role": m["role"], "content": text})
    return out


def _sent(msgs: list, sources: dict | None, spent: int = 0) -> list:
    """[(index in `msgs`, message)] of the messages `history` sends, oldest first; `spent`
    characters of HISTORY_BUDGET are taken already (the `about` block)."""
    pairs = [(i, m) for i, m in enumerate(msgs) if not m.get("unanswered")]
    if sources is not None:
        kept: list = []
        for i, m in pairs:
            if m["role"] == "assistant" and _made_with_off(m, sources):
                while kept and kept[-1][1]["role"] == "user":
                    kept.pop()
                continue
            kept.append((i, m))
        pairs = kept
    out, left = [], HISTORY_BUDGET - spent
    for i, m in reversed(pairs[-TURNS:]):
        text = m["text"].strip()
        if not text:
            continue
        if len(text) > left:
            break
        left -= len(text)
        out.append((i, m))
    out.reverse()
    while out and out[0][1]["role"] != "user":
        out.pop(0)
    return out


def remembers(msgs: list, sources: dict | None = None) -> int:
    """The index of the oldest message of `msgs` the model still gets on the next turn
    (`history`), for the Chat page's "The model remembers from here" line: 0 when it gets them
    all (no line), len(msgs) when it gets none."""
    sent = _sent(msgs, sources, ABOUT_MAX)  # the most `about` may take: never too generous
    return sent[0][0] if sent else len(msgs)


_HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)


RELATIVES = 3  # names one "my <relation>" may add to the search
_MY = re.compile(r"\bmy\s+\w", re.IGNORECASE)


def relatives(vault: Vault, text: str) -> list[str]:
    """Names of the people pages whose `relation` field `text` names as "my <relation>" ("my
    sister", "my study-partner"), for the search: the question rarely holds the name itself.
    Public people pages only: the index never holds a private one, and none is read here."""
    if not _MY.search(text):
        return []
    with _INDEX_LOCK:
        people = sorted(
            (n["title"], str(n["fields"].get("relation") or ""))
            for n in _index(vault)._notes.values()
            if n["kind"] == "person"
        )
    out = []
    for title, rel in people:
        tag = re.escape(rel).replace(r"\-", r"[\s-]")
        if (
            rel
            and re.search(rf"\bmy\s+{tag}s?\b", text, re.IGNORECASE)
            and (name := chat_study._title(title))
            and name not in out
        ):
            out.append(name)
    return out[:RELATIVES]


PICK = 8  # UX-B: rows of the "#" list
PICKED = 3  # pages one message may carry


def _may_read(idx, i: str, paths: dict, sources: dict) -> bool:
    """UX-B: may Chat read page `i` under its switches `sources` now? The one rule for "#",
    the list and the send: the switch `passage` asks (`ask._switch`) must be on; a private
    page (left out of `idx._notes`) only under `private`. An id the index lacks: never."""
    if i not in paths:
        return False
    if i in idx._private:
        return bool(sources.get("private"))
    if (n := idx._notes.get(i)) is None:
        return False
    rel = idx._rel(paths[i])
    kind = "browse" if rel.startswith("browse/") else "chat" if semantic.is_chat(n) else "note"
    return bool(sources.get(ask._switch({"path": rel, "kind": kind})))


def pick_list(vault: Vault, q: str, sources: dict, today: date | None = None) -> list[dict]:
    """UX-B: the "#" list, [{id, title, kind}] of at most PICK pages Chat may read
    (`_may_read`): those whose title or aliases hold every word of `q` (the index's
    `title_matches`), or with no words the most recently changed. The shared index holds no
    private page, so none is offered. A date, an order or a service in `q` (keepfold.query)
    keeps to the pages dated in that range (`ask._note_day`) that name the service, then
    earliest or latest first; its other words are matched."""
    from keepfold.index import fts_query

    qq = qparse.parse(q, today or _today())
    words = "" if qq.bare else qq.topic
    with _INDEX_LOCK:
        idx = _index(vault, FRESH)
        paths = {i: p for p, i in idx._ids.items()}
        # with a filter, every match is a candidate: the range is applied before the cut
        ids = (
            idx.title_matches(words, None, 10 * PICK if not qq.understood else len(paths))
            if fts_query(words)
            else (idx._ids[p] for p in sorted(idx._ids, key=lambda p: idx._stats[p], reverse=True))
        )
        out = []
        for i in ids:
            if i in idx._notes and _may_read(idx, i, paths, sources):
                n = idx._notes[i]
                day = ask._note_day(vault, i, n, paths[i]) if qq.understood else ""
                if not (qq.keeps(day) and qq.mentions(f"{n['title']}\n{n['body']}")):
                    continue
                out.append(
                    {
                        "id": i,
                        "title": chat_study._title(n["title"]) or i,
                        "kind": n["kind"],
                        "day": day,
                    }
                )
                if len(out) == PICK and not qq.sort:
                    break
    return [{k: v for k, v in p.items() if k != "day"} for p in qq.order(out)[:PICK]]


def picked_pages(vault: Vault, ids, sources: dict) -> list[dict]:
    """UX-B: the pages picked with "#" (at most PICKED ids) as passages led like an attached
    file's (`_page_passages`, up to askfile.CHUNK_MAX characters each); an id Chat may not
    read now (`_may_read`) is dropped before any page is read."""
    ids = (
        [*dict.fromkeys(i for i in ids if isinstance(i, str))][:PICKED]
        if isinstance(ids, builtins.list)
        else []
    )  # chat.list shadows the builtin
    if not ids:
        return []
    with _INDEX_LOCK:
        idx = _index(vault)
        paths = {i: p for p, i in idx._ids.items()}
        ok = [i for i in ids if _may_read(idx, i, paths, sources)]
    return _page_passages(vault, ok, askfile.CHUNK_MAX)


def _page_passages(vault: Vault, ids: list, cap: int = ask.PASSAGE) -> list[dict]:
    """The start of each page in `ids` (up to `cap` characters) as a passage
    (`ask._passages`' shape), for a compare's top pages and the pages picked with "#". The
    callers named them under Chat's switches, so a private one (only there under `private`)
    is read as `ask.private_pages` reads it."""
    with _INDEX_LOCK:
        idx = _index(vault)
        paths = {i: p for p, i in idx._ids.items()}
        private = set(idx._private)
    out = []
    for i in dict.fromkeys(ids):
        if i not in paths or (n := ask._page(vault, paths[i], i)) is None:
            continue
        p = ask._note(
            vault,
            i,
            n,
            paths[i].relative_to(vault.root).as_posix(),
            semantic._chunk_text(n, 0)[:cap],
            "chat" if semantic.is_chat(n) else "note",
            **({"private": True} if i in private else {}),
        )
        p["at"], p["len"] = ask._span(p.pop("_body"), p["text"], p["title"])
        out.append(p)
    return out


def _clean(text: str) -> str:
    """Untrusted page text, line by line, without links, images, URLs or HTML."""
    return "\n".join(render.plain(ln, 10_000) for ln in text.splitlines()).strip()


LOCKED_PASSAGE = "Something in your private notes matches. Unlock to see it."


def passage(vault: Vault, path, at, size, sources: dict, unlocked: bool = False) -> dict:
    """The passage an answer cited (`ask._passages`' path, at and len): {path, title, kind,
    heading (the last heading above it, "" at the top), text}, at most ask.PASSAGE characters
    from `at` of the page's body, links and images stripped. Under Chat's switches of now, as an
    answer reads (`ask._switch`): a page whose switch is off, a private one with `private` off,
    raises PermissionError, never shows. A path outside the vault or not a page: ValueError."""
    from keepfold.browse import vectors

    if (
        not isinstance(path, str)
        or not path.endswith(".md")
        or "\\" in path
        or path.startswith("/")
        or ".." in path.split("/")
    ):
        raise ValueError("Not a page of this vault.")
    try:
        at, size = max(0, int(at)), int(size)
    except TypeError, ValueError:
        raise ValueError("at and len must be whole numbers.") from None
    size = min(size, ask.PASSAGE) if size > 0 else ask.PASSAGE
    try:
        full = vault._contained(path)
    except VaultError as e:
        raise ValueError(str(e)) from None
    with _INDEX_LOCK:
        idx = _index(vault)
        id_ = idx._ids.get(full)
        private = id_ in idx._private
        n = idx._notes.get(id_) if id_ is not None and not private else None
    if id_ is not None and n is None:
        n = ask._page(vault, full, id_)
    if path.startswith("browse/") and n is None:  # a browse page the private search reads
        try:
            title, body = vectors._body(full.read_bytes().decode("utf-8", "replace"))
        except OSError:
            raise ValueError("That page is gone.") from None
        n = {"title": title or full.stem, "body": body, "kind": "browse"}
    if n is None:
        raise ValueError("That page is gone.")
    kind = "browse" if path.startswith("browse/") else "chat" if semantic.is_chat(n) else "note"
    if not sources.get(ask._switch({"path": path, "kind": kind, "private": private})):
        raise PermissionError("That page is under a source switch that is off in Chat now.")
    if (private or path.startswith(PRIVATE_BROWSE_DIR + "/")) and not unlocked:
        # D-16: the Hello lock (`unlocked`) gates a private page's text; the model read it anyway
        return {
            "path": path,
            "title": "",
            "kind": kind,
            "heading": "",
            "text": LOCKED_PASSAGE,
            "locked": True,
        }
    body = n["body"]
    heads = [m for m in _HEADING.finditer(body) if m.start() <= at]
    return {
        "path": path,
        "title": chat_study._title(n["title"]),
        "kind": kind,
        "heading": chat_study._title(heads[-1][1]) if heads else "",
        "text": _clean(body[at : at + size]),
    }


def _inert(text: str) -> str:
    """An attached file's passage shown as an answer: untrusted text (`_clean`) whose brackets,
    stars and backticks never become citations or markup in the app's renderer."""
    return _clean(text).translate({ord("["): "(", ord("]"): ")", ord("*"): None, ord("`"): "'"})


class Route(NamedTuple):
    """A question Keepfold answers from its own data: the step line, and either `data` (its
    words, no model) or `fq` (a chat_facts query: counted by code, a model may word it), with
    its `facts` when routing already read them (`_route`, D20 rule a)."""

    step: str
    data: Callable[[], str] | None = None
    fq: dict | None = None
    facts: dict | None = None
    pages: list | None = None  # the pages `data` cites [n] (a watch list's days), filled by it


# D20 §2.3 (a): these answers, empty, fall through to the passage search ("what book did I
# choose for ...?" with no decision page); the others' "nothing" is itself the answer
_FALLS_THROUGH = ("decisions", "between")
# D20 §2.3 (b): these are written by Keepfold (`chat_facts.say`, an about's lead lines), no model
_BY_CODE = (*chat_facts.PAGE_KINDS, "about")


def _picked_named(text: str, item: str | None) -> str:
    """D20 P1: `text` with the item its pick phrase ("the second one") picks named after it:
    "... the second one (TinySQL (14 commits))?"; unchanged with no pick phrase."""
    m = _PICK.search(text) if item else None
    if not m:
        return text
    end = m.end() + len(o[0] if (o := re.match(r"\s+ones?\b", text[m.end() :])) else "")
    return f"{text[:end]} ({item}){text[end:]}"


def _leads(found: list[dict], first: int = 1) -> str:
    """D20 D4: a line per passage, its first 1 or 2 sentences (`chat_pages.lead`, page text as
    plain text), cited by its number (from `first`)."""
    out = []
    for n, p in enumerate(found, first):
        first, _, rest = p["text"].partition("\n")  # a page's passage opens with its title
        if s := chat_pages.lead(
            rest if first.strip() == p["title"].strip() else p["text"], 2, 2 * chat_pages.LEAD_MAX
        ):
            out.append(f"- *{chat_study._title(p['title']) or p['path']}*: {s} [{n}]")
    return "\n".join(out)


def _best_page(vault: Vault, q: str, got, sources: dict, today: date) -> list[dict]:
    """SQ4: the page that best answers `q` (a split question's other half no model reads), as
    a passage: the passage search's top one with the search model; else words only, the
    index's keyword hits (BM25) and, under `private`, the private pages, by how many of `q`'s
    words each holds. Under Chat's switches (`_may_read`)."""
    if semantic.embedder_at(vault.root) is not None:
        past = got and got[0] <= today
        return ask._passages(
            vault,
            q,
            1,
            sources=sources,
            between=(got[0].isoformat(), min(got[1], today).isoformat()) if past else None,
            topic=topic(q, got[2]) if got else "",
        )
    # shortcut: words only ignores the half's dates; filter by ask._note_day if one misleads
    words = {w for w in WORD_RE.findall(q.lower()) if len(w) > 2 and w not in semantic.STOPWORDS}
    with _INDEX_LOCK:
        idx = _index(vault)
        paths = {i: p for p, i in idx._ids.items()}
        pages = {
            h["id"]: idx._notes.get(h["id"]) for h in semantic.search(idx, q, 8, save=False)[0]
        }
        if sources.get("private"):  # the shared index holds no private page
            pages |= {i: n for i, (_, n) in ask.private_pages(vault, idx).items()}
        ok = [i for i, n in pages.items() if n and _may_read(idx, i, paths, sources)]

    def held(i: str) -> int:
        have = set(WORD_RE.findall(f"{pages[i]['title']}\n{pages[i]['body']}".lower()))
        return len(words & have)

    best = sorted(ok, key=held, reverse=True)[:1]  # stable: BM25's order breaks a tie
    return _page_passages(vault, [i for i in best if held(i)])


def _code_pages(vault: Vault, fq: dict, facts: dict, sources: dict, stats: dict) -> list[dict]:
    """The passages a code-written answer (`_BY_CODE`) is about: a page answer's pages (and the
    decisions that replaced them), at most PAGES_READ; an about's topic page, then the passage
    search's 4 (with the search model), the period its facts cover (a subject's page, undated,
    only with no period)."""
    if fq["kind"] != "about":
        return _page_passages(
            vault,
            [*dict.fromkeys(i for r in facts["rows"] for i in (r["id"], r.get("by")) if i)][
                :PAGES_READ
            ],
        )
    page = facts.get("page")
    found = _page_passages(
        vault,
        [page["id"]] if page and (page.get("day") or fq["lo"] == chat_facts.FIRST_DAY) else [],
    )
    if semantic.embedder_at(vault.root) is not None:
        seen = {p["path"] for p in found}
        found += [
            p
            for p in ask._passages(
                vault,
                fq["term"],
                4,
                sources=sources,
                stats=stats,
                between=None if fq["lo"] == chat_facts.FIRST_DAY else (fq["lo"], fq["hi"]),
                topic=fq["term"],
            )
            if p["path"] not in seen
        ]
    return found


INTENTS = Path(__file__).parent / "assets" / "chat_intents.json"  # example questions per intent
# (floor, margin) of `intent` per search model: the best intent's closest example must score the
# floor and beat the next intent's by the margin. Picked on the 68 `paraphrases` of
# tests/fixtures/chat_personal.json (33 routable, 35 that must not route), 3 Dec 2026: bge-small
# 0.87/0.05 routes 20 of 33 with 0 wrong (0.85/0.05: 22, 1 wrong); EmbeddingGemma 0.88/0.05
# routes 22 with 0 wrong (0.87/0.05: 22, 1 wrong). The highest-routing zero-wrong pair with a
# margin of 0.05 or more; a model not listed (a later preset, a test's fake) gets INTENT_BAR
INTENT_BARS = {
    "BAAI/bge-small-en-v1.5": (0.87, 0.05),
    "onnx-community/embeddinggemma-2-ONNX": (0.88, 0.05),
}
INTENT_BAR = (0.90, 0.05)
_INTENT_MEMO: builtins.list = [None, [], None]  # [embed, labels, the examples' vectors]


def intent(vault: Vault, text: str) -> str | None:
    """What `text` asks by meaning, when no rule did: the INTENTS label (digest, range, watch,
    sites, likes; "none" is no route) whose closest example clears INTENT_BARS. Only with the
    search model already set up (`semantic.embedder_at`); None without it, for a question its
    cosine means nothing for (`semantic.cosine_counts`), or under the floor or margin."""
    embed = semantic.embedder_at(vault.root)
    if embed is None or not text.strip() or not semantic.cosine_counts(text, embed):
        return None
    memo = _INTENT_MEMO
    if memo[0] is not embed:  # the examples are embedded once per model
        spec = json.loads(INTENTS.read_text(encoding="utf-8"))
        labels = [k for k, xs in spec.items() for _ in xs]
        memo = [embed, labels, semantic._embed(embed, [x for xs in spec.values() for x in xs])]
        _INTENT_MEMO[:] = memo
    sims = memo[2] @ semantic._embed(embed, [" ".join(text.split())])[0]
    best: dict = {}
    for label, v in zip(memo[1], sims.tolist(), strict=True):
        best[label] = max(best.get(label, -1.0), v)
    (top, a), (_, b) = sorted(best.items(), key=lambda kv: -kv[1])[:2]
    floor, margin = INTENT_BARS.get(getattr(embed, "model", None), INTENT_BAR)
    return top if top != "none" and a >= floor and a - b >= margin else None


def _by_meaning(vault: Vault, text: str, own, today: date, s: dict) -> Route | None:
    """`_route`'s last step: the answer `intent` names. A day's digest or study needs the
    question's own past dates within the last year; the rest read all days without them. Only
    for a question about the asker ("I", "my", "maine", "njan"): every intent is about their
    own record, and any other question never wakes the search model here."""
    if (
        not (_WATCH_ME.search(text) or qparse.ME_IN.search(text))
        or (want := intent(vault, text)) is None
    ):
        return None
    span = f" from {_span(own[0], own[1], today)}" if own else ""
    if want in ("digest", "range") and not (
        own and today - timedelta(366) <= own[1] and own[0] <= today
    ):
        return None
    if want == "digest":
        lo, hi, listed = own[0], min(own[1], today), []
        return Route(
            "Putting together your "
            + (
                "day"
                if lo == hi == today
                else f"days {'on' if lo == hi else 'from'} {_span(lo, hi, today)}"
            ),
            lambda: digest(vault, lo, hi, s["sources"], today, None, listed),
            pages=listed,
        )
    if want == "range":
        return Route(
            chat_study.STEP["range"] + span,
            lambda: (
                chat_study.answer(vault, "range", own, today, bool(s["sources"].get("private")))
                if s["sources"].get("notes")
                else NOTES_OFF
            ),
        )
    if want == "watch":
        named = [(n, ss) for rx, n, ss in SERVICES if re.search(rx, text, re.IGNORECASE)]
        q = {
            "sites": {x for _, ss in named for x in ss} or None,
            "names": [n for n, _ in named],
            "langs": [],
            "old": False,
            "one": False,
            "count": False,
        }
        cite: list = []
        return Route(
            "Listing what you watched" + span,
            lambda: watch_list(vault, text, own, s["sources"], today, cite, q),
            pages=cite,
        )
    if want == "sites":
        return Route(
            "Counting the sites you visited" + span,
            lambda: site_list(vault, text, own, s["sources"], today, force=True),
        )
    cite = []
    return Route(
        "Reading your liked songs", lambda: liked_songs(vault, text, s["sources"], cite), pages=cite
    )


def _route(
    vault: Vault, text: str, own, today: date, first: bool, s: dict, leans: bool = False
) -> Route | None:
    """The data answer for `text`, or None (the passages answer it): a site list, a watch list,
    liked songs, a digest, a study answer, then chat_facts' typed answers, then by meaning
    (`_by_meaning`; neither for a follow-up). `own`: chat._when of `text`'s own date phrase;
    `first`: the chat's first question."""
    span = f" from {_span(own[0], own[1], today)}" if own else ""
    if asks_sites(text, today):
        return Route(
            "Counting the sites you visited" + span,
            lambda: site_list(vault, text, own, s["sources"], today),
        )
    if asks_watch(text, today):
        cite: list = []
        return Route(
            "Listing what you watched" + span,
            lambda: watch_list(vault, text, own, s["sources"], today, cite),
            pages=cite,
        )
    if asks_likes(text):
        liked: list = []
        return Route(
            "Reading your liked songs",
            lambda: liked_songs(vault, text, s["sources"], liked),
            pages=liked,
        )
    if (asked := chat_study.kind(text, own, today, first)) == "digest":
        lo, hi, unit = chat_study.digest_days(text, own, today)
        listed: list = []
        return Route(
            "Putting together your "
            + (
                "day"
                if (unit, lo) == ("day", today)
                else f"{unit} {'on' if lo == hi else 'from'} {_span(lo, hi, today)}"
            ),
            lambda: digest(vault, lo, hi, s["sources"], today, unit, listed),
            pages=listed,
        )
    if asked is not None:
        return Route(
            chat_study.STEP[asked] + (span if asked == "range" else ""),
            lambda: (
                chat_study.study_answer(
                    vault, text, own, today, first, bool(s["sources"].get("private"))
                )
                if s["sources"].get("notes")
                else NOTES_OFF
            ),
        )
    if not leans and (fq := chat_facts.route(text, own, today)) is not None:
        if fq["kind"] not in _FALLS_THROUGH and not fq.get("named"):
            return Route(chat_facts.step(fq, today), fq=fq)  # a model, if any, only words it
        facts = chat_facts.facts(vault, fq, s["sources"])
        if not chat_facts.empty(facts):
            return Route(chat_facts.step(fq, today), fq=fq, facts=facts)
    return None if leans else _by_meaning(vault, text, own, today, s)


def _by_code(vault: Vault, r: Route, sources: dict, today: date) -> str:
    """Route `r`'s answer in Keepfold's own words, no model."""
    return (
        r.data()
        if r.data
        else chat_facts.say(r.facts or chat_facts.facts(vault, r.fq, sources), today)
    )


_SPLIT = re.compile(r",?\s+and\s+|\s*;\s+", re.IGNORECASE)
_WH = re.compile(r"\b(?:what|which|who|whom|whose|when|where|why|how)\b", re.IGNORECASE)
_AUX = re.compile(
    r"\s*(?:is|are|was|were|do|does|did|can|could|should|would|will|have|has"
    r"|had)\b",
    re.IGNORECASE,
)
# "..., and did I reverse it later?" asks about the first half's own answer (D20 D2)
_NO_SPLIT = re.compile(
    r"^\s*compare\b|\bvs\.?(?!\w)|\bversus\b"
    r"|\band did i (?:reverse|change|undo|switch) (?:it|that)\b",
    re.IGNORECASE,
)
HALF_WORDS = 3  # "where and when ...?" is one question


def _asks(half: str) -> bool:
    return len(re.findall(r"[\w'.-]+", half)) >= HALF_WORDS and bool(
        _WH.search(half) or _AUX.match(half)
    )


def halves(text: str, routes) -> list[str]:
    """`text` as its two questions ("what does X use and how many times did I visit Y?"), split
    at the first " and " or "; " where both halves read as questions (a question word, or the
    second half `routes`), else []. "compare X and Y", "X vs Y" and an "and" inside one noun
    phrase ("the pros and cons of B-trees") are never split."""
    if _NO_SPLIT.search(text):
        return []
    for m in _SPLIT.finditer(text):
        a, b = text[: m.start()].strip(" ,"), text[m.end() :].strip()
        if _asks(a) and (_asks(b) or routes(b)):
            return [a, b]
    return []


# a data answer that found nothing: site_list, digest and `_nothing`, the study answers
_EMPTY = (
    "No sites are stored",
    "Browsing is switched off",
    "Keepfold has nothing",
    NOTES_OFF,
    "No videos",
    "No liked songs",
    "Notes are switched off",
    chat_study.NO_STUDY,
    "No concepts yet",
)


def certainty(
    *,
    data: bool = False,
    empty: bool = False,
    read: int = 0,
    cited: int = 0,
    quoted: bool = False,
    unquoted: bool = False,
    unanswered: bool = False,
    stopped: bool = False,
) -> str | None:
    """How far an answer can be trusted, from what `reply` already knows (no model call):

    | answer                                                         | certainty  |
    |----------------------------------------------------------------|------------|
    | stopped                                                        | None       |
    | nothing found, an empty data/facts answer, a switch off        | "none"     |
    | a data or facts answer counted by code, with a result          | "exact"    |
    | model: unanswered, cites nothing, or a quote no passage holds  | "thin"     |
    | model: cites, quotes at least one span, every quote found      | "exact"    |
    | model: cites, no quote, read 2+ passages                       | "grounded" |
    | model: cites, no quote, read 1 passage                         | "thin"     |

    `data`: counted by code (site list, digest, study answer, chat_facts); `empty`: it (or the
    search) found nothing; `read`/`cited`: passages; `quoted`/`unquoted`: any quoted span /
    any one no passage holds (`ask.unquoted`)."""
    if stopped:
        return None
    if empty:
        return "none"
    if data:
        return "exact"
    if unanswered or not cited or unquoted:
        return "thin"
    if quoted:
        return "exact"
    return "grounded" if read >= 2 else "thin"


def _conflicts(vault: Vault, ps: list[dict]) -> list[tuple[dict, dict]]:
    """[(old passage, new passage)] for each two of `ps` whose me/ pages hold a recorded pair
    (claims.recorded_pairs: `update_of`, `supersedes`), once per two pages: the newer is the
    later day, a tie the recorded direction."""
    from pathlib import PurePosixPath

    me = {PurePosixPath(p["path"]).stem: p for p in ps if p["path"].startswith("me/")}
    if len(me) < 2:  # the event log is read only when a pair could be there
        return []
    from keepfold import claims

    pairs, _ = claims.recorded_pairs(events.EventLog(vault).iter_events())
    out, seen = [], set()
    for old, new, *_ in pairs.values():
        a, b = me.get(old[0]), me.get(new[0])
        if a is None or b is None or a is b or (two := frozenset((a["path"], b["path"]))) in seen:
            continue
        seen.add(two)
        out.append((b, a) if (a.get("day") or "") > (b.get("day") or "") else (a, b))
    return out


def reply(
    vault: Vault,
    convo_id: str | None,
    text: str,
    runner,
    emit,
    cancel,
    settings: dict | None = None,
    today: date | None = None,
    files: list | None = None,
    pages: list | None = None,
) -> str:
    """One turn of chat `convo_id` (None: a new chat). Saves the question, retrieves, streams
    the answer through `emit`: {"t": "start", id, model}, {"t": "step", "s"} as it searches and
    as the model starts reading (the app shows each with a live count), {"t": "think"} while a
    reasoning model only thinks, {"t": "facts", facts} before any words of a typed data answer
    (`chat_facts`: count, first, last, timeline, about, compare, gaps; the model then only
    words them (a compare also reads each side's top page), or
    `chat_facts.say` does with no model; saved on the answer as `facts`), {"t": "tok", "s"}
    per piece, {"t": "src", sources: [{n, path, title, kind, at, len}] (the passages cited;
    `passage` shows one), searched (the same without n, when none is cited), coverage: {read,
    matched, more (true when a search was full: "matched" is a floor), also (names
    `relatives` added, when any)} when passages were searched (how many
    the model read of how many the search found; saved on the answer too), unquoted (quoted
    spans no cited passage holds, `ask.unquoted`; saved too) when any, certainty (`certainty`:
    exact, grounded, thin or none; saved too) unless stopped, horizon {first, last, months}
    ("YYYY-MM": `horizon`, what the search could read; saved as {first, last}) on an answer
    from the passage search, conflicts [{old, new}: {path, title, day}] when two pages it cited
    (read, when none cited) hold a recorded pair (`_conflicts`; saved too)}; {"t": "text", "s"}
    replaces the words so far (a loop cut, leaked tokens dropped, a retry). A model that says
    nothing is asked once more; still nothing, the answer is SAID_NOTHING with the pages it
    searched (saved with `unanswered`). A past date range (the question's or a follow-up's)
    that holds no page the search could read is answered at once by Keepfold (`_nothing`), with
    no search model or runner. Then {"t": "done", id, model, seconds, stopped,
    remembers (`remembers` of the chat now)}; or {"t": "err", code (not_set_up,
    no_local_model, no_answer), message}. A set `cancel` stops the stream; the partial answer
    is saved with `stopped: true`. Returns the chat id. `runner` is a local `localllm.Runner`
    or None; never a cloud one.

    `files` (C1, askfile): files attached in the app. Then every question searches them (no
    data answer): their matching chunks lead (at most askfile.LEAD) and the vault's passages
    fill the rest (none without the search model). A file is read only by a local runner: with
    none (or a refused setting) the answer is the askfile.SHOWN best passages under
    askfile.NO_MODEL (with askfile.LOCAL_ONLY first, once, when Chat's model is a cloud one),
    saved as their labels only, never the file's text.

    `pages` (UX-B): ids picked with "#", read as `picked_pages` reads them (an id Chat may not
    read now is dropped unread); they lead the passages as a file's do and, like a file,
    mean no data answer and no need of the search model."""
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        raise ValueError(f"Type a message (up to {MAX_TEXT:,} characters).")
    s = settings or get_settings()
    read = picked_pages(vault, pages, s["sources"]) if pages else []
    convo_id = convo_id or new()
    msgs = load(vault, convo_id)  # validates the id
    t0, today = time.monotonic(), today or _today()
    t = SimpleNamespace(
        vault=vault,
        id=convo_id,
        text=text,
        runner=runner,
        arg=runner,
        emit=emit,
        cancel=cancel,
        s=s,
        today=today,
        files=files,
        read=read,
        msgs=msgs,
    )
    if not _route_stage(t):
        return convo_id
    t.model = t.runner.model if t.passages and t.runner is not None else "Keepfold"
    msgs.append({"role": "user", "text": text.strip(), "ts": _now()})
    _save(vault, convo_id, msgs, s["history"])
    emit({"t": "start", "id": convo_id, "model": t.model})
    _retrieve(t)
    _prompt(t)
    _stream(t)
    _finish(t, t0)
    return convo_id


# `reply`'s stages share one turn, `t` (a SimpleNamespace: `reply` fills the inputs, each stage
# adds what the next reads). Every module name tests patch is looked up when a stage runs.


def _route_stage(t: SimpleNamespace) -> bool:
    """Turn `t`'s path, decided before `start` is sent: a data answer by code (`codes`,
    `listed`), a typed facts answer (`route`, `fq`) or the passage search (`passages`: `query`,
    `got`, `said`, two `searches`, a routed `front` half), and the runner it needs. Sends the
    err and returns False when the search model or a local runner is missing."""
    vault, text, s, msgs, today = t.vault, t.text, t.s, t.msgs, t.today
    files, read, runner, emit, convo_id = t.files, t.read, t.runner, t.emit, t.id
    prev = next((m["text"] for m in reversed(msgs) if m["role"] == "user"), "")
    # the last answer as the model would still see it (`history`): its list, if any, is what
    # "the second one" points at
    last = next(
        (
            m["text"]
            for m in reversed(msgs)
            if m["role"] == "assistant"
            and not m.get("unanswered")
            and not _made_with_off(m, s["sources"])
        ),
        "",
    )
    # D20 T1: "before July 2026" starts on the first day the search can read (read only then)
    first, hd = (
        None,
        re.search(r"\bbefore\b", f"{text}\n{prev}", re.IGNORECASE)
        and _horizon_days(vault, s["sources"]),
    )
    try:
        first = date.fromisoformat(hd[0]) if hd else None
    except ValueError:  # an odd page day ("2026-13-40"): "before" is read as before T1
        pass
    got, said = _when(text, today, first), text
    item = picked(text, got, list_items(last), prev)
    leans = item is not None or follow_up(text, got)
    if leans and not got and prev and (got_prev := _when(prev, today, first)):
        got, said = got_prev, prev  # "which of those was hardest?": the last dates still hold
    query = f"{text.strip()}\n{item or prev}".strip() if leans else text.strip()
    # a site list or a study answer is read from Keepfold's own data with no model, so it needs
    # neither the search model nor a local runner; it keeps to its own dates (a follow-up's
    # borrowed ones are for passages only), and so does its step line
    own = got if said is text else None

    # which data answer, if any, is decided first and cheaply; it is read after `start` and its
    # step are sent, so the app shows the step (and Stop) while a heavy vault is counted
    # (an attached file is asked about: passages, never a data answer)
    # a two-part question ("what does X use and how many times did I visit Y?"; not one that
    # leans on the last turn): each half routed on its own, both by code, one in front of the
    # other half's passages, or two searches. A half that routes wins over the whole question
    # routing ("how many times did I visit X and how many times did I visit Y?")
    def half(h: str) -> Route | None:
        return _route(vault, h, _when(h, today, first), today, not prev, s)

    split = (
        [(h, half(h)) for h in halves(text, lambda h: half(h) is not None)]
        if not files and not read and not (leans and prev)
        else []
    )
    # a chat's first question leans on nothing: its "it" is its own ("..., and did I reverse it?")
    route = (
        None
        if files or read or any(r for _, r in split)
        else _route(vault, text, own, today, not prev, s, leans and bool(prev))
    )
    split = split if route is None else []
    codes = (
        [route]
        if route and route.fq is None
        else [r for _, r in split]
        if split and all(r for _, r in split)
        else []
    )
    front = next((r for _, r in split if r), None) if split and not codes else None
    if front:  # the other half is searched alone, with its own dates
        query = said = next(h for h, r in split if r is None)
        got = _when(said, today, first)
    searches = (
        [
            (h, _when(h, today, first), n)
            for (h, _), n in zip(split, ((s["passages"] + 1) // 2, s["passages"] // 2), strict=True)
        ]
        if split and not codes and not front
        else None
    )
    fq = route.fq if route else None
    listed = "" if codes else None  # a data answer: filled in after its step
    passages = listed is None and fq is None  # the search model and a runner are needed
    searched_pages = passages  # the answer the horizon is for; sent with its sources
    days = None
    # a past range (pages are dated by when they were written: a future one keeps no page)
    # that holds no page the search could return is answered at once: no model, no embedder
    if passages and not files and not read and not split and got and got[0] <= today:
        days = _horizon_days(vault, s["sources"])
        end = min(got[1], today)
        if none := _nothing(got[0], end, days, today):
            codes, listed, passages = (
                [
                    Route(
                        f"Searching your notes and browsing from {_span(got[0], end, today)}",
                        lambda: none,
                    )
                ],
                "",
                False,
            )
    blocked = None  # with a routed half: why its other half gets no model answer
    shown = None  # no local model: the search results are the answer (`ask.results`), and why
    if passages and not files and not read and semantic.embedder_at(vault.root) is None:
        if front is None:
            emit({"t": "err", "code": "not_set_up", "message": NO_SEARCH_MODEL, "id": convo_id})
            return False
        blocked = NO_SEARCH_MODEL
    if passages and not blocked and callable(runner) and not isinstance(runner, localllm.Runner):
        try:  # the app passes localllm.find: it may start LM Studio, so only when needed
            runner = runner()
        except ValueError as e:  # a refused localllm setting (cloud model, non-loopback url)
            if not files and front is None:
                runner, shown = None, str(e)
            else:
                runner, blocked = None, None if files else str(e)
    if passages and not blocked and shown is None and not _local(runner):
        if not files and front is None:
            runner, shown = None, ""
        else:  # a file never reaches any other runner: its passages are shown instead
            runner, blocked = None, None if files else ask.NO_MODEL
    if blocked:  # the routed half by code, and why the rest has no answer
        codes, listed, passages = [front], "", False
    vars(t).update(
        asked=_picked_named(text, item),  # the model's question (D20 P1)
        got=got,
        said=said,
        query=query,
        split=split,
        route=route,
        codes=codes,
        front=front,
        searches=searches,
        fq=fq,
        listed=listed,
        passages=passages,
        searched_pages=searched_pages,
        days=days,
        blocked=blocked,
        runner=runner,
        shown=shown,
        off=None,
    )
    return True


def _retrieve(t: SimpleNamespace) -> None:
    """Turn `t`'s data, after `start`: each code answer, sent as it is counted (`listed`,
    `parts`); a facts answer's `facts` and the pages read to word them (`word`: a model words
    them); or a routed half's `front_text` and the passages searched (`found`, with `stats`
    and `also` for the coverage line)."""
    vault, s, today, files, read, emit = t.vault, t.s, t.today, t.files, t.read, t.emit
    cancel, runner, route, fq, listed, codes = t.cancel, t.runner, t.route, t.fq, t.listed, t.codes
    blocked, front, got, said, query, split = t.blocked, t.front, t.got, t.said, t.query, t.split
    searches, model = t.searches, t.model
    found: list = []
    also: list = []  # people's names `relatives` added to the search
    stats: dict = {}  # ask._passages' match count, for the coverage line
    parts: list = []
    facts = None
    word = False  # a facts answer the model words (`_prompt`)
    max_tokens = LENGTH[s["length"]]
    front_text = ""  # a routed half's answer, in front of the other half's passages
    if listed is not None:
        for r in codes:
            emit({"t": "step", "s": r.step})
            listed = _by_code(vault, r, s["sources"], today)
            if cancel is not None and cancel.is_set():  # Stop while counting: nothing shown
                break
            if r.pages:  # its [n] follow the pages an earlier part cited
                at = len(found)
                listed = ask._CITE.sub(
                    lambda m, at=at: (
                        "[" + ", ".join(str(int(n) + at) for n in m[1].split(",")) + "]"
                    ),
                    listed,
                )
                found += r.pages
            piece = ("\n\n" if parts else "") + listed
            parts.append(piece)
            emit({"t": "tok", "s": piece})
        if blocked and parts:
            # SQ4: the other half from its best page's lead lines, cited after the routed half's
            lead = (
                ""
                if cancel is not None and cancel.is_set()
                else _leads(
                    top := _best_page(vault, said, got, s["sources"], today), len(found) + 1
                )
            )
            if lead:
                found += top
            parts.append(
                "\n\n" + (f"{lead}\n\n{PARTIAL.get(blocked, blocked)}" if lead else blocked)
            )
            emit({"t": "tok", "s": parts[-1]})
    elif fq is not None:
        emit({"t": "step", "s": route.step})
        facts = route.facts or chat_facts.facts(vault, fq, s["sources"])
        code = fq["kind"] in _BY_CODE and not chat_facts.empty(facts)
        if cancel is not None and cancel.is_set():
            pass
        elif code or chat_facts.empty(facts) or (runner := _facts_runner(runner)) is None:
            emit({"t": "facts", "facts": facts})  # before the words, for the facts box
            said = chat_facts.say(facts, today)
            if code:  # D20 §2.3 (b): the pages it is about, read to be cited
                found = _code_pages(vault, fq, facts, s["sources"], stats)
                if fq["kind"] == "about" and (more := _leads(found)):
                    said += "\n\n" + more  # D4: a line per page
            parts.append(said)
            emit({"t": "tok", "s": parts[0]})
        else:
            emit({"t": "facts", "facts": facts})
            if fq["kind"] == "compare":  # each side's top page, read from its start
                found = _page_passages(
                    vault, [r["page"]["id"] for r in facts["rows"] if r["page"] and r["page"]["id"]]
                )
            model, max_tokens = runner.model, LENGTH["short"]  # 1 to 3 sentences
            emit(
                {
                    "t": "step",
                    "s": f"Wording the facts with {runner.model}"
                    + (f" and reading {len(found)} page{'s' * (len(found) != 1)}" if found else ""),
                }
            )
            word = True
    else:
        if front:
            emit({"t": "step", "s": front.step})
            if front.fq:
                facts = front.facts or chat_facts.facts(vault, front.fq, s["sources"])
                emit({"t": "facts", "facts": facts})
                front_text = "\n".join(chat_facts._lines(facts, today))
            else:  # its own [n] (a watch list's days) are not the passages' numbers
                front_text = ask._CITE.sub("", front.data())[:FRONT_MAX]
        # pages are dated by when they were written: a future range ("tomorrow's exam") keeps
        # no page, so it does not narrow the search; a range running past today stops at today
        past = got and got[0] <= today
        names = ", ".join([*(f.name for f in files or []), *(p["title"] for p in read)])
        emit(
            {
                "t": "step",
                "s": "Searching "
                + (f"{names} and " if names else "")
                + "your notes and browsing"
                + (f" from {_span(got[0], min(got[1], today), today)}" if past else ""),
            }
        )
        hits = askfile.rank(files, query) if files else []
        if files and runner is None:  # no local model: the file's best passages, shown as found
            found = [askfile.passage(f, n, t) for _, _, f, n, t in hits[: askfile.SHOWN]]
        else:
            found = (
                read + [askfile.passage(f, n, t) for _, ok, f, n, t in hits if ok][: askfile.LEAD]
            )
            shown = t.shown is not None  # the results are listed, not read
            k = (RESULTS if shown else s["passages"]) - len(found)
            budget = RESULTS * ask.PASSAGE if shown else ask.BUDGET
            if k > 0 and (not (files or read) or semantic.embedder_at(vault.root) is not None):
                left = budget - sum(len(p["text"]) for p in found)
                seen = {p.get("key", p["path"]) for p in found}  # a visit: by its item
                # two halves: half the passages each, merged; a half leaning on the other
                # ("... and what course does he teach?") is searched with it
                for q, g, n in searches or [(query, got, k)]:
                    if searches and follow_up(q, g):
                        q = f"{q}\n{next(h for h, _ in split if h != q)}"
                    more = relatives(vault, q)  # "my sister": her name is searched too
                    also += [a for a in more if a not in also]
                    pg, st = g and g[0] <= today, {}
                    for p in ask._passages(
                        vault,
                        "\n".join([q, *more]),
                        n,
                        between=(g[0].isoformat(), min(g[1], today).isoformat()) if pg else None,
                        sources=s["sources"],
                        topic=topic(said if g is got else q, g[2]) if g else "",
                        stats=st,
                        reading=qparse.parse(q, today),  # its services
                        budget=budget,
                    ):
                        if p.get("key", p["path"]) in seen:
                            continue
                        if len(p["text"]) > left:  # the file's passages took their share
                            break
                        seen.add(p.get("key", p["path"]))
                        left -= len(p["text"])
                        found.append(p)
                    if "matched" in st:
                        stats["matched"] = stats.get("matched", 0) + st["matched"]
                    if st.get("more"):  # C14: a full search makes the whole count a floor
                        stats["more"] = True
            if files:
                stats["matched"] = stats.get("matched", 0) + sum(h[1] for h in hits)
    vars(t).update(
        found=found,
        also=also,
        stats=stats,
        parts=parts,
        facts=facts,
        word=word,
        max_tokens=max_tokens,
        front_text=front_text,
        model=model,
        runner=runner,
        listed=listed,
    )


def _prompt(t: SimpleNamespace) -> None:
    """Turn `t`'s `messages` for the model (facts to word, or the passages), or its answer
    when no model reads: a file's passages shown as found (saved as `kept`: their labels
    only), or NO_ANSWER."""
    vault, text, s, today, msgs, emit = t.vault, t.text, t.s, t.today, t.msgs, t.emit
    files, runner, found, parts, facts = t.files, t.runner, t.found, t.parts, t.facts
    t.messages = t.kept = None
    if t.listed is not None:
        pass
    elif t.fq is not None:
        if t.word:
            t.messages = [
                {
                    "role": "system",
                    "content": chat_facts.SYSTEM.format(today=f"{today:%A}, {today.isoformat()}"),
                },
                {"role": "user", "content": chat_facts.prompt(facts, found, text, today)},
            ]
    elif files and runner is None:
        said_once = askfile.cloud_set() and not all(f.told for f in files)
        for f in files if said_once else []:
            f.told = True
        head = [askfile.LOCAL_ONLY] * said_once + [askfile.NO_MODEL]
        parts.append(
            "\n\n".join(
                head
                + (
                    [f"**{p['title']}** [{n}]\n{_inert(p['text'])}" for n, p in enumerate(found, 1)]
                    or [askfile.NO_MATCH]
                )
            )
        )
        emit({"t": "tok", "s": parts[0]})
        # the saved chat names the file's passages, never their text
        t.kept = "\n\n".join(
            head
            + (
                ["\n".join(f"- {p['title']} [{n}]" for n, p in enumerate(found, 1))]
                if found
                else [askfile.NO_MATCH]
            )
        )
    elif t.shown is not None:  # no local model: the search results, by code
        t.off = None if t.shown else model_off(t.arg, runner)  # a refused setting: `shown` says
        parts.append(ask.results(found, text, today, t.shown, s["sources"], t.off is None))
        emit({"t": "tok", "s": parts[0]})
    elif not found and not t.front_text:
        parts.append(NO_ANSWER)
        emit({"t": "tok", "s": NO_ANSWER})
    else:
        emit(
            {
                "t": "step",
                "s": f"Reading {len(found)} page{'s' * (len(found) != 1)} with {runner.model}",
            }
        )
        me = about(vault, s["sources"], today)
        # a routed half's answer goes first, as data the model words with the passages
        head = (
            _wrap("facts", "Facts computed by Keepfold:\n" + t.front_text) + "\n\n"
            if t.front_text
            else ""
        )
        # D20 M2: a range over before today asks what held then
        then = (
            (t.got[0].isoformat(), t.got[1].isoformat())
            if t.got and not t.searches and t.got[1] < today
            else None
        )
        t.messages = [
            {
                "role": "system",
                "content": SYSTEM.format(today=f"{today:%A}, {today.isoformat()}") + me,
            },
            *history(msgs[:-1], s["sources"], len(me)),
            {
                "role": "user",
                "content": head + ask.prompt(found, t.asked, between=then, today=today) + CITE,
            },
        ]


def _stream(t: SimpleNamespace) -> None:
    """Streams turn `t`'s `messages` through its runner into `parts`: a loop cut to each line
    once, leaked tokens dropped, and asked once more when the model says nothing (or only
    [n], D20 M3)."""
    messages, runner, parts, emit, cancel = t.messages, t.runner, t.parts, t.emit, t.cancel
    if messages:
        thought = []

        def thinking():
            if not thought and not parts:
                thought.append(1)
                emit({"t": "think"})

        for attempt in range(2):  # a small model now and then says nothing: ask once more
            if attempt:
                if parts:  # only whitespace or leaked tokens came
                    parts.clear()
                    emit({"t": "text", "s": ""})
                emit({"t": "step", "s": f"{runner.model} said nothing; asking once more"})
            try:
                for piece in runner.stream(
                    messages,
                    temperature=t.s["temperature"],
                    max_tokens=t.max_tokens,
                    cancel=cancel,
                    on_thinking=thinking,
                ):
                    parts.append(piece)
                    emit({"t": "tok", "s": piece})
                    if "\n" in piece and _looping("".join(parts)):  # stop a loop, each line once
                        parts[:] = [_once("".join(parts))]
                        emit({"t": "text", "s": parts[0]})
                        break
            except OSError, ValueError:  # no answer, a timeout, a refused url
                pass
            said_raw = "".join(parts)
            if (said := localllm._clean(said_raw)) != said_raw.strip():  # a leaked </think>
                parts[:] = [said]
                emit({"t": "text", "s": said})
            # D20 M3: an answer of only [n] ("[3]") is no answer either
            if re.search(r"\w", ask._CITE.sub("", said)) or (
                cancel is not None and cancel.is_set()
            ):
                break


def _finish(t: SimpleNamespace, t0: float) -> None:
    """Turn `t`'s answer, its fallbacks (the facts in plain words, SAID_NOTHING) or the
    no_answer err; a model answer's [n] checked (`ask.check_cites`; changed words sent as a
    text event); then its sources, coverage, quote proof, certainty, conflicts and horizon,
    saved on the answer and sent as `src`, then `done`."""
    vault, text, s, today, msgs, emit = t.vault, t.text, t.s, t.today, t.msgs, t.emit
    cancel, convo_id, runner, found, facts = t.cancel, t.id, t.runner, t.found, t.facts
    listed, stats, also, front_text, days = t.listed, t.stats, t.also, t.front_text, t.days
    answer = "".join(t.parts).strip()
    stopped = cancel is not None and cancel.is_set()
    # only the model's words: Keepfold's own (a digest, a site list, its fallbacks) quote titles
    by_model = bool(answer) and t.messages is not None
    if not answer and not stopped and facts is not None:  # the model said nothing: plain words
        answer = chat_facts.say(facts, today)
        emit({"t": "tok", "s": answer})
    unanswered = not answer and not stopped and bool(found)
    if unanswered:  # still nothing: the pages it searched, listed below, instead of an error
        answer = SAID_NOTHING.format(model=runner.model)
        emit({"t": "tok", "s": answer})
    if not answer and not stopped:
        emit(
            {
                "t": "err",
                "code": "no_answer",
                "id": convo_id,
                "message": f"{runner.describe()} did not answer; try again.",
            }
        )
        return
    cited = ask.cites(answer)
    if not by_model and t.fq is not None and found and not cited:
        cited = set(range(1, len(found) + 1))  # D20 C2: a code page answer cites its pages
    if by_model:  # D20 C1-C3: the model's [n] checked against what it read, in code
        fixed, cited = ask.check_cites(
            answer, found, text, pages=t.fq is not None and t.fq["kind"] in chat_facts.PAGE_KINDS
        )
        if fixed != answer:
            answer = fixed
            emit({"t": "text", "s": answer})

    def pill(p):  # titles are untrusted page text: no links, images or markup
        return {
            "path": p["path"],
            "title": chat_study._title(p["title"]) or p["path"],
            "kind": p["kind"],
            "at": p.get("at", 0),
            "len": p.get("len", 0),
        }

    sources = [{"n": n, **pill(p)} for n, p in enumerate(found, 1) if n in cited]
    # a small model often cites nothing: then show what it read, marked as not cited
    searched = [] if sources else [pill(p) for p in found[:SEARCHED]]
    coverage = (
        {
            "read": len(found),
            "matched": stats["matched"],
            **({"more": True} if stats.get("more") else {}),
            **({"also": also} if also else {}),
        }
        if "matched" in stats
        else None
    )
    # quote proof: a quoted span must be in a cited passage (any read one when none is cited)
    unquoted = (
        ask.unquoted(
            answer,
            [
                text,
                *(
                    f"{p['title']}\n{p['text']}"
                    for n, p in enumerate(found, 1)
                    if n in cited or not sources
                ),
                *(chat_facts._lines(facts, today) if facts else []),
                front_text,
            ],
        )
        if by_model
        else []
    )
    sure = certainty(
        data=listed is not None or facts is not None,
        empty=listed.startswith(_EMPTY)
        if listed is not None
        else chat_facts.empty(facts)
        if facts is not None
        else not found,
        read=len(found),
        cited=len(sources),
        quoted=bool(ask.unquoted(answer, [])),  # every quote, none to match
        unquoted=bool(unquoted),
        unanswered=unanswered,
        stopped=stopped,
    )

    def side(p):
        return {"path": p["path"], "title": pill(p)["title"], "day": p.get("day") or ""}

    clash = [
        {"old": side(a), "new": side(b)}
        for a, b in _conflicts(
            vault, [p for n, p in enumerate(found, 1) if n in cited or not sources]
        )
    ]
    hz = (
        _horizon(days if days is not None else _horizon_days(vault, s["sources"]))
        if t.searched_pages
        else None
    )
    extra = {
        **({"certainty": sure} if sure else {}),
        **({"no_model": True} if t.shown is not None else {}),  # search results shown
        **({"horizon": {"first": hz["first"], "last": hz["last"]}} if hz else {}),
        **({"conflicts": clash} if clash else {}),
    }
    msgs.append(
        {
            "role": "assistant",
            "text": t.kept or answer,
            "ts": _now(),
            "sources": sources,
            **({"searched": searched} if searched else {}),
            **({"unquoted": unquoted} if unquoted else {}),
            **({"facts": facts} if facts is not None else {}),
            **({"coverage": coverage} if coverage else {}),
            "model": t.model,
            "switches": dict(s["sources"]),
            **({"unanswered": True} if unanswered else {}),
            **({"stopped": True} if stopped else {}),
            **extra,
        }
    )
    _save(vault, convo_id, msgs, s["history"])
    off = t.off  # no model wrote it: the line over it, sent only (it holds for now, not later)
    if off is None and t.messages is None and t.shown is None and not t.files and not stopped:
        off = model_off(t.arg, t.runner)
    emit(
        {
            "t": "src",
            "sources": sources,
            "searched": searched,
            **({"unquoted": unquoted} if unquoted else {}),
            **({"coverage": coverage} if coverage else {}),
            **extra,
            **({"horizon": hz} if hz else {}),
            **({"model_off": off} if off else {}),
        }
    )
    emit(
        {
            "t": "done",
            "id": convo_id,
            "model": t.model,
            "stopped": stopped,
            "seconds": round(time.monotonic() - t0, 1),
            "remembers": remembers(msgs, s["sources"]),
        }
    )
