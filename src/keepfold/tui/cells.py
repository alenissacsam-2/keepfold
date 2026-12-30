"""Terminal text: which characters may reach the screen, and how many columns they take.

Every note title, hub reply and command output that is drawn passes through `clean` (the
Canvas does it in `put`), so no escape sequence or direction override typed into a note can
reach the terminal. Widths use the standard `unicodedata` tables only; a wcwidth package
costs 300 ms to import.
"""

import unicodedata
from collections.abc import Iterator
from functools import lru_cache

ZWNJ, ZWJ, VS16 = "\u200c", "\u200d", "\ufe0f"
ELLIPSIS = "\u2026"
# Symbols that are one column as text and two as emoji once VS16 follows them.
_EMOJI_RANGES = ((0x2600, 0x27BF), (0x1F300, 0x1FAFF))
_VIRAMA = 9  # unicodedata.combining() class of the mark that joins two consonants in Indic scripts


@lru_cache(maxsize=8192)
def keep(ch: str) -> str:
    """What one character becomes on screen: itself, a space, or nothing at all."""
    if ch in "\t\n":
        return " "
    if ch in (ZWJ, ZWNJ):  # they shape Malayalam chillu and Hindi half forms
        return ch
    # control (C0, DEL, C1), format (bidi, soft hyphen, tags), surrogate, line/paragraph separator
    if unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp"):
        return ""
    return ch


def clean(text: str) -> str:
    """Text with every character the terminal could act on removed."""
    if text.isascii() and text.isprintable():
        return text
    return "".join(map(keep, text))


@lru_cache(maxsize=8192)
def width(ch: str) -> int:
    """Columns one cleaned character takes: 0 for marks and joiners, 2 for wide, else 1."""
    if ord(ch) < 0x300:
        return 1
    if unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def widens(base: str, mark: str) -> bool:
    """True when `mark` is VS16 on a one-column symbol, which makes it a two-column emoji."""
    if mark != VS16 or not base or width(base) != 1:
        return False
    return any(lo <= ord(base) <= hi for lo, hi in _EMOJI_RANGES)


def text_width(text: str) -> int:
    """Columns the cleaned text takes; the same count `Canvas.put` advances by."""
    total, prev = 0, ""
    for ch in clean(text):
        total += width(ch) + widens(prev, ch)
        prev = ch
    return total


def clusters(text: str) -> Iterator[str]:
    """Split cleaned text into units never cut: a base with its marks, a conjunct, a ZWJ run."""
    return _split(clean(text))


def _split(text: str) -> Iterator[str]:
    unit = ""
    for ch in text:
        glued = width(ch) == 0 or _is_vowel_sign(ch) or unit.endswith(ZWJ) or _ends_in_virama(unit)
        if unit and not glued:
            yield unit
            unit = ""
        unit += ch
    if unit:
        yield unit


def cluster_before(text: str, at: int) -> int:
    """The offset where the cluster that ends at or before `at` starts (0 when none)."""
    start = 0
    for unit in _split(text):
        if start + len(unit) >= at:
            return start
        start += len(unit)
    return start


def cluster_after(text: str, at: int) -> int:
    """The offset where the cluster that starts at or after `at` ends (len(text) when none)."""
    start = 0
    for unit in _split(text):
        start += len(unit)
        if start > at:
            return start
    return len(text)


def _is_vowel_sign(ch: str) -> bool:
    return unicodedata.category(ch) == "Mc"  # a spacing vowel sign belongs to its consonant


def _ends_in_virama(unit: str) -> bool:
    return bool(unit) and unicodedata.combining(unit[-1]) == _VIRAMA


def fit(text: str, columns: int) -> str:
    """The longest whole-cluster start of text that takes at most `columns`, with no ellipsis."""
    out, used = "", 0
    for unit in clusters(text):
        if used + text_width(unit) > columns:
            break
        out, used = out + unit, used + text_width(unit)
    return out


def truncate(text: str, columns: int) -> str:
    """Cut text to at most `columns`, on a cluster boundary, ending in an ellipsis when cut."""
    text = clean(text)
    if text_width(text) <= columns:
        return text
    return fit(text, columns - 1) + ELLIPSIS if columns > 0 else ""


def pad(text: str, columns: int) -> str:
    """Text cut or padded with spaces to exactly `columns` columns."""
    text = truncate(text, columns)
    return text + " " * (columns - text_width(text))
