"""Answers to "what did I watch": the browsing store's visits to video sites, by code, no model."""

from __future__ import annotations

import functools
import re
from collections import Counter
from datetime import UTC, date, datetime
from typing import NamedTuple

from keepfold import chat_study, langpack
from keepfold import query as qparse
from keepfold.browse import items as visit_items
from keepfold.dates import _LB, _LE, _PB, _PE, _alt, _when
from keepfold.textnorm import WORD_RE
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

# Bengali, Urdu, Marathi, Telugu, Tamil, Nepali: the language packs' "I watched" forms say the
# person's own watching, as `qparse.WATCHED_IN` does for "dekha" and "kandu"; they, the packs'
# stopwords and the words of their question frames are no topic. A video noun in these
# languages is a topic: such a question goes to the passages, not the watch list.
_PACK_WATCHED = (
    re.compile(rf"{_PB}(?:{_alt(langpack.merged('watch'))}){_PE}", re.IGNORECASE)
    if langpack.merged("watch")
    else re.compile("(?!)")
)
_PACK_LISTS = (
    ("watch", None),
    ("stopwords", "script"),
    ("stopwords", "roman"),
    ("frames", "script"),
    ("frames", "roman"),
)
_PACK_WORDS = frozenset(
    w.casefold()
    for field, part in _PACK_LISTS
    for phrase in langpack.merged(field, part)
    for w in phrase.split()
)

_NO_LATIN = (re.compile("(?!)"), frozenset[str]())


@functools.cache
def _latin(codes: frozenset[str]) -> tuple[re.Pattern, frozenset[str]]:
    """(the "I watched" forms, the function and frame words) of the Latin packs (Swahili,
    Indonesian, Vietnamese) in `codes`, used for a question in their language only: their words
    are English words too."""
    watch = langpack.latin_words(codes, "watch")
    # a Devanagari or Bengali word takes vowel signs, which `\w` does not match: bound it by blocks
    own = langpack.deva_codes() | langpack.beng_codes()
    before, after = (_PB, _PE) if codes & own else (_LB, _LE)
    rx = re.compile(rf"{before}(?:{_alt(watch)}){after}", re.IGNORECASE) if watch else _NO_LATIN[0]
    words = frozenset(
        w.casefold()
        for field, part in _PACK_LISTS
        for phrase in langpack.latin_words(codes, field, part)
        for w in phrase.split()
    )
    return rx, words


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


def _own_watching(rest: str, named: list, said) -> bool:
    """Whether `rest` is about the person's own watching: first person (or "dekha", "kandu"), not
    advice, with a watch verb, a service plus a video word, or "saw" with either."""
    if not (said or _WATCH_ME.search(rest) or qparse.ME_IN.search(rest)):
        return False
    if _WATCH_ADVICE.search(rest):
        return False
    return bool(
        said
        or _WATCH_VERB.search(rest)
        or (named and _VIDEO_NOUN.search(rest))
        or (_SAW.search(rest) and (named or _VIDEO_NOUN.search(rest)))
    )


def _topic_words(rest: str) -> set[str]:
    """The words of `rest` that are no date, language or service name: the topic, if any."""
    bare = rest
    for _, rx, _ in _LANGS:  # a language named filters by the title, no topic either
        bare = rx.sub(" ", bare)
    for rx, _, _ in SERVICES:  # a service's name, with Malayalam's "on" (യൂട്യൂബിൽ), is no topic
        bare = re.sub(rf"(?:{rx})(?:ി(?:ൽ|ലെ))?", " ", bare, flags=re.IGNORECASE)
    return {w for w in follow_ups.topic(bare, (0, 0)).split() if not w.isdigit()}


def asks_watch(text: str, today: date | None = None) -> dict | None:
    """What a question about the person's own watching asks ("what did I watch on JioHotstar
    last week?", "the latest video I watched", "how many YouTube videos did I watch?"):
    {sites (a named service's, else None: every video site), old (earliest first), one (a
    single earliest or latest), count}; None for any other question (advice, a topic)."""
    dated = _when(text, today or turn_context._today())
    rest = text[: dated[2][0]] + " " + text[dated[2][1] :] if dated else text
    named = [(name, ss) for rx, name, ss in SERVICES if re.search(rx, rest, re.IGNORECASE)]
    # "dekha", "kandu", "dekhechi": the person's own, "I" or not
    codes = langpack.engaged(WORD_RE.findall(text.lower()))
    latin_watched, latin_words = _latin(codes) if codes else _NO_LATIN
    said = (
        qparse.WATCHED_IN.search(rest) or _PACK_WATCHED.search(rest) or latin_watched.search(rest)
    )
    if (
        not _own_watching(rest, named, said)
        or _topic_words(rest) - _WATCH_WORDS - _PACK_WORDS - latin_words
    ):
        return None
    langs = [name for name, rx, _ in _LANGS if rx.search(rest)]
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


class _Rules(NamedTuple):
    """What decides whether a visit is shown, and how: the browsing settings, the model's
    verdicts on titles, `sites._shown`, `sites._sides` and Chat's switches."""

    settings: object
    verdicts: dict
    shown: object
    side: object
    sources: dict


def _video_sites(llm: dict, category_of, want: set | None) -> list[str]:
    """The video sites (the built-in list, plus those the local model judged video) that are
    video under the settings, and among `want` when it is given."""
    from keepfold.browse import lists

    video = {s for s, c in lists.SITE_HOSTS.items() if c == "video"} | {
        s for s, e in llm.items() if isinstance(e, dict) and e.get("category") == "video"
    }
    return sorted(s for s in video if category_of(s) == "video" and (want is None or s in want))


def _video_rows(vault: Vault, lo: str, hi: str, video: list[str]) -> list:
    """The visits to `video` sites in [lo, hi], oldest first."""
    from contextlib import closing

    from keepfold.browse import store

    with closing(store.connect(vault)) as con:
        return con.execute(
            "SELECT source, ts, day, url, title, host, category, maybe, search, engine, video, "
            f"channel, site FROM visits WHERE day BETWEEN ? AND ? AND site IN "
            f"({', '.join('?' * len(video))}) ORDER BY ts",
            [lo, hi, *video],
        ).fetchall()


def _watched_visit(r: tuple, rules: _Rules) -> tuple | None:
    """One visit row as (day, ts, title, channel, service), or None when the settings drop it or
    its Chat switch is off."""
    from keepfold.browse import build, privacy, sites, store

    day, channel, site = r[2], r[11], r[12]
    k = store._kept(r[:11], rules.settings)
    if k is None:
        return None
    it = build.Item(day, datetime.fromtimestamp(r[1], UTC), 0.0, k, "", channel or "")
    if not (kept := build._apply([it], rules.verdicts, rules.settings, True, Counter())):
        return None
    k = kept[0].k
    domain = privacy.in_domains(k.host, rules.settings.private) or k.local
    h = rules.side(day, sites._key(site, k.category, domain))
    if h is None:
        return None
    hidden = bool(h or k.private or not rules.shown(k.title, None))
    if not rules.sources.get("private" if hidden else "browsing"):
        return None
    name = _SERVICE_OF.get(site, site)
    title = " ".join(chat_study._title(_TAIL.sub("", k.title or "")).split()) or f"a {name} video"
    return day, r[1], title, " ".join(chat_study._title(channel or "").split()), name


def _watched(vault: Vault, lo: str, hi: str, sources: dict, want: set | None) -> list:
    """[(day, ts, title, channel, service)] of the video visits in [lo, hi] (`want`: these
    sites only), one per day and video (a browser visit, an extension record or a Takeout row
    of the same video once), under Chat's `browsing` and `private` switches and the browsing
    settings of now, as the site list and the pages decide them: the deny and allow lists
    and a Don't-save category drop a visit (`store._kept`, `sites._sides`), a private domain,
    a hidden category or the local model's verdict on its title (`build._apply`, kept local
    when there is none; `sites._shown`) make it private."""
    from keepfold.browse import load_settings, sites, store

    if not store.exists(vault):
        return []
    settings, llm = load_settings(), sites.load_cache(vault)["llm"]
    side, scat = sites._sides(settings, llm, sites.lean_days(vault))
    verdicts = sites.load_verdicts(vault)
    video = _video_sites(llm, scat, want)
    if not video:
        return []
    rules = _Rules(settings, verdicts, sites._shown(settings, verdicts), side, sources)
    out: dict = {}
    for r in _video_rows(vault, lo, hi, video):
        day, url, site, vid = r[2], r[3], r[12], r[10]
        if not _watched_item(site, url, vid) or (day, vid or url) in out:
            continue
        if (item := _watched_visit(r, rules)) is not None:
            out[day, vid or url] = item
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
    *,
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
    items = _watch_items(vault, got, sources, today, q)
    tail = _stored_note(vault, got, items)
    answer = _WatchAnswer(vault, sources, today=today, got=got, q=q, tail=tail)
    answer.cite = cite if cite is not None else []
    if not items:
        return answer.nothing()
    if q["one"]:
        return answer.one(items[0])
    return answer.listing(items)


def _watch_items(vault: Vault, got, sources: dict, today: date, q: dict) -> list:
    """The videos `q` asks for in `got`'s days, in the order it asks for, narrowed to its
    languages (a script in the title, or the name in the title or channel)."""
    lo, hi = (
        (got[0].isoformat(), min(got[1], today).isoformat()) if got else ("", today.isoformat())
    )
    items = sorted(
        _watched(vault, lo, hi, sources, q["sites"]), key=lambda x: x[1], reverse=not q["old"]
    )
    if not q["langs"]:
        return items
    return [
        x
        for x in items
        if any(
            name.search(f"{x[2]} {x[3]}") or script.search(x[2])
            for n, name, script in _LANGS
            if n in q["langs"]
        )
    ]


def _stored_note(vault: Vault, got, items: list) -> list[str]:
    """The line under an answer when the range starts before the browsing Keepfold has: only
    when it explains a gap (the Don't-save categories are no video site)."""
    from keepfold.browse import sites

    days = sites.lean_days(vault)
    stored = min((d for d in days if isinstance(days[d], dict)), default=None)
    lo = got[0].isoformat() if got else ""
    if got and stored and lo < stored and not any(x[0] < stored for x in items):
        return [
            "",
            f"Keepfold has browsing from {stored} on; browsers keep about 90 days of "
            "history, so older days are here only if they were imported then (or from a "
            "Google Takeout of your YouTube history).",
        ]
    return []


def _video_line(x: tuple) -> str:
    """One video: title, channel and service."""
    return f"**{x[2]}**" + (f" · {x[3]}" if x[3] else "") + f" · {x[4]}"


class _WatchAnswer:
    """The wording of a watch answer: the question `q`, the range, the pages cited and the note
    under it."""

    def __init__(self, vault: Vault, sources: dict, *, today: date, got, q: dict, tail: list):
        self.vault, self.sources, self.today = vault, sources, today
        self.got, self.q, self.tail = got, q, tail
        self.cite: list = []
        self.pages: dict = {}
        self.what = " ".join(" or ".join(q[k]) for k in ("langs", "names") if q[k])
        self.what += " " if self.what else ""
        a, b = (got[0], min(got[1], today)) if got else (None, None)
        self.when = (
            ("on " if a == b else "from ") + turn_context._span(a, b, today)
            if got
            else "in everything Keepfold has stored"
        )

    def mark(self, day: str) -> str:
        """ " [n]" for the browse page of `day` (added to the citations once), else nothing."""
        if day not in self.pages:
            p = _day_page(self.vault, day, self.sources)
            self.pages[day] = p and (self.cite.append(p) or len(self.cite))
        return f" [{self.pages[day]}]" if self.pages[day] else ""

    def nothing(self) -> str:
        """No video matched."""
        q = self.q
        on = f" on {' or '.join(q['names'])}" if q["names"] else ""
        lang = " or ".join(q["langs"])
        return "\n".join(
            [
                f"No {lang + ' ' if lang else ''}videos you watched{on} are stored {self.when}.",
                *(
                    [f"A video counts as {lang} by a title in its script or one that names it."]
                    if lang
                    else []
                ),
                *self.tail,
            ]
        )

    def one(self, x: tuple) -> str:
        """The earliest or latest video, in a sentence."""
        d = date.fromisoformat(x[0])
        when = f"{self.when} " if self.got else ""
        return (
            f"The {'earliest' if self.q['old'] else 'latest'} {self.what}video you watched {when}"
            f"is {_video_line(x)}, on {turn_context._span(d, d, self.today)}"
            f"{self.mark(x[0])}." + ("\n".join(["", *self.tail]) if self.tail else "")
        )

    def listing(self, items: list) -> str:
        """The count, or the videos grouped by day (at most WATCH_SHOWN)."""
        q, n = self.q, len(items)
        noun = f"{self.what}video{'s' * (n != 1)}"
        if q["count"]:
            by = Counter(x[4] for x in items)
            split = (
                f" ({', '.join(f'{s} {c}' for s, c in by.most_common())})" if len(by) > 1 else ""
            )
            head = f"You watched **{n} {noun}** {self.when}{split}:"
        else:
            order = "oldest" if q["old"] else "newest"
            head = f"**{n} {noun}** you watched {self.when}, {order} first:"
        out, last = [head], None
        for x in items[:WATCH_SHOWN]:
            if x[0] != last:
                last, d = x[0], date.fromisoformat(x[0])
                out += ["", f"**{turn_context._span(d, d, self.today)}**{self.mark(x[0])}"]
            out.append(f"- {_video_line(x)}")
        if n > WATCH_SHOWN:
            out.append(f"- and {n - WATCH_SHOWN} more")
        return "\n".join(out + self.tail)
