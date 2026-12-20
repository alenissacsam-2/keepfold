"""The word regexes outside `translit` read Meitei Mayek (Manipuri) and Ol Chiki (Santali) words
whole. Python's `\\w` holds the letters of both scripts but not Meitei Mayek's vowel signs and its
apun iyek (virama), so a regex that adds only the marks of U+0900-0DFF cut a Manipuri word at every
sign: the graph's name keys, an update line's words, a `//forget:` name's word edges and a
tombstone's tokens. Ol Chiki's letters (Lo) and modifiers U+1C78-1C7D (Lm) are `\\w` already; the
Ol Chiki cases prove it."""

import json
import re
from hashlib import sha1
from pathlib import Path

import pytest

from keepfold import cascade, implicit, tombstone
from keepfold.forget import matching

BENCH = Path(__file__).parent / "fixtures" / "bench"
GOLDEN = Path(__file__).parent / "fixtures" / "word_marks_base.json"

# (word, what it holds): from the Manipuri bench notes, the loanwords hostel and library in Meitei
# Mayek; the apun iyek U+ABED joins a consonant cluster, the vowel signs are U+ABE3-ABEA
HOSTEL = "ꯍꯣꯁ꯭ꯇꯦꯜ"
LIBRARY = "ꯂꯥꯏꯕ꯭ꯔꯦꯔꯤ"
# Santali words of the language pack: Ol Chiki letters with the modifiers U+1C79 and U+1C78
OL_SARDI = "ᱥᱟᱹᱨᱫᱤ"
OL_TAHENJ = "ᱛᱟᱦᱮᱸᱡ"
OL_SAGUN = "ᱥᱟᱹᱜᱩᱱ"
WORDS = [HOSTEL, LIBRARY, OL_SARDI, OL_TAHENJ]
IDS = ["hostel", "library", "sardi", "tahenj"]


REGEXES = [
    cascade._TOKEN,
    cascade._CHAT_WORD,
    implicit._UPDATE_WORD,
    re.compile(matching.WORD + "+"),
    tombstone._TOK,
]
REGEX_IDS = ["cascade-word", "cascade-chat-word", "update-word", "forget-word", "tombstone-tok"]


@pytest.mark.parametrize("regex", REGEXES, ids=REGEX_IDS)
@pytest.mark.parametrize(
    "words", [[HOSTEL, LIBRARY], [OL_SARDI, OL_TAHENJ]], ids=["meitei-mayek", "ol-chiki"]
)
def test_each_word_regex_keeps_a_word_of_either_script_whole(regex, words):
    assert regex.findall(f"{words[0]} {words[1]}, ({words[0]}). {words[1]}") == [
        words[0],
        words[1],
        words[0],
        words[1],
    ]


@pytest.mark.parametrize("pair", [(HOSTEL, LIBRARY), (OL_SARDI, OL_SAGUN)], ids=["mtei", "olck"])
def test_the_graph_names_a_pair_of_title_words_whole(pair):
    assert cascade.names(" ".join(pair)) == {" ".join(pair)}


@pytest.mark.parametrize("word", WORDS, ids=IDS)
def test_has_finds_a_name_only_as_a_whole_word(word):
    assert cascade._has(f"ꯑꯗꯨ {word} ꯑꯁꯤ", word)
    assert not cascade._has(word, word[:3])


@pytest.mark.parametrize("word", WORDS, ids=IDS)
def test_tombstone_words_keep_the_whole_word_and_its_span(word):
    text = f"ꯑꯗꯨ {word} ꯑꯁꯤ"
    got = tombstone.words(text)
    start = text.index(word)
    assert (start, start + len(word)) in [(s, e) for _, s, e in got]
    assert len(got) == 3


@pytest.mark.parametrize("word", WORDS, ids=IDS)
def test_update_words_keep_the_whole_word(word):
    assert implicit._UPDATE_WORD.findall(word) == [word]


# ---- a `//forget:` name matches the word standing alone, never inside a longer one ---------------


def _forget(name: str, text: str) -> bool:
    return matching._pattern([name]).search(text) is not None


@pytest.mark.parametrize("word", WORDS, ids=IDS)
def test_forget_matches_a_word_standing_alone(word):
    assert _forget(word, word)
    assert _forget(word, f"ꯑꯗꯨ {word} ꯑꯁꯤ")
    assert _forget(word, f"({word}).")


def test_forget_does_not_match_a_meitei_mayek_prefix_before_an_apun_iyek():
    # ꯍꯣꯁ ends in a letter and the next character in HOSTEL is the apun iyek: not a word edge
    assert not _forget(HOSTEL[:3], HOSTEL)
    assert not _forget("ꯂꯥꯏꯕ", LIBRARY)


def test_forget_does_not_match_a_meitei_mayek_suffix_after_an_apun_iyek():
    assert not _forget("ꯇꯦꯜ", HOSTEL)
    assert not _forget("ꯔꯦꯔꯤ", LIBRARY)


def test_forget_does_not_match_a_name_ending_in_a_vowel_sign_inside_a_longer_word():
    # ꯃꯤ ends in the vowel sign ꯤ (U+ABE4)
    assert not _forget("ꯃꯤ", "ꯃꯤꯇꯩꯂꯣꯟ")
    assert _forget("ꯃꯤ", "ꯑꯗꯨ ꯃꯤ ꯑꯁꯤ")


def test_forget_does_not_match_a_name_starting_with_a_vowel_sign_inside_a_longer_word():
    assert not _forget("ꯤꯇꯩ", "ꯃꯤꯇꯩꯂꯣꯟ")
    assert not _forget("ꯣꯟ", "ꯃꯤꯇꯩꯂꯣꯟ")


@pytest.mark.parametrize(
    ("name", "text"),
    [(OL_SARDI[:3], OL_SARDI), (OL_SARDI[1:], OL_SARDI), (OL_TAHENJ[:4], OL_TAHENJ)],
    ids=["prefix", "suffix", "before-modifier"],
)
def test_forget_does_not_match_inside_a_longer_ol_chiki_word(name, text):
    assert not _forget(name, text)


# ---- every other script reads as before ------------------------------------------------


def _bench_rows() -> list[str]:
    """Each bench row that is neither Manipuri (either script) nor Santali, in file order."""
    out = []
    for f in ("docs", "questions", "heldout", "negatives-5dec"):
        for line in (BENCH / f"{f}.jsonl").read_text("utf-8").splitlines():
            row = json.loads(line)
            if any(tag in row["id"] for tag in ("-mni-", "-mnib-", "-sat-")):
                continue
            out.append(" ".join(str(row.get(k, "")) for k in ("title", "text", "q")).strip())
    return out


def _digests(rows: list[str]) -> dict[str, str]:
    """A sha1 per changed regex (and `names`, which rests on one) over every row's output."""
    regexes = {
        "cascade._TOKEN.findall": cascade._TOKEN.findall,
        "cascade._CHAT_WORD": cascade._CHAT_WORD.findall,
        "implicit._UPDATE_WORD": implicit._UPDATE_WORD.findall,
        "forget.WORD": re.compile(matching.WORD + "+").findall,
        "tombstone._TOK": tombstone._TOK.findall,
        "cascade.names": lambda t: sorted(cascade.names(t)),
    }
    return {
        name: sha1(json.dumps([fn(t) for t in rows], ensure_ascii=False).encode()).hexdigest()
        for name, fn in regexes.items()
    }


def test_every_other_scripts_words_are_what_they_were_before_the_meitei_mayek_marks():
    """`word_marks_base.json` holds each regex's output over every bench row that is neither
    Manipuri nor Santali, made by 23ea6c04's code (before Meitei Mayek's marks joined the classes)
    over the rows of cbd1e5e6."""
    base = json.loads(GOLDEN.read_text("utf-8"))
    rows = _bench_rows()
    assert len(rows) == base.pop("rows") >= 1800
    assert _digests(rows) == base
