"""One reading of a search question for every search path (the app's Chat and its "#" list,
`keepfold ask`, keepfold_recall, keepfold_find, keepfold_context and prime's related pages): its
topic, its date range, earliest or latest first, the services it is scoped to and what it asks
for, and `explain`, one line of what was searched, so a misread shows at once. The dates are
keepfold.dates' rules (English, Hindi, Malayalam and Chinese): this module adds no date grammar."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import NamedTuple

from keepfold import dates
from keepfold.dates import _B, _E
from keepfold.index import STOPWORDS
from keepfold.textnorm import WORD_RE, normalize_for_search

# "my latest X": a search hit scoring under this share of the best is weak, and `order` puts
# weak rows after the rest, so a weak match never comes before the pages clearly about X
# (bench, 2 Dec 2026: first/latest questions through keepfold_recall .366 -> .681 with Fast,
# .710 -> .872 with Best for meaning; .70 to .80 score the same)
SORT_SURE = 0.75
# an as-of question's fill lists first the pages scoring at least this share of the best that were
# written by the day it asks about (newest first); the midpoint of the 0.29 chat noise and the
# 0.40 weakest held value measured on MemLife v5 (15 Dec 2026)
HELD_SURE = 0.35
# a named service -> (its name, its sites); every site is a "video" one in browse.lists
SERVICES = (
    (r"you\s*tube|\byt\b|यूट्यूब|യൂട്യൂബ്?", "YouTube", ("youtube.com", "youtu.be")),
    (r"(?:jio\s*)?hotstar", "JioHotstar", ("jiohotstar.com", "hotstar.com")),
    (r"netflix", "Netflix", ("netflix.com",)),
    (r"prime\s*video|amazon\s+prime", "Prime Video", ("primevideo.com",)),
    (r"jio\s*cinema", "JioCinema", ("jiocinema.com",)),
    (r"sony\s*liv", "SonyLIV", ("sonyliv.com",)),
    (r"zee\s*5", "ZEE5", ("zee5.com",)),
    (r"vimeo", "Vimeo", ("vimeo.com",)),
    (r"twitch", "Twitch", ("twitch.tv",)),
    (r"dailymotion", "Dailymotion", ("dailymotion.com",)),
    (r"crunchyroll", "Crunchyroll", ("crunchyroll.com",)),
    (r"disney\s*(?:\+|plus)", "Disney+", ("disneyplus.com",)),
    (r"hulu", "Hulu", ("hulu.com",)),
    (r"apple\s*tv", "Apple TV", ("tv.apple.com",)),
    (r"mx\s*player", "MX Player", ("mxplayer.in",)),
    (r"sun\s*nxt", "Sun NXT", ("sunnxt.com",)),
    (r"manorama\s*max", "ManoramaMAX", ("manoramamax.com",)),
)
# Chinese: earliest and latest ("最近" alone; "最近三天" is a date phrase, read first)
_ZE = "最早|最初|起初|第一次|第一个"
_ZL = "最近|最新|最后|最晚"
# 第一次, 第一个 and 最后 can name a topic, like first and last, so they stay in it
_ZS = "最早|最初|起初|最近|最新|最晚"
# Chinese words that name no topic: "I", "what", "wrote", "did", "of" ("我写了什么")
_ZH_FILLER = re.compile(
    "我们|我|写了|写过|写|做了|做过|做|什么|啥|干了|看了|看过|看|学了|学过|学"
    "|读了|读|记了|记|了|过|的|是|吗|呢|都|有哪些|哪些|有|发生|在|关于"
    f"|{_ZE}|{_ZL}"
)
# earliest and latest, read outside the date phrase ("last" in "last week" is a date)
EARLY = re.compile(
    rf"\b(?:earliest|first|oldest)\b|{_B}(?:sabse\s+pe?h?le|sabse\s+pahle"
    rf"|pehli\s+baar|pahli\s+baar|सबसे\s+पहले|पहली\s+बार|aadyam|aadyamayi|ആദ്യം"
    rf"|ആദ്യമായി){_E}|{_ZE}",
    re.IGNORECASE,
)
LATE = re.compile(
    rf"\b(?:latest|last|newest|most\s+recent(?:ly)?|recently|lately|of\s+late)\b"
    rf"|{_B}(?:aakhri|akhri|आखिरी|आख़िरी|avasanam|avasanamayi|അവസാനം|അവസാനമായി"
    rf"|haal\s+hi\s+mein|हाल\s+ही\s+में|ഈയിടെ|അടുത്തിടെ){_E}"
    rf"|{_ZL}",
    re.IGNORECASE,
)
# the sort words that never name a topic ("first" and "last" can: "first-order logic")
_SORT_ONLY = re.compile(
    rf"\b(?:earliest|oldest|latest|newest|most\s+recent(?:ly)?|recently|lately|of\s+late)\b|{_B}(?:"
    rf"sabse\s+pe?h?le|sabse\s+pahle|pehli\s+baar|pahli\s+baar|सबसे\s+पहले"
    rf"|पहली\s+बार|aadyam|aadyamayi|ആദ്യം|ആദ്യമായി|aakhri|akhri|आखिरी|आख़िरी"
    rf"|avasanam|avasanamayi|അവസാനം|അവസാനമായി"
    rf"|haal\s+hi\s+mein|हाल\s+ही\s+में|ഈയിടെ|അടുത്തിടെ){_E}|{_ZS}",
    re.IGNORECASE,
)
HOW_MANY = re.compile(
    rf"\bhow\s+many\b|\bnumber\s+of\b|\bcount\b"
    rf"|{_B}(?:kitne|kitni|kitna|कितने|कितनी|कितना|ethra|എത്ര){_E}",
    re.IGNORECASE,
)
_LIST = re.compile(
    rf"\blist\b|\bwhat\s+(?:did|have)\s+i\s+(?:watch|see|seen|visit|read)\w*"
    rf"|{_B}(?:kya\s+dekha|क्या\s+देखा|entha\s+kandath|enthanu\s+kandath"
    rf"|എന്താണ്\s+കണ്ടത്){_E}",
    re.IGNORECASE,
)
# a named service filters only when the question watches or is scoped to it: "on YouTube",
# "youtube par", യൂട്യൂബിൽ, "YouTube videos I watched"; "notes about the YouTube API" is a topic
# "saw" or "watched" in Hindi and Malayalam: one verb there for both, and the "I" is often left
# out ("kal kya dekha", "innale enthokke kandu"); and "I", "my" there (chat.asks_watch)
WATCHED_IN = re.compile(
    rf"{_B}(?:dekha|dekhi|dekhe|देखा|देखी|देखे|kandath|kandathu|kandu"
    rf"|കണ്ടത്|കണ്ടു|കണ്ട){_E}",
    re.IGNORECASE,
)
ME_IN = re.compile(
    rf"{_B}(?:maine|mainne|humne|hamne|mera|meri|mere|मैंने|हमने|मेरा|मेरी|मेरे"
    rf"|njan|njaan|ente|enikku|ഞാൻ|എന്റെ|എനിക്ക്){_E}",
    re.IGNORECASE,
)
_WATCHES = re.compile(
    rf"\b(?:watch(?:ed|ing|es)?|seen|saw|viewed|videos?|movies?|films?"
    rf"|shows?|episodes?|shorts?)\b|{WATCHED_IN.pattern}",
    re.IGNORECASE,
)
_ON = re.compile(r"\b(?:on|from|in|at|via)\s+(?:the\s+)?$", re.IGNORECASE)
_PAR = re.compile(r"\s*(?:par|pe)\b|\s*(?:पर|पे)(?![ऀ-ॿ])|ി(?:ൽ|ലെ)|il\b", re.IGNORECASE)
# conversational wrappers, out of the words searched by keyword and meaning
_WRAPPERS = re.compile(
    r"\bwhat\s+(?:did|have|do|am|was)\s+i\s+(?:been\s+|just\s+)?(?:start(?:ed)?|begin|began|begun"
    r"|learn(?:ed|t|ing)?|study|studied|studying|write|wrote|written|read|note[d]?|save[d]?)"
    r"(?:\s+(?:to|about|on|up))*\b"
    r"|\b(?:what\s+(?:did|have)\s+i|show\s+me|can\s+you\s+(?:find|show(?:\s+me)?|tell\s+me"
    r"(?:\s+about)?)|could\s+you\s+find|tell\s+me\s+about|do\s+you\s+remember|find\s+me)\b",
    re.IGNORECASE,
)
_EDGE = re.compile(
    r"^(?:\s*\b(?:from|in|on|during|since|of|at|for|ke|ka|ki|mein|me)\b)+|"
    r"(?:\b(?:from|in|on|during|since|of|at|for|ke|ka|ki|mein|me)\b\s*)+$",
    re.IGNORECASE,
)
# words of a question that name nothing to search for: with only these the range is listed
_GENERIC = frozenset(
    "do did done doing anything something everything stuff thing things happened happen "
    "note notes page pages read see saw seen watch watched visit visited work worked learn "
    "learned learnt study studied write wrote kya kiya maine mujhe entha enthu what which "
    "show list all every i me my ve have has had "
    "start started starting begin began begun learning studying recently lately new newly".split()
)
# the same in Hindi and Malayalam, romanised and in script: "I", "what", "which" and the see,
# watch, read, write, learn and hear verbs ("kal raat maine kya dekha", "innale njan enthokke
# kandu"), so such a question lists its range as its English twin does
_GENERIC_IN = frozenset(
    normalize_for_search(w)
    for w in (
        "maine mainne main humne hamne mujhe mera meri mere kya kiya kiye kaun kaunsa kaunsi "
        "kaunse "
        "konsa konsi konse se si sa ne dekha dekhi dekhe padha padhi padhe likha likhi seekha "
        "sikha "
        "suna raat ko tha thi the "
        "मैंने मैं हमने मुझे मेरा मेरी मेरे क्या किया किए कौन कौनसा कौनसी कौनसे से सी सा ने देखा देखी देखे "
        "पढ़ा पढ़ी पढ़े लिखा लिखी सीखा सुना रात को था थी थे "
        "njan njaan ente enikku enthokke entha enthanu enthu ethu ethokke kandu kandath kandathu "
        "kanda cheythu vaayichu ezhuthi padichu kettu raathri "
        "ഞാൻ എന്റെ എനിക്ക് എന്തൊക്കെ എന്ത് എന്താണ് ഏത് ഏതൊക്കെ കണ്ടു കണ്ടത് കണ്ട ചെയ്തു വായിച്ചു "
        "എഴുതി പഠിച്ചു കേട്ടു രാത്രി"
    ).split()
)
# with a watch verb, what was watched is what is asked, not a topic: "which videos did I watch
# last week", "कौन से वीडियो देखे", "കണ്ട സിനിമകൾ" list the week; "cooking videos" keeps cooking
_KINDS = frozenset(
    normalize_for_search(w)
    for w in (
        "video videos movie movies film films show shows episode episodes series shorts "
        "वीडियो फिल्म फिल्में मूवी मूवीज शो एपिसोड सीरीज "
        "വീഡിയോ വീഡിയോകൾ സിനിമ സിനിമകൾ ഷോ എപ്പിസോഡ് എപ്പിസോഡുകൾ സീരീസ്"
    ).split()
)
_SAW = re.compile(rf"\b(?:watch(?:ed|ing)?|seen|saw|viewed)\b|{WATCHED_IN.pattern}", re.IGNORECASE)
EPOCH = date(1900, 1, 1)  # "before 3 Nov" starts here: everything before it
# a decision page's text holds the word "decision" (its `## Decision` heading) and no form
# of the verb, so "what did I decide", "फैसला", "theerumanam" and "തീരുമാനിച്ചു" read as that word.
# The Hindi and Malayalam words always; English "decide" only in a question that also holds a
# Hindi or Malayalam word ("rehne ke baare mein kya decide kiya tha"), so an English note that
# says "decided" still matches an English question.
_DECIDE_IN = re.compile(
    rf"{_B}(?:faisl[ae]|nirnay|theeruma+n\w*|(?:फ़|फ़?)ैसल"
    rf"[ाे]|निर्णय|तय|തീരുമാന[ഀ-ൿ]*){_E}",
    re.IGNORECASE,
)
# roman "tay" and "tai" are words outside Hindi too ("tai chi"): like "decide", only in a Hindi
# or Malayalam question
_DECIDE_ALL = re.compile(
    _DECIDE_IN.pattern + r"|\b(?:tay|tai|decid(?:e|es|ed|ing))\b", re.IGNORECASE
)
# a word that names a kind of page, not what it is about: "which test do I have in
# December" lists the assessments dated in December (a Wipro page holds no word "test")
_ASSESSMENT = re.compile(
    rf"\b(?:tests?|exams?|interviews?|oa|assessments?|quiz(?:zes)?)\b"
    rf"|\b(?:mid-?terms?|finals|pareeksha|pariksha|imtihan|imtehan)\b"
    rf"|{_B}(?:परीक्षा|परीक्षाएं|इम्तिहान|इम्तेहान|इंटरव्यू|പരീക്ഷ|ഇന്റർവ്യൂ|امتحان|انٹرویو){_E}",
    re.IGNORECASE,
)
# "when" about such a page (with `_ASSESSMENT`): the question is the date, so the dated assessments
# lead ("exam kab hai", "my upcoming test date", "परीक्षा कब है", "pareeksha eppozha")
_WHEN_ASK = re.compile(
    rf"\b(?:when|upcoming|next|dates?|schedule[d]?)\b"
    rf"|{_B}(?:kab|eppol|eppozha|epol|ennanu|कब|എപ്പോൾ|എപ്പോഴാ|എന്നാണ്){_E}",
    re.IGNORECASE,
)
# a roman word only Hindi or Malayalam has: "the", "main" and "se" are English words too
_ROMAN_INDIC = frozenset(
    w for w in _GENERIC_IN if w.isascii() and w not in {"ne", "se", "si", "sa", "ko", "the", "main"}
) | {"mein", "hai", "baare"}
_INDIC_STOP = frozenset(
    normalize_for_search(w)
    for w in (
        "ke ka ki ko se ne mein me par pe hai tha thi the baare bare liye "
        "के का की को से ने में पर पे है था थी थे बारे लिए"
    ).split()
)
# the date's own locative suffix in Malayalam: "3 August 2026-il", "12 Aug 2026il", "2026ൽ"
_LOCATIVE = re.compile(rf"[-‐‑–]?(?:il|ൽ){_E}", re.IGNORECASE)


class Query(NamedTuple):
    """`parse`'s reading. `lo`/`hi`: ISO days, a past range cut at today; `future`: a range
    after today, kept for deadlines but no page search (pages are dated by when they were
    written). `sort`: "old", "new" or None. `sites`: service names. `intent`: count, list or
    search. `bare`: no words beyond the date, sort and wrappers ("what did I do yesterday"),
    so a path lists the range instead of matching words. `span`: the date phrase in `text`."""

    text: str
    topic: str
    lo: str | None = None
    hi: str | None = None
    sort: str | None = None
    sites: tuple[str, ...] = ()
    intent: str = "search"
    future: bool = False
    bare: bool = False
    span: tuple[int, int] | None = None
    end: str | None = None  # the range's last day as named, which `hi` cuts at today
    kind: str | None = None  # the kind of page a bare question names ("which test ...")
    # asks when such a page is ("exam kab hai") or dates it ahead ("kal pariksha hai"): dated lead
    when: bool = False

    @property
    def between(self) -> tuple[str, str] | None:
        """The range a page search keeps to, or None (none, or a future one)."""
        return None if self.lo is None or self.future else (self.lo, self.hi)

    @property
    def understood(self) -> bool:
        return bool(self.between or self.sort or self.sites)

    @property
    def watches(self) -> bool:
        """A question about what was watched that names no service ("what did I watch
        yesterday", "कौन से वीडियो देखे"): its listing puts the pages on a video site first."""
        return not self.sites and bool(_SAW.search(self.text))

    def explain(self, outside: bool = False) -> str:
        """One line of what was searched ("Searched: YouTube, 22-28 Nov 2026, newest first"),
        or "" when the question named no date, order or service. `outside`: pages dated
        outside the range follow the ones inside it."""
        parts = [" and ".join(self.sites)] if self.sites else []
        if self.between:
            parts.append(_range(self.lo, self.end or self.hi))
        if self.sort:
            parts.append("oldest first" if self.sort == "old" else "newest first")
        return (
            "Searched: "
            + ", ".join(parts)
            + ("; pages from other dates follow, marked outside" if outside else "")
            if parts
            else ""
        )

    def keeps(self, day: str) -> bool:
        """Whether a page dated `day` ("" undated) is inside the range: any with no range,
        never an undated one with a range."""
        return self.between is None or bool(day) and self.lo <= day <= (self.end or self.hi)

    def order(self, rows: list, day=lambda r: r.get("day") or "", weak=None) -> list:
        """`rows` earliest or latest first by `day`, undated last, each tie in its rank; the
        rows `weak` says yes to (a match under SORT_SURE of the best) after the rest, in the
        same order."""
        if not self.sort:
            return list(rows)
        if weak is not None:
            return self.order([r for r in rows if not weak(r)], day) + self.order(
                [r for r in rows if weak(r)], day
            )
        return sorted((r for r in rows if day(r)), key=day, reverse=self.sort == "new") + [
            r for r in rows if not day(r)
        ]

    def domains(self) -> set[str]:
        return {s for _, name, ss in SERVICES if name in self.sites for s in ss}

    def mentions(self, text: str) -> bool:
        """Whether `text` names one of the services (or its sites); True with none named."""
        if not self.sites:
            return True
        low = (text or "").lower()
        return any(d in low for d in self.domains()) or any(
            re.search(rx, text or "", re.IGNORECASE)
            for rx, name, _ in SERVICES
            if name in self.sites
        )


def on_video_site(text: str) -> bool:
    """Whether `text` names a video service's site, as a visit's page or a day's browsing does."""
    low = (text or "").lower()
    return any(d in low for _, _, ds in SERVICES for d in ds)


def _range(lo: str, hi: str) -> str:
    a, b = date.fromisoformat(lo), date.fromisoformat(hi)
    if a == EPOCH:
        return f"up to {b.day} {b:%b %Y}"
    if a == b:
        return f"{a.day} {a:%b %Y}"
    if (a.year, a.month) == (b.year, b.month):
        if a.day == 1 and (b + timedelta(days=1)).day == 1:
            return f"{a:%b %Y}"
        return f"{a.day}-{b.day} {b:%b %Y}"
    return f"{a.day} {a:%b}" + (f" {a.year}" if a.year != b.year else "") + f" - {b.day} {b:%b %Y}"


def sites(text: str) -> tuple[str, ...]:
    """The services `text` names as a filter: scoped to ("on YouTube", "youtube par",
    യൂട്യൂബിൽ) or watched; first named first."""
    return _scoped(text)[0]


def _scoped(text: str) -> tuple[tuple[str, ...], list[tuple[int, int]]]:
    """(`sites`, the spans of their scoping phrases: "on YouTube", "youtube par"), so the
    topic keeps a service's name only where it is not a filter's."""
    watch, out, spans = bool(_WATCHES.search(text)), [], []
    for rx, name, _ in SERVICES:
        hit = False
        for m in re.finditer(rx, text, re.IGNORECASE):
            on, par = _ON.search(text[: m.start()]), _PAR.match(text, m.end())
            if on or par:
                spans.append((on.start() if on else m.start(), par.end() if par else m.end()))
            hit = hit or watch or bool(on or par)
        if hit:
            out.append(name)
    return tuple(out), spans


def parse(text: str, today: date, first: date | None = None) -> Query:
    """`text` read once for every search path. `first`: where "before 3 Nov" starts (the
    vault's first day, else EPOCH). The topic never comes back empty: with nothing left it is
    `text` itself."""
    text = text or ""
    got = dates._when(text, today, first or EPOCH)
    lo = hi = end = None
    future = False
    span = got[2] if got else None
    if got:
        future = got[0] > today
        lo, hi = got[0].isoformat(), (got[1] if future else min(got[1], today)).isoformat()
        end = got[1].isoformat()  # "in December" holds a test dated later in the month
        if m := _LOCATIVE.match(text, span[1]):  # "2026-il": no word to search
            span = (span[0], m.end())
    rest = text[: span[0]] + " " + text[span[1] :] if got else text
    # the first sort word, a plain "first" or "last" only with no other ("newest first")
    said = [(m.start(), "old", m[0]) for m in EARLY.finditer(rest)] + [
        (m.start(), "new", m[0]) for m in LATE.finditer(rest)
    ]
    strong = [s for s in said if s[2].lower() not in ("first", "last")]
    sort = min(strong or said)[1] if said else None
    intent = "count" if HOW_MANY.search(rest) else "list" if _LIST.search(rest) else "search"
    named, spans = _scoped(rest)
    for a, b in sorted(spans, reverse=True):  # "on YouTube" is a filter, not words to match
        rest = rest[:a] + " " + rest[b:]
    # wrappers, the order and the count are what is asked, not what it is about
    words = HOW_MANY.sub(" ", _SORT_ONLY.sub(" ", _WRAPPERS.sub(" ", rest)))
    words = _EDGE.sub("", " ".join(words.split()).strip(" ?.!,;:")).strip(" ?.!,;:")
    indic = any(
        w in _ROMAN_INDIC for w in WORD_RE.findall(normalize_for_search(words.lower()))
    ) or any("ऀ" <= c <= "ൿ" for c in words)
    words = (_DECIDE_ALL if indic else _DECIDE_IN).sub("decision", words)
    if indic:  # Hindi's "in", "of", "about": a title with "mein" is not about the topic
        left = " ".join(w for w in words.split() if normalize_for_search(w) not in _INDIC_STOP)
        words = left or words
    # a plain "first" or "last" that set the order stays in the words, yet names no topic
    plain = {min(said)[2].lower()} if said and not strong else set()
    kinds = _KINDS if _SAW.search(rest) else frozenset()
    held = normalize_for_search(_ZH_FILLER.sub(" ", words.lower()))
    cue = {normalize_for_search(m[0]) for m in _ASSESSMENT.finditer(words.lower())}
    bare = (
        not {
            w
            for w in WORD_RE.findall(held)  # words whole
            if not w.isdigit()
        }
        - STOPWORDS
        - _GENERIC
        - _GENERIC_IN
        - kinds
        - plain
        - (cue if got or sort or named else set())  # "exam" alone is a word to find, not a kind
    )
    return Query(
        text,
        words or text.strip(),
        lo,
        hi,
        sort,
        named,
        intent,
        future,
        bare,
        span,
        end,
        "assessment" if cue else None,
        bool(cue and (future or _WHEN_ASK.search(rest))),
    )
