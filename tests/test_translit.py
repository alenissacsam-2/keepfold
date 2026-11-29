"""SEARCH3b: Devanagari and Malayalam to Latin, and the loose skeleton both sides share."""

import pytest

from keepfold.textnorm import normalize_for_search
from keepfold.translit import columns, fold, skeleton, to_latin


def sk(s: str) -> str:
    return skeleton(normalize_for_search(s))


@pytest.mark.parametrize("script, latin", [
    ("भारत", "bhaarat"),  # the final inherent a dropped
    ("इतिहास", "itihaas"),
    ("समझना", "samajhnaa"),  # Hindi's medial schwa (VC_CV) dropped too
    ("बचपन", "bachpan"),
    ("कमरा", "kamraa"),
    ("क्या", "kyaa"),
    ("हिंदी", "hindii"),  # anusvara: n
    ("क्षमा", "kshamaa"),
    ("नमस्ते", "namaste"),
    ("ബിരിയാണി", "biriyaani"),
    ("മലയാളം", "malayaalam"),  # Malayalam keeps its inherent a; anusvara: m
    ("എന്റെ", "ente"),  # the nta cluster
    ("കുറിപ്പുകൾ", "kurippukal"),  # a chillu
    ("ഇങ്ങനെ", "ingane"),
    ("ഞാൻ", "njaan"),
    ("കോഴിക്കോട്", "kozhikkot"),  # a final virama: no vowel
])
def test_common_words_in_latin(script, latin):
    assert to_latin(normalize_for_search(script)) == latin


def test_other_text_is_left_alone_and_danda_is_a_space():
    assert to_latin("Two Pointers, café") == "Two Pointers, café"
    assert to_latin("नमस्ते। bye") == "namaste  bye"


@pytest.mark.parametrize("script, typed", [
    ("भारत का इतिहास", "bharat ka itihas"),
    ("ബിരിയാണി", "biriyani"),
    ("കോഴിക്കോട്", "kozhikode"),
    ("എന്റെ കുറിപ്പുകൾ", "ente kurippukal"),
    ("पिछले हफ़्ते", "pichle hafte"),
    ("क्या है", "kya hai"),
    ("ज़िंदगी", "zindagi"),
    ("വീട്", "veedu"),
    ("കണ്ടത്", "kandathu"),
    ("മാസം", "maasam"),
    ("पढ़ाई", "padhai"),
])
def test_script_and_its_romanised_spelling_share_a_skeleton(script, typed):
    assert sk(script) == sk(typed)


@pytest.mark.parametrize("a, b", [("bhaarat", "bharat"), ("kshama", "xama"), ("phal", "fal"),
                                  ("veedu", "vidu"), ("pooja", "puja"), ("zhi", "li"),
                                  ("khana", "kana"), ("wada", "vada"), ("kozhikode", "kolikot"),
                                  ("pattu", "patu"), ("Bharat", "BHARAT")])
def test_fold_rules(a, b):
    assert fold(a) == fold(b)


def test_fold_keeps_what_tells_words_apart():
    assert fold("ki") != fold("ka") and fold("bharat") != fold("barik")
    assert fold("a") == "a" and fold("") == ""


@pytest.mark.parametrize("s", ["bharat ka itihas", "kozhikode biryani", "the quick brown fox",
                               "kssh pph zhh ooo eee aue dd", "भारत का इतिहास",
                               "എന്റെ കുറിപ്പുകൾ", "Two Pointers 42"])
def test_idempotent(s):
    once = skeleton(normalize_for_search(s))
    assert fold(once) == once and skeleton(once) == once


def test_columns_hold_script_skeletons_and_latin_names():
    names, body, latin = columns("भारत notes", "## इतिहास\nEnglish text here")
    assert (names, body) == ("barat", "itihas") and latin == fold("  notes")
    assert columns("Two Pointers", "plain English body") == ("", "", fold("Two Pointers"))
