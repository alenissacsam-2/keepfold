"""Latin spelling variants of a query word, found per page: "biriyani" meets a page that says
"biryani" even when other pages say "biriyani".

`translit.skeleton` makes the two one skeleton. The vault's own spellings with a query word's
skeleton are looked up in `SurfaceMap` (skeleton -> words, derived from the index's vocabulary by
`index_store.surface_map`), and each is searched **exactly** in `fts`: a page enters by a word it
holds, never by a skeleton match (a `phw MATCH skeleton` would let card meet cart and sleep slip).
English words that are different words are kept apart by `EN_CORE` (SCOWL size 60 and under, minus
the Indic loanwords with two spellings): a pair of different words that are both in it is never a
variant. `ARM` says which gate runs ("A" is off: the df == 0 skeleton match of `keyword_arm`)."""

from __future__ import annotations

import functools
import re
import zlib
from pathlib import Path

from keepfold import translit
from keepfold.index_store.surface_map import SurfaceMap

__all__ = [
    "ARM",
    "LOANWORDS",
    "W_VAR",
    "alternatives",
    "eligible",
    "en_core",
    "hits",
    "homographs",
    "kept",
    "surface_map",
]

# which gate runs, so one process can bench all four (docs/benchmarks/prereg/E-PHON.md):
# A off; B both words in EN_CORE blocks the pair; C B plus the homograph gate; D query word only
ARM = "A"
W_VAR = (
    0.5  # a variant-only page's share of `W_PHON` (the dev-pair fit, prereg: 0.5, 0.7 and 1.0 tied)
)
MAX_VARIANTS = 12  # the most-held spellings tried per word. shortcut: a skeleton with more
# surface words than that (a long run of names) drops its rarest; the fts query per variant is
# the cost, and a real spelling variant is one of the few most written

# SCOWL/ESDB size 60 and under, 4+ ASCII letters (en-wl/wordlist rel-2026.02.25, HPND-family
# notice in THIRD_PARTY_NOTICES.md), zlib. Plain text; nothing of the archive was run.
_WORDS = Path(__file__).resolve().parent.parent / "assets" / "en_words.txt.z"

# Indic loanwords that SCOWL holds in two spellings (chapati, chapatti; sari, saree): a pair of
# them is a spelling variant, not two English words. Listed in docs/benchmarks/prereg/E-PHON.md
# before any score was read.
LOANWORDS = frozenset(
    """
anna ashram ashrams avatar avatars ayurveda bandana bandanas bandanna bangle bangles bazaar
bazaars bhaji bungalow bungalows cardamom cardamoms cardamon caroms chapati chapatti cheetah
cheetahs chutney coolie coolies coriander cumin curries curry dharma dhoti diwali ghee gunny
gurkha guru gurus henna hennaed hennas idly kabob kabobs karma karmic kebab kebabs kedgeree kohl
korma ladyfinger mahal maharaja maharajah maharanee maharani mahatma mahout mahouts mandala
mantra mantras memsahib naan naans nabob nans nirvana pajama pajamas pariah pilaf pilaff pilau
pilaw poppadom poppadoms pundit pundits purdah pyjama pyjamas raga ragas raja rajah rajas ranee
rani rupee rupees sadhu sadhus sahib sahibs samosa samosas saree sarees sari saris sepoy sitar
sitars swami swamis tabla tablas tandoori tantra turmeric veranda verandah verandas yoga yogi
""".split()
)

_CAMEL = re.compile(r"[a-z][A-Z]")


@functools.cache
def en_core() -> frozenset[str]:
    """The English words of 4+ letters that are different words from each other (arm B's gate)."""
    return frozenset(zlib.decompress(_WORDS.read_bytes()).decode("ascii").split()) - LOANWORDS


@functools.cache
def homographs() -> frozenset[str]:
    """EN_CORE words that are also a function word of an Indian pack's romanised list, Roman
    Urdu, Finglish or Arabizi (arm C's gate): 4+ letters."""
    from keepfold import langpack

    from . import keyword_arm

    roman = langpack.merged("stopwords", "roman") | keyword_arm._HINDUSTANI | keyword_arm._FINGLISH
    return frozenset(w for w in roman | keyword_arm._ARABIZI_WORDS if len(w) >= 4) & en_core()


def eligible(word: str, typed: str = "") -> bool:
    """Whether `word` (a lowercased query word) may meet spelling variants: 4+ ASCII letters (no
    digit, `_` or script), a skeleton of `VARIANT_MIN`+ letters and, in `typed` (the query as
    written), no camelCase: `getUserName` is code, not a romanised word."""
    if len(word) < translit.VARIANT_MIN or not word.isascii() or not word.isalpha():
        return False
    if len(translit.skeleton(word)) < translit.VARIANT_MIN:
        return False
    return not any(_CAMEL.search(t) and t.lower() == word for t in re.findall(r"\w+", typed))


def kept(w: str, v: str, arm: str | None = None) -> bool:
    """Whether the variant `v` of `w` survives the gate of `arm` (default: `ARM`)."""
    arm = arm or ARM
    if v == w or arm == "A":
        return False
    en = en_core()
    if arm == "D":
        return w not in en
    if w in en and v in en:
        return False
    return not (arm == "C" and (w in homographs() or v in homographs()))


def surface_map(index) -> SurfaceMap:
    """The spelling map of `index`'s store, made by the first call."""
    store = index._store
    if store.variants is None:
        store.variants = SurfaceMap(store)
    return store.variants


def alternatives(index, w: str) -> list[str]:
    """The spellings of `w` in the vault that arm `ARM` lets meet it: the words with `w`'s
    skeleton, minus `w`, minus the gate's pairs; the most-held `MAX_VARIANTS` first."""
    sk = translit.skeleton(w)
    if ARM == "A" or len(sk) < translit.VARIANT_MIN:
        return []
    got = surface_map(index).surfaces(sk)
    vs = sorted((v for v in got if kept(w, v)), key=lambda v: (-got[v], v))
    return vs[:MAX_VARIANTS]


def hits(index, w: str) -> dict[str, float]:
    """Page id -> BM25 (a positive score) summed over the variants of `w` it holds, for the pages
    that `w` itself does not match (its `"w"*` match set is the keyword arm's). Memoised per
    index generation."""
    memo = index.memo("variant_hits", dict)
    if (got := memo.get((ARM, w))) is None:
        got = memo[ARM, w] = {}
        if vs := alternatives(index, w):
            own = set(index.fts_ids(f'"{w}"*'))
            found = (hit for v in vs for hit in index.fts_scores(f'"{v}"'))
            for i, b in (hit for hit in found if hit[0] not in own):
                got[i] = got.get(i, 0.0) - b
    return got
