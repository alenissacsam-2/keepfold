"""Search text normalisation shared by the full-text index and its queries, so both sides
fold a word the same way. English passes through as is.

`MARKS` are every script's vowel signs, viramas, nukta, harakat and other combining marks
(Unicode Mn/Mc in the BMP): FTS5's unicode61 and Python's `\\w` treat them as separators,
which shreds "भारत" into "भ", "रत" and "தமிழ்" into "த", "ம", "ழ". The index's `tokenchars`
and `WORD_RE` keep them inside words. `normalize_for_search` adds Hindi and Malayalam
spelling folds, drops Arabic and Hebrew points and folds Arabic's alef forms. shortcut: Thai,
Lao, Khmer and Myanmar put no spaces between words, so a token is a whole space-separated run
and a prefix search finds only its start; ICU word breaking would fix it. Code points, not
literals, below: joiners and marks are invisible or hard to tell apart in source.
"""

from __future__ import annotations

import functools
import re
import unicodedata
from pathlib import Path

# The Combining Diacritical Marks (U+0300-036F) and their supplement (U+1DC0-1DFF) stay out:
# remove_diacritics 2 already folds them for Latin (café -> cafe); WORD_RE alone keeps them.
# CJK, Yi, Hangul syllables, surrogates and private use (U+3400-A5FF, U+AC00-F8FF) hold no
# marks: skipping them makes this import-time scan 4x faster (a test checks the set against
# the full BMP scan).
_SCAN = (range(0x0370, 0x3400), range(0xA600, 0xAC00), range(0xF900, 0x10000))
MARKS = "".join(
    chr(c)
    for r in _SCAN
    for c in r
    if unicodedata.category(chr(c)) in ("Mn", "Mc") and not 0x1DC0 <= c <= 0x1DFF
)
# A query or name word, marks kept inside it. The Latin combining marks stay in too: the index
# folds them away on its own side, so the query word must hold them for both to fold alike
# (Yoruba and Igbo vowels have no precomposed form: a split leaves "E" and "ko" for "Eko").
WORD_RE = re.compile(f"[\\w{MARKS}\u0300-\u036f\u1dc0-\u1dff]+")

ZWJ, ZWNJ, NUKTA = "\u200d", "\u200c", "\u093c"
# legacy chillu (consonant + virama + ZWJ) -> the atomic chillu (Unicode 5.1): ണ ന ര റ ല ള ക
_CHILLU = {
    "\u0d23": "\u0d7a",
    "\u0d28": "\u0d7b",
    "\u0d30": "\u0d7c",
    "\u0d31": "\u0d7c",
    "\u0d32": "\u0d7d",
    "\u0d33": "\u0d7e",
    "\u0d15": "\u0d7f",
}
_CHILLU_RE = re.compile(f"([{''.join(_CHILLU)}])\u0d4d{ZWJ}")
NTA = "\u0d28\u0d4d\u0d31"  # the form both nta spellings fold to
# Text of only these needs no NFC pass: ASCII, the two scripts (their few canonical forms are
# done by hand below) but not their digits (U+0966-096F, U+0D66-0D6F: a text holding one takes
# the slow path, where the digit fold runs, so Hindi and Malayalam text with none pays nothing
# for it), Latin-1 punctuation, general punctuation, currency, arrows, maths,
# symbols and emoji, less the few there that NFC changes (U+2000-2001, U+2329-232A, U+2ADC).
# CPython's NFC over Malayalam (its vowel signs are NFC "maybe" characters) costs ~0.25 us a
# character, 25x Hindi; a regex fullmatch over these ranges costs ~1 ns.
_NFC_FREE = re.compile(
    "[\\x00-\\x7f\\xa0-\\xbf\\u0900-\\u0965\\u0970-\\u097f\\u0d00-\\u0d65\\u0d70-\\u0d7f"
    "\\u200c\\u200d"
    "\\u2002-\\u206f\\u20a0-\\u20cf\\u2190-\\u2328\\u232b-\\u2adb\\u2add-\\u2bff"
    "\\U0001f000-\\U0001faff]*"
)
# NFC's own forms of the nukta letters are क़ ख़ ग़ ज़ ड़ ढ़ फ़ य़ decomposed (composition-excluded)
# and ऩ ऱ ऴ composed: fold each to its base letter, and drop the nukta and ZWJ/ZWNJ
# (rendering hints, not letters)
_DROP = str.maketrans(
    {
        NUKTA: None,
        ZWJ: None,
        ZWNJ: None,
        "\u0929": "\u0928",
        "\u0931": "\u0930",
        "\u0934": "\u0933",
        **{
            chr(0x0958 + i): b
            for i, b in enumerate("\u0915\u0916\u0917\u091c\u0921\u0922\u092b\u092f")
        },
    }
)
_DROPPED = tuple(chr(c) for c in _DROP)  # `in` per char: 5x faster than a regex search
# Arabic harakat, Quranic marks and the tatweel, and Hebrew points and cantillation: dropped,
# so an unpointed word finds a pointed one and back ("كتب" and "كَتَبَ", "שלום" and "שָׁלוֹם")
_POINT_CODES = [
    *range(0x064B, 0x0660),
    0x0670,
    *range(0x06D6, 0x06EE),
    0x0640,
    *range(0x0591, 0x05BE),
    0x05BF,
    0x05C1,
    0x05C2,
    0x05C4,
    0x05C5,
    0x05C7,
]
_HAMZA = tuple(map(chr, (0x0653, 0x0654, 0x0655)))  # madda, hamza: NFC may join to alef
_POINTS = dict.fromkeys(c for c in _POINT_CODES if chr(c) not in _HAMZA)
# Hebrew presentation forms (U+FB1D-FB4F, NFC decomposes them): straight to the bare letter
_POINTS.update(
    {
        c: "".join(x for x in unicodedata.normalize("NFD", chr(c)) if ord(x) not in _POINTS)
        for c in range(0xFB1D, 0xFB50)
        if unicodedata.decomposition(chr(c))[:1] != "<" and unicodedata.decomposition(chr(c))
    }
)
# a regex search finds whether to translate (~10 ns a char; translate costs ~60 on non-ASCII)
_POINTED = re.compile("[{}]".format("".join(map(chr, [*_POINT_CODES, *range(0xFB1D, 0xFB50)]))))
# Letters NFC leaves as they are that people type as another one, folded after NFC in one pass:
# an alef with madda, hamza above or below, or wasla (آ أ إ ٱ) is the bare alef ا, so "احمد"
# finds "أحمد" and back; the Latin letters with no accent to strip (Vietnamese đ, Hausa ɓ ɗ ƙ ƴ)
# are their plain letter, so "duong" finds "đường" and "kasar" finds "ƙasar", the case kept;
# Arabic kaf ك and yeh ي or alef maksura ى are the Persian ک and ی, the letters Persian and Urdu
# keyboards type, so "کتاب" and "كتاب" meet (for every user: search engines do the same).
_FOLD = str.maketrans(
    {
        **dict.fromkeys(map(chr, (0x0622, 0x0623, 0x0625, 0x0671)), chr(0x0627)),
        chr(0x0643): chr(0x06A9),
        **dict.fromkeys(map(chr, (0x064A, 0x0649)), chr(0x06CC)),
        **{
            chr(a): b
            for a, b in zip(
                (0x0111, 0x0110, 0x0257, 0x018A, 0x0253, 0x0181, 0x0199, 0x0198, 0x01B4, 0x01B3),
                "dDdDbBkKyY",
                strict=True,
            )
        },
    }
)
_FOLDED = re.compile("[{}]".format("".join(map(chr, _FOLD))))
# Full-width digits and Latin letters (U+FF10-FF19, FF21-FF3A, FF41-FF5A) are their ASCII
# twins, so "API" finds "ＡＰＩ" and back; the offset to ASCII is 0xFEE0 for all three runs
_FW_CODES = [*range(0xFF10, 0xFF1A), *range(0xFF21, 0xFF3B), *range(0xFF41, 0xFF5B)]
_FULLWIDTH_TO_ASCII = {c: c - 0xFEE0 for c in _FW_CODES}
_FULLWIDTH = re.compile("[０-９Ａ-Ｚａ-ｚ]")
# Every decimal digit outside ASCII (Unicode Nd: Devanagari, Bengali, Tamil, Arabic-Indic,
# Persian, Thai, Khmer, Myanmar, full-width...) is its ASCII digit, so "2025" finds "२०२५" and
# "1403" finds "۱۴۰۳" however each was typed. Each script's ten digits are consecutive and in
# order, so one start per script gives the table and the regex that finds them (~15 ns a
# character; `\d` is 5x slower). A test checks the starts against every Nd of the BMP.
# Superscripts and circled numbers (No) stay as they are. shortcut: the astral digit sets (the
# mathematical digits, Adlam, Brahmi...) stay, as a regex over them costs 10x more; add
# them if a user types one.
_DIGIT_STARTS = (
    *(0x0660, 0x06F0, 0x07C0, 0x0966, 0x09E6, 0x0A66, 0x0AE6, 0x0B66, 0x0BE6, 0x0C66, 0x0CE6),
    *(0x0D66, 0x0DE6, 0x0E50, 0x0ED0, 0x0F20, 0x1040, 0x1090, 0x17E0, 0x1810, 0x1946, 0x19D0),
    *(0x1A80, 0x1A90, 0x1B50, 0x1BB0, 0x1C40, 0x1C50, 0xA620, 0xA8D0, 0xA900, 0xA9D0, 0xA9F0),
    *(0xAA50, 0xABF0, 0xFF10),
)
_NATIVE_DIGIT = re.compile("[{}]".format("".join(f"{chr(c)}-{chr(c + 9)}" for c in _DIGIT_STARTS)))
_DIGITS = {c + i: 0x30 + i for c in _DIGIT_STARTS for i in range(10)}
# Malayalam's NFC compositions: the two-part vowel signs
_COMPOSE = (("\u0d46\u0d3e", "\u0d4a"), ("\u0d47\u0d3e", "\u0d4b"), ("\u0d46\u0d57", "\u0d4c"))


def normalize_for_search(text: str) -> str:
    """NFC; legacy Malayalam chillus -> atomic; both nta spellings -> one; the Devanagari nukta
    and ZWJ/ZWNJ dropped; every decimal digit (Nd) -> its ASCII digit; Arabic and Hebrew points
    dropped; Arabic alef forms -> the bare alef; Arabic kaf and yeh -> the Persian ones; đ and
    the Hausa hooked letters -> their plain letter.
    Pure and idempotent; ASCII text is returned unchanged."""
    if text.isascii():  # O(1) in CPython: the common case costs nothing
        return text
    if not _NFC_FREE.fullmatch(text):  # Arabic and Hebrew are never NFC-free: checked only here
        if _NATIVE_DIGIT.search(text):
            text = text.translate(_DIGITS)
        pointed = _POINTED.search(text)
        if pointed:  # before NFC: pointed text costs it ~6x more
            text = text.translate(_POINTS)
        text = unicodedata.normalize("NFC", text)
        if pointed and any(h in text for h in _HAMZA):  # NFC left unjoined (alef+hamza: U+0623)
            text = text.translate(dict.fromkeys(map(ord, _HAMZA)))
        if _FOLDED.search(text):
            text = text.translate(_FOLD)
        if _FULLWIDTH.search(text):  # never NFC-free, so ASCII and the common scripts skip this
            text = text.translate(_FULLWIDTH_TO_ASCII)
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


def mostly_non_latin(text: str) -> bool:
    """More than half of the letters are of a script other than Latin."""
    letters = [c for c in text if c.isalpha()]
    return sum(not unicodedata.name(c, "").startswith("LATIN ") for c in letters) * 2 > len(letters)


# Simplified-Chinese search: FTS5's unicode61 makes a whole run of Han characters one token
# ("数据库" inside "关系型数据库的索引" is never found), and Chinese has no spaces to split on.
# So the index keeps a side copy of each Han run as overlapping bigrams (the CJKAnalyzer
# recipe, no dictionary), and a query word is turned into the same bigrams. shortcut: no
# word segmentation, so "学习机器" shares bigrams with "机器学习"; ranking, not the AND, absorbs it.
HAN = "[㐀-䶿一-鿿豈-﫿\U00020000-\U0002ebef]"
HAN_RE = re.compile(f"{HAN}+")
_HAN_OR_GLUED = re.compile(f"{HAN}+|(?<={HAN})[A-Za-z0-9_]+|[A-Za-z0-9_]+(?={HAN})")


@functools.cache
def _t2s() -> dict[int, str]:
    """OpenCC's Traditional -> Simplified single-character table (assets/han_t2s.txt), loaded
    once, on the first Han text. shortcut: character level only, so a regional word ("資料庫"
    vs "数据库") or a one-to-many character is not unified; a phrase table would."""
    lines = (Path(__file__).parent / "assets" / "han_t2s.txt").read_text("utf-8").splitlines()
    return {ord(p[0]): p[1] for p in lines if p[:1] != "#" and len(p) == 2}


def han_fold(run: str) -> str:
    """`run` with every Traditional character as its Simplified one."""
    return run.translate(_t2s())


def han_bigrams(run: str) -> list[str]:
    """A Han run's overlapping bigrams; a one-character run is its character."""
    return [run[i : i + 2] for i in range(len(run) - 1)] or [run]


def han_text(text: str) -> str:
    """The space-joined bigrams of every Han run in `text` (and the final character of each run
    as its own token, so a one-character query finds it), plus any Latin word glued to Han.
    '' for text without Han: English, Hindi and Malayalam rows add nothing."""
    if text.isascii() or not HAN_RE.search(text):
        return ""
    return " ".join(
        t
        for m in _HAN_OR_GLUED.findall(han_fold(text))
        for t in ([*han_bigrams(m), m[-1]] if HAN_RE.match(m) and len(m) > 1 else [m])
    )
