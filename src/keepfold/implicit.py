"""Implicit supersede. Two live lines of one claim page that say the same thing about the
same subject with a different number, amount, time, date or count, the later one with no update
word ("now", "moved") in it, are one attribute that changed. Read time only: the older line stays
in its file and in the log; `prime.held` keeps it out of what is served, and `prime.served_claims`
gives the newer line a label the server makes from the two values ("was 06:00, now 23:00? (ask)").
Nothing is stored; a pure fold of the claim rows and the days their lines were written.

How a pair is matched: `values` reads each line's values (date, time or range, amount, plain
number) and leaves the rest as the subject; the subject is the line's words less function words,
update words and times of day, compared by sound (`translit`, so "gym" meets "जिम" and "yoga" meets
"യോഗ"). Equal subject and the same kinds of value with one differing: the same attribute. A subject
that has a word the other lacks on both sides ("rent for the flat" / "rent for the hall") is two
attributes, and so is a line with no subject.
shortcut: claim lines only (me/*), one page at a time; a note page's lines are not read. Subject
words that differ in a way sound cannot join ("rent" / "kiraya") stay two attributes (safe side).
"""

from __future__ import annotations

import functools
import json
import re
import unicodedata
from fractions import Fraction
from pathlib import Path

from keepfold import claims, langpack, review, translit
from keepfold.textnorm import HAN_RE

ASK = " (ask)"
_SYM = {"INR": "₹", "USD": "$", "GBP": "£", "EUR": "€", "CNY": "¥"}
_MON = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

# ---- the words that are not the subject ---------------------------------------------------------
# Latin spellings (Hindi and Malayalam romanised too); a word in Devanagari or Malayalam script is
# stopped when its skeleton is one of these words' skeletons. Update words are here: the match
# never needs them. Times of day belong to the value, not the subject.
# The update words (a line that says its value changed), kept apart so cascade's chat-page change
# detector reads the same words: Latin spellings (en, Hindi and Malayalam romanised), the words
# in script, the postponement verbs, and Han strings (found by substring).
UPDATE_WORDS = frozenset(
    "now currently moved changed switched shifted instead anymore ab abhi ajkal aajkal ippo ippol "
    "ini".split()
)
UPDATE_POSTPONE = frozenset("postponed postpone rescheduled delayed preponed".split())
UPDATE_SCRIPT = frozenset("अब अभी आजकल स्थगित ഇപ്പോൾ ഇനി മാറ്റിവെച്ചു മാറ്റി".split())
UPDATE_HAN = tuple("现在 目前 如今 改成 改为 改到 换成 变成 推迟 延期 提前".split())
_STOP = UPDATE_WORDS | frozenset(
    """
a an the i me my mine myself we our us you your he she it its they their this that these those
is are was were be been being am has have had do does did will would can could should shall may
to of in on at by for from with and or but so as if than then too also just only even very
about around approximately roughly nearly almost per each every each all any some more most
after before between till until upto since while during within over under up down off out
current nowadays today lately recently
again still these days usually generally normally mostly typically always often
sometimes new old latest earlier later once twice time timing schedule schedules routine
get gets got go goes going went come comes came make makes made keep keeps kept
hai hain hoon hu hun ho tha thi the hota hoti hote raha rahi rahe ka ki ke
ko se me mein par pe main mai mera meri mere hum humara tum aap ye woh wo aur ya bhi hi toh
nahi nahin na kuch jab tab jaata jaati jaate jata jati jate karta karti
karte karna kar liye lie baad pehle pahle tak shuru waqt samay roz rozana hamesha aksar
aanu aan njan njaan ente enikku aayi aayirunnu und undu ulla ullathu
cheyyum cheyyunnu cheyyunnathu cheyyarund shesham sheshum mumpu mumbu vare varey muthal
aayittu pinne pinneed ellaa ellam ennum
where what which who whom whose when why how kahan kaha kya kaun kaise kab kyun kitna kitne kitni
evide evideya enthu aaru engane eppol entha ethra
""".split()
)


CHANGE_CUES = Path(__file__).parent / "assets" / "change_cues.json"


@functools.cache
def change_cues() -> tuple[frozenset, frozenset]:
    """(roman words, script words) of the Hindi and Malayalam "no longer, stopped, changed" cues
    in `assets/change_cues.json` (a machine draft, its review notes in the file)."""
    data = json.loads(CHANGE_CUES.read_text("utf-8"))
    langs = [v for k, v in data.items() if not k.startswith("@")]
    return (
        frozenset(w.lower() for v in langs for w in v["roman"]),
        frozenset(w for v in langs for w in v["script"]),
    )


@functools.cache
def _update_skels() -> frozenset:
    return frozenset(translit.skeleton(w) for w in (*UPDATE_SCRIPT, *change_cues()[1]))


def is_update(text: str) -> bool:
    """The line says something changed: an update word (a Latin one by spelling, so "Nova" is no
    "now"; one in script by its skeleton) or a Han update string."""
    if any(h in text for h in UPDATE_HAN):
        return True
    roman = change_cues()[0]
    for w in _UPDATE_WORD.findall(text.lower()):
        if (
            (w in UPDATE_WORDS or w in UPDATE_POSTPONE or w in roman)
            if w.isascii()
            else (translit.skeleton(w) in _update_skels())
        ):
            return True
    return False


_PARTS = {
    "morning": "morning mornings dawn sunrise subah savere savera raavile ravile pularche "
    "सुबह सवेरे सबेरे सवेरा രാവിലെ പുലർച്ചെ 早上 早晨 上午 凌晨",
    "noon": "noon afternoon afternoons dopahar dopahr uchakku दोपहर ഉച്ച ഉച്ചയ്ക്ക് 中午 下午",
    "evening": "evening evenings shaam sham vaikunneram वैकुन्नേരം शाम വൈകുന്നേരം 傍晚",
    "night": "night nights midnight tonight raat raatri raathri rathri रात രാത്രി 晚上 夜里 夜晚 "
    "深夜",
    "late": "late early lately",
}
_PART = {w: p for p, ws in _PARTS.items() for w in ws.split()}


@functools.cache
def _skels() -> tuple[frozenset, frozenset]:
    """(skeletons of the function words, of the ascii times of day): built on first use, so the
    MCP server's start-up pays nothing for them."""
    return (
        frozenset(translit.skeleton(w) for w in _STOP),
        frozenset(translit.skeleton(w) for w in _PART if w.isascii()),
    )


@functools.cache
def _pack_stop() -> frozenset:
    """The language packs' function words and one-word question frames (Bengali, Urdu, Marathi,
    Telugu, Tamil, Nepali; script and romanised), compared as written: a sound skeleton would
    join them to unrelated English, Hindi and Malayalam words. Kept apart from `_STOP` and
    `_skels`, which `supersede` reads for English, Hindi and Malayalam."""
    return frozenset(
        w.casefold()
        for part in ("script", "roman")
        for w in langpack.merged("stopwords", part)
        | {f for f in langpack.merged("frames", part) if " " not in f}
    )


@functools.cache
def _latin_stop(codes: frozenset[str]) -> frozenset:
    """`_pack_stop` and the same words of the Latin packs (Swahili, Indonesian, Vietnamese) in
    `codes`: their function words are English words too, so only a line in their language
    loses them."""
    return _pack_stop() | frozenset(
        w.casefold()
        for part in ("script", "roman")
        for w in langpack.latin_words(codes, "stopwords", part)
        | {f for f in langpack.latin_words(codes, "frames", part) if " " not in f}
    )


# Chinese has no spaces: stop strings are cut out of the text, longest first
_HAN_STOP = re.compile(
    "|".join(
        sorted(
            "现在改成 现在 改成 改为 换成 变成 目前 如今 最近 这些天 一般 通常 平常 每天 每周 每月 "
            "总是 "
            "已经 以后 之后 以前 之前 早上 早晨 晚上 上午 下午 中午 凌晨 夜里 夜晚 开始 大概 左右 "
            "我们 我 你 他 她 的 了 是 在 又 还 都 到 至 从 个 约 也 就 会 要 去 做 "
            "哪里 哪儿 什么 怎么 多少 谁 吗 呢 几".split(),
            key=len,
            reverse=True,
        )
    )
)

# a word: letters and digits, with the Indic signs (vowel marks, virama) `\w` leaves out, Meitei
# Mayek's too (the same ranges as `translit.INDIC`)
_UPDATE_WORD = re.compile(
    r"[^\W_]+(?:[\u0900-\u0dff\u200c\u200d"
    r"\uaaeb-\uaaef\uaaf5\uaaf6\uabe3-\uabea\uabec\uabed]+[^\W_]*)*"
)

# ---- values -------------------------------------------------------------------------------------
_NUM = r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_MAG = {
    "k": 1000,
    "thousand": 1000,
    "lakh": 100000,
    "lakhs": 100000,
    "lac": 100000,
    "lacs": 100000,
    "l": 100000,
    "cr": 10**7,
    "crore": 10**7,
    "crores": 10**7,
    "लाख": 100000,
    "हज़ार": 1000,
    "हजार": 1000,
    "ലക്ഷം": 100000,
    "万": 10000,
    "千": 1000,
}
_MAGS = "|".join(sorted(map(re.escape, _MAG), key=len, reverse=True))
_PRE = {
    "₹": "INR",
    "rs": "INR",
    "inr": "INR",
    "रु": "INR",
    "रू": "INR",
    "$": "USD",
    "usd": "USD",
    "£": "GBP",
    "€": "EUR",
    "¥": "CNY",
    "rmb": "CNY",
}
_SUF = {
    "rupees": "INR",
    "rupee": "INR",
    "rs": "INR",
    "inr": "INR",
    "रुपये": "INR",
    "रुपए": "INR",
    "रुपया": "INR",
    "rupaye": "INR",
    "rupaya": "INR",
    "roopa": "INR",
    "രൂപ": "INR",
    "dollars": "USD",
    "dollar": "USD",
    "usd": "USD",
    "元": "CNY",
    "块钱": "CNY",
    "块": "CNY",
}
_UNIT = "baje|bajke|bje|बजे|बजकर|manikku|manikkoor|manik|മണിക്ക്|മണിക്കൂർ|മണി|o'?clock|点|點|时|時"
_AMPM = r"a\.?m\.?|p\.?m\.?"
_HM = r"(\d{1,2})(?::(\d\d))?"
_RANGE = r"to|till|until|se|से|-|–|—|~|到|至"
_U = rf"({_AMPM}|{_UNIT})"
_CJK_UNIT = (
    "点點时時元块个章天周年月日号次页门科道"  # measure words that follow a numeral
    "节位本篇条张套项遍回岁倍名间只台辆件场期题分"
)
_ZH_DIGIT = {
    c: n
    for n, cs in enumerate(("〇零", "一", "二两", "三", "四", "五", "六", "七", "八", "九"))
    for c in cs
}
_ZH_UNIT = {"十": 10, "百": 100, "千": 1000}
_ZH_RUN = re.compile(rf"[〇零一二两三四五六七八九十百千万]+(?=[{_CJK_UNIT}])")


def _digits(text: str) -> str:
    """Native digits (Devanagari, Malayalam, full-width, ...) as ASCII."""
    if text.isascii():
        return text
    return "".join(
        str(unicodedata.decimal(c)) if c.isdecimal() and not c.isascii() else c for c in text
    )


def zh_number(run: str) -> int:
    """A Chinese numeral run (十五, 两百, 三千五, 一万五, 二〇二六) as an integer; 0 for none."""
    if all(c in _ZH_DIGIT for c in run):  # positional: 二〇二六
        return int("".join(str(_ZH_DIGIT[c]) for c in run)) if len(run) > 1 else _ZH_DIGIT[run]
    total = section = digit = 0
    last, zero = 1, False
    for c in run:
        if c in _ZH_DIGIT:
            digit, zero = _ZH_DIGIT[c], zero or c in "零〇"
        elif c in _ZH_UNIT:
            last = _ZH_UNIT[c]
            section += (digit or 1) * last
            digit = 0
        elif c == "万":
            total += (section + digit or 1) * 10000
            section = digit = 0
            last, zero = 10000, False
    if digit:  # 三千五 is 3500 and 一万五 is 15000; 一百零五 is 105
        section += digit * (last // 10 if last >= 100 and not zero else 1)
    return total + section


def _zh_digits(text: str) -> str:
    """Chinese numerals before a unit or measure word as digits (一般 and 统一 are no numbers)."""
    return _ZH_RUN.sub(lambda m: str(zh_number(m[0])), text) if _ZH_RUN.search(text) else text


def _amount(n: str, mag: str | None) -> Fraction:
    return Fraction(n.replace(",", "")) * (_MAG[mag.lower()] if mag else 1)


def _money(v: Fraction, cur: str | None) -> str:
    n = f"{int(v):,}" if v.denominator == 1 else f"{float(v):g}"
    return f"{_SYM.get(cur, cur + ' ')}{n}" if cur else n


def _part_of(text: str) -> str | None:
    low = text.lower()
    found = {_PART[w] for w in re.findall(r"[^\W\d_]+|[一-鿿]+", low) if w in _PART}
    found |= {p for w, p in _PART.items() if not w.isascii() and w in low and p != "late"}
    found.discard("late")
    return next((p for p in ("night", "evening", "noon", "morning") if p in found), None)


def _hour(h: int, unit: str | None, part: str | None) -> tuple[int, bool]:
    """(hour on a 24-hour clock, sure): am and pm decide, else the time of day, else the hour as
    written (not sure: 7 may be 07 or 19)."""
    u = (unit or "").lower().replace(".", "")
    if u == "am":
        return h % 12, True
    if u == "pm":
        return h % 12 + 12, True
    if part == "night":
        return (0 if h == 12 else h + 12 if h >= 6 else h), True
    if part == "evening" and h < 12:
        return h + 12, True
    if part == "noon":
        return (h + 12 if h <= 6 else h), True
    if part == "morning":
        return h % 12, True
    return h % 24, False


def _clock(hm: tuple[int, bool, int]) -> str:
    h, sure, m = hm
    return f"{h:02d}:{m:02d}" if sure else f"{h % 12 or 12}:{m:02d} o'clock"


class _Val:
    """kind: date, time, amount or number; key: what is compared; shown: what a label says."""

    __slots__ = ("kind", "key", "shown")

    def __init__(self, kind: str, key: tuple, shown: str):
        self.kind, self.key, self.shown = kind, key, shown


def _month_no(name: str) -> int:
    from keepfold import dates  # not at import: the server's start-up loads no date rules

    return dates._mon(name.strip(". ").lower() if name.isascii() else name.strip())


def _date_val(y: str | None, mo: int, d: str | None) -> _Val:
    key = (int(y) if y else None, mo, int(d) if d else None)
    shown = (
        f"{key[0]:04d}-{mo:02d}-{key[2]:02d}"
        if key[0] and key[2]
        else " ".join(p for p in (d and str(int(d)), _MON[mo - 1], y) if p)
    )
    return _Val("date", key, shown)


def _same_key(a: _Val, b: _Val) -> bool:
    """Equal values; a date with no year or day equals one that has it when the rest agrees, an
    hour with no am or pm when its hour matches on a 12-hour clock."""
    if a.kind == "date":
        return all(
            x == y for x, y in zip(a.key, b.key, strict=True) if x is not None and y is not None
        )
    if a.kind == "time":
        (s1, e1), (s2, e2) = a.key, b.key
        return _same_hm(s1, s2) and (
            e1 is e2 is None or (e1 is not None and e2 is not None and _same_hm(e1, e2))
        )
    if a.kind == "amount":
        return a.key[0] == b.key[0] and (a.key[1] == b.key[1] or None in (a.key[1], b.key[1]))
    return a.key == b.key


def _same_hm(x: tuple, y: tuple) -> bool:
    """Two (hour, sure, minute) are equal; when an hour is not sure, on a 12-hour clock."""
    return x == y if x[1] and y[1] else (x[0] % 12, x[2]) == (y[0] % 12, y[2])


@functools.lru_cache(maxsize=8192)
def values(text: str) -> tuple[tuple[_Val, ...], str]:
    """(the values of a line, the line with them cut out): dates, times and ranges, amounts, then
    plain numbers. Values are `_Val`s in the order read; the cut text keeps everything else."""
    from keepfold import dates

    _ANYM = dates._ANYM
    s = _zh_digits(_digits(claims.bare(text)))
    part, out = _part_of(s), []

    def take(rx: re.Pattern, make) -> None:
        nonlocal s

        def sub(m):
            v = make(m)
            if v is not None:
                out.append((m.start(), v))
            return " " if v is not None else m[0]

        s = rx.sub(sub, s)

    L = "A-Za-z0-9_"  # ASCII only: a Han or Indic letter beside a value does not glue to it
    take(
        re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"),
        lambda m: _date_val(m[1], int(m[2]), m[3]) if 1 <= int(m[2]) <= 12 else None,
    )
    take(
        re.compile(
            rf"(?<![{L}-])(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_ANYM})"
            rf"(?:,?\s+(\d{{4}}))?(?![{L}])",
            re.IGNORECASE,
        ),
        lambda m: _date_val(m[3], _month_no(m[2]), m[1]),
    )
    take(
        re.compile(
            rf"(?<![{L}])({_ANYM})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?",
            re.IGNORECASE,
        ),
        lambda m: _date_val(m[3], _month_no(m[1]), m[2]),
    )
    take(
        re.compile(r"(?:(\d{4})年)?(\d{1,2})月(?:(\d{1,2})[日号])?"),
        lambda m: _date_val(m[1], int(m[2]), m[3]) if 1 <= int(m[2]) <= 12 else None,
    )
    take(
        re.compile(
            rf"(?<![{L}:]){_HM}\s*{_U}?\s*(?:{_RANGE})\s*{_HM}\s*{_U}(?![{L}])", re.IGNORECASE
        ),
        lambda m: _time(m.group(1, 2, 3), m.group(4, 5, 6), part),
    )
    take(
        re.compile(rf"(?<![{L}:]){_HM}\s*{_U}(?![{L}])", re.IGNORECASE),
        lambda m: _time(m.group(1, 2, 3), None, part),
    )
    take(
        re.compile(rf"(?<![{L}:])(\d{{1,2}}):(\d\d)(?![{L}:])"),
        lambda m: _time((m[1], m[2], None), None, part),
    )
    pre = "|".join(sorted(map(re.escape, _PRE), key=len, reverse=True))
    suf = "|".join(sorted(map(re.escape, _SUF), key=len, reverse=True))
    take(
        re.compile(rf"(?<![{L}])({pre})\.?\s*({_NUM})\s*({_MAGS})?(?![{L}])", re.IGNORECASE),
        lambda m: _cur(m[2], m[3], _PRE[m[1].lower()]),
    )
    take(
        re.compile(rf"(?<![{L}.,-])({_NUM})\s*({_MAGS})?\s*({suf})(?![{L}])", re.IGNORECASE),
        lambda m: _cur(m[1], m[2], _SUF[m[3].lower()]),
    )
    take(
        re.compile(rf"(?<![{L}.,:/-])({_NUM})\s*({_MAGS})(?![{L}])", re.IGNORECASE),
        lambda m: _cur(m[1], m[2], None),
    )
    take(
        re.compile(rf"(?<![{L}.,:/-])(\d+(?:[.,]\d+)*)(?![{L}:/])"),
        lambda m: _number(m[1]),
    )
    return tuple(v for _, v in sorted(out, key=lambda x: x[0])), s


def _number(n: str) -> _Val | None:
    # two or more dots is a version, an IP or a dotted date (16.2.0), not a number
    return None if n.count(".") > 1 else _Val("number", (Fraction(n.replace(",", "")),), n)


def _cur(n: str, mag: str | None, cur: str | None) -> _Val:
    v = _amount(n, mag)
    return _Val("amount", (v, cur), _money(v, cur))


def _time(a: tuple, b: tuple | None, part: str | None) -> _Val | None:
    """A time (hour, minute, unit) or a range of two: an end with no unit takes the other end's
    am or pm. None for an hour or minute no clock has."""
    ends = [a] if b is None else [a, b]
    unit = next((x[2] for x in reversed(ends) if x[2]), None)
    out = []
    for h, mi, u in ends:
        if int(h) > 24 or int(mi or 0) > 59:
            return None
        u = u or unit
        hh = _hour(int(h), u if u and re.fullmatch(_AMPM, u, re.IGNORECASE) else None, part)
        out.append((hh[0], hh[1], int(mi or 0)))
    return _Val("time", (out[0], out[1] if len(out) > 1 else None), "-".join(map(_clock, out)))


# ---- the subject --------------------------------------------------------------------------------
@functools.lru_cache(maxsize=1 << 14)
def _key(word: str) -> frozenset:
    """A word's sound keys: its skeleton (a loanword in script also its English word's)."""
    return frozenset(translit.skeleton(word if not word.isascii() else review._stem(word)).split())


@functools.lru_cache(maxsize=8192)
def subject(text: str) -> tuple[frozenset, frozenset]:
    """(sound keys of the subject's words, its Han characters), after the values, the function
    and update words and the times of day are taken out. Two empty sets: no subject."""
    rest = values(text)[1].lower()
    han = frozenset("".join(_HAN_STOP.sub(" ", " ".join(HAN_RE.findall(rest)))).replace(" ", ""))
    words, rest = [], HAN_RE.sub(" ", rest)
    found = review._word().findall(unicodedata.normalize("NFC", rest))
    pack = _latin_stop(codes) if (codes := langpack.engaged(found)) else _pack_stop()
    for w in found:
        w = w.strip("'")
        if w.isascii():
            if w in _STOP or w in _PART or w in pack or len(w) < 2 or w.isdigit():
                continue
        else:
            sk = translit.skeleton(w)
            if sk in _skels()[0] or sk in _skels()[1] or w in pack or w in _PART or len(sk) < 2:
                continue
        if k := _key(w):
            words.append(k)
    return frozenset(words), han


def _covered(a: frozenset, b: frozenset) -> bool:
    return all(any(x & y for y in b) for x in a)


def same_subject(a: str, b: str) -> bool:
    """The two lines name the same thing: each has a subject and each word of one has its match
    in the other (by sound), and the Han characters are the same."""
    (wa, ha), (wb, hb) = subject(a), subject(b)
    return bool((wa or ha) and (wb or hb) and ha == hb and _covered(wa, wb) and _covered(wb, wa))


def differs(a: str, b: str) -> tuple[_Val, _Val] | None:
    """The first pair of values (of `a`, of `b`) that differ when both lines carry the same kinds
    of value, one or more apiece; None when they agree, or the kinds are not the same."""
    va, vb = values(a)[0], values(b)[0]
    if not va or [v.kind for v in va] != [v.kind for v in vb]:
        return None
    return next(((x, y) for x, y in zip(va, vb, strict=True) if not _same_key(x, y)), None)


# ---- the fold -----------------------------------------------------------------------------------


def _day(r: dict, written: dict) -> str:
    return claims.since(r["text"]) or written.get((r["page"], r["id"])) or str(r.get("day") or "")


def fold(rows: list[dict], written: dict, owned=lambda r: True) -> tuple[set[str], dict[str, str]]:
    """({ids of the older lines to hold back}, {id of the newer line: its label}) over live claim
    `rows` (claims.tiers' rows, none private): per page, the lines of one subject with one kind
    of value; when the newest (by `(since …)`, else the day a change event wrote it) says
    another value than an older one, the older ones are held and the newest is labelled "was X,
    now Y? (ask)". Not when two lines of the newest day disagree, when a line has no day, or for
    an owned older line against a newest that is not owned (`owned(row)`: a guess never hides
    what the owner said). Pure; the values in a label are the fold's own, never the note's text."""
    hold, label = set(), {}
    for lines in _by_page(rows).values():
        seen: set[int] = set()
        for i, r in enumerate(lines):
            if i in seen:
                continue
            group = _same_kind_group(lines, i, r, seen)
            seen.update(group)
            if len(group) >= 2:
                held, labels = _fold_group(lines, group, written, owned)
                hold |= held
                label.update(labels)
    return hold, label


def _by_page(rows: list[dict]) -> dict[str, list[dict]]:
    """The rows that carry a value and a subject, grouped by page in row order."""
    pages: dict[str, list[dict]] = {}
    for r in rows:
        if values(r["text"])[0] and subject(r["text"]) != (frozenset(), frozenset()):
            pages.setdefault(r["page"], []).append(r)
    return pages


def _same_kind_group(lines: list[dict], i: int, r: dict, seen: set[int]) -> list[int]:
    """Line `i` and the unseen lines after or before it with its subject and the same kinds of
    value."""
    return [
        k
        for k in range(len(lines))
        if k == i
        or (
            k not in seen
            and same_subject(r["text"], lines[k]["text"])
            and [v.kind for v in values(r["text"])[0]]
            == [v.kind for v in values(lines[k]["text"])[0]]
        )
    ]


def _fold_group(
    lines: list[dict], group: list[int], written: dict, owned
) -> tuple[set[str], dict[str, str]]:
    """The hold set and labels of one same-subject group: empty unless the newest day moved a
    value that no tie, missing day or owned line forbids."""
    days = {k: _day(lines[k], written) for k in group}
    if not all(days.values()):
        return set(), {}
    top = max(days.values())
    new = [k for k in group if days[k] == top]
    if len(new) > 1 and any(differs(lines[new[0]]["text"], lines[k]["text"]) for k in new):
        return set(), {}
    news = lines[new[0]]
    older = [k for k in group if days[k] < top and not (owned(lines[k]) and not owned(news))]
    moved = [
        k
        for k in sorted(older, key=lambda k: days[k], reverse=True)
        if differs(lines[k]["text"], news["text"])
    ]
    if not moved:
        return set(), {}
    was, now = differs(lines[moved[0]]["text"], news["text"])
    held = {lines[k]["id"] for k in older}
    return held, {lines[k]["id"]: f" — was {was.shown}, now {now.shown}? (ask)" for k in new}


# ---- a first-person question and the user's own claim lines ------------------------------------
_ME = re.compile(
    r"(?<![A-Za-z0-9_'])(?:i|i'm|i've|i'd|i'll|me|my|mine|myself|main|mai|mera|meri|"
    r"mere|mujhe|maine|njan|njaan|ente|enikku)(?![A-Za-z0-9_'])|我|मैं|मेरा|मेरी|मेरे|"
    r"मुझे|मैंने|ഞാൻ|എന്റെ|എനിക്ക്",
    re.IGNORECASE,
)


def first_person(query: str) -> bool:
    """The question is the user's own ("where do I live", "main abhi kahan rehta hoon")."""
    return bool(_ME.search(query))


@functools.lru_cache(maxsize=1 << 16)  # `_near` runs it for every pair of words, chat pages too
def _consonants(key: str) -> str:
    return re.sub("[aeiou ]", "", key)


def _near(a: frozenset, b: frozenset) -> bool:
    """Two words by sound with vowels and endings apart: equal consonants, or three alike at the
    start of longer ones (rehta / रहता, thamasam / താമസിക്കുന്നു)."""
    for x in a:
        for y in b:
            cx, cy = _consonants(x), _consonants(y)
            if cx and cy and (cx == cy or (min(len(cx), len(cy)) >= 3 and cx[:3] == cy[:3])):
                return True
    return False


def answers(query: str, line: str) -> bool:
    """Every term of `query` (less question, function and update words) is in the claim `line`."""
    (qw, qh), (lw, lh) = subject(query), subject(line)
    return bool(qw or qh) and qh <= lh and all(any(_near(x, y) for y in lw) for x in qw)


def own_pages(vault, query: str) -> set[str]:
    """For a first-person `query`: the claim pages (ids) with a live line that answers it whole
    (`answers`); empty for any other question. A statement of the user's own about themselves is
    the answer to a question about themselves; a note about someone else is not."""
    if not first_person(query):
        return set()
    return {
        r["page"] for r in claims.rows(vault) if r["status"] == "live" and answers(query, r["text"])
    }
