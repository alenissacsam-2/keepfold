"""Language packs: one JSON file per language, assets/lang/<code>.json (format: its README.md).

`load` reads a pack lazily and caches it by file mtime, like `i18n._read`, so an edited file is
read again without a restart. A pack that cannot be used raises `PackError` naming the file;
nothing here guesses. `index_fields` hands `index_cols` the fields that change the search
index, which it hashes into `FOLDS`. `per_pack` and `merged` are the one way a consumer reads a
list field (once, at its own set-up: they cache for the life of the process). They read the
packs of languages that have a script of their own. A pack whose only script is Latin (Swahili,
Indonesian, Vietnamese) shares its letters with English, and the packs in Arabic script (Urdu,
Persian, Sindhi, Kashmiri) share most letters with each other and with Arabic, which has no pack:
such a pack's words are read only for a text that is in that language (Sindhi and Kashmiri also by
a letter of their own, `OWN_LETTERS`). `engaged` says which of these "gated" packs a text is in,
`latin_words` hands over their lists (the name stays from when the Latin
packs were the only ones). Six Devanagari packs (Bhojpuri, Maithili, Konkani, Dogri, Bodo,
Sanskrit) are gated too: they share their script and many words with Hindi, which has no pack,
so a word of theirs that Hindi also uses ("बा", "काल", "हम") would otherwise be dropped or read
from every Hindi line. So are the Bengali letters of the Manipuri pack (Meitei Mayek, a script of
its own, is read in every text): Bengali and Assamese share them and many words.
Stdlib only: `index_cols` loads this at import time.
"""

from __future__ import annotations

import functools
import json
import re
import unicodedata
from collections.abc import Collection, Iterable
from pathlib import Path
from typing import Any

DIR = Path(__file__).parent / "assets" / "lang"
# Fields that change what is stored in the index: an edit must re-derive old indexes. `markers` of
# every pack, not only the gated ones: `engaged` reads all of them (a Latin marker that another
# pack also holds is dropped), and `engaged` decides which rules `reldates` reads for a page.
INDEX_FIELDS = ("script", "fold", "loanwords", "markers")
# Fields only the query side reads: an edit changes no stored row, so they stay out of FOLDS.
QUERY_FIELDS = (
    "stopwords",
    "frames",
    "dates",
    "digits",
    "negators",
    "watch",
    "models",
)
# The `dates` keys `reldates` reads while a page is derived (`index_cols.derive` adds the days a
# chat turn names to its search text): an edit to one must re-derive, so `index_fields` hands
# them over. The other `dates` keys (`dates.when` reads them for a question) stay out.
INDEX_DATES = (
    "yesterday",
    "tomorrow",
    "day_before_yesterday",
    "day_after_tomorrow",
    "next",
    "last",
    "weekdays",
    "weekdays_more",
    "either",
    "ahead",
    "back",
    "not_after",
)
FIELDS = ("@meta", *INDEX_FIELDS, *QUERY_FIELDS)
REQUIRED_META = ("code", "english", "name", "scripts", "status", "reviewed", "sources")
# A Latin pack's fields act on a text only when it holds this many distinct markers of the pack.
LATIN_MIN = 2
# English words and names that are also words of a Latin pack (apa, ada, dan, si, la, co ...): they
# stay in the pack's stopword and date lists, where they act only on a text already known to be in
# the language, but are never markers, whatever a pack lists.
COLLISIONS = frozenset(
    "a ada ai apa au ba bi can cho co dan day de den di do dr ga hai hoc hr jana juli juni "
    "ke ko la leo len mei na ni o se si the ve vi wa wiki ya".split()
)

# The packs in Arabic script (Urdu, Persian) list only words that the other one and Arabic do not
# use (a letter or spelling of their own: Urdu ہ ے ں, Persian که است را), so one marker is enough:
# Urdu text was read by the Urdu pack on one marker before the gate, and a Persian date query is
# often two words.
ARAB_MIN = 1
# The Devanagari packs that act only on a text holding a marker of theirs, the Arabic gate's rule:
# one marker. Their markers are words that Hindi, Marathi and Nepali do not use (a test checks each
# against the words of those three), so one is enough, and a two-word query ("काल्ह परीक्षा") still
# reads its date. Marathi and Nepali stay ungated: their words act on every Devanagari text.
DEVA_GATED = ("bho", "mai", "kok", "doi", "brx", "sa")
DEVA_MIN = 1
# The Manipuri pack holds Bengali-script words next to its Meitei Mayek ones (`gated_word`): the
# Bengali ones act only on a text holding a marker of theirs, one marker, as the Devanagari packs
# do. Their markers are words that Bengali and Assamese do not use (a test checks each against both
# packs); Bengali and Assamese stay ungated. A form of them is "mni-beng".
BENG_GATED = ("mni",)
BENG_MIN = 1
_BENGALI = re.compile("[\u0980-\u09ff]")
# script -> (markers that engage, the packs gated in it)
_SCRIPT_GATES = {"deva": (DEVA_MIN, DEVA_GATED), "beng": (BENG_MIN, BENG_GATED)}
# Sindhi and Kashmiri share their script with Urdu, Persian and Arabic, and write letters none of
# those writes: a text that holds one of these is in the language, as if it held a marker (each
# distinct letter counts as one, so a Sindhi text with three of them outweighs an Urdu marker
# that a loanword brings). Sindhi: ٻ ڀ ٺ ٽ ٿ ڄ ڃ ڇ ڊ ڏ ڌ ڍ ڙ ڦ ڪ ڳ ڱ ڻ and the conjunction
# letter ڽ (۽); Kashmiri: ٲ ٳ ۄ ۆ ێ ۍ ؠ. `translit` reads the same letters.
OWN_LETTERS = {"sd": "ٻڀٺٽٿڄڃڇڊڏڌڍڙڦڪڳڱڻڽ", "ks": "ٲٳۄۆێۍؠ"}
_OWN_OF = {c: code for code, letters in OWN_LETTERS.items() for c in letters}
# a cheap first look at a text: a class of the letters themselves costs 1 ms to compile
_ARABIC_BLOCK = re.compile("[\u0620-\u06ff]")
ZWNJ = "\u200c"
NUKTA = "\u093c"  # `normalize_for_search` drops it, so a normalised text has none
# Persian kaf, yeh -> the Arabic keyboard's
_ARABIC_KEYS = str.maketrans("\u06a9\u06cc", "\u0643\u064a")
# what `textnorm.normalize_for_search` makes of a typed word (the query side reads normalised
# words): alef with madda or hamza is a bare alef, Arabic kaf and yeh the Persian ones
_FOLDED = str.maketrans(
    "\u0622\u0623\u0625\u0671\u0643\u064a\u0649", "\u0627\u0627\u0627\u0627\u06a9\u06cc\u06cc"
)

# the Arabic points `normalize_for_search` drops (harakat and Kashmiri's vowel signs)
_UNPOINT = dict.fromkeys([*range(0x064B, 0x0660), 0x0670])

Pack = dict[str, Any]
_CACHE: dict[Path, tuple[int, Pack]] = {}


class PackError(ValueError):
    """A pack file that is missing, unreadable or does not follow the format."""


def codes() -> list[str]:
    """The language codes of every shipped pack, sorted."""
    return sorted(p.stem for p in DIR.glob("*.json"))


def load(code: str) -> Pack:
    """The pack of `code`. Raises `PackError` when there is none or the file is bad."""
    path = DIR / f"{code}.json"
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        raise PackError(f"no language pack {path}") from None
    hit = _CACHE.get(path)
    if hit and hit[0] == stamp:
        return hit[1]
    pack = _parse(path, code)
    _CACHE[path] = (stamp, pack)
    return pack


def index_fields() -> dict[str, dict[str, Any]]:
    """For every shipped pack, the fields that change the index (absent ones left out): the
    INDEX_FIELDS and the INDEX_DATES keys of `dates`, and for a gated pack the roman markers it
    shares. Under "@gate": the gate's rules and every pack's `@meta.scripts`, which decide whether
    a pack is Latin, Arabic or gated (so which of its words `engaged` reads)."""
    out: dict[str, dict[str, Any]] = {}
    latin = gated_codes()
    for code in codes():
        pack = load(code)
        got = {k: pack[k] for k in INDEX_FIELDS if k in pack}
        if dates := {k: v for k, v in pack.get("dates", {}).items() if k in INDEX_DATES}:
            got["dates"] = dates
        if code in ROMAN_SHARED:
            got["roman_own"] = sorted(roman_own(code))
        out[code] = got
    if latin:
        out["@gate"] = {
            "min": LATIN_MIN,
            "arab": ARAB_MIN,
            "deva": [DEVA_MIN, *DEVA_GATED],
            "beng": [BENG_MIN, *BENG_GATED],
            "letters": {c: v for c, v in OWN_LETTERS.items() if c in out},
            "collisions": sorted(COLLISIONS),
            "scripts": {c: load(c)["@meta"]["scripts"] for c in out},
        }
    return out


def latin_codes() -> frozenset[str]:
    """The codes of the packs whose only script is Latin. Cached per folder."""
    return _latin_codes(DIR)


@functools.cache  # the first prime asked 33 times, and each ask read every pack's mtime
def _latin_codes(folder: Path) -> frozenset[str]:
    return frozenset(c for c in codes() if load(c)["@meta"]["scripts"] == ["Latn"])


def arab_codes() -> frozenset[str]:
    """The codes of the packs written in Arabic script. Their Latin-letter words (Roman Urdu) are
    read everywhere; their script words only for a text `engaged` is in. Cached per folder."""
    return _arab_codes(DIR)


@functools.cache
def _arab_codes(folder: Path) -> frozenset[str]:
    return frozenset(c for c in codes() if "Arab" in load(c)["@meta"]["scripts"])


def deva_codes() -> frozenset[str]:
    """The codes of the shipped Devanagari packs that are gated (DEVA_GATED); the rest (Marathi,
    Nepali) are read for every Devanagari text. Cached per folder."""
    return _gated_in(DIR, "deva")


def beng_codes() -> frozenset[str]:
    """The codes of the shipped packs gated in Bengali script (BENG_GATED); Bengali and Assamese are
    read for every Bengali-script text. Cached per folder."""
    return _gated_in(DIR, "beng")


@functools.cache
def _gated_in(folder: Path, script: str) -> frozenset[str]:
    return frozenset(_SCRIPT_GATES[script][1]).intersection(codes())


def gated_script_codes() -> frozenset[str]:
    """The gated packs whose words are in a script of their own: Arabic, Devanagari and Bengali."""
    return arab_codes() | deva_codes() | beng_codes()


def gated_word(code: str, word: str) -> bool:
    """Whether `word` of the pack `code`, one of `gated_script_codes`, is read only in a text
    `engaged` says is in its language: any word not in Latin letters, but of the Bengali-script
    pack only its Bengali letters (its Meitei Mayek words are read in every text)."""
    return not word.isascii() and (code not in beng_codes() or bool(_BENGALI.search(word)))


def ungated(code: str, entry: str) -> str:
    """The words of `entry` (of the pack `code`, space-joined) that every text reads."""
    return " ".join(w for w in entry.split() if not gated_word(code, w))


# A pack in Arabic script whose Latin-letter markers show that a Latin-letter text is its language
# (Roman Urdu: imtihan, jumeraat), less the ones Roman Hindi types too (bohot).
ROMAN_SHARED = {"ur": frozenset({"bohat", "bohot"})}


def roman_own(code: str) -> frozenset[str]:
    """The Latin-letter markers of the pack `code` (a key of `ROMAN_SHARED`) that Roman Hindi
    does not use."""
    marks = per_pack("markers").get(code, ())
    return frozenset(w for w in marks if w.isascii()) - ROMAN_SHARED[code]


def gated_codes() -> frozenset[str]:
    """The codes of the packs read only for a text `engaged` is in: Latin, Arabic script and the
    gated Devanagari ones."""
    return latin_codes() | gated_script_codes()


def per_pack(
    field: str, part: str | None = None, *, latin: bool = False
) -> dict[str, tuple[str, ...]]:
    """{code: the strings of `field` (of its `part`, for a field that holds lists by name, like
    `stopwords.roman` or `dates.today`)} for every pack that has them. NFC, in file order. Cached
    for the life of the process: a consumer calls it once, building its own set or regex. The
    packs with a script of their own; `latin=True`: the Latin packs instead."""
    return _per_pack(DIR, field, part, latin)


def merged(field: str, part: str | None = None) -> frozenset[str]:
    """Every pack's `per_pack` strings as one set: those of a gated pack in a script of its own
    (Arabic, gated Devanagari, Bengali) only where they are not `gated_word`s, the rest are
    `latin_words`'."""
    gated = gated_script_codes()
    return frozenset(
        w
        for c, ws in per_pack(field, part).items()
        for w in ws
        if c not in gated or not gated_word(c, w)
    )


def latin_words(codes: Iterable[str], field: str, part: str | None = None) -> frozenset[str]:
    """The strings of `field` of the gated packs in `codes`, as one set (`engaged`'s answer):
    those of a Latin pack, and the script ones of a pack in a script of its own, each also as
    typed (`typed`)."""
    return _latin_words(DIR, frozenset(codes), field, part)


@functools.cache
def _latin_words(folder: Path, codes: frozenset[str], field: str, part: str | None):
    latin = _per_pack(folder, field, part, True)
    script = _per_pack(folder, field, part, False)
    native = gated_script_codes()
    return frozenset(
        w
        for c in codes
        for s in latin.get(c) or [s for s in script.get(c, ()) if gated_word(c, s)]
        for w in (typed(s) if c in native else (s,))
    )


def typed(word: str) -> tuple[str, ...]:
    """`word` as a student types it in Arabic or Devanagari script: as written, without its ZWNJ
    (U+200C) or with a space in its place, without its Devanagari nukta, each also with the Arabic
    keyboard's kaf and yeh and as `normalize_for_search` leaves it. A word in Latin letters is as
    it is."""
    if word.isascii():
        return (word,)
    forms = (word, word.replace(ZWNJ, ""), word.replace(ZWNJ, " "), word.replace(NUKTA, ""))
    forms += tuple(f.translate(_UNPOINT) for f in forms)  # Kashmiri's marks: `normalize_for_search`
    keys = (_ARABIC_KEYS, _FOLDED)
    return tuple(dict.fromkeys(v for f in forms for v in (f, *(f.translate(k) for k in keys))))


@functools.cache
def _per_pack(
    folder: Path, field: str, part: str | None, latin: bool
) -> dict[str, tuple[str, ...]]:
    out = {}
    for code in latin_codes() if latin else sorted(set(codes()) - latin_codes()):
        got = load(code).get(field)
        if part is not None:
            got = got.get(part) if isinstance(got, dict) else None
        if isinstance(got, list) and got:
            out[code] = tuple(unicodedata.normalize("NFC", w) for w in got)
    return out


# ---- which pack a text belongs to (by markers) --------------------------------------------------

_NONE: frozenset[str] = frozenset()


def _fold(word: str) -> str:
    """`word` without its accents (Vietnamese tone marks, đ as d): how it is typed on a keyboard
    that has none."""
    if word.isascii():
        return word
    bare = unicodedata.normalize("NFD", word.replace("đ", "d"))
    return "".join(c for c in bare if not unicodedata.combining(c))


@functools.cache
def _markers(folder: Path) -> tuple[dict[str, str | None], dict[str, tuple[str, str] | None]]:
    """({marker: form}, {marker: (code, marker without accents)} for the Latin packs). A script
    pack's form is "bn-roman" for a marker in Latin letters, "bn-beng" for one in script; a Latin
    pack's is "id-latn"; the Manipuri pack's is "mni-mtei" or "mni-beng". A Latin marker is also
    read without its accents; a spelling in COLLISIONS (the marker's, or the accent-free one) is
    not read. A marker that two packs hold names neither (it would be a guess)."""
    forms: dict[str, str | None] = {}
    for code, words in _per_pack(folder, "markers", None, False).items():
        for w in words:
            _claim(forms, w.casefold(), f"{code}-{'roman' if w.isascii() else _script(code, w)}")
    return forms, _latin_markers(folder, forms)


def _latin_markers(folder: Path, forms: dict[str, str | None]) -> dict[str, tuple[str, str] | None]:
    """The gated packs' markers as `_markers` describes them; they join `forms` too. A pack in
    Arabic or Devanagari script lists them in script and gets each as typed (`typed`)."""
    latin: dict[str, tuple[str, str] | None] = {}
    for code, words in _per_pack(folder, "markers", None, True).items():
        for w in map(str.casefold, words):
            spellings = {w, w.replace("đ", "d"), _fold(w)} - COLLISIONS
            _register(forms, latin, f"{code}-latn", spellings, _fold(w))
    script = _per_pack(folder, "markers", None, False)
    for code in sorted(gated_script_codes()):
        for w in (w.casefold() for w in script.get(code, ()) if gated_word(code, w)):
            _register(forms, latin, f"{code}-{_script(code, w)}", typed(w), _fold(w))
    return latin


def _script(code: str, word: str) -> str:
    """The script of `word` of the pack `code`, in the name of its form: the pack's main one, but
    "beng" for a Bengali-script word of a pack gated in it."""
    if code in beng_codes() and _BENGALI.search(word):
        return "beng"
    return _main_script(DIR, code)


@functools.cache  # one ask per marker word (about 1,000): each `load` is a stat of the pack file
def _main_script(folder: Path, code: str) -> str:
    return load(code)["@meta"]["scripts"][0].lower()


def _register(
    forms: dict[str, str | None],
    latin: dict[str, tuple[str, str] | None],
    form: str,
    spellings: Iterable[str],
    ident: str,
) -> None:
    """Record each of `spellings` as a marker of `form` (`ident` counts them as one); a spelling
    another pack holds too names neither."""
    for v in spellings:
        if _claim(forms, v, form):
            latin[v] = (form.rpartition("-")[0], ident)
        elif v in latin:
            latin[v] = None


def _claim(forms: dict[str, str | None], word: str, form: str) -> bool:
    """Record `word` as a marker of `form`; False (and the word names no form) when another pack
    holds it too."""
    mine = forms.get(word, form) == form
    forms[word] = form if mine else None
    return mine


def marker_forms() -> tuple[dict[str, str], frozenset[str]]:
    """({marker: form}, the markers) of the language packs; a marker two packs hold is left out."""
    return _tables()[0]


_MEMO: tuple[Path, tuple] = (Path(), ())  # (the folder it was made for, the tables)


def _tables() -> tuple[tuple[dict[str, str], frozenset[str]], frozenset[str]]:
    """(`marker_forms`, every spelling of every Latin marker: a text with none of them is in no
    Latin pack), made once per folder. A plain check and no cache call: this runs on every query
    and note line."""
    global _MEMO
    if _MEMO[0] is not DIR:
        forms, latin = _markers(DIR)
        named = {w: f for w, f in forms.items() if f}
        _MEMO = (DIR, ((named, frozenset(named)), frozenset(latin)))
    return _MEMO[1]


def engaged(words: Collection[str]) -> frozenset[str]:
    """The gated packs `words` (the lower-case words of one text) are in: those of which the text
    holds at least LATIN_MIN distinct markers (a marker typed with and without accents, with or
    without its ZWNJ or nukta, or on an Arabic keyboard is one), ARAB_MIN for a pack in Arabic
    script, DEVA_MIN for a gated Devanagari one, BENG_MIN for one gated in Bengali script.
    shortcut: words are matched as given, so Vietnamese typed with decomposed (NFD) accents is
    seen only by a consumer that normalises first (`query_words` does); add NFC there when a
    keyboard sends it."""
    joined = "".join(words)  # a plain check for the letters: this runs on every query and note line
    own = {} if joined.isascii() or not _ARABIC_BLOCK.search(joined) else _own_letters(joined)
    if _tables()[1].isdisjoint(words) and not own:  # the one check an English text pays
        return _NONE
    seen: dict[str, set[str]] = {c: set(ls) for c, ls in own.items()}
    latin = _markers(DIR)[1]
    for w in words:
        if hit := latin.get(w):
            seen.setdefault(hit[0], set()).add(hit[1])
    need = {c: _need(c) for c in seen}
    got = {c for c, ids in seen.items() if len(ids) >= need[c]}
    for family in (arab_codes(), deva_codes(), beng_codes()):  # Urdu and Persian, or Bhojpuri and
        if len(both := got & family) > 1:  # Maithili, in one text: the one with more markers
            top = max(len(seen[c]) for c in both)
            got -= {c for c in both if len(seen[c]) < top}
    return frozenset(got)


def _need(code: str) -> int:
    """How many distinct markers put a text in the pack `code`: ARAB_MIN, the script's own gate
    (DEVA_MIN, BENG_MIN), else LATIN_MIN."""
    if code in arab_codes():
        return ARAB_MIN
    return next((n for s, (n, _) in _SCRIPT_GATES.items() if code in _gated_in(DIR, s)), LATIN_MIN)


def _own_letters(joined: str) -> dict[str, set[str]]:
    """{code: its OWN_LETTERS that the text `joined` holds} for the shipped packs."""
    out: dict[str, set[str]] = {}
    shipped = arab_codes()  # cached: `codes()` lists the folder, 0.5 ms a call
    for c in filter(_OWN_OF.__contains__, joined):
        if (code := _OWN_OF[c]) in shipped:
            out.setdefault(code, set()).add(c)
    return out


def _gated_form(form: str) -> bool:
    """A form of a gated pack ("id-latn", "ur-arab", "bho-deva", "mni-beng"), not "ur-roman",
    "mr-deva", "bn-beng" or "mni-mtei"."""
    code, _, script = form.rpartition("-")
    return (
        script in ("latn", "arab")
        or script == "deva"
        and code in deva_codes()
        or script == "beng"
        and code in beng_codes()
    )


def marked(words: Collection[str]) -> str | None:
    """The pack form whose markers `words` hold most of (the first found on a tie), else None. A
    gated pack (Latin, Arabic, gated Devanagari or Bengali script) counts only for a text that is in
    its language (`engaged`)."""
    marks, _ = marker_forms()
    found = [f for w in words if (f := marks.get(w))]
    if not found:
        return None
    if any(map(_gated_form, found)):
        ok = engaged(words)
        found = [f for f in found if not _gated_form(f) or f[:-5] in ok]
    return max(found, key=found.count) if found else None


def _parse(path: Path, code: str) -> Pack:
    try:
        pack = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise PackError(f"cannot read language pack {path}: {err}") from None
    if not isinstance(pack, dict):
        raise PackError(f"language pack {path} must be a JSON object")
    if unknown := sorted(set(pack) - set(FIELDS)):
        raise PackError(f"language pack {path} has unknown fields {unknown}")
    meta = pack.get("@meta")
    if not isinstance(meta, dict):
        raise PackError(f"language pack {path} has no @meta object")
    if missing := [k for k in REQUIRED_META if k not in meta]:
        raise PackError(f"language pack {path}: @meta lacks {missing}")
    if meta["code"] != code:
        raise PackError(f"language pack {path}: @meta.code is {meta['code']!r}, not {code!r}")
    return pack
