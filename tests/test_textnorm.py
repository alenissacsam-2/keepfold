import unicodedata

import pytest

from keepfold.textnorm import MARKS, WORD_RE, mostly_indic
from keepfold.textnorm import normalize_for_search as norm

ZWJ, ZWNJ = "\u200d", "\u200c"
NTA = "\u0d28\u0d4d\u0d31"


def test_marks_are_the_two_blocks_vowel_signs_viramas_and_nukta():
    assert len(MARKS) == 57
    assert set("\u093e\u094d\u093c\u0d3e\u0d4d\u0d57") <= set(MARKS)
    assert all(unicodedata.category(c) in ("Mn", "Mc") for c in MARKS)
    assert WORD_RE.findall("भारत का इतिहास") == ["भारत", "का", "इतिहास"]
    assert WORD_RE.findall("കോഴിക്കോട് ബിരിയാണി") == ["കോഴിക്കോട്", "ബിരിയാണി"]


@pytest.mark.parametrize("cons, chillu", [("\u0d23", "\u0d7a"), ("\u0d28", "\u0d7b"),
                                          ("\u0d30", "\u0d7c"), ("\u0d31", "\u0d7c"),
                                          ("\u0d32", "\u0d7d"), ("\u0d33", "\u0d7e"),
                                          ("\u0d15", "\u0d7f")])
def test_legacy_chillu_becomes_atomic(cons, chillu):
    assert norm(f"\u0d05{cons}\u0d4d{ZWJ}") == f"\u0d05{chillu}"


def test_nta_forms_fold_to_one():
    for s in ("\u0d7b\u0d4d\u0d31", "\u0d7b\u0d31", NTA, f"\u0d28\u0d4d{ZWJ}\u0d31",
              f"\u0d7b{ZWNJ}\u0d31"):
        assert norm(f"\u0d0e{s}\u0d46") == f"\u0d0e{NTA}\u0d46"


def test_nukta_dropped_in_composed_and_decomposed_forms():
    kitab = "\u0915\u093f\u0924\u093e\u092c"
    assert norm("\u0915\u093c\u093f\u0924\u093e\u092c") == kitab
    assert norm("\u0958\u093f\u0924\u093e\u092c") == kitab  # NFC would decompose it
    assert [norm(chr(c)) for c in range(0x0958, 0x0960)] == list(
        "\u0915\u0916\u0917\u091c\u0921\u0922\u092b\u092f")
    assert norm("\u0929") == norm("\u0928\u093c") == "\u0928"  # NFC composes this one
    assert norm("\u0931") == "\u0930" and norm("\u0934") == "\u0933"


def test_joiners_stripped_and_nfc():
    assert norm(f"\u0915\u094d{ZWNJ}\u0937") == "\u0915\u094d\u0937"
    assert norm(f"\u0d1a\u0d4d{ZWJ}\u0d1a") == "\u0d1a\u0d4d\u0d1a"  # not a chillu
    assert norm("\u0d46\u0d3e") == norm("\u0d4a") == "\u0d4a"  # NFC, by hand
    assert norm("\u0d47\u0d3e") == "\u0d4b" and norm("\u0d46\u0d57") == "\u0d4c"
    assert norm(f"\u0d46{ZWJ}\u0d3e") == "\u0d4a"  # a dropped joiner composes after
    assert norm("cafe\u0301 भारत") == "caf\u00e9 भारत"  # NFC outside the two scripts
    assert norm("\u00c5ngstr\u00f6m") == "\u00c5ngstr\u00f6m"


@pytest.mark.parametrize("s", ["Two pointers", "café au lait", "", "x-y_z 42"])
def test_latin_unchanged(s):
    assert norm(s) == s


@pytest.mark.parametrize("s", ["\u0958\u093f\u0924\u093e\u092c",
                               f"\u0d0e\u0d28\u0d4d{ZWJ}\u0d31\u0d46",
                               f"\u0d46{ZWJ}\u0d3e", "\u0929", f"\u0d7b{ZWNJ}\u0d31",
                               "भारत का इतिहास", "Café कुल केला", "e\u0301\u0d46\u0d3e"])
def test_idempotent(s):
    assert norm(norm(s)) == norm(s)


def test_mostly_indic():
    assert mostly_indic("भारत का इतिहास") and mostly_indic("കോഴിക്കോട് ബിരിയാണി 2024")
    assert not mostly_indic("history of India") and not mostly_indic("bharat ka itihas")
    assert not mostly_indic("") and not mostly_indic("123")
    assert not mostly_indic("YouTube videos about भारत")
