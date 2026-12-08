"""Minimal text normalisation for the dataset's own checks (S03's scorer supersedes it):
native numerals to ASCII digits, Chinese numerals to integers, number extraction."""

import re
import unicodedata

_NATIVE = str.maketrans("०१२३४५६७८९൦൧൨൩൪൫൬൭൮൯", "01234567890123456789")
_ZH = "零一二三四五六七八九"
_ZH_RUN = re.compile("[零一二三四五六七八九十百千万]+")


def zh_to_int(s: str) -> int:
    total = sec = cur = 0
    for ch in s:
        if ch in _ZH:
            cur = _ZH.index(ch)
        elif ch == "十":
            sec, cur = sec + (cur or 1) * 10, 0
        elif ch == "百":
            sec, cur = sec + cur * 100, 0
        elif ch == "千":
            sec, cur = sec + cur * 1000, 0
        elif ch == "万":
            total, sec, cur = total + (sec + cur) * 10000, 0, 0
    return total + sec + cur


def numbers(text: str) -> list[int]:
    """Every integer in text: ASCII or native digits (commas allowed), Chinese numerals."""
    t = unicodedata.normalize("NFC", text)
    out = [zh_to_int(m) for m in _ZH_RUN.findall(t)]
    t = re.sub(r"(?<=\d),(?=\d)", "", t.translate(_NATIVE))
    return out + [int(m) for m in re.findall(r"\d+", t)]


def fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()
