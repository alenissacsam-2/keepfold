"""Date phrases. `when` reads the day or range a question names (the app's Chat and its
helpers, moved here from chat.py; `keepfold.query` for every other search), in English, in
Hindi and Malayalam (their scripts and romanised) and in Chinese; `pin` stamps a durable
statement's relative dates ("met the recruiter yesterday", "exam next Monday") with the ISO
day they meant when it was written, so the line still says it a month later."""

from __future__ import annotations

import functools
import re
from datetime import date, timedelta

from keepfold import langpack
from keepfold.textnorm import WORD_RE

# whole month names or their short forms only: "market", "decisions" or "novel" are not months
_M = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?"
)
_DATE = (
    rf"(?:\d{{4}}-\d{{1,2}}-\d{{1,2}}|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_M}"
    rf"(?:,?\s+\d{{4}})?|{_M}\s+\d{{1,2}}(?:st|nd|rd|th)?\b(?:,?\s+\d{{4}})?)"
)
_NUM = (
    r"(\d{1,3}|an?|one|two|three|four|five|six|seven|eight|nine|ten"
    r"|(?:a\s+)?couple(?:\s+of)?|(?:a\s+)?few)"
)
_WORDS = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "couple": 2,
    "few": 3,
}
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_UNIT = {"day": 1, "week": 7, "month": 30}
_PAD = {"day": 1, "week": 3, "month": 7}  # "N units ago" is fuzzy: wider for longer units


def _n(s: str) -> int:
    s = s.lower()
    return int(s) if s.isdigit() else next(_WORDS[w] for w in reversed(s.split()) if w in _WORDS)


def _day(s: str, today: date) -> date:
    """12 Nov, Nov 12, 12th of November 2025, 2026-11-12; a day with no year is the last one
    on or before `today`."""
    s = s.lower()
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s):
        return date(*map(int, m.groups()))
    mon = next(i for i, name in enumerate(_MONTHS, 1) if re.search(r"\b" + name, s))
    nums = [int(x) for x in re.findall(r"\d+", s)]
    d = date(nums[1] if len(nums) > 1 else today.year, mon, nums[0])
    return d.replace(year=d.year - 1) if len(nums) == 1 and d > today else d


def _month(mon: str, year: str | None, today: date) -> tuple[date, date]:
    m = _MONTHS.index(mon.lower()[:3]) + 1
    y = int(year) if year else today.year - (m > today.month)
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return date(y, m, 1), nxt - timedelta(days=1)


def _ago(m, t: date) -> tuple[date, date]:
    return _around(_n(m[1]), m[2].lower(), t)


def _around(n: int, unit: str, t: date) -> tuple[date, date]:
    """ "N units ago": that day, padded by _PAD[unit] each side, never past `t`."""
    mid = t - timedelta(days=n * _UNIT[unit])
    return mid - timedelta(days=_PAD[unit]), min(mid + timedelta(days=_PAD[unit]), t)


def _monday(t: date) -> date:
    return t - timedelta(days=t.weekday())


_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _weekday(m, t: date) -> tuple[date, date]:
    """The most recent such day on or before `t`; "last Monday" on a Monday is a week ago."""
    back = (t.weekday() - _WEEKDAYS.index(m[2].lower())) % 7 or 7 * (m[1].lower() == "last")
    return t - back * _D, t - back * _D


def _weekend(t: date) -> tuple[date, date]:
    sat = t - (t.weekday() - 5) % 7 * _D  # the last Saturday, today on a Saturday
    return sat, min(sat + _D, t)


def _last_weekend(t: date) -> tuple[date, date]:
    """ "last weekend": the latest finished Saturday-Sunday (on a Saturday or a Sunday, the one
    before)."""
    sun = t - ((t.weekday() - 6) % 7 or 7) * _D
    return sun - _D, sun


def _last(n: int, unit: str, t: date) -> tuple[date, date]:
    """The last `n` units ending today: "last 3 days" is 3 days, today the third."""
    return t - (n * _UNIT[unit.lower()] - 1) * _D, t


def _before(m, t: date) -> tuple[None, date]:
    """ "before (in) July 2026": up to the day before that month; the start is the vault's
    first day, which only `_when`'s caller knows (None here)."""
    return None, _month(m[1], m[2], t)[0] - _D


def _after(m, t: date) -> tuple[date, date]:
    """ "after (in) July 2026": from the day after that month to today; a month not over yet
    names no past day (ValueError: the next rule is tried)."""
    lo = _month(m[1], m[2], t)[1] + _D
    if lo > t:
        raise ValueError(lo)
    return lo, t


def _after_day(m, t: date) -> tuple[date, date]:
    lo = _day(m[1], t) + _D
    if lo > t:
        raise ValueError(lo)
    return lo, t


def _since_month(m, t: date) -> tuple[date, date]:
    return _month(m[1], m[2], t)[0], t


def _day_span(m, t: date) -> tuple[date, date]:
    """ "between 3 and 10 Nov": the first day takes the second's month and year."""
    hi = _day(m[2], t)
    lo = hi.replace(day=int(m[1]))
    if lo > hi:
        raise ValueError(lo)
    return lo, hi


def _date_span(m, t: date) -> tuple[date, date]:
    """ "between 25 Dec and 5 Jan": a first day after the second is the year before it."""
    lo, hi = _day(m[1], t), _day(m[2], t)
    return (lo if lo <= hi else lo.replace(year=hi.year - 1)), hi


def _month_span(m, t: date) -> tuple[date, date]:
    """ "from Nov to Jan": each month past-biased; a first one after the second, a year back."""
    lo, hi = _month(m[1], m[2], t)[0], _month(m[3], m[4], t)[1]
    if lo > hi and not m[2]:
        lo = lo.replace(year=lo.year - 1)
    return lo, hi


# a lower-case "may" + number is a date only with a scoping word before it or an ordinal or a
# year: "you may 2x the speed" is not 2 May
_SCOPED = re.compile(
    r"(?:\b(?:in|during|from|since|of|before|after|on|by|till|until|between"
    r"|and|to)|[-–])\s*$",
    re.IGNORECASE,
)


def _in_month(m, t: date) -> tuple[date, date]:
    """ "in May", "of May", "May 2026": not a day's month ("the 3rd of May", "5 Nov. 2026": the
    day rule after it)."""
    if re.search(r"\d(?:st|nd|rd|th)?\s+(?:of\s+)?$", m.string[: m.start(1)], re.IGNORECASE):
        raise ValueError(m[0])
    return _month(m[1], m[2], t)


def _on_day(m, t: date) -> tuple[date, date]:
    if (
        re.match(r"may\s+\d+$", m[1])
        and not m[0].lower().startswith("on")
        and not _SCOPED.search(m.string[: m.start()])
    ):
        raise ValueError(m[1])
    d = _day(m[1], t)
    return d, d


# ---- Hindi and Malayalam, in their own scripts and romanised ---------------------------------
# `\b` fails inside a Devanagari or Malayalam word (a vowel sign is a mark, not a word
# character: "पिछले" has a boundary after "प"), so their words are bounded by lookarounds on
# word characters and both scripts' blocks
_IN = r"\wऀ-ॿഀ-ൿ"
_B, _E = rf"(?<![{_IN}])", rf"(?![{_IN}])"
# Hindi/Urdu "kal" and "parson" name a day back or ahead; the tense decides: a future or
# present marker is ahead, a past marker is back, neither (or both) searches both sides
_FUTURE = re.compile(
    r"\b(?:hoga|hogi|honge|hoge|karega|karegi|karenge|karunga|karungi|jayega|jaayega|jayegi"
    r"|jaenge|aaunga|aaoge|aaogi|milega|milegi|milenge|aayega|aayegi|ayega|aaega|dekhunga|dekhenge|padhunga"
    r"|padhenge|tomorrow|due|deadline)\b"
    r"|(?<![ऀ-ॿ])(?:होगा|होगी|होंगे|करेगा|करेगी|करेंगे|करूंगा|करूँगा|जाएगा|मिलेगा|मिलेगी"
    r"|आएगा|आऊँगा|आऊंगा|आओगे|आओगी|देखूंगा|देखेंगे|पढ़ूंगा)(?![ऀ-ॿ])"
    r"|(?<![ء-ۿ])(?:ہوگا|ہوگی|ہوں گے|کروں گا|کروں گی)(?![ء-ۿ])",
    re.IGNORECASE,
)
_AHEAD = re.compile(rf"{_B}(?:hai|hain|है|हैं|ہے|ہیں){_E}", re.IGNORECASE)
_BACK = re.compile(
    rf"{_B}(?:tha|thi|thin|hua|hui|kiya|gaya|gayi|gaye|dekha|dekhi|padha|padhi|seekha|likha"
    rf"|था|थी|थीं|हुआ|हुई|किया|गया|गई|गए|देखा|देखी|पढ़ा|पढ़ी|सीखा|लिखा|تھا|تھی|تھے|گیا|گئی|گئے){_E}",
    re.IGNORECASE,
)
_IWORDS = {
    "ek": 1,
    "do": 2,
    "teen": 3,
    "char": 4,
    "chaar": 4,
    "paanch": 5,
    "panch": 5,
    "एक": 1,
    "दो": 2,
    "तीन": 3,
    "चार": 4,
    "पांच": 5,
    "पाँच": 5,
    "chhe": 6,
    "chheh": 6,
    "saat": 7,
    "aath": 8,
    "nau": 9,
    "das": 10,
    "छह": 6,
    "छः": 6,
    "सात": 7,
    "आठ": 8,
    "नौ": 9,
    "दस": 10,
    "aaru": 6,
    "ezhu": 7,
    "ettu": 8,
    "onpathu": 9,
    "pathu": 10,
    "ആറ്": 6,
    "ആറു": 6,
    "ഏഴ്": 7,
    "ഏഴു": 7,
    "എട്ട്": 8,
    "എട്ടു": 8,
    "ഒമ്പത്": 9,
    "ഒൻപത്": 9,
    "പത്ത്": 10,
    "oru": 1,
    "onnu": 1,
    "randu": 2,
    "rendu": 2,
    "moonnu": 3,
    "munnu": 3,
    "naalu": 4,
    "nalu": 4,
    "anchu": 5,
    "ഒരു": 1,
    "ഒന്ന്": 1,
    "രണ്ട്": 2,
    "രണ്ടു": 2,
    "മൂന്ന്": 3,
    "മൂന്നു": 3,
    "നാല്": 4,
    "നാലു": 4,
    "അഞ്ച്": 5,
    "അഞ്ചു": 5,
}
_INUM = r"(\d{1,3}|" + "|".join(sorted(_IWORDS, key=len, reverse=True)) + ")"
_IMONTHS: dict[str, int] = {}  # Devanagari and Malayalam month names, with Malayalam's "in X"
for _i, _forms in enumerate(
    (
        "जनवरी ജനുവരി ജനുവരിയിൽ",
        "फरवरी फ़रवरी फ़रवरी ഫെബ്രുവരി ഫെബ്രുവരിയിൽ",
        "मार्च മാർച്ച് മാർച്ചിൽ",
        "अप्रैल अप्रेल ഏപ്രിൽ ഏപ്രിലിൽ",
        "मई മേയ് മെയ് മേയിൽ",  # not മെയിൽ: that is "mail"
        "जून ജൂൺ ജൂണിൽ",
        "जुलाई ജൂലൈ ജൂലൈയിൽ",
        "अगस्त ഓഗസ്റ്റ് ആഗസ്റ്റ് ഓഗസ്റ്റിൽ ആഗസ്റ്റിൽ",
        "सितंबर सितम्बर സെപ്റ്റംബർ സെപ്റ്റംബറിൽ",
        "अक्टूबर अक्तूबर ഒക്ടോബർ ഒക്ടോബറിൽ",
        "नवंबर नवम्बर നവംബർ നവംബറിൽ",
        "दिसंबर दिसम्बर ഡിസംബർ ഡിസംബറിൽ",
    ),
    1,
):
    _IMONTHS |= dict.fromkeys(_forms.split(), _i)
# Malayalam "in X" (-il) and "of/to X" (-inu) forms of each month name: a chillu becomes its
# consonant, a final virama is dropped, a final vowel takes "y" (മാർച്ച് -> മാർച്ചിൽ, ഒക്ടോബർ ->
# ഒക്ടോബറിൽ). മെയ് is left out: its "-il" form is "mail".
_CHILLU_BASE = {"ർ": "റ", "ൽ": "ല", "ൺ": "ണ", "ൻ": "ന", "ൾ": "ള"}
for _i, _w in enumerate(
    (
        "ജനുവരി",
        "ഫെബ്രുവരി",
        "മാർച്ച്",
        "ഏപ്രിൽ",
        "മേയ്",
        "ജൂൺ",
        "ജൂലൈ",
        "ഓഗസ്റ്റ്",
        "സെപ്റ്റംബർ",
        "ഒക്ടോബർ",
        "നവംബർ",
        "ഡിസംബർ",
    ),
    1,
):
    _stem = (
        _w[:-1] + _CHILLU_BASE[_w[-1]] + "ി"
        if _w[-1] in _CHILLU_BASE
        else _w[:-1] + "ി"
        if _w[-1] == "്"
        else _w + "യി"
    )
    _IMONTHS |= dict.fromkeys((_stem + "ൽ", _stem + "ന്"), _i)
_IMON = "|".join(sorted(_IMONTHS, key=len, reverse=True))
# English or Indic month name: "सितंबर 2026 से पहले", "September 2026 se pehle"
_ANYM = rf"(?:{_IMON}|{_M})"


def _mon(name: str) -> int:
    return _IMONTHS[name] if name in _IMONTHS else _MONTHS.index(name.lower()[:3]) + 1


# weekday names: Hindi in script and roman, Malayalam in script and roman
_IWEEKDAYS = {
    w: i
    for i, forms in enumerate(
        (
            "सोमवार somvar somvaar thinkalazhcha തിങ്കളാഴ്ച",
            "मंगलवार mangalvar mangalwar chovvazhcha ചൊവ്വാഴ്ച",
            "बुधवार budhvar budhwar budhanazhcha ബുധനാഴ്ച",
            "गुरुवार बृहस्पतिवार guruvar guruwar brihaspativar vyazhazhcha വ്യാഴാഴ്ച",
            "शुक्रवार shukravar shukrvar velliyazhcha വെള്ളിയാഴ്ച",
            "शनिवार shanivar shanivaar shaniyazhcha ശനിയാഴ്ച",
            "रविवार इतवार ravivar itvar njayarazhcha ഞായറാഴ്ച",
        )
    )
    for w in forms.split()
}
_IWD = "|".join(sorted(_IWEEKDAYS, key=len, reverse=True))
_WEEK = "hafte|hafta|haftay|हफ्ते|हफ़्ते|हफ़्ते|हफ्ता|हफ़्ता|सप्ताह"


def _inum(s: str) -> int:
    return int(s) if s.isdigit() else _IWORDS[s.lower()]


def _kal(n: int):
    """Hindi/Urdu "kal" (n=1) and "parson" (n=2): `n` days ahead, back, or the span of both."""

    def span(m, t: date) -> tuple[date, date]:
        ahead = bool(_FUTURE.search(m.string) or _AHEAD.search(m.string))
        back = bool(_BACK.search(m.string))
        if ahead and not back:
            return (t + n * _D,) * 2
        return (t - n * _D,) * 2 if back and not ahead else (t - n * _D, t + n * _D)

    return span


def _last_month(m, t: date) -> tuple[date, date]:
    return _month(_MONTHS[(t.month - 2) % 12], str(t.year - (t.month == 1)), t)


def _ymd(y: int | None, mon: int, d: int, t: date) -> date:
    """A day with no year is the last one on or before `t` (as `_day`)."""
    r = date(y or t.year, mon, d)
    return r.replace(year=r.year - 1) if y is None and r > t else r


def _ibefore(m, t: date) -> tuple[None, date]:
    return None, _month(_MONTHS[_mon(m[2]) - 1], m[1] or m[3], t)[0] - _D


def _iafter(m, t: date) -> tuple[date, date]:
    lo = _month(_MONTHS[_mon(m[2]) - 1], m[1] or m[3], t)[1] + _D
    if lo > t:
        raise ValueError(lo)
    return lo, t


def _iday(m, t: date) -> tuple[date, date]:
    d = _ymd(int(m[3]) if m[3] else None, _mon(m[2]), int(m[1]), t)
    return d, d


def _imday(m, t: date) -> tuple[date, date]:
    d = _ymd(int(m[3]) if m[3] else None, _mon(m[1]), int(m[2]), t)
    return d, d


def _iweekday(m, t: date) -> tuple[date, date]:
    """As `_weekday`: the most recent such day; "pichhle somvar" on a Monday is a week ago."""
    back = (t.weekday() - _IWEEKDAYS[m[2]]) % 7 or 7 * bool(m[1])
    return (t - back * _D,) * 2


_PREV = r"(?:pichh?l[ea]|पिछले|पिछला|kazhinja|കഴിഞ്ഞ)"
_AGO = []  # "3 din pehle", "2 haftay pehle", "oru maasam munpu"; "pichhle 3 din", "കഴിഞ്ഞ 3 ദിവസം"
for _u, _hi, _ml in (
    ("day", "din|दिन", "divasam|dhivasam|ദിവസം"),
    ("week", _WEEK, "aazhcha|azhcha|ആഴ്ച"),
    ("month", "mahine|mahina|महीने|महीना", "maasam|masam|മാസം"),
):
    _AGO += [
        (
            rf"{_B}{_INUM}\s+(?:{_hi})\s+(?:pehle|pahle|pehele|पहले){_E}",
            lambda m, t, u=_u: _around(_inum(m[1]), u, t),
        ),
        (
            rf"{_B}{_INUM}\s+(?:{_ml})\s+(?:munpu|munpe|mumbu|mumpu|munp|മുമ്പ്|മുൻപ്){_E}",
            lambda m, t, u=_u: _around(_inum(m[1]), u, t),
        ),
        (
            rf"{_B}{_PREV}\s+{_INUM}\s+(?:{_hi}|{_ml}){_E}",
            lambda m, t, u=_u: _last(_inum(m[1]), u, t),
        ),
    ]

# before or after a month, its year either side; ahead of the English month rules, which
# would read "September 2026 se pehle" as the month
_IBA = [
    # "सितंबर 2026 से पहले", "2026 ഒക്ടോബറിന് മുമ്പ്": before or after a month, year either side
    (
        rf"{_B}(?:(\d{{4}})\s+)?({_ANYM})(?:\s+(\d{{4}}))?\s*(?:से\s+|se\s+|ke\s+)?"
        rf"(?:pehle|pahle|पहले|munpu|mumbu|mumpu|munp|മുമ്പ്|മുൻപ്){_E}",
        _ibefore,
    ),
    (
        rf"{_B}(?:(\d{{4}})\s+)?({_ANYM})(?:\s+(\d{{4}}))?\s*(?:के\s+|ke\s+)?"
        rf"(?:baad|बाद|shesham|ശേഷം){_E}",
        _iafter,
    ),
]

_INDIC = [
    *_AGO,
    (rf"{_B}(\d{{1,2}})\s+({_ANYM})(?:\s+(\d{{4}}))?{_E}", _iday),
    # "मई 29", "ജൂൺ 22": month first, as the as-of questions write it
    (rf"{_B}({_ANYM})\s+(\d{{1,2}})(?:\s+(\d{{4}}))?{_E}", _imday),
    (rf"{_B}({_PREV}\s+)?({_IWD}){_E}", _iweekday),
    (rf"{_B}(\d{{4}})\s+({_IMON}){_E}", lambda m, t: _month(_MONTHS[_mon(m[2]) - 1], m[1], t)),
    (rf"{_B}(?:parson|parso|परसों|परसो|پرسوں){_E}", _kal(2)),
    (rf"{_B}(?:mininjaannu|mininjannu|മിനിഞ്ഞാന്ന്){_E}", lambda m, t: (t - 2 * _D,) * 2),
    (rf"{_B}(?:innale|ഇന്നലെ|ഇന്നലത്തെ){_E}", lambda m, t: (t - _D,) * 2),
    (
        # "guzishta kal", "जंदा कल" and the like are the language packs' own words
        rf"{_B}(?<!گزشتہ )(?<!گذشتہ )(?<!آنے والا )(?<!آئندہ )(?<!guzishta )(?<!aainda )"
        rf"(?<!जंदा )(?<!औंदे )"
        rf"(?:kal|कल|کل){_E}",
        _kal(1),
    ),
    (rf"{_B}(?:aaj|आज|innu|ഇന്ന്|ഇന്നത്തെ){_E}", lambda m, t: (t, t)),
    (
        rf"{_B}(?:pichh?l[ea]|पिछले|पिछला)\s+(?:{_WEEK}){_E}",
        lambda m, t: (_monday(t) - 7 * _D, _monday(t) - _D),
    ),
    (rf"{_B}(?:pichh?l[ea]|पिछले|पिछला)\s+(?:mahine|mahina|महीने|महीना){_E}", _last_month),
    (rf"{_B}(?:is|इस)\s+(?:{_WEEK}){_E}", lambda m, t: (_monday(t), t)),
    (rf"{_B}(?:is|इस)\s+(?:mahine|महीने){_E}", lambda m, t: (t.replace(day=1), t)),
    (
        rf"{_B}(?:kazhinja|കഴിഞ്ഞ)\s+(?:aazhcha|azhcha|aazhchayil|ആഴ്ച(?:യിൽ)?){_E}",
        lambda m, t: (_monday(t) - 7 * _D, _monday(t) - _D),
    ),
    (rf"{_B}(?:kazhinja|കഴിഞ്ഞ)\s+(?:maasam|masam|maasathil|മാസം|മാസത്തിൽ){_E}", _last_month),
    (rf"{_B}(?:ee|ഈ)\s+(?:aazhcha|azhcha|ആഴ്ച(?:യിൽ)?){_E}", lambda m, t: (_monday(t), t)),
    (rf"{_B}(?:ee|ഈ)\s+(?:maasam|masam|മാസം|മാസത്തിൽ){_E}", lambda m, t: (t.replace(day=1), t)),
    (
        rf"{_B}({_IMON})(?:\s+(\d{{4}}))?{_E}",
        lambda m, t: _month(_MONTHS[_IMONTHS[m[1]] - 1], m[2], t),
    ),
]

# ---- Chinese: no spaces and no word boundaries, so plain substrings ---------------------------
_ZN = r"[0-9〇零一二两三四五六七八九十]+"  # a number: 3, 三, 十二, 二十三, 两
_ZC = rf"(?:{_ZN}|几|幾)"  # a count, which may be vague: 几天前
_ZY = r"(\d{4}|[〇零一二三四五六七八九]{4})"  # a year: 2026, 二〇二六
_ZWK = "周|週|星期|礼拜|禮拜"
_ZWD = {c: i for i, c in enumerate("一二三四五六日")} | {"天": 6}
_ZDIGIT = {c: i for i, c in enumerate("〇一二三四五六七八九")} | {"零": 0, "两": 2}


def _zn(s: str) -> int:
    """Arabic digits or a Chinese numeral: 12, 十二, 二十三, positional 二〇二六, 两, 几 (3)."""
    if s in "几幾":
        return 3
    if "十" in s:
        a, _, b = s.partition("十")
        return (_zn(a) if a else 1) * 10 + (_zn(b) if b else 0)
    return int("".join(str(int(c) if c.isdigit() else _ZDIGIT[c]) for c in s))


def _zunit(u: str) -> str:
    return "month" if "月" in u else "day" if u in ("天", "日") else "week"


def _zweekday(m, t: date) -> tuple[date, date]:
    """ "周一" is the most recent Monday; "上周一", "这周一" and "下周一" are that day of the
    week before, this and next one."""
    idx, base = _ZWD[m[2]], _monday(t)
    d = {"上": base - 7 * _D, "下": base + 7 * _D, "这": base, "這": base, "本": base}.get(
        m[1], t - (t.weekday() - idx) % 7 * _D
    )
    d = d + idx * _D if m[1] else d
    return d, d


def _zdate(m, t: date) -> tuple[date | None, date]:
    """2026年3月5日, 3月5号, 三月, 2026年9月, each with an optional 之前/之后/以来."""
    y = _zn(m[1]) if m[1] else None
    mon = _zn(m[2])
    if not 1 <= mon <= 12:
        raise ValueError(mon)
    if m[3]:
        lo = hi = _ymd(y, mon, _zn(m[3]), t)
    else:
        lo, hi = _month(_MONTHS[mon - 1], str(y) if y else None, t)
    if m[4] in ("之前", "以前"):
        return None, lo - _D
    if m[4] in ("之后", "以后", "之後", "以後"):
        if hi + _D > t:
            raise ValueError(hi)
        return hi + _D, t
    return (lo, t) if m[4] else (lo, hi)


def _zfixed(words: str, n: int):
    return (rf"(?:{words})", lambda m, t: (t + n * _D,) * 2)


_ZH = [
    _zfixed("大前天", -3),
    _zfixed("前天", -2),
    _zfixed("昨天|昨日|昨晚|昨夜", -1),
    _zfixed("今天|今日|今晚|今早|今晨|今夜", 0),
    _zfixed("明天|明日|明晚|明早", 1),
    _zfixed("大后天|大後天", 3),
    _zfixed("后天|後天", 2),
    (
        rf"({_ZC})\s*(天|日|(?:个|個)?(?:{_ZWK})|(?:个|個)月)\s*(?:以|之)?前",
        lambda m, t: _around(_zn(m[1]), _zunit(m[2]), t),
    ),
    (
        rf"(?:过去|過去|最近|近|这|這)\s*({_ZC})\s*(?:个|個)?(天|日|{_ZWK}|月)",
        lambda m, t: _last(_zn(m[1]), _zunit(m[2]), t),
    ),
    (r"上(?:个|個)?周末", lambda m, t: _last_weekend(t)),
    (r"(?:(?:这|這|本)(?:个|個)?)?周末", lambda m, t: _weekend(t)),
    (rf"(?<!每)(?:(上|这|這|本|下)(?:个|個)?)?(?:{_ZWK})([一二三四五六日天])", _zweekday),
    (rf"上(?:个|個)?(?:{_ZWK})", lambda m, t: (_monday(t) - 7 * _D, _monday(t) - _D)),
    (rf"(?:这|這|本)(?:个|個)?(?:{_ZWK})", lambda m, t: (_monday(t), t)),
    (r"上(?:个|個)?月", _last_month),
    (r"(?:这|這|本|当)(?:个|個)?月", lambda m, t: (t.replace(day=1), t)),
    (
        rf"(?:{_ZY}\s*年\s*)?({_ZN})\s*月(?:份)?(?:\s*({_ZN})\s*[日号號])?\s*"
        r"(之前|以前|之后|以后|之後|以後|以来|以來|开始|開始)?",
        _zdate,
    ),
]

_D = timedelta(days=1)
_TO = r"\s*(?:and|to|till|until|through|-|–)\s*"
_RULES = [  # first match wins. "last week" is the Monday-to-Sunday week before this one
    (rf"\b(?:between|from)\s+(\d{{1,2}})(?:st|nd|rd|th)?{_TO}({_DATE})", _day_span),
    (rf"\b(?:between|from)\s+({_DATE}){_TO}({_DATE})", _date_span),
    (
        rf"\b(?:between|from)\s+({_M})(?:\s+(\d{{4}}))?{_TO}({_M})(?:\s+(\d{{4}}))?(?![\w-])",
        _month_span,
    ),
    (rf"\bsince\s+({_DATE})", lambda m, t: (_day(m[1], t), t)),
    (rf"\bsince\s+(?:in\s+)?({_M})(?:\s+(\d{{4}}))?(?![\w-])", _since_month),
    (rf"\bafter\s+({_DATE})", _after_day),
    (rf"\bbefore\s+({_DATE})", lambda m, t: (None, _day(m[1], t) - _D)),
    # before or after a month, its year optional as "in July"'s
    (rf"\bbefore\s+(?:in\s+)?({_M})(?:\s+(\d{{4}}))?(?![\w-])", _before),
    (rf"\bafter\s+(?:in\s+)?({_M})(?:\s+(\d{{4}}))?(?![\w-])", _after),
    (r"\b(?:the\s+)?day\s+before\s+yesterday\b", lambda m, t: (t - 2 * _D, t - 2 * _D)),
    (r"\b(?:yesterday|last\s+night)\b", lambda m, t: (t - _D, t - _D)),
    (r"\btomorrow\b", lambda m, t: (t + _D, t + _D)),  # "what is due tomorrow?"
    (r"\b(?:today|tonight|this\s+morning|this\s+afternoon|this\s+evening)\b", lambda m, t: (t, t)),
    (rf"\b{_NUM}\s+(day|week|month)s?\s+ago\b", _ago),
    (
        rf"\b(?:last|past|previous)\s+{_NUM}\s*(?:to|-|–|or)\s*{_NUM}\s+(day|week|month)s?\b",
        lambda m, t: _last(max(_n(m[1]), _n(m[2])), m[3], t),
    ),  # the wider
    (
        rf"\b(?:last|past|previous)\s+{_NUM}\s+(day|week|month)s?\b",
        lambda m, t: _last(_n(m[1]), m[2], t),
    ),
    (r"\bpast\s+(week|month)\b", lambda m, t: _last(1, m[1], t)),
    (r"\blast\s+weekend\b", lambda m, t: _last_weekend(t)),
    (r"\b(?:this|over\s+the)\s+weekend\b", lambda m, t: _weekend(t)),
    (rf"\b(on|last|this|past)\s+({'|'.join(_WEEKDAYS)})\b", _weekday),
    (r"\bthis\s+week\b", lambda m, t: (_monday(t), t)),
    (r"\blast\s+week\b", lambda m, t: (_monday(t) - 7 * _D, _monday(t) - _D)),
    (r"\bthis\s+month\b", lambda m, t: (t.replace(day=1), t)),
    (r"\blast\s+month\b", _last_month),
    *_IBA,
    # a bare month is past-biased ("in May" asked in February: last May) and counts only after
    # one of these words, with a year, or before Hindi "mein": "what may break" is no month
    (rf"\b(?:in|during|from|of)\s+({_M})(?:\s+(\d{{4}}))?(?![\w-])(?!\s*\d)", _in_month),
    (rf"\b({_M})\s+(\d{{4}})(?![\w-])", _in_month),
    (rf"\b({_M})(?:\s+(\d{{4}}))?\s+(?:mein|me|में)(?![\wऀ-ॿ])", lambda m, t: _month(m[1], m[2], t)),
    (
        rf"\b(?:the\s+)?week\s+of\s+({_DATE})",  # Monday to Sunday of that day's week
        lambda m, t: (_monday(_day(m[1], t)), _monday(_day(m[1], t)) + 6 * _D),
    ),
    (rf"\b(?:on\s+)?({_DATE})", _on_day),
    *_INDIC,
    *_ZH,
]
_RULES = [(re.compile(p, re.IGNORECASE), f) for p, f in _RULES]


# ---- Bengali, Urdu, Marathi, Telugu, Tamil, Nepali: read from their language packs --------------
# The words are `dates.*` of assets/lang/<code>.json, merged over the packs, and the rules are
# built on the first text that holds one of them. They come after every rule above, so a text
# those rules read is read as before. The boundaries are `_B` and `_E` over these scripts' blocks
# too. shortcut: a count is digits (native ones too), not a number word; a month name takes a case
# suffix only as `dates.months_more` lists it (Tamil "ஜனவரியில்", Bengali "জানুয়ারিতে") and a month
# with no year or day is not read, except after `dates.last_year`: add a suffix when asked.
# Bengali to Kannada, Sinhala, Arabic, and Meitei Mayek
_PIN = _IN + r"\u0980-\u0cff\u0d80-\u0dff\u0600-\u06ff\uaae0-\uaaf6\uabc0-\uabed"
_PB, _PE = rf"(?<![{_PIN}])", rf"(?![{_PIN}])"
_LB, _LE = r"(?<!\w)", r"(?!\w)"  # the same for a word in Latin letters
_PACK_SKIP = frozenset({"मे"})  # Marathi May; Hindi "में" is often typed this way: never a month


def _alt(words) -> str:
    """The words as one alternation, longest first, a space matching any run of spaces."""
    ordered = sorted(set(words), key=len, reverse=True)
    return "|".join(r"\s+".join(map(re.escape, w.split())) for w in ordered)


_UNITS = frozenset({"day", "days", "week", "weeks", "month", "months"})


def _needles(words) -> set[str]:
    """The longest word of each phrase, lower-cased: a text with none of them as a word holds no
    phrase. A token set is the gate because a regex of 250 words costs 20 times as much. An
    English unit ("3 days purvi", typed as Marathi students do) is never the word: every
    English text has one."""
    out = set()
    for w in words:
        parts = w.replace("{n}", "").split()
        out.add(max([p for p in parts if p.lower() not in _UNITS] or parts, key=len).lower())
    return out


def _holds(needles: frozenset, text: str) -> bool:
    return not needles.isdisjoint(WORD_RE.findall(text.lower()))


def _day_of(m, month: dict, t: date) -> date:
    """ "15 জানুয়ারি 2026": the day, its year optional as `_ymd`'s."""
    return _ymd(int(m[3]) if m[3] else None, month[m[2].casefold()] + 1, int(m[1]), t)


class PackWords:
    """Where one rule set reads its words: the script packs together (`code` ""), or the one gated
    pack `code` (Swahili, Indonesian, Vietnamese; Urdu, Persian; Bhojpuri, Maithili, Konkani;
    Manipuri in Bengali script), whose rules read a text only when `langpack.engaged` says it is in
    that language. `before` and `after` bound a word."""

    def __init__(self, code: str = "") -> None:
        self.code = code
        self.before, self.after = (_LB, _LE) if code in langpack.latin_codes() else (_PB, _PE)

    def words(self, key: str) -> frozenset:
        """The `dates.<key>` words."""
        if self.code:
            return langpack.latin_words([self.code], "dates", key)
        return langpack.merged("dates", key) - _PACK_SKIP

    @property
    def guard(self) -> str:
        """A lookbehind for the words (`dates.not_after`) that make a day word part of another
        phrase: Swahili "mwaka jana" is last year, not yesterday, Indonesian "tahun kemarin" the
        same."""
        return "".join(rf"(?<!{re.escape(w)}\s)" for w in sorted(self.words("not_after")))

    def lists(self, key: str) -> list[tuple[str, ...]]:
        """The `dates.<key>` list of each pack of this set (`weekdays`, `months`). The script packs
        together hold, of the Manipuri pack, its Meitei Mayek words only; the places stay."""
        got = langpack.per_pack("dates", key, latin=self.code in langpack.latin_codes())
        gated, beng = langpack.gated_script_codes(), langpack.beng_codes()
        out = []
        for c, ws in got.items():
            if c == self.code or not self.code and c not in gated:
                out.append(ws)
            elif not self.code and c in beng:
                out.append(tuple(langpack.ungated(c, w) for w in ws))
        return out

    def indexed(self, key: str) -> dict[str, int]:
        """{name: its place in the `dates.<key>` list (Monday, January: 0)}; a name of a gated
        pack in its own script also as typed (`langpack.typed`)."""
        typed = langpack.typed if self.code in langpack.gated_script_codes() else lambda w: (w,)
        out = {
            v.casefold(): i
            for ws in self.lists(key)
            for i, w in enumerate(ws)
            if w
            for v in typed(w)
        }
        if key in ("weekdays", "months"):  # more spellings: one space-joined group a day or month
            out |= {
                v.casefold(): i
                for ws in self.lists(f"{key}_more")
                for i, group in enumerate(ws)
                for w in group.split()
                for v in typed(w)
            }
        return out

    def cue(self, key: str) -> re.Pattern | None:
        """A pattern for the `dates.<key>` words (a verb that says the tense), None if none."""
        ws = self.words(key)
        return (
            re.compile(rf"{self.before}(?:{_alt(ws)}){self.after}", re.IGNORECASE) if ws else None
        )


def _count_rules(src: PackWords, add) -> None:
    """ "{n} din age": the count first, in every template."""
    for key, unit in (("n_days_ago", "day"), ("n_weeks_ago", "week"), ("n_months_ago", "month")):
        if ws := src.words(key):
            tails = {w.removeprefix("{n}").strip() for w in ws}
            add(
                rf"{src.before}(\d{{1,3}})\s+(?:{_alt(tails)}){src.after}",
                lambda m, t, u=unit: _around(int(m[1]), u, t),
                tails,
            )


def _either(ahead: re.Pattern, back: re.Pattern, text: str, t: date) -> tuple[date, date]:
    """A day word that means yesterday and tomorrow (Bhojpuri "काल्ह", `dates.either`): tomorrow
    when the text has a future verb (`dates.ahead`) and no past one (`dates.back`), yesterday for
    the reverse, else both and the day between, as a window."""
    future, past = bool(ahead.search(text)), bool(back.search(text))
    if future != past:
        return (t + _D,) * 2 if future else (t - _D,) * 2
    return t - _D, t + _D


def _day_rules(src: PackWords, add) -> None:
    """One day, then a week or a month: a day word that stands after a `not_after` word is no
    day."""
    for key, f in (
        ("day_before_yesterday", lambda m, t: (t - 2 * _D,) * 2),
        ("day_after_tomorrow", lambda m, t: (t + 2 * _D,) * 2),
        ("yesterday", lambda m, t: (t - _D,) * 2),
        ("tomorrow", lambda m, t: (t + _D,) * 2),
        ("today", lambda m, t: (t, t)),
    ):
        if ws := src.words(key):
            add(rf"{src.before}{src.guard}(?:{_alt(ws)}){src.after}", f, ws)
    if (ws := src.words("either")) and (ahead := src.cue("ahead")) and (back := src.cue("back")):
        add(
            rf"{src.before}(?:{_alt(ws)}){src.after}",
            lambda m, t: _either(ahead, back, m.string, t),
            ws,
        )
    for key, f in (
        ("last_week", lambda m, t: (_monday(t) - 7 * _D, _monday(t) - _D)),
        ("this_week", lambda m, t: (_monday(t), t)),
        ("last_month", _last_month),
        ("this_month", lambda m, t: (t.replace(day=1), t)),
    ):
        if ws := src.words(key):
            add(rf"{src.before}(?:{_alt(ws)}){src.after}", f, ws)


def _month_rules(src: PackWords, add) -> None:
    month = {w: i for w, i in src.indexed("months").items() if w not in _PACK_SKIP}
    if (
        not month
    ):  # a year may take a case suffix (Telugu "2025లో"); a month with no year is not read
        return
    names, (before, after) = _alt(month), (src.before, src.after)
    year = rf"(?:(?:{_alt(ys)})\s+)?" if (ys := src.words("year")) else ""  # Vietnamese "năm"
    add(
        rf"{before}(\d{{1,2}})\s+({names})(?:\s+{year}(\d{{4}})(?!\d)|{after})",
        lambda m, t: (_day_of(m, month, t),) * 2,
        month,
    )
    add(
        rf"{before}(?:(\d{{4}})\s+({names}){after}|({names})\s+{year}(\d{{4}})(?!\d))",
        lambda m, t: _month(_MONTHS[month[(m[2] or m[3]).casefold()]], m[1] or m[4], t),
        month,
    )
    if ly := src.words("last_year"):  # "last year March": that month of last year
        add(
            rf"{before}(?:{_alt(ly)})\s+({names}){after}",
            _last_year_month(month),
            ly,
        )


def _last_year_month(month: dict):
    def read(m, t: date) -> tuple[date, date]:
        return _month(_MONTHS[month[m[1].casefold()]], str(t.year - 1), t)

    read.early = True  # type: ignore[attr-defined]  # read before `_RULES`: see `_when`
    return read


def _weekday_rule(src: PackWords, add) -> None:
    """ "last Friday", as English: a bare weekday is no date."""
    weekday = src.indexed("weekdays")
    if weekday and (last := src.words("last")):
        add(
            rf"{src.before}(?:{_alt(last)})\s+({_alt(weekday)}){src.after}",
            lambda m, t: (t - ((t.weekday() - weekday[m[1].casefold()]) % 7 or 7) * _D,) * 2,
            weekday,
        )


# Solar Hijri (Persian) calendar: 1 Farvardin 1403 was 20 March 2024.
_SOLAR_YEAR0 = (1403, date(2024, 3, 20))
_SOLAR_LEAP = frozenset((1, 5, 9, 13, 17, 22, 26, 30))  # year % 33 of a leap year


def _solar_month(year: int, month: int) -> tuple[date, date]:
    """First and last day of Solar Hijri `month` (1-12) of `year`: 31 days a month for the first
    six, 30 for the next five, 29 (30 in a leap year) for the last. Years 1300-1499 only.
    shortcut: the 33-year leap rule, which agrees with the Iranian calendar for the years a
    student writes; use an astronomical table past 1499."""
    if not 1300 <= year <= 1499:
        raise ValueError(year)
    y0, d0 = _SOLAR_YEAR0
    span = range(y0, year) if year >= y0 else range(year, y0)
    days = 365 * len(span) + sum(1 for y in span if y % 33 in _SOLAR_LEAP)
    lengths = [31] * 6 + [30] * 5 + [30 if year % 33 in _SOLAR_LEAP else 29]
    first = d0 + (days if year >= y0 else -days) * _D + sum(lengths[: month - 1]) * _D
    return first, first + (lengths[month - 1] - 1) * _D


def _solar_rules(src: PackWords, add) -> None:
    """ "فروردین ۱۴۰۳" and "۵ فروردین ۱۴۰۳": a Solar Hijri month (`dates.solar_months`) is read
    only with its year (13xx or 14xx, Persian or ASCII digits), never as a Gregorian month."""
    month = src.indexed("solar_months")
    if not month:
        return

    def read(m, t):
        lo, hi = _solar_month(int(m[3]), month[m[2].casefold()] + 1)
        if not m[1]:
            return lo, hi
        if int(m[1]) > (hi - lo).days + 1:  # no 31st of Esfand: try the next rule
            raise ValueError(m[1])
        return (lo + (int(m[1]) - 1) * _D,) * 2

    add(rf"{src.before}(?:(\d{{1,2}})\s+)?({_alt(month)})\s+(\d{{4}})(?!\d)", read, month)


@functools.cache
def _pack(code: str = "") -> tuple[frozenset, tuple]:
    """(the gate's words: a text holding none of them as a word is read by no rule, the rules in
    order) of the script packs together (`code` ""), or of the one Latin pack `code`."""
    rules, needles = [], set()

    def add(pattern: str, f, ws) -> None:
        rules.append((pattern, f))  # compiled by `_pack_rules`, for a text that holds a needle
        needles.update(_needles(ws))

    src = PackWords(code)
    for build in (_count_rules, _day_rules, _month_rules, _weekday_rule, _solar_rules):
        build(src, add)
    return frozenset(needles), tuple(rules)


def _pack_rules(text: str, pack=None) -> tuple:
    """The rules of `pack` (`_pack`, or `reldates._pack`) that read `text`: the script packs'
    when it holds one of their words, and each Latin pack's when it is in that language
    (`langpack.engaged`: their words are English words too, so a text with fewer than two markers
    of a pack takes none of its rules)."""
    pack = pack or _pack
    words = WORD_RE.findall(text.lower())
    needles, rules = pack()
    out = rules if not needles.isdisjoint(words) else ()
    if codes := langpack.engaged(words):
        for code in sorted(codes):
            out += pack(code)[1]
    return tuple((rx(p), f) for p, f in out)  # an English text compiles none of the 200 patterns


@functools.cache
def rx(pattern: str) -> re.Pattern:
    """A pack rule's pattern, compiled on its first use."""
    return re.compile(pattern, re.IGNORECASE)


# ---- Thai, Burmese, Khmer, Arabic: a month with its year, or in last year ----------------------
# No pack: plain tables, as Chinese is. Machine draft, not native-checked: the month names are the
# standard ones (Wikipedia, CLDR) and the order of the words is the simplest, so a form a student
# writes otherwise is not read. A month with no year ("in March") is not read, as in the packs.
_NATIVE = str.maketrans("๐๑๒๓๔๕๖๗๘๙၀၁၂၃၄၅၆၇၈၉០១២៣៤៥៦៧៨៩٠١٢٣٤٥٦٧٨٩", "0123456789" * 4)
_ALEF = str.maketrans("أإآ", "ااا")  # Arabic writes the alef in three ways: one
# (months, words for last year, a word before a month, one after it, a space-separated script)
_SEA = {
    "th": (
        "มกราคม กุมภาพันธ์ มีนาคม เมษายน พฤษภาคม มิถุนายน กรกฎาคม สิงหาคม กันยายน ตุลาคม พฤศจิกายน ธันวาคม",
        "ปีที่แล้ว ปีก่อน ปีที่ผ่านมา",
        "เดือน",
        "",
        False,
    ),
    "my": (
        "ဇန်နဝါရီ ဖေဖော်ဝါရီ မတ် ဧပြီ မေ ဇွန် ဇူလိုင် ဩဂုတ် စက်တင်ဘာ အောက်တိုဘာ နိုဝင်ဘာ ဒီဇင်ဘာ",
        "ပြီးခဲ့တဲ့နှစ် ပြီးခဲ့သည့်နှစ် မနှစ်",
        "",
        "လ",
        False,
    ),
    "km": (
        "មករា កុម្ភៈ មីនា មេសា ឧសភា មិថុនា កក្កដា សីហា កញ្ញា តុលា វិច្ឆិកា ធ្នូ",
        "ឆ្នាំមុន",
        "ខែ",
        "",
        False,
    ),
    "ar": (
        "يناير|كانون_الثاني فبراير|شباط مارس|آذار أبريل|نيسان مايو|أيار يونيو|حزيران "
        "يوليو|تموز أغسطس|آب سبتمبر|أيلول أكتوبر|تشرين_الأول نوفمبر|تشرين_الثاني "
        "ديسمبر|كانون_الأول",
        "العام_الماضي السنة_الماضية العام_الفائت",
        "",
        "",
        True,
    ),
}
_SEA_SCRIPT = {
    "th": "\u0e00-\u0e7f",
    "my": "\u1000-\u109f",
    "km": "\u1780-\u17ff",
    "ar": "\u0600-\u06ff",
}
_SEA_GATE = re.compile(f"[{''.join(_SEA_SCRIPT.values())}]")
_YEAR4 = r"(?P<y>[0-9๐-๙၀-၉០-៩٠-٩]{4})(?!\d)"


@functools.cache
def _sea(code: str) -> tuple:
    """The rules of one of `_SEA`: month and year either way round, and last year's month."""
    months, last, pre, post, spaced = _SEA[code]
    names, index = [], {}
    for i, group in enumerate(months.split()):
        for w in group.replace("_", " ").split("|"):
            index[w.translate(_ALEF)] = i
            names.append(
                "[اأإآ]".join(map(re.escape, w.translate(_ALEF).split("ا"))).replace("\\ ", r"\s+")
            )
    block = _SEA_SCRIPT[code]
    b, e = (rf"(?<![{block}])", rf"(?![{block}])") if spaced else ("", "")
    month = rf"(?:{pre})?\s*(?P<mon>{'|'.join(sorted(names, key=len, reverse=True))}){e}(?:{post})?"
    ly = "|".join(w.replace("_", r"\s+") for w in last.split())

    def read(m, t: date) -> tuple[date, date]:
        name = re.sub(r"\s+", " ", m["mon"]).translate(_ALEF)
        year = m.groupdict().get("y")
        if year:  # Thai years are often Buddhist
            n = int(year.translate(_NATIVE))
            year = str(n - 543 if code == "th" and n > 2400 else n)
        return _month(_MONTHS[index[name]], year or str(t.year - 1), t)

    return tuple(
        (re.compile(rx), read)
        for rx in (
            rf"{b}{month}\s*{_YEAR4}",
            rf"{_YEAR4}\s*{month}",
            rf"(?:{ly})\s*{month}",
            rf"{b}{month}\s*(?:{ly})",
        )
    )


def _sea_rules(text: str) -> tuple:
    """The rules of each of `_SEA` whose script `text` holds."""
    return tuple(
        r
        for code, block in _SEA_SCRIPT.items()
        if re.search(f"[{block}]", text)
        for r in _sea(code)
    )


def _when(
    text: str, today: date, first: date | None = None
) -> tuple[date, date, tuple[int, int]] | None:
    """As `when`, with the matched span."""
    pack_rules = (
        *_pack_rules(text or ""),
        *(_sea_rules(text or "") if _SEA_GATE.search(text or "") else ()),
    )
    # a rule marked `early` (a month of last year) goes first: `_INDIC` would read the bare month
    early = [r for r in pack_rules if getattr(r[1], "early", False)]
    for rx, f in [*early, *_RULES, *pack_rules] if pack_rules else _RULES:
        if m := rx.search(text or ""):
            try:
                lo, hi = f(m, today)
            except ValueError, StopIteration:  # 31 Feb and the like: try the next rule
                continue
            if lo is None:  # "before MONTH": from the vault's first day, when the caller knows it
                if first is None:
                    # no start to give: no range, not the month itself (a month with a year
                    # matches a later rule); "before in July" still reads as "in July"
                    if re.match(r"before\s+in\b", m[0], re.IGNORECASE):
                        continue
                    return None
                lo = min(first, hi)  # nothing that early: one day, which holds no page
            return lo, hi, m.span()
    return None


def when(text: str, today: date, first: date | None = None) -> tuple[date, date] | None:
    """(first day, last day) named in `text` (today, yesterday, 3 days ago, last week, this
    month, on 12 Nov, in October, since 2026-11-01, after July 2026, ...), or None. `first`:
    the vault's first day, where "before July 2026" starts; without it that phrase
    is read as the rules after it read it."""
    got = _when(text, today, first)
    return got[:2] if got else None


# ---- pinning relative dates in a statement --------------------------------------------------


def _this(m, t: date) -> tuple[date, date]:
    """ "this Friday": that day of the current Monday-to-Sunday week, ahead or behind."""
    d = _monday(t) + _WEEKDAYS.index(m[1].lower()) * _D
    return d, d


def _next(m, t: date) -> tuple[date, date]:
    """ "next Wednesday": that day of next Monday-to-Sunday week, as "this" is of this week."""
    d = _monday(t) + (7 + _WEEKDAYS.index(m[1].lower())) * _D
    return d, d


_DAYS = "|".join(_WEEKDAYS)
# a count that names no one day: "a few days ago", "3 or 4 days ago", "in a day or two"
_VAGUE = re.compile(r"couple|few", re.IGNORECASE)
_RANGE_BEFORE = re.compile(r"(?:\bor|\bto|[-–])\s*$", re.IGNORECASE)
_RANGE_AFTER = re.compile(r"\s+or\b", re.IGNORECASE)
# Only phrases that name one day or one clear range, in statements (`when`'s rules are for
# questions: "since", "past 3 days", "in October" or a bare month are not pinned). Order: the
# longer phrase first, so "the day before yesterday" is not read as "yesterday". The flag: a
# counted phrase, checked for vagueness.
_PIN_RULES = [
    (re.compile(p, re.IGNORECASE), f, counted)
    for p, f, counted in [
        (r"\b(?:the\s+)?day\s+before\s+yesterday\b", lambda m, t: (t - 2 * _D,) * 2, False),
        (r"\byesterday\b", lambda m, t: (t - _D,) * 2, False),
        (r"\btomorrow\b", lambda m, t: (t + _D,) * 2, False),
        (r"\b(?:today|tonight)\b", lambda m, t: (t,) * 2, False),
        (
            rf"\b{_NUM}\s+(day|week)s?\s+ago\b",
            lambda m, t: (t - _n(m[1]) * _UNIT[m[2].lower()] * _D,) * 2,
            True,
        ),
        (rf"\bin\s+{_NUM}\s+days?\b", lambda m, t: (t + _n(m[1]) * _D,) * 2, True),
        (r"\blast\s+week\b", lambda m, t: (_monday(t) - 7 * _D, _monday(t) - _D), False),
        (r"\bthis\s+weekend\b", lambda m, t: (_monday(t) + 5 * _D, _monday(t) + 6 * _D), False),
        # as `when`: the most recent one. "on Friday" and a bare "Friday" have no tense ("exam on
        # Friday", said on a Wednesday), so they are never pinned
        (rf"\b(last)\s+({_DAYS})\b", _weekday, False),
        (rf"\bthis\s+({_DAYS})\b", _this, False),
        (rf"\bnext\s+({_DAYS})\b", _next, False),
    ]
]
_CODE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.DOTALL)  # fences (even unclosed), inline code
# already dated: "(2026-11-23)" after it (a second save), or an absolute date ("on Monday, 30
# Nov"); a possessive ("yesterday's") is stepped over first
_DATED = re.compile(rf"(?:['’]s)?(?:\s*\(\d{{4}}-\d\d-\d\d|,?\s+(?:the\s+)?{_DATE})", re.IGNORECASE)
_POSSESSIVE = re.compile(r"['’]s\b")
_PINNED = re.compile(r" \(\d{4}-\d\d-\d\d(?: to \d{4}-\d\d-\d\d)?\)")


def unpin(text: str) -> str:
    """`text` without the days `pin` added: the words the person typed."""
    return _PINNED.sub("", text)


def pin(text: str, today: date) -> str:
    """`text` with the ISO day after each relative date phrase, the person's words kept:
    "met the recruiter yesterday (2026-11-23)", "away last week (2026-11-16 to 2026-11-22)".
    Not in inline or fenced code, and not where a date already follows, so pinning twice
    changes nothing."""
    if not text:
        return text
    taken = [m.span() for m in _CODE.finditer(text)]
    adds: list[tuple[int, str]] = []
    for rx, f, counted in _PIN_RULES:
        for m in rx.finditer(text):
            s, e = m.span()
            if any(s < b and a < e for a, b in taken) or _DATED.match(text, e):
                continue
            if counted and (
                _VAGUE.search(m[0])
                or _RANGE_BEFORE.search(text[:s][-4:])
                or _RANGE_AFTER.match(text, e)
            ):
                continue
            lo, hi = f(m, today)
            taken.append((s, e))
            if p := _POSSESSIVE.match(text, e):
                e = p.end()
            adds.append(
                (
                    e,
                    f" ({lo.isoformat()})"
                    if lo == hi
                    else f" ({lo.isoformat()} to {hi.isoformat()})",
                )
            )
    for e, add in sorted(adds, reverse=True):
        text = text[:e] + add + text[e:]
    return text
