"""Answers to "what did I watch": the browsing store's visits to video sites, by code, no model."""

from __future__ import annotations

import re
from collections import Counter
from datetime import UTC, date, datetime

from keepfold import chat_study
from keepfold import query as qparse
from keepfold.browse import items as visit_items
from keepfold.dates import _when
from keepfold.vault import PRIVATE_BROWSE_DIR, Vault

from . import follow_ups, turn_context

__all__ = [
    "SERVICES",
    "_SERVICE_OF",
    "_WATCH_VERB",
    "_SAW",
    "_VIDEO_NOUN",
    "_WATCH_ME",
    "_WATCH_ADVICE",
    "_EARLY",
    "_LATE",
    "_HOW_MANY",
    "_PLURAL",
    "_WATCH_WORDS",
    "_LANGS",
    "WATCH_SHOWN",
    "_NOT_WATCHED",
    "_TAIL",
    "_watched_item",
    "asks_watch",
    "_watched",
    "_day_page",
    "watch_list",
]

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
    dated = _when(text, today or turn_context._today())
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
    words = {w for w in follow_ups.topic(bare, (0, 0)).split() if not w.isdigit()}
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
    today = today or turn_context._today()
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
        ("on " if a == b else "from ") + turn_context._span(a, b, today)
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
            + f"is {line(x)}, on {turn_context._span(d, d, today)}"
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
            out += ["", f"**{turn_context._span(d, d, today)}**{mark(x[0])}"]
        out.append(f"- {line(x)}")
    if n > WATCH_SHOWN:
        out.append(f"- and {n - WATCH_SHOWN} more")
    return "\n".join(out + tail)
