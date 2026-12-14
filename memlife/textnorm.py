"""Text normalisation for the MemLife scorer (S03; replaces the S01 minimal version).

`norm(text)` maps served text and answer keys to one comparable form:
casefold, NFC, native digits (Devanagari, Malayalam, fullwidth) and Chinese numerals to ASCII,
currency symbols and words stripped, thousands separators (Western 1,234,567 and Indian
1,00,000) removed, dates in every form of the generator rewritten to ISO. A date with no year
becomes `????-MM-DD`; a key `YYYY-MM-DD` matches both that and the full ISO form.
`match_key(key)` returns a compiled pattern for one answer key; search it in a normalised text.
`numbers`, `fold` and `zh_to_int` keep the S01 API.
"""

import re
import unicodedata
from functools import lru_cache

from .templates import en, hi, ml

_NATIVE = str.maketrans(
    "०१२३४५६७८९൦൧൨൩൪൫൬൭൮൯０１２３４５６７８９",
    "0123456789" * 3,
)
_ZH = "零一二三四五六七八九"
_ZH_RUN = re.compile("[零一二三四五六七八九十百千万两]+")
# not the day of an ISO date norm() already wrote ("1月1号万" -> "????-01-01万" stays put)
_ZH_MUL = re.compile(r"(?<!\d)(?<![\d?]{4}-\d\d-)(\d+(?:\.\d+)?)([万千])")


def zh_to_int(s: str) -> int:
    total = sec = cur = 0
    for ch in s:
        if ch in _ZH:
            cur = _ZH.index(ch)
        elif ch == "两":
            cur = 2
        elif ch == "十":
            sec, cur = sec + (cur or 1) * 10, 0
        elif ch == "百":
            sec, cur = sec + cur * 100, 0
        elif ch == "千":
            sec, cur = sec + cur * 1000, 0
        elif ch == "万":
            total, sec, cur = total + (sec + cur) * 10000, 0, 0
    return total + sec + cur


def _zh_run(m: re.Match) -> str:
    s = m.group(0)
    if not any(c in _ZH or c in "两十" for c in s):  # bare 百/千/万: a word, not a number
        return s
    return str(zh_to_int(s))


def _zh_mul(m: re.Match) -> str:
    return str(int(float(m[1]) * (10000 if m[2] == "万" else 1000)))


def numbers(text: str) -> list[int]:
    """Every integer in text: ASCII or native digits (commas allowed), Chinese numerals."""
    t = unicodedata.normalize("NFC", text)
    out = [zh_to_int(m) for m in _ZH_RUN.findall(t)]
    t = re.sub(r"(?<=\d),(?=\d)", "", t.translate(_NATIVE))
    return out + [int(m) for m in re.findall(r"\d+", t)]


def fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


# ---- months: the generator's own names, plus a few common spellings ------------------------
_EXTRA = {
    "सितम्बर": 9, "अक्तूबर": 10, "नवम्बर": 11, "दिसम्बर": 12, "अप्रेल": 4,
    "മെയ്": 5, "sept": 9, "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7,
    "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip
MONTHS: dict[str, int] = {}
for _names in (en.MONTHS, hi.MONTHS[0], ml.MONTHS[0]):
    for _i, _n in enumerate(_names, 1):
        MONTHS[fold(_n)] = _i
MONTHS.update({fold(k): v for k, v in _EXTRA.items()})
_MON = "(" + "|".join(re.escape(n) for n in sorted(MONTHS, key=len, reverse=True)) + ")"
_YEAR = r"(?:\s*,?\s*((?:19|20)\d\d)(?!\d))?"
_DM = re.compile(
    rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?(?<![a-z]){_MON}(?![a-z])\.?{_YEAR}"
)
_MD = re.compile(rf"(?<![a-z]){_MON}(?![a-z])\.?\s*(\d{{1,2}})(?!\d){_YEAR}")
_ZHD = re.compile(r"(?:((?:19|20)\d\d)年)?(\d{1,2})月(\d{1,2})[日号]")
_SLASH = re.compile(r"(?<!\d)((?:19|20)\d\d)/(\d{1,2})/(\d{1,2})(?!\d)")


def _iso(y, m: int, d: int, raw: str) -> str:
    if not (1 <= m <= 12 and 1 <= d <= 31):
        return raw
    return f"{y or '????'}-{m:02d}-{d:02d}"


def _dates(t: str) -> str:
    t = _ZHD.sub(lambda m: _iso(m[1], int(m[2]), int(m[3]), m[0]), t)
    t = _SLASH.sub(lambda m: _iso(m[1], int(m[2]), int(m[3]), m[0]), t)
    t = _DM.sub(lambda m: _iso(m[3], MONTHS[m[2]], int(m[1]), m[0]), t)
    return _MD.sub(lambda m: _iso(m[3], MONTHS[m[1]], int(m[2]), m[0]), t)


_CUR = re.compile(
    r"[₹$¥€£元块圆]|रुपये|रुपए|रुपया|रुपयों|രൂപ"
    r"|(?<![a-z])(?:rs|inr|usd|rmb|yuan|rupees?|rupa(?:ye|iya|y)|rupiya|roopa|roopai"
    r"|dollars?)(?![a-z])\.?"
)
# Western 1,234,567 and Indian 1,00,000 (last group three digits); a bare "10,20,30" is a list
_SEP = re.compile(r"(?<![\d,])(?:\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3})(?!\d)")


@lru_cache(maxsize=65536)
def norm(text: str) -> str:
    t = unicodedata.normalize("NFC", text or "").casefold()
    t = t.replace("\u200c", "").replace("\u200d", "").translate(_NATIVE)
    while (u := _ZH_MUL.sub(_zh_mul, t)) != t:  # "0万千" folds twice
        t = u
    t = _ZH_RUN.sub(_zh_run, t)
    t = _dates(t)
    t = _CUR.sub(" ", t)
    t = _SEP.sub(lambda m: m[0].replace(",", ""), t)
    return re.sub(r"\s+", " ", t).strip()


_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


@lru_cache(maxsize=65536)
def match_key(key: str) -> re.Pattern:
    """Pattern for one answer key, to search in norm(text): an ISO date (with or without its
    year), a number on digit boundaries, or a string on ASCII word edges."""
    k = norm(key)
    if m := _ISO.fullmatch(k):
        return re.compile(rf"(?<![\d?])(?:{m[1]}|\?{{4}})-{m[2]}-{m[3]}(?!\d)")
    if k.isdigit():
        return re.compile(rf"(?<!\d){k}(?!\d)")
    lo = r"(?<![a-z0-9])" if k[:1].isascii() and k[:1].isalnum() else ""
    hi_ = r"(?![a-z0-9])" if k[-1:].isascii() and k[-1:].isalnum() else ""
    return re.compile(lo + re.escape(k) + hi_)
