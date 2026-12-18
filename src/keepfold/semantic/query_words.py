"""Split a query into the words and FTS terms the keyword arms search for.

Stopwords, question frames ("how many", "did I") and Chinese question words leave the query
unless nothing else is left, because they are in almost no answer page."""

from __future__ import annotations

import functools
import re

from keepfold import idaffix, langpack
from keepfold.index import STOPWORDS, han_terms
from keepfold.textnorm import HAN_RE, WORD_RE, normalize_for_search

__all__ = [
    "QUESTION_WORDS",
    "ZH_QUESTION",
    "_words",
    "_quoted",
    "_terms",
]

# A question's frame ("how many", "did I", "remember") is in almost no answer page, so it held
# the right page's keyword cover under MIN_KW_COVER; these words leave the cover and the BM25
# (`_terms`) unless the query is nothing else.
QUESTION_WORDS = frozenset(
    "what which who whom whose when where why how did do does done was were have has had ever "
    "remember recall know knew tell show find found give about any anything something "
    "everything please many much long one two three four five six seven eight nine ten first "
    "second third last different named called say says said kind type vault note notes "
    "mine".split()
)
# The same in Devanagari and Malayalam script: postpositions, pronouns, helper verbs and
# question words, chosen from the grammar and not from the bench's questions. Few pages share
# a script, so BM25 weighed "की" or "എന്തൊക്കെ" like a rare word (bench, 2 Dec 2026: nDCG all
# bge .764 -> .780, Gemma .868 -> .873, Gemma Empty .50 -> .75, held-out up on both; the same
# words romanised, "kya", "mein", went nowhere or down, so they stay).
QUESTION_WORDS |= frozenset(
    normalize_for_search(w)
    for w in (
        "का की के को में मे से पर ने है हैं था थी थे हो हूँ हूं और या भी तो ही एक यह वह ये वे इस उस "
        "इन उन क्या कैसे कैसा कैसी कौन कब कहाँ कहां क्यों लिए लिये अपने अपना अपनी मैं मेरा मेरी मेरे "
        "मुझे हम हमें हमारा तुम आप कि जो कुछ वाला वाले वाली करना करें करने करते चाहिए होता होती होते "
        "बारे "
        "എന്ത് എന്താണ് എന്തൊക്കെ എങ്ങനെ എവിടെ എപ്പോൾ എന്തിന് എന്തുകൊണ്ട് ആര് ഏത് ഏതാണ് ഒരു ഈ ആ "
        "ആണ് ഉണ്ട് ഇല്ല വേണം എന്ന് എന്നാൽ അത് ഇത് എന്റെ എനിക്ക് ഞാൻ നമ്മുടെ നിങ്ങൾ കൂടെ പോലെ മാത്രം"
    ).split()
)

# Bengali, Urdu, Marathi, Telugu, Tamil and Nepali: the pack stopwords (script and romanised), and
# the pack question frames as word runs ("bolo to"), each frame cut out of a query where it stands
# whole. Read once; a query with none of them takes no extra step. The Latin packs (Swahili,
# Indonesian, Vietnamese) add theirs only to a query in their language (`_latin`).
PACK_STOP = frozenset(
    normalize_for_search(w.lower())
    for part in ("script", "roman")
    for w in langpack.merged("stopwords", part)
)


def _frame_table(frames) -> dict[str, list[tuple[str, ...]]]:
    """{first word: the word runs it opens, longest first} of the frames."""
    table: dict[str, list[tuple[str, ...]]] = {}
    for frame in frames:
        if run := tuple(WORD_RE.findall(normalize_for_search(frame.lower()))):
            table.setdefault(run[0], []).append(run)
    for runs in table.values():
        runs.sort(key=len, reverse=True)
    return table


_PACK_FRAMES = langpack.merged("frames", "script") | langpack.merged("frames", "roman")
_FRAMES = _frame_table(_PACK_FRAMES)
_FRAME_HEADS = frozenset(_FRAMES)
_DROP = QUESTION_WORDS | PACK_STOP  # the words a query leaves (unless nothing else is left)


@functools.cache
def _latin(codes: frozenset[str]) -> tuple[frozenset[str], dict, frozenset[str]]:
    """(the words to drop, the frame table, its first words) of a query in the Latin packs
    `codes`: the above and theirs."""
    stop = {
        normalize_for_search(w.lower())
        for part in ("script", "roman")
        for w in langpack.latin_words(codes, "stopwords", part)
    }
    frames = _PACK_FRAMES | langpack.latin_words(codes, "frames", "script")
    table = _frame_table(frames | langpack.latin_words(codes, "frames", "roman"))
    return _DROP | stop, table, frozenset(table)


# Chinese question words and sentence-final particles (Simplified and Traditional), glued to
# the content in a Han run; idea from textfold. Longest first; a particle only at the run's
# end, so 吗啡 (morphine) and 呢子 (woollen cloth) stay whole.
ZH_QUESTION = re.compile(
    "为什么|為什麼|为何|為何|怎么样|怎麼樣|怎么|怎麼|怎样|怎樣|如何|什么|什麼|"
    "哪里|哪裡|哪儿|哪兒|哪个|哪個|哪些|多少|(?:吗|嗎|呢)$"
)


def _unframed(tokens: list[str], frames: dict[str, list[tuple[str, ...]]]) -> list[str]:
    """`tokens` less the pack frames that stand whole in them."""
    out, i = [], 0
    while i < len(tokens):
        run = next((r for r in frames.get(tokens[i], ()) if tuple(tokens[i : i + len(r)]) == r), ())
        out += [] if run else [tokens[i]]
        i += len(run) or 1
    return out


def _words(query: str) -> list[str]:
    """The query's words without stopwords and, unless nothing else is left, QUESTION_WORDS,
    the pack stopwords and frames (and the Chinese question words inside a Han word,
    ZH_QUESTION). A query in a Latin pack's language also loses that pack's."""
    return _split(query)[0]


def _split(query: str) -> tuple[list[str], frozenset[str]]:
    """`_words` and the Latin packs the query is in (`langpack.engaged`)."""
    tokens = WORD_RE.findall(normalize_for_search((query or "").lower()))
    words = [t for t in tokens if t not in STOPWORDS]
    drop, frames, heads = _DROP, _FRAMES, _FRAME_HEADS
    if codes := langpack.engaged(tokens):
        drop, frames, heads = _latin(codes)
    kept = [t for t in words if t not in drop]
    if not heads.isdisjoint(tokens):
        kept = [t for t in _unframed(tokens, frames) if t not in STOPWORDS and t not in drop]
    kept = [s for t in kept if (s := ZH_QUESTION.sub("", t) if HAN_RE.search(t) else t)]
    return kept or words, codes


def _quoted(words) -> list[str]:
    """Distinct FTS terms; short words match exactly: a prefix like "i"* would hit most of
    the vault."""
    return list(
        dict.fromkeys(
            x
            for t in words
            for x in (
                han_terms(t) if HAN_RE.search(t) else [f'"{t}"' + ("*" if len(t) > 3 else "")]
            )
        )
    )


def _terms(query: str) -> list[str]:
    words, codes = _split(query)
    return idaffix.terms(words, _quoted) if "id" in codes else _quoted(words)
