"""Language packs: one JSON file per language, assets/lang/<code>.json (format: its README.md).

`load` reads a pack lazily and caches it by file mtime, like `i18n._read`, so an edited file is
read again without a restart. A pack that cannot be used raises `PackError` naming the file;
nothing here guesses. `index_fields` hands `index_cols` the fields that change the search
index, which it hashes into `FOLDS`. `per_pack` and `merged` are the one way a consumer reads a
list field (once, at its own set-up: they cache for the life of the process). They read the
packs of languages that have a script of their own. A pack whose only script is Latin (Swahili,
Indonesian, Vietnamese) shares its letters with English, so its words are read only for a text
that is in that language: `engaged` says which Latin packs a text is in, `latin_words` hands
over their lists. Stdlib only: `index_cols` loads this at import time.
"""

from __future__ import annotations

import functools
import json
import unicodedata
from collections.abc import Collection, Iterable
from pathlib import Path
from typing import Any

DIR = Path(__file__).parent / "assets" / "lang"
# Fields that change what is stored in the index: an edit must re-derive old indexes.
INDEX_FIELDS = ("script", "fold", "loanwords")
# Fields only the query side reads: an edit changes no stored row, so they stay out of FOLDS.
QUERY_FIELDS = (
    "markers",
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
    INDEX_FIELDS and the INDEX_DATES keys of `dates`, and for a Latin pack its `markers` too (they
    decide which texts `reldates` reads while a page is derived), under "@gate" with the rule that
    counts them."""
    out: dict[str, dict[str, Any]] = {}
    latin = latin_codes()
    for code in codes():
        pack = load(code)
        got = {k: pack[k] for k in INDEX_FIELDS if k in pack}
        if dates := {k: v for k, v in pack.get("dates", {}).items() if k in INDEX_DATES}:
            got["dates"] = dates
        if code in latin:
            got["markers"] = pack.get("markers", [])
        out[code] = got
    if latin:
        out["@gate"] = {"min": LATIN_MIN, "collisions": sorted(COLLISIONS)}
    return out


def latin_codes() -> frozenset[str]:
    """The codes of the packs whose only script is Latin: read only for a text `engaged` is in."""
    return frozenset(c for c in codes() if load(c)["@meta"]["scripts"] == ["Latn"])


def per_pack(
    field: str, part: str | None = None, *, latin: bool = False
) -> dict[str, tuple[str, ...]]:
    """{code: the strings of `field` (of its `part`, for a field that holds lists by name, like
    `stopwords.roman` or `dates.today`)} for every pack that has them. NFC, in file order. Cached
    for the life of the process: a consumer calls it once, building its own set or regex. The
    packs with a script of their own; `latin=True`: the Latin packs instead."""
    return _per_pack(DIR, field, part, latin)


def merged(field: str, part: str | None = None) -> frozenset[str]:
    """Every pack's `per_pack` strings as one set."""
    return frozenset(w for ws in per_pack(field, part).values() for w in ws)


def latin_words(codes: Iterable[str], field: str, part: str | None = None) -> frozenset[str]:
    """The strings of `field` of the Latin packs in `codes`, as one set (`engaged`'s answer)."""
    return _latin_words(DIR, frozenset(codes), field, part)


@functools.cache
def _latin_words(folder: Path, codes: frozenset[str], field: str, part: str | None):
    got = _per_pack(folder, field, part, True)
    return frozenset(w for c in codes for w in got.get(c, ()))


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
    pack's is "id-latn". A Latin marker is also read without its accents; a spelling in
    COLLISIONS (the marker's, or the accent-free one) is not read. A marker that two packs hold
    names neither (it would be a guess)."""
    forms: dict[str, str | None] = {}
    for code, words in _per_pack(folder, "markers", None, False).items():
        script = load(code)["@meta"]["scripts"][0].lower()
        for w in words:
            _claim(forms, w.casefold(), f"{code}-{'roman' if w.isascii() else script}")
    return forms, _latin_markers(folder, forms)


def _latin_markers(folder: Path, forms: dict[str, str | None]) -> dict[str, tuple[str, str] | None]:
    """The Latin packs' markers as `_markers` describes them; they join `forms` too."""
    latin: dict[str, tuple[str, str] | None] = {}
    for code, words in _per_pack(folder, "markers", None, True).items():
        for w in map(str.casefold, words):
            for v in {w, w.replace("đ", "d"), _fold(w)} - COLLISIONS:
                if _claim(forms, v, f"{code}-latn"):
                    latin[v] = (code, _fold(w))
                elif v in latin:
                    latin[v] = None
    return latin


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
    """The Latin packs `words` (the lower-case words of one text) are in: those of which the text
    holds at least LATIN_MIN distinct markers (a marker typed with and without accents is one).
    shortcut: words are matched as given, so Vietnamese typed with decomposed (NFD) accents is
    seen only by a consumer that normalises first (`query_words` does); add NFC there when a
    keyboard sends it."""
    if _tables()[1].isdisjoint(words):  # the one check an English text pays
        return _NONE
    seen: dict[str, set[str]] = {}
    latin = _markers(DIR)[1]
    for w in words:
        if hit := latin.get(w):
            seen.setdefault(hit[0], set()).add(hit[1])
    return frozenset(c for c, ids in seen.items() if len(ids) >= LATIN_MIN)


def marked(words: Collection[str]) -> str | None:
    """The pack form whose markers `words` hold most of (the first found on a tie), else None. A
    Latin pack counts only for a text that is in its language (`engaged`)."""
    marks, _ = marker_forms()
    found = [f for w in words if (f := marks.get(w))]
    if not found:
        return None
    if any(f.endswith("-latn") for f in found):
        ok = engaged(words)
        found = [f for f in found if not f.endswith("-latn") or f[:-5] in ok]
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
