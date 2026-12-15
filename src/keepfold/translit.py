"""Romanised Hindi and Malayalam matching: Devanagari and Malayalam to Latin letters, then a
loose Latin "skeleton" both sides share, so "bharat ka itihas" meets "भारत का इतिहास" and
"biriyani" meets "ബിരിയാണി" (the index's phonetic arm, `index.PHON`). No dependency: a small
Brahmic-to-Latin table. Text should be `textnorm.normalize_for_search`ed first (NFC, atomic
chillus, one nta form, no nukta). Code points, not literals: marks are hard to tell apart.
"""

from __future__ import annotations

import functools
import re

from keepfold.loanwords import LOAN

_DEVA, _MLYM = 0x0900, 0x0D00
# consonants by their offset in the block (the two blocks share the Brahmic layout), each
# with an inherent a. Malayalam's own: ഴ zh (U+0D34), റ r (U+0D31), ഺ tt (U+0D3A).
_CONS = dict(
    zip(
        range(0x15, 0x3A),
        (
            "k kh g gh n ch chh j jh n t th d dh n t th d dh n n p ph b bh m y r r l l l v sh sh s "
            "h"
        ).split(),
        strict=True,
    )
)
_MCONS = {**_CONS, 0x19: "ng", 0x1E: "nj", 0x24: "th", 0x25: "th", 0x34: "zh", 0x3A: "tt"}
_SIGNS = {
    0x3E: "aa",
    0x3F: "i",
    0x40: "ii",
    0x41: "u",
    0x42: "uu",
    0x43: "ri",
    0x44: "rii",
    0x45: "e",
    0x46: "e",
    0x47: "e",
    0x48: "ai",
    0x49: "o",
    0x4A: "o",
    0x4B: "o",
    0x4C: "au",
    0x57: "au",
    0x62: "li",
    0x63: "lii",
}
_VOWELS = {
    0x04: "a",
    0x05: "a",
    0x06: "aa",
    0x07: "i",
    0x08: "ii",
    0x09: "u",
    0x0A: "uu",
    0x0B: "ri",
    0x0C: "li",
    0x0D: "e",
    0x0E: "e",
    0x0F: "e",
    0x10: "ai",
    0x11: "o",
    0x12: "o",
    0x13: "o",
    0x14: "au",
    0x60: "rii",
    0x61: "lii",
}
_MARKS = {0x01: "n", 0x02: "n", 0x03: "h"}  # candrabindu, anusvara, visarga (Malayalam's: m)
_CHILLU = {
    0x7A: "n",
    0x7B: "n",
    0x7C: "r",
    0x7D: "l",
    0x7E: "l",
    0x7F: "k",
    0x54: "m",
    0x55: "y",
    0x56: "l",
}
_MCLUSTER = {(0x28, 0x31): "nt", (0x31, 0x31): "tt", (0x19, 0x19): "ng", (0x1E, 0x1E): "nj"}
VIRAMA, SCHWA = 0x4D, "@"
INDIC = re.compile("[ऀ-ॿഀ-ൿ]")
_WORD = re.compile("[ऀ-ॣॱ-ॿ]+|[ഀ-ൣ൰-ൿ]+")


def _units(word: str, base: int) -> list[str]:
    """One word as units: a consonant, a vowel, or SCHWA (an inherent a)."""
    mal = base == _MLYM
    cons, out, k = _MCONS if mal else _CONS, [], 0
    while k < len(word):
        c = ord(word[k]) - base
        nxt = ord(word[k + 2]) - base if k + 2 < len(word) else -1
        if (
            mal
            and k + 1 < len(word)
            and ord(word[k + 1]) - base == VIRAMA
            and (c, nxt) in _MCLUSTER
        ):  # ന്റ nt, റ്റ tt, ങ്ങ ng, ഞ്ഞ nj
            out.append(_MCLUSTER[c, nxt])
            k += 2
            c = nxt
        elif c in cons:
            out.append(cons[c])
        else:
            if c in _VOWELS:
                out.append(_VOWELS[c])
            elif c in _MARKS:
                out.append("m" if mal and c == 0x02 else _MARKS[c])
            elif mal and c in _CHILLU:
                out.append(_CHILLU[c])
            k += 1
            continue
        k += 1
        s = ord(word[k]) - base if k < len(word) else -1
        if s in _SIGNS:
            out.append(_SIGNS[s])
            k += 1
        elif s == VIRAMA:
            k += 1
        else:
            out.append(SCHWA)
    return out


def _is_vowel(u: str) -> bool:
    return u == SCHWA or u[0] in "aeiou"


def _hindi_schwa(units: list[str]) -> list[str]:
    """Hindi drops the inherent a at a word's end and, right to left, between a vowel and
    consonant before it and a consonant and vowel after it (VC_CV): समझना samajhnaa,
    भारत bhaarat, बचपन bachpan."""
    u = units[:]
    if len(u) > 1 and u[-1] == SCHWA:
        u.pop()
    for k in range(len(u) - 3, 1, -1):
        if (
            u[k] == SCHWA
            and _is_vowel(u[k - 2])
            and not _is_vowel(u[k - 1])
            and not _is_vowel(u[k + 1])
            and _is_vowel(u[k + 2])
        ):
            del u[k]
    return u


@functools.lru_cache(maxsize=1 << 16)  # ~1 us a character; a vault repeats its words
def _latin(w: str) -> str:
    base = _MLYM if ord(w[0]) >= _MLYM else _DEVA
    u = _units(w, base)
    u = _hindi_schwa(u) if base == _DEVA else u
    latin = "".join(u).replace(SCHWA, "a") or " "
    # SQ3: a listed loanword also gets its English word (the sound alone says "retio" for radio)
    return f"{LOAN[w]} {latin}" if w in LOAN and fold(LOAN[w]) != fold(latin) else latin


@functools.lru_cache(maxsize=1 << 16)
def _skeleton(w: str) -> str:
    return fold(_latin(w))


def to_latin(text: str) -> str:
    """Devanagari and Malayalam words in Latin letters (ā as aa, retroflex and dental alike);
    other text is left as it is. Danda and other signs become spaces."""
    return _WORD.sub(lambda m: _latin(m[0]), text).translate({0x0964: " ", 0x0965: " "})


_H = re.compile("(?<=[b-df-gj-np-tv-z])h+")  # h after a consonant (kh, bh, th, sh, ch...)
_TWICE = re.compile(r"([a-z])\1+")
_TAIL = re.compile(r"(?<=[a-z])[aeu]+\b")  # Hindi's lost schwa, Malayalam's final u and e
# SEARCH5: in a word of 5+ letters once repeats are one, a y between letters and an e before a
# vowel (or such a y) are an i: biryani, biriyani and ബിരിയാണി meet as "biriani", video and
# वीडियो as "vitio". Not in shorter ones: क्या (kya), किया (kiya) and की (ki) would meet
_I = re.compile("(?<=[a-z])y(?=[a-z])|e(?=[aeiou]|y[a-z])")
_LONG = re.compile("[a-z]{5,}")
VARIANT_MIN = 4  # a shorter skeleton ("tat": that, data, date) is too common to match Latin words


def fold(text: str) -> str:
    """Latin text to its loose skeleton: lowercase; ksh x, ph f, zh l, ee i, oo u, h after a
    consonant dropped, w v, z j, d t; repeated letters once; in a word of 5+ letters, y
    between letters and e before a vowel i; a word's final a, e and u dropped ("kozhikode"
    and "kozhikkot" are both "kolikot"). Pure and idempotent."""
    s = (
        text.lower()
        .replace("ksh", "x")
        .replace("ph", "f")
        .replace("zh", "l")
        .replace("ee", "i")
        .replace("oo", "u")
    )
    s = _H.sub("", s).replace("w", "v").replace("z", "j").replace("d", "t")
    s = _LONG.sub(lambda m: _I.sub("i", m[0]), _TWICE.sub(r"\1", s))
    return _TAIL.sub("", _TWICE.sub(r"\1", s))


def skeleton(text: str) -> str:
    """`fold(to_latin(text))`: any text's phonetic skeleton."""
    return fold(to_latin(text))


# an ASCII letter run is a word, any other character a space: as bytes, translated and split,
# each word folded once (a vault repeats its words), ~0.03 us a character, 1/14 of folding the
# whole text. shortcut: an accented word splits ("Ångström": "ngstr"); harmless, as a stray
# skeleton matches only an absent word's identical one
_LETTERS = bytes(c if c < 128 and chr(c).isalpha() else 32 for c in range(256))


@functools.lru_cache(maxsize=1 << 16)
def _word_key(w: bytes) -> str:
    s = fold(w.decode())
    return s if len(s) >= VARIANT_MIN else ""


def columns(names: str, body: str) -> tuple[str, str, str, str]:
    """A page's phonetic row (`index.PHON`) from its normalised names (title, aliases) and
    body (headings, text): the skeletons of its Devanagari and Malayalam words in the names
    and in the body, of its Latin names, and (SEARCH5, for `index.phw`) each distinct skeleton
    of VARIANT_MIN+ letters of its body's ASCII words. The last two meet a query in script, and
    a Latin word only when the keyword arm finds no page for it (`semantic._phon_terms`)."""
    names_s, body_s = (
        " ".join(map(_skeleton, _WORD.findall(s))) if not s.isascii() and INDIC.search(s) else ""
        for s in (names, body)
    )
    words = dict.fromkeys(
        map(_word_key, dict.fromkeys(body.encode("ascii", "replace").translate(_LETTERS).split()))
    )
    words.pop("", None)
    return names_s, body_s, fold(_WORD.sub(" ", names)), " ".join(words)
