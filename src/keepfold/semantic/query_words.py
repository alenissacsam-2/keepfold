"""Split a query into the words and FTS terms the keyword arms search for.

Stopwords, question frames ("how many", "did I") and Chinese question words leave the query
unless nothing else is left, because they are in almost no answer page."""

from __future__ import annotations

import functools
import re
from collections.abc import Iterable

from keepfold import idaffix, kokstem, langpack, taint
from keepfold.index import STOPWORDS, han_terms
from keepfold.textnorm import HAN_RE, RUN_RE, WORD_RE, normalize_for_search

__all__ = [
    "QUESTION_WORDS",
    "ZH_QUESTION",
    "roman_urdu",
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

# The pack stopwords (script and romanised) and the pack question frames as word runs ("bolo to"),
# each frame cut out of a query where it stands whole. Read once; a query with none of them takes
# no extra step. A script word is its language's: it leaves every query. A romanised word of one
# of the eleven Indian packs below is also a word people type in English letters inside an English
# or Hinglish question, so it leaves only a query that is in that pack (`_roman_engaged`). The
# Latin packs (Swahili, Indonesian, Vietnamese) add theirs only to a query in their language
# (`_tables`). Sinhala's romanised words ("mama", "oya", "mage") are English names too: they are
# gated like the Indian packs' (E-NOSTOP', 27 Dec 2026).
ROMAN_PACKS = ("bn", "as", "mr", "ne", "gu", "kn", "or", "pa", "ta", "te", "ur", "sat", "mni", "si")
# Urdu's romanised stopwords and frames are Roman Hindi's too (ka, kya, mein, "ke baare mein"), so
# only its own markers (`langpack.roman_own`: imtihan, jumeraat) show a query is Urdu
# a pack is engaged by this many distinct words of its romanised vocabulary (markers, stopwords
# and the words of its frames); one long word does it when nothing else in the query says it is
# English, since one is an English word often enough ("which IDE", "the mane")
ROMAN_MIN = 2


def _norm(word: str) -> str:
    return normalize_for_search(word.lower())


def _ungated_roman(field: str) -> frozenset[str]:
    """The romanised `field` strings of the packs whose romanised words every query reads."""
    got = langpack.per_pack(field, "roman")
    return frozenset(w for c, ws in got.items() if c not in ROMAN_PACKS for w in ws)


# Marathi and Nepali share Devanagari with Hindi, Bengali and Assamese share a script, and each list
# acts on every text of the script (Nepali मलाई is Hindi "cream", Assamese মই is Bengali "ladder").
# Arm B (docs/benchmarks/prereg/E-NOSTOP.md): a list acts only when its language is in the
# picker's `languages`, or always when the picker was never answered (today's behaviour).
SHARED_SCRIPT = {"deva": ("hi", "mr", "ne"), "beng": ("bn", "as")}  # Hindi has no pack
SHARED_PACKS = ("mr", "ne", "bn", "as")
SHARED_ARM = (
    "B"  # "A" today's, "B" gated by the picker, "C" B with the picked languages' intersection
)


def _script_words(field: str, codes: Iterable[str] | None = None) -> dict[str, frozenset[str]]:
    """{pack: its script `field` strings, normalised} of `codes`, or of the packs outside
    SHARED_PACKS that `langpack.merged` reads in every text."""
    gated = langpack.gated_script_codes()
    out = {}
    for c, ws in langpack.per_pack(field, "script").items():
        if codes is None and c not in SHARED_PACKS or codes is not None and c in codes:
            out[c] = frozenset(
                _norm(w)
                for w in ws
                if codes is not None or c not in gated or not langpack.gated_word(c, w)
            )
    return out


_SHARED_STOP = _script_words("stopwords", SHARED_PACKS)
_SHARED_FRAMES = _script_words("frames", SHARED_PACKS)
_HINDI_STOP = frozenset(w for w in QUESTION_WORDS if not w.isascii())  # Hindi's own list


def picked_languages() -> frozenset[str] | None:
    """The picker's `languages` (config key Setup writes), None when it was never answered."""
    got = taint.config().get("languages")
    return (
        frozenset(c for c in got if isinstance(c, str)) if isinstance(got, list) and got else None
    )


@functools.cache
def _shared(picked: frozenset[str] | None, arm: str) -> tuple[frozenset[str], frozenset[str]]:
    """(stopwords, frames) the shared-script packs add to a query, for the `picked` languages."""
    on = {c for c in SHARED_PACKS if picked is None or arm == "A" or c in picked}
    stop = {c: _SHARED_STOP.get(c, frozenset()) for c in on}
    if (
        arm == "C" and picked is not None
    ):  # a word stays only if every picked language of its script drops it
        for langs in SHARED_SCRIPT.values():
            mine = [c for c in langs if c in picked]
            common = (
                frozenset.intersection(*(_SHARED_STOP.get(c, _HINDI_STOP) for c in mine))
                if mine
                else frozenset()
            )
            stop = {c: ws & common if c in mine else ws for c, ws in stop.items()}
    return (
        frozenset().union(*stop.values()),
        frozenset().union(*(_SHARED_FRAMES.get(c, frozenset()) for c in on)),
    )


PACK_STOP = frozenset().union(*_script_words("stopwords").values()) | frozenset(
    map(_norm, _ungated_roman("stopwords"))
)


def _frame_table(frames) -> dict[str, list[tuple[str, ...]]]:
    """{first word: the word runs it opens, longest first} of the frames."""
    table: dict[str, list[tuple[str, ...]]] = {}
    for frame in frames:
        if run := tuple(WORD_RE.findall(_norm(frame))):
            table.setdefault(run[0], []).append(run)
    for runs in table.values():
        runs.sort(key=len, reverse=True)
    return table


_PACK_FRAMES = frozenset().union(*_script_words("frames").values()) | _ungated_roman("frames")
_DROP = QUESTION_WORDS | PACK_STOP  # the words a query leaves (unless nothing else is left)


class _RomanPack:
    """What one Indian pack drops from a query typed in English letters, and what shows the
    query is in the pack."""

    def __init__(self, code: str) -> None:
        stop = langpack.per_pack("stopwords", "roman").get(code, ())
        frames = langpack.per_pack("frames", "roman").get(code, ())
        marks = (w for w in langpack.per_pack("markers").get(code, ()) if w.isascii())
        self.stop = frozenset(map(_norm, stop))
        self.frames = frames
        if code in langpack.ROMAN_SHARED:
            words = {_norm(w) for w in langpack.roman_own(code)}
        else:
            words = {_norm(w) for w in marks} | self.stop
            words |= {w for f in frames for w in WORD_RE.findall(_norm(f))}
        self.vocab = words - STOPWORDS  # an English function word ("to" of "bolo to") shows nothing
        ranges = langpack.load(code)["script"]["ranges"]
        self.blocks = {
            b for r in ranges for b in range(int(r[:4], 16) >> 7, (int(r[5:], 16) >> 7) + 1)
        }


_NONE: frozenset[str] = frozenset()
_ROMAN = {c: _RomanPack(c) for c in ROMAN_PACKS}
_ROMAN_WORDS = frozenset().union(*(p.vocab for p in _ROMAN.values()))
_ROMAN_MARKS = frozenset(
    _norm(w) for ws in langpack.per_pack("markers").values() for w in ws if w.isascii()
)


# {word: the packs whose vocabulary holds it}, and the words that can engage a pack alone
_ROMAN_OF = {w: tuple(c for c, p in _ROMAN.items() if w in p.vocab) for w in _ROMAN_WORDS}
_SOLO = frozenset(w for w in _ROMAN_WORDS if len(w) > 2 or w in _ROMAN_MARKS)


def _roman_engaged(tokens: list[str], latin: bool) -> frozenset[str]:
    """The Indian packs a query is in: it holds ROMAN_MIN distinct words of the pack's romanised
    vocabulary, or one such word, of 3+ letters or a marker ("ni", "ma", "er" are words of other
    languages too), in a query with no English function word and no Latin pack (`latin`), or
    with a letter of the pack's script ("माझे ML notes kuthe")."""
    if _ROMAN_WORDS.isdisjoint(tokens):  # the one check an English query pays
        return _NONE
    seen = _ROMAN_WORDS.intersection(tokens)
    if len(seen) < ROMAN_MIN and seen.isdisjoint(_SOLO):
        return _NONE
    count: dict[str, int] = {}
    for w in seen:
        for c in _ROMAN_OF[w]:
            count[c] = count.get(c, 0) + 1
    out = {c for c, n in count.items() if n >= ROMAN_MIN}
    if alone := {c for w in seen & _SOLO for c in _ROMAN_OF[w]} - out:
        blocks = {ord(c) >> 7 for t in tokens for c in t if c > "\u00ff"}
        plain = not (blocks or latin) and STOPWORDS.isdisjoint(tokens)  # no English function word
        out |= {c for c in alone if plain or not blocks.isdisjoint(_ROMAN[c].blocks)}
    return frozenset(out)


_UR_WORDS = _ROMAN["ur"].vocab


def roman_urdu(tokens: set[str]) -> bool:
    """Whether a query's words are Roman Urdu: one of Urdu's own words (imtihan, jumeraat) in a
    query that is no English or Latin-pack one, or two of them (`_roman_engaged`)."""
    if _UR_WORDS.isdisjoint(tokens):  # the one check an English or Hinglish query pays
        return False
    return "ur" in _roman_engaged(list(tokens), bool(langpack.engaged(tokens)))


@functools.cache
def _tables(
    latin: frozenset[str], roman: frozenset[str], shared: tuple[frozenset[str], frozenset[str]]
) -> tuple[frozenset[str], dict, frozenset[str]]:
    """(the words to drop, the frame table, its first words) of a query in the Latin packs
    `latin` and the Indian packs `roman`, with the shared-script words `shared` (`_shared`): the
    base ones and theirs."""
    stop = set(shared[0])
    stop |= {
        _norm(w)
        for part in ("script", "roman")
        for w in langpack.latin_words(latin, "stopwords", part)
    }
    frames = set(_PACK_FRAMES) | shared[1]
    frames |= langpack.latin_words(latin, "frames", "script")
    frames |= langpack.latin_words(latin, "frames", "roman")
    for c in roman:
        stop |= _ROMAN[c].stop
        frames.update(_ROMAN[c].frames)
    table = _frame_table(frames)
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
    if not any(  # most queries that open a frame word stand in none: no copy then
        tuple(tokens[i : i + len(r)]) == r for i, t in enumerate(tokens) for r in frames.get(t, ())
    ):
        return tokens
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
    codes = langpack.engaged(tokens)
    roman = _roman_engaged(tokens, bool(codes))
    drop, frames, heads = _tables(codes, roman, _shared(picked_languages(), SHARED_ARM))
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
                han_terms(t) if RUN_RE.search(t) else [f'"{t}"' + ("*" if len(t) > 3 else "")]
            )
        )
    )


def _terms(query: str) -> list[str]:
    words, codes = _split(query)
    quote = kokstem.quoting(_quoted) if "kok" in codes else _quoted
    return idaffix.terms(words, quote, engaged="id" in codes)
