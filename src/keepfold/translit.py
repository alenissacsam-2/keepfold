"""Romanised matching for the Brahmic scripts: Devanagari, Bengali, Gurmukhi, Gujarati, Odia,
Tamil, Telugu, Kannada and Malayalam to Latin letters, then a loose Latin "skeleton" both sides
share, so "bharat ka itihas" meets "भारत का इतिहास" and "biriyani" meets "ബിരിയാണി" (the
index's phonetic arm, `index.PHON`). No dependency: one Brahmic-to-Latin table, as the nine
blocks share the ISCII layout (a letter sits at the same offset from its block's start), with a
few per-script overrides: Malayalam's and Gurmukhi's here, Bengali's, Tamil's and Telugu's in
their language packs (`script.translit`, read through `langpack`); Sinhala, whose block is
laid out its own way, has a table of its own; Assamese, in Bengali's block, reads on top of
Bengali's for a page that holds ৰ or ৱ; Meitei Mayek (Manipuri), no Brahmic block, has code of
its own (`_mtei_latin`), and Ol Chiki, Santali's alphabet, a letter table of its own
(`_olck_latin`). Text should be
`textnorm.normalize_for_search`ed first (NFC, atomic chillus, one nta form, no nukta). Code
points, not literals: marks are hard to tell apart.
"""

from __future__ import annotations

import functools
import itertools
import math
import re
import string
from typing import NamedTuple

from keepfold import langpack
from keepfold.loanwords import LOAN

_DEVA, _BENG, _GURM, _ODIA, _MLYM = 0x0900, 0x0980, 0x0A00, 0x0B00, 0x0D00
# consonants by their offset in the block (the blocks share the Brahmic layout), each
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
# Devanagari to Sinhala: ten whole blocks; Meitei Mayek (its letters and signs, not its
# cheikhei punctuation, digits or unassigned code points); and Ol Chiki
INDIC = re.compile(
    "[\u0900-\u0dff\uaae0-\uaaef\uaaf2-\uaaf6\uabc0-\uabea\uabec\uabed\u1c5a-\u1c7d]"
)
# each block's letters and signs, less its digits and punctuation (the danda U+0964-0970 too)
_BLOCK_LETTERS = (
    "\u0900-\u0963\u0971-\u097f",
    "\u0980-\u09e3\u09f0\u09f1",  # and Assamese ৰ ৱ, which `textnorm` folds to র ব
    "\u0a00-\u0a65\u0a70-\u0a7f",
    "\u0a80-\u0ae3\u0af9-\u0aff",
    "\u0b00-\u0b63\u0b71",  # and ୱ, which Odia writes after a virama (ଶ୍ୱ)
    "\u0b80-\u0be5",
    "\u0c00-\u0c63",
    "\u0c80-\u0ce3",
    "\u0d00-\u0d63\u0d70-\u0d7f",
    "\u0d80-\u0de5\u0df2\u0df3",  # Sinhala: its own layout, see `_SINH_BLOCK`
    "\uaae0-\uaaef\uaaf2-\uaaf6\uabc0-\uabea\uabec\uabed",  # Meitei Mayek: see `_mtei_latin`
    "\u1c5a-\u1c7d",  # Ol Chiki: an alphabet, see `_olck_latin`
)
_WORD = re.compile("|".join(f"[{r}]+" for r in _BLOCK_LETTERS))
# `_WORD` tries twelve branches at every character, 3x the time on Latin text: `_RUN` finds the
# Indic runs first (one character class), `_WORD` then cuts each into words, a word a block
_RUN = re.compile(INDIC.pattern + "+")


def _sub_words(repl, text: str) -> str:
    return _RUN.sub(lambda run: _WORD.sub(repl, run[0]), text)


def _words(text: str) -> list[str]:
    return [w for run in _RUN.findall(text) for w in _WORD.findall(run)]


class _Block(NamedTuple):
    """How one script reads, its tables keyed by offset from the block's start."""

    cons: dict[int, str]
    vowels: dict[int, str]
    signs: dict[int, str]
    marks: dict[int, str]
    standalone: dict[int, str]  # letters that take no vowel sign (Malayalam's chillus)
    cluster: dict[tuple[int, int], str]  # consonant, virama, consonant read as one sound
    schwa: str  # what an inherent vowel reads
    drop: bool  # drop it as Hindi does (see `_hindi_schwa`)
    both: bool  # and also read it in full, as Gujarati and Gurmukhi are typed both ways
    nukta: str  # the nukta of this block, taken out ("" where textnorm already does)
    choices: bool  # some letter has several readings
    virama: int = VIRAMA  # offset of the sign that kills the inherent vowel (Sinhala's al-lakuna)


_DEVA_BLOCK = _Block(_CONS, _VOWELS, _SIGNS, _MARKS, {}, {}, "a", True, False, "", False)
_MLYM_BLOCK = _Block(
    _MCONS, _VOWELS, _SIGNS, {**_MARKS, 0x02: "m"}, _CHILLU, _MCLUSTER, "a", False, False, "", False
)
# Gurmukhi's tippi (a nasal) and addak (doubles the next consonant, which `fold` does anyway)
_OWN = {_GURM: {0x70: "n", 0x71: ""}, _BENG: {0x70: "r", 0x71: "w"}}
# a tippi straight after a letter: Punjab's short a, typed a or u (ਪੰਜਾਬੀ "punjabi", "panjabi")
_OWN_SIGNS = {_GURM: {0x70: "an|un"}}
# Sinhala (U+0D80) is laid out its own way: vowels from 0x05, consonants from 0x1A with gaps,
# al-lakuna at 0x4A, signs from 0x4F. Its inherent a stays (Sinhala drops none), the anusvara is
# n as in Hindi, the prenasalised ඟ ඬ ඳ ඹ read ng nd nd mb, and ZWJ (dropped by textnorm, and
# skipped here) joins a conjunct without changing its sound. A long ē and ō read e and o, as in
# the base map, so Singlish "ee" (folded to i) does not meet them.
_SINH = 0x0D80
_SINH_BLOCK = _Block(
    dict(
        zip(
            [*range(0x1A, 0x32), *range(0x33, 0x3C), 0x3D, *range(0x40, 0x47)],
            (
                "k kh g gh ng ng ch chh j jh ny gn nj t th d dh n nd th th d dh n "
                "nd p ph b bh m mb y r l v sh sh s h l f"
            ).split(),
            strict=True,
        )
    ),
    dict(
        zip(
            range(0x05, 0x17),
            "a aa ae ae i ii u uu ri rii li lii e e ai o o au".split(),
            strict=True,
        )
    ),
    dict(
        zip(
            [*range(0x4F, 0x55), 0x56, *range(0x58, 0x60), 0x72, 0x73],
            "aa ae ae i ii u uu ri e e ai o o au li rii lii".split(),
            strict=True,
        )
    ),
    {0x01: "n", 0x02: "n", 0x03: "h"},
    {},  # no standalone letters
    {},  # no cluster read as one sound
    "a",  # the inherent vowel
    False,  # none dropped
    False,  # nor read both ways
    "",  # no nukta
    False,  # one reading a letter
    0x4A,  # al-lakuna
)


_LATE_CONS = {(_ODIA, 0x71), (_BENG, 0x70), (_BENG, 0x71)}  # consonants past the usual range


def _kind(off: int, base: int) -> int:
    """The table of `_Block` (as an index into its fields) a letter at this offset belongs to."""
    if off < 4:
        return 3  # marks
    if off < 0x15 or off in (0x60, 0x61):
        return 1  # vowels
    if off <= 0x3A or 0x58 <= off <= 0x5F or (base, off) in _LATE_CONS:
        return 0  # consonants (Odia's ୱ and Assamese ৰ ৱ too)
    if off <= 0x4C or off in (0x57, 0x62, 0x63):
        return 2  # vowel signs
    return 4


def _pack_translit(base: int) -> dict:
    """The `script.translit` of the pack whose `script.brahmic_base` is this block, or {}."""
    for code in langpack.codes():
        script = langpack.load(code).get("script", {})
        if "brahmic_base" in script and int(script["brahmic_base"], 16) == base:
            return script.get("translit", {})
    return {}


_BLOCKS = {_DEVA: _DEVA_BLOCK, _MLYM: _MLYM_BLOCK, _SINH: _SINH_BLOCK}  # the others on first use


def _block(base: int) -> _Block:
    """The reading of the block at `base`, made on first use."""
    return _BLOCKS.setdefault(base, _make_block(base, _pack_translit(base)))


def _make_block(base: int, pack: dict) -> _Block:
    """The shared tables, then the block's own overrides and those of `pack` (a `script.translit`:
    code point -> a reading, or a list of readings that all spell the letter: Tamil's one க is k,
    g or h; `clusters`: a consonant, virama and consonant, as `"0995+09B7"`, read as one)."""
    tables = [dict(_CONS), dict(_VOWELS), dict(_SIGNS), dict(_MARKS), {}]
    own = {
        **_OWN.get(base, {}),
        **{int(k, 16) - base: v for k, v in pack.get("overrides", {}).items()},
    }
    for off, reading in own.items():
        tables[_kind(off, base)][off] = reading if isinstance(reading, str) else "|".join(reading)
    tables[2].update(_OWN_SIGNS.get(base, {}))
    vowel, _, rule = pack.get("schwa", "a").partition("-")
    clusters = {
        tuple(int(c, 16) - base for c in k.split("+")): "|".join(v) if isinstance(v, list) else v
        for k, v in pack.get("clusters", {}).items()
    }
    return _Block(
        *tables,
        clusters,
        vowel,
        rule in ("drop", "both"),
        rule == "both",
        chr(base + 0x3C),
        any("|" in r for t in tables for r in (*t.values(), *clusters.values(), vowel)),
    )


# Assamese is written in the Bengali block, which `_BLOCKS` reads as Bengali. A page that holds ৰ
# or ৱ is Assamese, and its Bengali-block words read with the `as` pack's `script.translit` over
# Bengali's: শ ষ স x or s, the inherent vowel and অ o or a, ৱ w or b, ক্ষ kh, ks or x, and the
# letters Bengali drops its nukta from (য় ড় ঢ়) kept. The nukta forms are NFC-decomposed in text.
ASSAMESE = re.compile("[\u09f0\u09f1]")
_NUKTA_FORMS = {"\u09af\u09bc": "\u09df", "\u09a1\u09bc": "\u09dc", "\u09a2\u09bc": "\u09dd"}
_NUKTA_RE = re.compile("|".join(_NUKTA_FORMS))


def assamese(*texts: str) -> bool:
    """Whether any of the (raw, not `normalize_for_search`ed) texts holds ৰ or ৱ."""
    return any(not t.isascii() and ASSAMESE.search(t) for t in texts)


@functools.cache
def _assamese_block() -> _Block:
    bn, mine = _pack_translit(_BENG), langpack.load("as")["script"]["translit"]
    pack = {**bn, **mine, "overrides": {**bn.get("overrides", {}), **mine["overrides"]}}
    return _make_block(_BENG, pack)._replace(nukta="")


def _units(word: str, base: int, blk: _Block) -> list[str]:
    """One word as units: a consonant, a vowel, or SCHWA (an inherent a); a unit of several
    readings is `a|b`."""
    cons, vowels, signs, marks, standalone, cluster = blk[:6]
    virama = blk.virama
    out, k = [], 0
    while k < len(word):
        c = ord(word[k]) - base
        nxt = ord(word[k + 2]) - base if k + 2 < len(word) else -1
        if (
            cluster
            and k + 1 < len(word)
            and ord(word[k + 1]) - base == virama
            and (c, nxt) in cluster
        ):  # ന്റ nt, റ്റ tt, ങ്ങ ng, ഞ്ഞ nj
            out.append(cluster[c, nxt])
            k += 2
            c = nxt
        elif c in cons:
            out.append(cons[c])
        else:
            if c in vowels:
                out.append(vowels[c])
            elif c in marks:
                out.append(marks[c])
            elif standalone.get(c):  # not the addak (""), which `fold` doubles anyway
                out.append(standalone[c])
            k += 1
            continue
        k += 1
        s = ord(word[k]) - base if k < len(word) else -1
        if s in signs:
            out.append(signs[s])
            k += 1
        elif s == virama:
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


_MAX_SPELLINGS = 12
_MAX_ASSAMESE = 48  # an Assamese word has a choice at most letters (x or s, o or a, w or b)


def _spellings(units: list[str], limit: int = _MAX_SPELLINGS) -> list[str]:
    """Every spelling of units some of which are `a|b|c` choices. A doubled letter (Tamil க்க) is
    the first reading twice. Past `limit`, only the first and the second reading of every
    choice. shortcut: a long word with many choices keeps two spellings, so "ganapathi" meets
    கணபதி but a spelling mixing voiced and voiceless letters in a long word may not."""
    pools = [u.split("|") for u in units]
    for i in range(1, len(pools)):
        if units[i] == units[i - 1] and len(pools[i]) > 1:
            pools[i - 1] = pools[i] = pools[i][:1]
    if math.prod(map(len, pools)) <= limit:
        return list(map("".join, itertools.product(*pools)))
    return ["".join(p[min(j, len(p) - 1)] for p in pools) for j in (0, 1)]


def _spell(units: list[str], blk: _Block) -> str:
    """The units as Latin letters: a letter with several readings makes a word of each spelling."""
    limit = _MAX_SPELLINGS
    if "|" in blk.schwa:  # Assamese's inherent vowel is typed o or a: one more choice each
        units, limit = [blk.schwa if u == SCHWA else u for u in units], _MAX_ASSAMESE
    latin = " ".join(_spellings(units, limit)) if blk.choices else "".join(units)
    return latin.replace(SCHWA, blk.schwa) or " "


# Meitei Mayek (Manipuri): U+ABC0-ABED and the extension U+AAE0-AAF6, laid out its own way, so
# it has code of its own. Each consonant letter has an inherent a (ꯀ ka); a vowel sign takes its
# place (ꯀꯥ kaa); the lonsum letters ꯛ ꯜ ꯝ ꯞ ꯟ ꯠ ꯡ ꯢ close a syllable (k l m p n t ng i) and
# take no vowel; the nung ꯪ is "ang"; the apun iyek (the virama) kills the inherent a of the
# letter before it (ꯀ꯭ꯋꯥꯛ kwaak). ꯑ (atiya) carries a bare vowel: ꯑ a, ꯑꯣ o. Letter values and
# sign names: the Meitei script article of Wikipedia and Wiktionary's `Module:Mtei-translit`
# (aspirates kh th ph gh bh dh jh as in its table; ꯆ ch, which it writes c; ꯥ aa, its ā). Lay
# usage, as in Wikivoyage's Manipuri phrasebook: Manipur, Imphal, Kangla, Sagolsen, "Nga-see"
# (ꯉꯁꯤ ngasi). The nung is "ng" there, where Wiktionary writes ṃ. Wiktionary's ʼ (the glottal
# onset of ꯑ ꯏ ꯎ) is dropped. shortcut: one reading a letter; Manipuri spells a stop voiced or
# voiceless by position (ꯂꯩꯄꯥꯛ and ꯂꯩꯕꯥꯛ, both "leibak"; ꯁꯀꯣꯜ and ꯁꯒꯣꯜ), so a Latin
# spelling with the other one misses: give k g, p b choices as Tamil's க has, if a pack's
# bench shows it.
_MT_CONS = dict(
    zip(
        [*range(0xABC0, 0xABCE), 0xABD0, *range(0xABD2, 0xABDB), *range(0xAAE2, 0xAAEB)],
        (
            "k s l m p n ch t kh ng th w y h ph g jh r b j d gh dh bh ch ny t th d dh n sh sh"
        ).split(),
        strict=True,
    )
)
_MT_CONS[0xABD1] = ""  # atiya: the carrier of a vowel
# letters and signs that end a syllable or stand alone: lonsum k l m p n t ng i, the vowel
# letters ꯎ ꯏ ꫠ ꫡ, the visarga
_MT_PLAIN = {
    **dict(zip(range(0xABDB, 0xABE3), "k l m p n t ng i".split(), strict=True)),
    0xABCE: "u",
    0xABCF: "i",
    0xAAE0: "e",
    0xAAE1: "o",
    0xAAF5: "h",
}
_MT_SIGNS = {
    **dict(zip(range(0xABE3, 0xABEB), "o i aa e ou u ei ang".split(), strict=True)),
    0xAAEB: "ii",
    0xAAEC: "uu",
    0xAAED: "aai",
    0xAAEE: "au",
    0xAAEF: "au",
}
_MT_VIRAMA = (0xABED, 0xAAF6)  # the apun iyek; the lum iyek, anji and repetition marks read nothing
MEITEI = re.compile("[\uaae0-\uaaff\uabc0-\uabff]")  # the Meitei Mayek block and its extension


def _mtei_latin(word: str) -> str:
    """One Meitei Mayek word in Latin letters (see above). An a is the inherent vowel of a
    consonant that no sign, lonsum letter or virama followed; the last one `fold` drops."""
    out, bare = [], False  # bare: the last letter still has its inherent a
    for c in map(ord, word):
        if c in _MT_SIGNS:
            out.append(_MT_SIGNS[c])
            bare = False
        elif c in _MT_VIRAMA:
            bare = False
        elif c in _MT_CONS or c in _MT_PLAIN:
            if bare:
                out.append("a")
            out.append(_MT_CONS.get(c) or _MT_PLAIN.get(c, ""))
            bare = c in _MT_CONS
    return "".join(out + ["a"] * bare) or " "


# Ol Chiki (U+1C5A-1C7D), the script of Santali, is an alphabet: a letter is one sound, there is
# no inherent vowel and no virama, so it has none of the `_Block` machinery. It reads as Zide's
# romanisation of Santali, the Roman Santali (as Wikipedia's "Ol Chiki script" table and
# Wiktionary's Santali transliteration give it), ASCII only and with its dots and hooks left
# off, as a student types it. A sound typed more than one way is a choice (`a|b`, see
# `_spellings`): the nasal ny of ᱧ (iny, in), ᱲ r or l (santari, santali), the nasal marks
# (enga, ega), and a final stop, which is voiceless in speech and typed either way (ᱫᱟᱜ dag or
# dak, ᱵᱚᱦᱚᱜ bohog or bohok).
_OLCK = 0x1C00
_OLCK_LETTERS = {
    0x1C5A: "o",  # ᱚ ɔ (Zide's ọ)
    0x1C5B: "t",  # ᱛ
    0x1C5C: "g",  # ᱜ
    0x1C5D: "ng",  # ᱝ
    0x1C5E: "l",  # ᱞ
    0x1C5F: "a",  # ᱟ
    0x1C60: "k",  # ᱠ
    0x1C61: "j",  # ᱡ
    0x1C62: "m",  # ᱢ
    0x1C63: "w",  # ᱣ
    0x1C64: "i",  # ᱤ
    0x1C65: "s",  # ᱥ
    0x1C66: "h",  # ᱦ
    0x1C67: "ny|n",  # ᱧ ñ
    0x1C68: "r",  # ᱨ
    0x1C69: "u",  # ᱩ
    0x1C6A: "c",  # ᱪ (typed c or ch: `fold` drops the h)
    0x1C6B: "d",  # ᱫ
    0x1C6C: "n",  # ᱬ ṇ
    0x1C6D: "y",  # ᱭ
    0x1C6E: "e",  # ᱮ
    0x1C6F: "p",  # ᱯ
    0x1C70: "d",  # ᱰ ḍ
    0x1C71: "n",  # ᱱ
    0x1C72: "r|l",  # ᱲ ṛ
    0x1C73: "o",  # ᱳ
    0x1C74: "t",  # ᱴ ṭ
    0x1C75: "b",  # ᱵ
    0x1C76: "w",  # ᱶ w̃
    0x1C77: "h",  # ᱷ aspirates the consonant before it (kh, th), which `fold` drops
    0x1C78: "n|",  # ᱸ mu ttuddag: nasalises the vowel before it, often not typed
    0x1C79: "",  # ᱹ gaahlaa ttuddaag: changes the vowel (ᱟᱹ ə, ᱮᱹ ɛ), has no letter of its own
    0x1C7A: "n|",  # ᱺ mu-gaahlaa ttuddaag: both
    0x1C7B: "",  # ᱻ relaa: lengthens the vowel, and `fold` joins a doubled letter
    0x1C7C: " |",  # ᱼ phaarkaa: joins a suffix (ᱥᱮᱛᱟᱼᱠᱤᱱ seta-kin) or guards a glottal stop
    0x1C7D: "",  # ᱽ ahad: ends a glottalised stop (a ʼ in Latin)
}
# a letter at the end of a word reads as it is typed there, g or k, j or c, b or p, and y after a
# vowel as y, i or e (ᱚᱠᱚᱭ okoy, okoi, okoe)
_OLCK_FINAL = {0x1C5C: "g|k", 0x1C61: "j|c", 0x1C75: "b|p", 0x1C6D: "y|i|e"}


def _olck_units(word: str) -> list[str]:
    """One Ol Chiki word as units (a letter's reading, `a|b` where it has several)."""
    out = []
    for k, c in enumerate(word):
        code = ord(c)
        last = code in _OLCK_FINAL and all(ord(x) > 0x1C77 for x in word[k + 1 :])  # modifiers only
        out.append(_OLCK_FINAL[code] if last else _OLCK_LETTERS[code])
    return out


def _olck_latin(word: str) -> str:
    """An Ol Chiki word in Latin letters, one word for each way it is typed."""
    spellings = dict.fromkeys(_spellings(_olck_units(word)))
    return " ".join(spellings).strip() or " "


@functools.lru_cache(maxsize=1 << 16)  # ~1 us a character; a vault repeats its words
def _latin(w: str, assam: bool = False) -> str:
    if MEITEI.match(w):  # Ol Chiki (U+1C5A) is in no Meitei block and reads in the try
        return _mtei_latin(w)
    base = ord(w[0]) & ~0x7F  # a block is 128 code points
    try:
        blk = _BLOCKS[base]
    except KeyError:
        if base == _OLCK:
            return _olck_latin(w)
        blk = _block(base)
    if assam and base == _BENG:
        blk, w = _assamese_block(), _NUKTA_RE.sub(lambda m: _NUKTA_FORMS[m[0]], w)
    u = _units(w.replace(blk.nukta, "") if blk.nukta else w, base, blk)
    latin = _spell(_hindi_schwa(u) if blk.drop else u, blk)
    if blk.both:  # a speaker drops the a or says it: "amdavad" and "vadodara" both meet
        more = {}
        for x in _spell(u, blk).split():
            more.setdefault(fold(x), x)
        have = {fold(x) for x in latin.split()}
        latin = " ".join([latin, *(x for f, x in more.items() if f not in have)])
    # a listed loanword also gets its English word (the sound alone says "retio" for radio)
    return f"{LOAN[w]} {latin}" if w in LOAN and fold(LOAN[w]) != fold(latin) else latin


@functools.lru_cache(maxsize=1 << 16)
def _skeleton(w: str, assam: bool = False) -> str:
    """A page word's stored skeleton. A Meitei word of under VARIANT_MIN letters ("ni", "fi", "t":
    its words are one or two syllables) is left out of the sound column, where it would meet the
    same few letters of every other language's query."""
    skeleton = fold(_latin(w, assam))
    return skeleton if not MEITEI.match(w) or len(skeleton) >= VARIANT_MIN else ""


_PUNCT = dict.fromkeys((0x0964, 0x0965, 0x1C7E, 0x1C7F), " ")  # danda, double danda, mucaad


def to_latin(text: str, assamese: bool = False) -> str:
    """Words of the nine Brahmic blocks, Sinhala and Ol Chiki in Latin letters (ā as aa, retroflex
    and dental alike; a letter of several sounds, as Tamil's க, gives one word per sound); other
    text is left as it is. Danda, mucaad and other signs become spaces. `assamese`: the
    Bengali-block words read as Assamese (see `_assamese_block`)."""
    return _sub_words(lambda m: _latin(m[0], assamese), text).translate(_PUNCT)


_H = re.compile("(?<=[b-df-gj-np-tv-z])h+")  # h after a consonant (kh, bh, th, sh, ch...)
_TWICE = re.compile(r"([a-z])\1+")
_TAIL = re.compile(r"(?<=[a-z])[aeu]+\b")  # Hindi's lost schwa, Malayalam's final u and e
# in a word of 5+ letters once repeats are one, a y between letters and an e before a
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


def skeleton(text: str, assamese: bool = False) -> str:
    """`fold(to_latin(text, assamese))`: any text's phonetic skeleton."""
    return fold(to_latin(text, assamese))


# The consonant key: Urdu, Hindi and Roman spellings of one word share it (کتاب, किताब and kitab
# are "ktb"), as Urdu leaves short vowels out and every script spells the long ones its own way.
KEY_MARK = "0"  # no skeleton or phw word holds a digit, so a stored key never meets one
# Persian, Arabic and Arabizi keys carry their own mark: a query that meets Urdu keys ("0": a
# Devanagari word, Roman Urdu, an Urdu word in phw) never sees them, and Urdu pages keep theirs
ARABIC_MARK = "1"
KEY_MIN = 3  # a shorter key meets too many words
# Latin words of 4+ letters in the bench vocabulary merge 12 true and 6 false, 3 letters ~1/3 true
KEY_SURE = 4
# Sindhi's and Kashmiri's own letters. No Arabic, Persian or Urdu text holds one, and a page or
# query in either language is gated and keyed as an Urdu one is (`URDU`): its words meet `KEY_MARK`
# keys, and no `ARABIC_MARK` ones.
_SINDHI, _KASHMIRI = langpack.OWN_LETTERS["sd"], langpack.OWN_LETTERS["ks"]
SINDHI = re.compile(f"[{_SINDHI}]")
KASHMIRI = re.compile(f"[{_KASHMIRI}]")
# letters Arabic and Persian never write: Urdu's, Sindhi's and Kashmiri's; the page gate
URDU = re.compile(f"[ٹڈڑںھہےۃ{_SINDHI}{_KASHMIRI}]")
ARABIC_WORD = re.compile("[ؠ-غف-يٱ-ۓ]+")  # from U+0620, Kashmiri's yeh
_ARABIC = {
    c: reading
    for letters, reading in (
        ("ا", "a"),
        ("ب", "b"),
        ("پ", "p"),
        ("تٹط", "t"),
        ("ثسص", "s"),
        ("ج", "j"),
        ("چ", "ch"),
        ("ح", "h"),
        ("خ", "kh"),
        ("دڈ", "d"),
        ("ذزضظژ", "z"),
        ("ر", "r"),
        ("ڑ", "r|d"),  # larka and ladka
        ("ش", "sh"),
        ("غ", "gh"),
        ("ف", "f"),
        ("قک", "k"),
        ("گ", "g"),
        ("ل", "l"),
        ("م", "m"),
        ("نں", "n"),
        ("ھ", "h"),
        ("ؤ", "o"),
        ("ۓے", "e"),
        ("ۃة", "t"),
        ("ۂ", "a"),
        ("ہه", "h"),
    )
    for c in letters
}  # any other letter (ain, hamza, Pashto letters) reads as nothing
# Sindhi: the letter plus h for the aspirates and breathy letters (Wikipedia "Sindhi alphabet", IPA
# column), the implosives ٻ ڏ ڄ ڳ as the plain stops, ڃ ny, ڱ ng, ڙ r. Kashmiri: each vowel letter
# one vowel (Wikipedia "Kashmiri alphabet", Wiktionary Module:ks-translit); a vowel after the
# first letter does not count in a key. Their vowel signs ٔ ٕ ٖ ٗ ٚ ٛ ٟ are dropped by textnorm.
_ARABIC |= {
    c: reading
    for letters, reading in (
        ("ٻ", "b"),
        ("ڀ", "bh"),
        ("ٺٿ", "th"),
        ("ٽ", "t"),
        ("ڄ", "j"),
        ("ڃ", "ny"),
        ("ڇ", "chh"),
        ("ڊڏ", "d"),
        ("ڌڍ", "dh"),
        ("ڙ", "r"),
        ("ڦ", "ph"),
        ("ڪ", "k"),
        ("ڳ", "g"),
        ("ڱ", "ng"),
        ("ڻ", "n"),
        ("ڽ", "a"),
        ("ٲ", "a"),
        ("ٳ", "u"),
        ("ۄۆ", "o"),
        ("ێ", "e"),
        ("ۍ", "i"),
        ("ؠ", "y"),
    )
    for c in letters
}
_READINGS = {"": _ARABIC, "sd": _ARABIC, "ks": {**_ARABIC, "ژ": "z|ts"}}  # by `arabic_mode`
_VOWELS_AFTER_FIRST = str.maketrans("", "", "aeiouyv")


def arabic_mode(text: str) -> str:
    """How a page's or query's Arabic-script words are read: "sd" when it holds a Sindhi letter,
    "ks" for a Kashmiri one (both: "ks"), else "". The mode adds readings, never takes one away:
    a Sindhi ه after a letter is "h" (breathy: گه gh, ڏينهن dinh) as well as "ah", and a Kashmiri
    ژ is "ts" as well as "z"; so a word typed without a letter of its language, in a query, still
    meets the page's keys. shortcut: ک plus ش reads "ksh", which `fold` makes x, so کشمیر keys
    "xmr" and a Latin "kashmir" misses it (Urdu does too); the rule is shared, change it with
    its tests."""
    return "ks" if KASHMIRI.search(text) else "sd" if SINDHI.search(text) else ""


def _reading(c: str, i: int, last: bool, mode: str = "") -> str:
    """One Urdu letter's reading, `i` letters into its word. و and ی are a consonant first and a
    vowel after; ہ and ح after the first letter read "ah", a final ہ "a": a plain "h" after a
    consonant would be dropped by `fold` (نہاری is nhr, not nr)."""
    if c == "و":
        return "o" if i else "v"
    if c == "ی":
        return "i" if i else "y"
    if i and c in "ہهح":
        return _h_reading(c, last, mode)
    return _READINGS[mode].get(c, "")


def _h_reading(c: str, last: bool, mode: str) -> str:
    """ہ ه ح after a word's first letter; Sindhi's ه also follows its breathy letters (گه)."""
    if mode and c == "ه" and not last:
        return "h|ah"
    return "a" if last and c != "ح" else "ah"


def _arabic_readings(w: str, mode: str = "") -> list[str]:
    """The Latin readings of an Urdu word (several when a letter has two sounds); `mode` as in
    `arabic_mode`."""
    out = [""]
    for i, c in enumerate(w):
        out = [o + r for o in out for r in _reading(c, i, i == len(w) - 1, mode).split("|")]
    return out


@functools.lru_cache(maxsize=1 << 16)
def cons_key(skel: str) -> str:
    """The consonant key of one folded skeleton word: q is k, a leading vowel and every vowel
    (and y, v) after the first letter dropped, repeats once."""
    s = skel.replace("q", "k").lstrip("aeiou")
    return _TWICE.sub(r"\1", s[:1] + s[1:].translate(_VOWELS_AFTER_FIRST))


@functools.lru_cache(maxsize=1 << 16)
def arabic_keys(w: str, mode: str = "") -> tuple[str, ...]:
    """The distinct keys of KEY_MIN+ letters of an Urdu word (one per reading); `mode` as in
    `arabic_mode`: a page's, never a query word's, which the page's extra readings meet."""
    keys = dict.fromkeys(cons_key(fold(r)) for r in _arabic_readings(w, mode))
    return tuple(k for k in keys if len(k) >= KEY_MIN)


# English spellings Roman Urdu borrows whole: school, operation, package, cricket (the steps
# touch only the key, never a skeleton)
_ENGLISH = tuple(
    (re.compile(pattern), sub)
    for pattern, sub in (("^sch", "sk"), ("tion$", "shan"), ("d?ge$", "j"), ("c(?!h)", "k"))
)


def latin_key(word: str) -> str:
    """The consonant key of a Latin word."""
    w = word.lower()
    for pattern, sub in _ENGLISH:
        w = pattern.sub(sub, w)
    return cons_key(fold(w))


# an ASCII letter run is a word, any other character a space: as bytes, translated and split,
# each word folded once (a vault repeats its words), ~0.03 us a character, 1/14 of folding the
# whole text. shortcut: an accented word splits ("Ångström": "ngstr"); harmless, as a stray
# skeleton matches only an absent word's identical one
_LETTERS = bytes(c if c < 128 and chr(c).isalpha() else 32 for c in range(256))


@functools.lru_cache(maxsize=1 << 16)
def _word_key(w: bytes) -> str:
    s = fold(w.decode())
    return s if len(s) >= VARIANT_MIN else ""


@functools.cache
def _roman_urdu_words() -> frozenset[bytes]:
    """Urdu's own Latin-letter words (`langpack.roman_own`), as typed in lower case and with a
    capital. shortcut: a word in any other case (all capitals) does not show a page is Roman
    Urdu; pages that write one that way hold others."""
    own = langpack.roman_own("ur")
    return frozenset(w.encode() for word in own for w in (word, word.capitalize()))


@functools.lru_cache(maxsize=1 << 16)
def _roman_key(w: bytes) -> str:
    """The stored key (`KEY_MARK` first) of a Latin word of a Roman Urdu page, or ""."""
    key = latin_key(w.decode())
    return KEY_MARK + key if len(key) >= KEY_MIN else ""


def _urdu_keys(s: str) -> str:
    mode = arabic_mode(s)
    return " ".join(KEY_MARK + k for w in ARABIC_WORD.findall(s) for k in arabic_keys(w, mode))


def arabic_forms(w: str) -> list[str]:
    """An Arabic-script word and what its writers leave out: a leading article ال ("الكتاب" is
    also "كتاب") and a final ة (written ه or a in Latin letters, "madrasa" for "مدرسة")."""
    out = [w]
    if w.startswith("ال") and len(w) > 3:
        out.append(w[2:])
    return out + [f[:-1] for f in out if f.endswith("ة")]


@functools.lru_cache(maxsize=1 << 16)
def _persian_word_keys(w: str) -> tuple[str, ...]:
    return tuple(ARABIC_MARK + k for f in arabic_forms(w) for k in arabic_keys(f))


def _persian_keys(s: str) -> list[str]:
    """The keys (`ARABIC_MARK` first) of a text's Arabic-script words, each with its forms."""
    return [k for w in dict.fromkeys(ARABIC_WORD.findall(s)) for k in _persian_word_keys(w)]


# Arabizi: Arabic typed in Latin letters, digits for the letters Latin lacks (7 ح, 5 خ, 8 غ, 9 ق,
# 6 ط; 2 ء and 3 ع are not read, as the table reads ء and ع). A word of 3+ letters whose digits
# are each followed by a letter and none is 0, 1 or 4: tech tokens end in a digit (mp3, web3,
# utf8, html5), hold 0, 1 or 4 (h264, covid19, cs101, a11y, i18n) or have under 3 letters
# (b2b, k8s, 3d, 2fa, 2nd, 7pm). shortcut: a word that ends in a digit ("mashro3", "sa7") and
# 3' and 7' (غ, خ: a query's tokens drop the quote) get no key; a word like "7zip" does.
_ARABIZI = re.compile("(?=.*[2356-9])(?:[A-Za-z]|[2356-9](?=[A-Za-z]))+")
_SHAPE_OF = {
    **dict.fromkeys(string.ascii_letters.encode(), ord("a")),
    **dict.fromkeys(b"2356789", ord("d")),
    **dict.fromkeys(b"014", ord("n")),
}
_SHAPE = bytes(_SHAPE_OF.get(c, 32) for c in range(256))  # `_arabizi_keys`; any other: a space
_ARABIZI_DIGITS = str.maketrans(
    {"2": "", "3": "", "5": "kh", "6": "t", "7": "ah", "8": "gh", "9": "q"}
)
# Persian and Arabic do not read a final ه or ة after a vowel: "daneshgah" is "دانشگاه"
_SILENT_H = re.compile("(?<=[aeiou])h$")


def is_arabizi(word: str) -> bool:
    """Whether a Latin word is Arabizi: it has digits read as Arabic letters (see above)."""
    return _ARABIZI.fullmatch(word) is not None and sum(map(str.isalpha, word)) >= 3


def _reading_key(reading: str) -> str:
    return cons_key(fold(_SILENT_H.sub("", reading)))


@functools.lru_cache(maxsize=1 << 16)
def latin_arabic_keys(word: str) -> tuple[str, ...]:
    """The keys of KEY_MIN+ letters of a Latin word read as Persian or Arabic (Finglish or
    Arabizi): the word, and the word less a leading `el` or `al`, the article. Its digits read
    as the page side reads their letters (7 as "ah": ح after the first letter reads "ah")."""
    w = word.lower().translate(_ARABIZI_DIGITS)
    keys = dict.fromkeys(map(_reading_key, (w, w[2:] if w[:2] in ("el", "al") else w)))
    return tuple(k for k in keys if len(k) >= KEY_MIN)


@functools.lru_cache(maxsize=1 << 16)
def _arabizi_word_keys(word: str) -> tuple[str, ...]:
    return tuple(ARABIC_MARK + k for k in latin_arabic_keys(word)) if is_arabizi(word) else ()


def _arabizi_keys(text: str, raw: bytes | None = None) -> list[str]:
    """The keys (`ARABIC_MARK` first) of a text's Arabizi words. As bytes (`raw`: the text, a byte
    a character) a letter is "a", an Arabizi digit "d", another digit "n", anything else a space,
    and only the words around a "da" are looked at: most pages have none, and a scan of every
    word, or a regex over the text, costs 50%."""
    shape = (text.encode("ascii", "replace") if raw is None else raw).translate(_SHAPE)
    keys, i = {}, shape.find(b"da")
    while i >= 0:
        end = shape.find(b" ", i)
        if end < 0:
            end = len(shape)
        keys.update(dict.fromkeys(_arabizi_word_keys(text[shape.rfind(b" ", 0, i) + 1 : end])))
        i = shape.find(b"da", end)
    return list(keys)


def _arabic_keys(names: str, body: str, raw: bytes) -> list[str]:
    """The `ARABIC_MARK` keys a page stores in `phw`: its Arabizi words' (`raw`: the body as
    bytes) and, when no text of it holds an Urdu-only letter (an Urdu page keeps `KEY_MARK` keys
    alone), its Persian and Arabic words'. In `phw`, not the phon columns: a column's average
    length moves every page's score, and phw's is that of all the Latin words."""
    keys = _arabizi_keys(names) + _arabizi_keys(body, raw)
    texts = [t for t in (names, body) if not t.isascii()]
    if not texts or not any(map(ARABIC_WORD.search, texts)) or any(map(URDU.search, texts)):
        return keys
    return keys + [k for t in texts for k in _persian_keys(t)]


_DEVANAGARI = re.compile(f"[{_BLOCK_LETTERS[0]}]")  # not the danda, which Bengali text uses too


@functools.lru_cache(maxsize=1 << 16)
def _mark(skeleton: str) -> str:
    """The stored key of one skeleton word, `0` first, or "" when shorter than KEY_MIN."""
    key = cons_key(skeleton)
    return KEY_MARK + key if len(key) >= KEY_MIN else ""


def _deva_keys(skeletons: str) -> list[str]:
    """The distinct keys of a Devanagari text's skeletons. They come from the joined skeletons,
    in C-level passes: a scan of the words as well costs 30-60% more. shortcut: a page with
    Devanagari and Malayalam gets the Malayalam words' keys too (harmless, they meet only an
    Arabic or Latin word's key); split them if it matters."""
    keys = dict.fromkeys(map(_mark, skeletons.split()))
    keys.pop("", None)
    return list(keys)


def _column(s: str, assam: bool = False) -> tuple[str, list[str]]:
    """The Brahmic skeletons of one normalised text (its Bengali-block words read as Assamese when
    `assam`), then (if it has an Urdu-only letter) the keys of its Arabic-script words; and a
    Devanagari text's keys (for `phw`)."""
    if s.isascii():
        return "", []
    skel = functools.partial(_skeleton, assam=True) if assam else _skeleton
    skeletons = " ".join(filter(None, map(skel, _words(s)))) if INDIC.search(s) else ""
    keys = _deva_keys(skeletons) if skeletons and _DEVANAGARI.search(s) else []
    if URDU.search(s):
        skeletons = " ".join(filter(None, (skeletons, _urdu_keys(s))))
    return skeletons, keys


def columns(names: str, body: str, assam: bool = False) -> tuple[str, str, str, str]:
    """A page's phonetic row (`index.PHON`) from its normalised names (title, aliases) and
    body (headings, text): the skeletons of its Devanagari and Malayalam words in the names
    and in the body, and the keys of an Urdu page's words (`0` and the key) or of a Persian or
    Arabic page's (`1` and the key), of its Latin names, and (for `index.phw`) each distinct
    skeleton of VARIANT_MIN+ letters of its body's ASCII words, then the keys of its Devanagari
    words, so an Urdu query finds a Hindi page, of its Arabizi words (`1`), and, when it holds a
    word of Urdu's own (`langpack.roman_own`), of its Latin words (`0`: a Roman Urdu page).
    The last two meet a query in script, and a Latin word only when the keyword arm finds no
    page for it (`semantic._phon_terms`). `assam`: the page is Assamese (`assamese` of its raw
    text), so its Bengali-block words read as Assamese."""
    names_s, name_keys = _column(names, assam)
    body_s, body_keys = _column(body, assam)
    raw = body.encode("ascii", "replace")
    distinct = dict.fromkeys(raw.translate(_LETTERS).split())
    words = dict.fromkeys(map(_word_key, distinct))
    words.pop("", None)
    words.update(dict.fromkeys(name_keys + body_keys))
    if not _roman_urdu_words().isdisjoint(distinct):  # a Roman Urdu page: an Urdu word meets it
        words.update(dict.fromkeys(map(_roman_key, distinct)))
        words.pop("", None)
    if keys := _arabic_keys(names, body, raw):
        words.update(dict.fromkeys(keys))
    return names_s, body_s, fold(_sub_words(" ", names)), " ".join(words)
