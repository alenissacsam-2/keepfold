"""Search text normalisation for Hindi (Devanagari) and Malayalam, shared by the full-text
index and its queries, so both sides fold a word the same way. English passes through as is.

`MARKS` are the two scripts' vowel signs, viramas and nukta (Unicode Mn/Mc): FTS5's unicode61
and Python's `\\w` treat them as separators, which shreds "भारत" into "भ", "रत". The index's
`tokenchars` and `WORD_RE` keep them inside words. Code points, not literals, below: joiners
and marks are invisible or hard to tell apart in source.
"""

from __future__ import annotations

import re
import unicodedata

BLOCKS = ((0x0900, 0x097F), (0x0D00, 0x0D7F))  # Devanagari, Malayalam
MARKS = "".join(chr(c) for lo, hi in BLOCKS for c in range(lo, hi + 1)
                if unicodedata.category(chr(c)) in ("Mn", "Mc"))
WORD_RE = re.compile(f"[\\w{MARKS}]+")  # a query or name word, marks kept inside it

ZWJ, ZWNJ, NUKTA = "\u200d", "\u200c", "\u093c"
# legacy chillu (consonant + virama + ZWJ) -> the atomic chillu (Unicode 5.1): ണ ന ര റ ല ള ക
_CHILLU = {"\u0d23": "\u0d7a", "\u0d28": "\u0d7b", "\u0d30": "\u0d7c", "\u0d31": "\u0d7c",
           "\u0d32": "\u0d7d", "\u0d33": "\u0d7e", "\u0d15": "\u0d7f"}
_CHILLU_RE = re.compile(f"([{''.join(_CHILLU)}])\u0d4d{ZWJ}")
NTA = "\u0d28\u0d4d\u0d31"  # the form both nta spellings fold to
# Text of only these needs no NFC pass: ASCII, the two scripts (their few canonical forms are
# done by hand below), Latin-1 punctuation, general punctuation, currency, arrows, maths,
# symbols and emoji, less the few there that NFC changes (U+2000-2001, U+2329-232A, U+2ADC).
# CPython's NFC over Malayalam (its vowel signs are NFC "maybe" characters) costs ~0.25 us a
# character, 25x Hindi; a regex fullmatch over these ranges costs ~1 ns.
_NFC_FREE = re.compile("[\\x00-\\x7f\\xa0-\\xbf\\u0900-\\u097f\\u0d00-\\u0d7f\\u200c\\u200d"
                       "\\u2002-\\u206f\\u20a0-\\u20cf\\u2190-\\u2328\\u232b-\\u2adb\\u2add-\\u2bff"
                       "\\U0001f000-\\U0001faff]*")
# NFC's own forms of the nukta letters are क़ ख़ ग़ ज़ ड़ ढ़ फ़ य़ decomposed (composition-excluded)
# and ऩ ऱ ऴ composed: fold each to its base letter, and drop the nukta and ZWJ/ZWNJ
# (rendering hints, not letters)
_DROP = str.maketrans({NUKTA: None, ZWJ: None, ZWNJ: None, "\u0929": "\u0928",
                       "\u0931": "\u0930", "\u0934": "\u0933",
                       **{chr(0x0958 + i): b for i, b in enumerate(
                           "\u0915\u0916\u0917\u091c\u0921\u0922\u092b\u092f")}})
_DROPPED = tuple(chr(c) for c in _DROP)  # `in` per char: 5x faster than a regex search
# Malayalam's NFC compositions: the two-part vowel signs
_COMPOSE = (("\u0d46\u0d3e", "\u0d4a"), ("\u0d47\u0d3e", "\u0d4b"),
            ("\u0d46\u0d57", "\u0d4c"))


def normalize_for_search(text: str) -> str:
    """NFC; legacy Malayalam chillus -> atomic; both nta spellings -> one; the Devanagari nukta
    and ZWJ/ZWNJ dropped. Pure and idempotent; ASCII text is returned unchanged."""
    if text.isascii():  # O(1) in CPython: the common case costs nothing
        return text
    if not _NFC_FREE.fullmatch(text):
        text = unicodedata.normalize("NFC", text)
    if ZWJ in text:
        text = _CHILLU_RE.sub(lambda m: _CHILLU[m[1]], text)
    if any(c in text for c in _DROPPED):
        text = text.translate(_DROP)
    if "\u0d7b" in text:  # after the drop: chillu n + ZWNJ + rra is an nta once ZWNJ is gone
        text = text.replace("\u0d7b\u0d4d\u0d31", NTA).replace("\u0d7b\u0d31", NTA)
    for pair, one in _COMPOSE:
        if pair in text:
            text = text.replace(pair, one)
    return text


def mostly_indic(text: str) -> bool:
    """More than half of the letters are Devanagari or Malayalam."""
    letters = [c for c in text if c.isalpha()]
    return sum(any(lo <= ord(c) <= hi for lo, hi in BLOCKS) for c in letters) * 2 > len(letters)
