"""Indonesian affixes: find a word's root and the forms a root grows, for a keyword query.

Indonesian builds words from a root (`baca`, read) with prefixes, suffixes and clitics:
`membaca`, `dibaca`, `bacaan`, `pembaca`, `membacakan`. The index stores each word as written, so a
note with `pembelajaran` is not found by `belajar`. `terms` gives each word of a query in
Indonesian a group of FTS terms: the word, its roots and the common forms of each root. A query
that `langpack.engaged` reads as Indonesian has every word expanded. A shorter query (two words
carry no two markers) has a word expanded only when a root of it is in idroots.ROOTS, so an
English word is never read as affixed. A word that only looks affixed (`pertama`, `berita`,
`teman`, idroots.LOOKS_AFFIXED) stays whole.

shortcut: ROOTS is a short list of everyday roots, not a dictionary: a short query with a word
whose root is missing from it is not expanded; add the root to idroots.ROOTS.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Iterable, Iterator

from keepfold.idroots import LOOKS_AFFIXED, ROOTS

VOWELS = "aeiou"
ROOT_MIN = 4  # a root shorter than this is not accepted: `teman` is not `tem`, `makan` not `mak`
MENGE_MIN = 3  # except after menge-/penge-, which go before one-syllable roots: mengecat, cat
MIN_WORD = 6  # no affixed word is shorter: a 4-letter root and a 2-letter affix
CLITICS = (("nya", 4), ("lah", 5), ("kah", 5), ("pun", 5), ("ku", 5), ("mu", 5))  # with min root
SUFFIXES = ("kan", "an", "i")
PLAIN_PREFIXES = ("di", "ter", "ber", "memper", "diper")
# A root that takes `bel-`/`pel-` where others take `ber-`/`per-`, and the forms that follow
IRREGULAR = {
    "ajar": "belajar pelajar pelajaran pembelajaran pembelajar mempelajari dipelajari".split()
}


@functools.lru_cache(maxsize=4096)
def roots(word: str) -> frozenset[str]:
    """The roots `word` may come from: what is left after every way to strip a clitic, a suffix
    and up to two prefixes. `word` itself when nothing can be stripped."""
    if not _is_plain(word) or word in LOOKS_AFFIXED:
        return frozenset((word,))
    found = set()
    for stem in _unclitic(word):
        for core, suffix in _unsuffix(stem):
            leaves = _unprefix(core, suffix, 2)
            found.update(leaf for leaf in leaves if leaf != core or suffix != "i")  # -i: prefix too
    return frozenset(found - {word} or {word})


def forms(root: str) -> list[str]:
    """The common words built from `root`: meN-, di-, ber-, ter-, peN-, ke-...-an, per-...-an and
    the suffixes -an, -kan, -i, -nya. [] for a root that is too short or has no vowel."""
    if len(root) < ROOT_MIN or not _is_plain(root) or not any(v in root for v in VOWELS):
        return []
    me, pe = _nasal_stems(root)
    ber = ("be" if _be_root(root) else "ber") + root
    out = [root + s for s in (*SUFFIXES, "nya")]
    for m in me:
        out += [m, m + "kan", m + "i"]
    for p in pe:
        out += [p, p + "an"]
    out += [f"di{root}", f"di{root}kan", f"di{root}i", ber, ber + "an", f"ter{root}"]
    out += [f"ke{root}an", f"per{root}an", *IRREGULAR.get(root, ())]
    if root[1:3] == "er":
        out.append("pe" + root)
    return out


def terms(
    words: Iterable[str], quote: Callable[[list[str]], list[str]], *, engaged: bool = True
) -> list[str]:
    """The FTS terms of a query's `words`: `quote([word])` as is, or, for a word with roots to
    look for, one group `(word OR root OR form ...)`, so a word still counts as one term for the
    query-term cover. `engaged`: the query is in Indonesian by the two-marker test; if not, only
    a root in ROOTS counts. A query with no such word is `quote(words)`, the call it always made."""
    words = list(words)
    extras = [_extra_terms(word, engaged) for word in words]
    if not any(extras):
        return quote(words)
    out = []
    for word, extra in zip(words, extras, strict=True):
        base = quote([word])
        group = list(dict.fromkeys(base + list(extra)))
        out += [f"({' OR '.join(group)})"] if len(group) > len(base) else base
    return list(dict.fromkeys(out))


@functools.lru_cache(maxsize=4096)
def _extra_terms(word: str, engaged: bool) -> tuple[str, ...]:
    """The quoted roots and forms to OR with `word`, () for a word that stays whole."""
    if len(word) < MIN_WORD or not _is_plain(word):
        return ()
    found = roots(word)
    listed = frozenset(r for r in found if r in ROOTS and r != word)
    if listed or not engaged:  # a listed root beats its unlisted look-alikes (tulis, not nulis)
        found = listed
    return tuple(f'"{f}"' for r in sorted(found) for f in (r, *forms(r)))


def _is_plain(word: str) -> bool:
    return word.isascii() and word.isalpha()


def _be_root(root: str) -> bool:
    """A root that takes `be-` and not `ber-`: it has er at once (kerja) or starts with r and is
    long (renang; `berita` is not `be-` + `rita`)."""
    return root[1:3] == "er" or (root[0] == "r" and root[1:2] in VOWELS and len(root) > ROOT_MIN)


def _unclitic(word: str) -> Iterator[str]:
    yield word
    for clitic, floor in CLITICS:
        if word.endswith(clitic) and len(word) - len(clitic) >= floor:
            yield word[: -len(clitic)]


def _unsuffix(stem: str) -> Iterator[tuple[str, str]]:
    yield stem, ""
    for suffix in SUFFIXES:
        if stem.endswith(suffix) and len(stem) - len(suffix) >= ROOT_MIN:
            yield stem[: -len(suffix)], suffix


def _unprefix(word: str, suffix: str, limit: int) -> Iterator[str]:
    """The ends of every way to strip up to `limit` prefixes from `word`: `word` itself when no
    prefix fits (or the limit is reached), else what is left after the prefix."""
    rests = list(_prefix_strips(word, suffix)) if limit else []
    if not rests:
        yield word
    for rest in rests:
        yield from _unprefix(rest, suffix, limit - 1)


def _prefix_strips(word: str, suffix: str) -> Iterator[str]:
    """What is left of `word` after each prefix that fits it."""
    yield from _plain_strips(word, suffix)
    yield from _be_pel_strips(word)
    for stem in ("me", "pe"):
        if word.startswith(stem):
            yield from _nasal_roots(word[2:], stem)


def _plain_strips(word: str, suffix: str) -> Iterator[str]:
    """The prefixes that change nothing. `ke-` goes with -an and `per-` with a suffix (`pertama` is
    no `per-` + `tama`); a root does not start with ng or ny (`dingin` is no `di-` + `ngin`)."""
    prefixes = [*PLAIN_PREFIXES, *(["per"] if suffix else []), *(["ke"] if suffix == "an" else [])]
    for prefix in prefixes:
        rest = word[len(prefix) :]
        if word.startswith(prefix) and _root_like(rest) and not rest.startswith(("ng", "ny")):
            yield rest


def _be_pel_strips(word: str) -> Iterator[str]:
    """`be-` (bekerja) and `bel-`/`pel-` before the irregular roots (belajar, pelajaran)."""
    if word.startswith("be") and _be_root(word[2:]) and _root_like(word[2:]):
        yield word[2:]
    if word[:3] in ("bel", "pel") and word[3:] in IRREGULAR:
        yield word[3:]


def _nasal_roots(rest: str, stem: str) -> Iterator[str]:
    """The roots that fit after `me`/`pe` (`rest` is what follows it), as `_nasal_strips` says;
    `pe-` also takes the `be-` roots (pekerja)."""
    for root, floor in _nasal_strips(rest):
        if _root_like(root, floor):
            yield root
    if stem == "pe" and _be_root(rest) and _root_like(rest):
        yield rest


def _root_like(rest: str, floor: int = ROOT_MIN) -> bool:
    return len(rest) >= floor and any(v in rest for v in VOWELS)


# the nasal that meN-/peN- put before a root, the first letter it drops, the letters it keeps
NASALS = (("ng", "k", "gh"), ("ny", "s", ""), ("n", "t", "cdjz"), ("m", "p", "bfv"))


def _nasal_strips(rest: str) -> Iterator[tuple[str, int]]:
    """The roots that can follow meN-/peN- when `rest` is what follows `me`/`pe`, undoing the
    sound change of the root's first letter (menulis, tulis), as (root, shortest it may be)."""
    if rest.startswith("nge"):  # before a one-syllable root: mengecat
        yield rest[3:], MENGE_MIN
    for nasal, dropped, kept in NASALS:
        root = rest[len(nasal) :]
        if not (rest.startswith(nasal) and root):
            continue
        if root[0] in VOWELS:
            yield dropped + root, ROOT_MIN
            yield (root if nasal == "ng" else rest), ROOT_MIN  # ambil, or the root starts with it
        elif root[0] in kept:
            yield root, ROOT_MIN
    if rest[:1] in "lrwy" and rest[1:2] in VOWELS:
        yield rest, ROOT_MIN


def _nasal_stems(root: str) -> tuple[list[str], list[str]]:
    """The meN- and peN- stems `root` takes (the first letter changes: baca -> membaca)."""
    first, tail = root[0], root[1:]
    if first in VOWELS or first == "g" or first == "h" or root[:2] == "kh":
        n = ["ng" + root]
    elif first == "k":
        n = ["ng" + tail]
    elif first in "bfv":
        n = ["m" + root]
    elif first == "p":
        n = ["m" + tail]
    elif first in "cdjz":
        n = ["n" + root]
    elif first == "t":
        n = ["n" + tail]
    elif first == "s":
        n = ["ny" + tail]
    else:
        n = [root]
    if sum(c in VOWELS and root[i - 1 : i] not in tuple(VOWELS) for i, c in enumerate(root)) <= 1:
        n.append("nge" + root)  # one syllable: mengecat
    return [f"me{x}" for x in n], [f"pe{x}" for x in n]
