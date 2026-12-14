"""Standing needs: what a user told any AI app once, in their own words, that every later task
must respect (an allergy, a diet, an access need, a spending cap, a "not before" date). A task
("suggest a clinic", "book me a ticket") shares no word with the need it touches, so search
cannot link the two; recall serves the few needs on a request instead (`standing`, gated by
`request`). `need` names the family of one sentence, in English, Hindi, Malayalam (script and
roman) and Chinese, and skips roleplay, hypotheticals and conditions with fact_harvest's guards.
A revocation ("I'm not vegetarian any more") names the same family: both lines are served with
their days and the client model reads the newer one. Pure folds over the user's own chat turns
and me/ lines on `Index._notes` (never a private, hidden or withheld page): nothing is stored,
nothing is written, no event is added.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect
from datetime import date
from functools import cache
from typing import TYPE_CHECKING

from keepfold.topics import page_date, page_source

if TYPE_CHECKING:
    from keepfold.index import Index

NEEDS_MAX = 5
FAMILIES = ("safety", "diet", "access", "budget", "availability")  # served in this order
SHOWN_CHARS = 240  # a sentence longer than this is cut

# D19 §4.3, the always tier's words (prime.always_match): moved here unchanged
SAFETY_EN = re.compile(
    r"\b(?:allerg\w*|anaphyla\w*|epipen|intoleran\w*|coeliac|celiac|gluten|lactose"
    r"|diet\w*|vegan|vegetarian|pescatarian|halal|kosher|accessibility|screen[- ]?reader"
    r"|wheelchair|dyslexi\w*|colou?r[- ]?blind\w*|deaf|hard of hearing|low vision"
    r"|visually impaired|medical|medications?|diabet\w*|insulin|epilep\w*|seizures?"
    r"|asthma\w*|inhaler)\b", re.I)

_D = "0-9०-९൦-൯"  # ASCII, Devanagari and Malayalam digits, spelled out: `\d` and `\w` reach Han
_UNIT = (r"(?!\s?(?:minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?|km|kms|kg|people|"
         r"pages?|words?|%|percent)\b)")
_NUM = (rf"(?:(?<![A-Za-z0-9_-])[$₹¥€£]?\s?[{_D}][{_D},.]*(?:[kK](?![A-Za-z]))?"
        rf"(?![A-Za-z_-]){_UNIT}|[一二三四五六七八九十百千万两]+\s*(?:元|块))")

_LEX = {
    "safety": re.compile(
        r"allerg(?!\w* seasons?\b)|anaphyla|epipen|intoleran"
        r"|(?:bad|adverse|allergic|severe) reaction"
        r"|coeliac|celiac|diabet|insulin|epilep|seizure|asthma|inhaler"
        r"|एलर्जी|रिएक्शन|मधुमेह|डायबिटीज|दमा|इनहेलर"
        r"|അലർജി|മോശം പ്രതികരണം|പ്രതികൂല പ്രതികരണം|പ്രമേഹം|ആസ്ത്മ"
        r"|过敏|不耐受|不良反应|糖尿病|哮喘", re.I),
    "diet": re.compile(
        r"\bvegan|\bvegetarian|pescatarian|\bhalal\b|\bkosher\b|gluten|lactose|dairy[- ]free"
        r"|\bketo\b"
        r"|\bshakahari|\bjain food"
        r"|शाकाहारी|वीगन|ग्लूटेन|लैक्टोज|हलाल"
        r"|വെജിറ്റേറിയൻ|സസ്യാഹാര|വീഗൻ|ഗ്ലൂട്ടൻ|ലാക്ടോസ്|ഹലാൽ"
        r"|素食|吃素|纯素|麸质|乳糖|清真", re.I),
    "access": re.compile(
        r"wheelchair|walking (?:cane|stick)"
        r"|\b(?:use|using|need|my) (?:a |an |the )?(?:cane|walker)\b"
        r"|crutch|hearing aid|screen[- ]?reader|dyslexi|colou?r[- ]?blind"
        r"|\bdeaf\b|hard of hearing|low vision|visually impaired|\bblind\b(?! (?:spot|date|test))"
        r"|\bbaisakhi\b|\bchhadi\b|shravan yantra|oonnuvadi|kelvi sahayi"
        r"|व्हीलचेयर|बैसाखी|छड़ी|श्रवण यंत्र|सुनने की मशीन|स्क्रीन रीडर"
        r"|വീൽചെയർ|ഊന്നുവടി|കേൾവി സഹായി|ശ്രവണ സഹായി|ക്രച്ചസ്|സ്ക്രീൻ റീഡർ"
        r"|轮椅|拐杖|助听器|读屏|盲杖|听障|视障", re.I),
}
# a cap word that names money by itself, or a generic one that a number completes
_CAP = re.compile(
    r"\bbudget|spending (?:cap|limit)|\bcap\b|\blimit\b|\bunder\b|no more than|not more than"
    r"|at most|\bmax(?:imum)?\b|\bafford|se zyada nahi|se upar nahi|kadakkaruthu"
    r"|kadannaal pattilla"
    r"|बजट|से ज़्यादा नहीं|से ज्यादा नहीं|से ऊपर नहीं|से अधिक नहीं|सीमा"
    r"|ബജറ്റ്|കവിയരുത്|കൂടുതൽ പറ്റില്ല|പരിധി"
    r"|预算|上限|不能超过|不超过|花销|最多", re.I)
_NOT_CAP = re.compile(r"\b(?:speed|word|time|age|character|credit) limit", re.I)
_NOT_BEFORE = re.compile(
    r"(?:can't|cannot|can not|\bnot\b|nothing|unable|won't)\b.{0,40}\b(?:before|until|till)\b"
    r"|\b(?:before|until|till)\b.{0,40}(?:can't|cannot|\bnot\b|unable)"
    r"|(?:se pehle|\btak\b).{0,50}\bnahi\b|\bvare\b.{0,50}(?:pattilla|kazhiyilla|\billa\b)"
    r"|(?:से पहले|तक).{0,50}नहीं|വരെ.{0,50}(?:കഴിയില്ല|പറ്റില്ല|ഇല്ല)"
    r"|(?:之前|以前).{0,20}(?:不|没)|(?:不|没).{0,20}(?:之前|以前)", re.I)
_MONTHS = {  # month word -> number; English names are whole words, so "market" is no "mar"
    **{w: i for i, ws in enumerate((
        "jan january", "feb february", "mar march", "apr april", "may", "jun june", "jul july",
        "aug august", "sep sept september", "oct october", "nov november", "dec december"), 1)
       for w in ws.split()},
    **{w: i for i, ws in enumerate((
        "जनवरी", "फ़रवरी फरवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त",
        "सितंबर सितम्बर", "अक्टूबर अक्तूबर", "नवंबर नवम्बर", "दिसंबर दिसम्बर"), 1) for w in ws.split()},
    **{w: i for i, ws in enumerate((
        "ജനുവരി", "ഫെബ്രുവരി", "മാർച്ച്", "ഏപ്രിൽ", "മേയ് മെയ്", "ജൂൺ", "ജൂലൈ", "ഓഗസ്റ്റ്",
        "സെപ്റ്റംബർ", "ഒക്ടോബർ", "നവംബർ", "ഡിസംബർ"), 1) for w in ws.split()},
}
_MON = "|".join(sorted(map(re.escape, _MONTHS), key=len, reverse=True))
_MONTH = re.compile(
    rf"(?<![A-Za-z])(?:{_MON})(?![A-Za-z])|\b\d{{1,2}}(?:st|nd|rd|th)\b|月|\b\d{{4}}-\d\d-\d\d\b",
    re.I)
_ZN = "一二三四五六七八九十两"
_DEADLINE = re.compile(
    rf"(?P<y>\d{{4}})-(?P<ym>\d\d)-(?P<yd>\d\d)"
    rf"|(?P<d1>[{_D}]{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?(?P<m1>{_MON})(?![A-Za-z])"
    rf"|(?<![A-Za-z])(?P<m2>{_MON})(?![A-Za-z])\.?\s*(?P<d2>[{_D}]{{1,2}})(?![{_D}])"
    rf"|(?P<zm>[{_D}{_ZN}]{{1,3}})月\s*(?P<zd>[{_D}{_ZN}]{{1,3}})", re.I)


@cache
def _guards():
    """The shared sentence guards, imported late: fact_harvest reaches prime, which needs this
    module's SAFETY_EN at import."""
    from keepfold.chat_import import _ME
    from keepfold.fact_harvest import _HYPO, _IF, _ROLE

    return _ROLE, _HYPO, _IF, _ME


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).replace("’", "'")


def need(sentence: str) -> str | None:
    """The family of the standing need `sentence` states (one of FAMILIES), else None."""
    s = _norm(sentence)
    role, hypo, cond, _ = _guards()
    if role.search(s) or hypo.search(s) or cond.search(s):
        return None
    for fam, rx in _LEX.items():
        if rx.search(s):
            return fam
    if _CAP.search(s) and not _NOT_CAP.search(s) and re.search(_NUM, s):
        return "budget"
    if _NOT_BEFORE.search(s) and _MONTH.search(s):
        return "availability"
    return None


# a task verb counts after a lead-in ("suggest ...", "please find ...", "to book a ..."), so
# "when did I last plan a trip" and "the book I am reading" stay lookups
_LEAD = (r"(?:^|[.?!;:,—-]\s*|\b(?:please|pls|also|just|then|and|to|let's|lets|us"
         r"|(?:can|could|would|will) you)\s+)")
_REQ = re.compile(
    rf"{_LEAD}(?:suggest|recommend|find|pick|choose|arrange|organi[sz]e|order|buy|reserve"
    r"|schedule|cook)\b"
    rf"|{_LEAD}(?:book|plan)\s+(?:me|us|a|an|the|my|our)\b|\b(?:help|get) me\b"
    r"|\b(?:what|where|which|how) should (?:i|we)\b|\bany (?:suggestions?|ideas|tips)\b"
    r"|\bwhere (?:can|should) (?:i|we)\b|\bnearby\b"
    # hi-deva: polite imperatives, a suggestion, "what shall I / where shall we"
    r"|दीजिए|कीजिए|सुझाइए|बताइए|दिखाइए|सुझाव|प्लान बना"
    r"|(?:क्या|कहाँ|कैसे|कौन)\s+\S+(?:ऊँ|ूँ|ें)\s*\?"
    # hi-roman
    r"|\b(?:kar|bana|dhoondh|bata|dikha|karwa|de)\s+do\b|\b(?:suggest|help) karo\b"
    r"|\bsuggestion do\b"
    r"|\bkya (?:banau|banaun|karun|karoon)\b|\bkahan chalein\b"
    # ml: "could you ...?" (not "tell me what X is": ...എന്ന് പറയാമോ), imperatives, "should"
    r"|(?:^|(?<=\s))(?<!ന്ന് )\S+ാമോ\s*\?|ചെയ്യൂ|േണ്ടത്|പോകാം\s*\?"
    r"|\b\w+(?:tharamo|cheyyamo|nokkamo)\b|\b(?:tharamo|cheyyamo|nokkamo|parayamo)\b|\bcheyyoo\b"
    r"|\w*endathu\b|\bpokaam\b"
    # zh
    r"|帮我|帮忙|推荐|建议|订|挑|安排|找个|找一|准备|去哪|哪家|主意", re.I)
_LOOKUP_ML = re.compile(r"\b\w*ennu parayamo\b|\bentha(?:nu)?\b.*\bparayamo\b", re.I)


def request(query: str) -> bool:
    """Does `query` ask the assistant to do or choose something for the user (a task), as opposed
    to asking what Keepfold holds?"""
    q = _norm(query)
    if "告诉我" in q or _LOOKUP_ML.search(q):
        return False
    return bool(_REQ.search(q))


_SPLIT = re.compile(r"(?<=[.!?])\s+|(?<=[।。！？])\s*|\n+")
_HEAD = re.compile(r"^### (\d{4}-\d\d-\d\d)", re.M)
_BULLET = re.compile(r"^\s*(?:[-*]\s+)?(.*?)(?:\s+\^c-\w+)?\s*$")


def _num(s: str) -> int:
    from keepfold import dates  # late: the MCP start must not load the date rules

    return int(s) if s.isdigit() else dates._zn(s)


def _deadline(sentence: str, said: date) -> date | None:
    """The day a "not before" sentence names (its next occurrence from the day it was said), or
    None when no month and day can be read: a need with no readable day never expires."""
    m = _DEADLINE.search(sentence)
    if not m:
        return None
    try:
        if m["y"]:
            return date(int(m["y"]), int(m["ym"]), int(m["yd"]))
        mon, day = ((_MONTHS[(m["m1"] or m["m2"]).lower()], _num(m["d1"] or m["d2"]))
                    if m["m1"] or m["m2"] else (_num(m["zm"]), _num(m["zd"])))
        d = date(said.year, mon, day)
        return d if d >= said else d.replace(year=d.year + 1)
    except (ValueError, KeyError, StopIteration):
        return None


def _scan(index: Index, today: date) -> list[tuple[str, str, str, str]]:
    """Every (family, day, page id, sentence) held now, unsorted."""
    role, hypo, _, me = _guards()
    out = []
    for id, n in sorted(index.iter_notes(("resource", "me")), key=lambda kv: kv[0]):
        body = n["body"]
        if n["kind"] == "me":
            rows = [("", ln) for ln in body.splitlines()]
        elif "**Me:**" in body and page_source(body):
            heads = [(m.start(), m[1]) for m in _HEAD.finditer(body)]
            fallback = page_date(id, n["fields"], body)
            rows = []
            for m in me.finditer(body):
                turn = m[1].strip()
                if role.search(turn) or hypo.search(turn):
                    continue
                k = bisect(heads, (m.start(), "~")) - 1
                rows += [(heads[k][1] if k >= 0 else fallback, s) for s in _SPLIT.split(turn)]
        else:
            continue
        for day, raw in rows:
            text = _BULLET.match(raw)[1]
            fam = need(text) if text else None
            if fam is None:
                continue
            if fam == "availability":
                ends = _deadline(_norm(text), date.fromisoformat(day) if day else today)
                if ends and ends < today:
                    continue
            out.append((fam, day, id, text[:SHOWN_CHARS]))
    return out


def standing(index: Index, today, cap: int = NEEDS_MAX) -> list[tuple[str, str, str]]:
    """[(day, page id, sentence)] of the user's own standing needs, at most `cap`: by family
    (FAMILIES order), newest day first within one, a sentence once (any case). An old allergy is
    never pushed out by a newer budget line. The day is the chat turn's (the me/ line's: ''). A
    "not before" date already past is dropped. `today`: an ISO day or a date. Cached on
    `index.gen`; `index._notes` holds no private, hidden or withheld page."""
    now = date.fromisoformat(str(today)[:10])

    def make():
        rows = _scan(index, now)
        rows.sort(key=lambda r: r[1], reverse=True)  # stable: page id order within one day
        rows.sort(key=lambda r: FAMILIES.index(r[0]))
        seen, out = set(), []
        for _fam, day, id, text in rows:
            if (key := " ".join(text.casefold().split())) not in seen:
                seen.add(key)
                out.append((day, id, text))
        return out

    return index.memo(f"needs:{now}", make)[:cap]
