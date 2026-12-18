import unicodedata

import pytest

from keepfold.textnorm import MARKS, WORD_RE, mostly_non_latin
from keepfold.textnorm import normalize_for_search as norm

ZWJ, ZWNJ = "\u200d", "\u200c"
NTA = "\u0d28\u0d4d\u0d31"
KATABA = "\u0643\u064e\u062a\u064e\u0628\u064e"  # Arabic with harakat


def test_marks_are_every_bmp_mark_but_the_latin_diacritics():
    full = "".join(
        chr(c)
        for c in range(0x10000)
        if unicodedata.category(chr(c)) in ("Mn", "Mc")
        and not (0x0300 <= c <= 0x036F or 0x1DC0 <= c <= 0x1DFF)
    )
    assert full == MARKS  # the CJK, Hangul and private ranges the scan skips hold none
    assert len(MARKS) > 1000 and not {"'", '"'} & set(MARKS)  # safe inside the tokenize quotes
    assert set("\u093e\u094d\u093c\u0d3e\u0d4d\u0d57") <= set(MARKS)  # Hindi, Malayalam
    # Tamil, Bengali, Arabic, Hebrew, Telugu, Thai, Tibetan, Myanmar, Khmer
    assert set("\u0bcd\u0bbf\u09be\u064e\u05b8\u0c46\u0e34\u0f72\u102c\u17b6") <= set(MARKS)
    assert not {"\u0301", "\u0308", "\u1dc0"} & set(MARKS)  # remove_diacritics folds these
    assert WORD_RE.findall("भारत का इतिहास") == ["भारत", "का", "इतिहास"]
    assert WORD_RE.findall("കോഴിക്കോട് ബിരിയാണി") == ["കോഴിക്കോട്", "ബിരിയാണി"]
    assert WORD_RE.findall(f"தமிழ்நாடு বাংলাদেশ {KATABA}") == ["தமிழ்நாடு", "বাংলাদেশ", KATABA]


def test_word_re_keeps_the_latin_combining_marks_inside_a_word():
    """Yoruba "Ẹ̀kọ́" has no precomposed form: a mark must not split it."""
    assert WORD_RE.findall("Ẹ̀kọ́ café ét᷀") == [
        "Ẹ̀kọ́",
        "café",
        "ét᷀",
    ]
    assert not {"́", "᷀"} & set(MARKS)  # the tokenizer's own set is unchanged


@pytest.mark.parametrize(
    "cons, chillu",
    [
        ("\u0d23", "\u0d7a"),
        ("\u0d28", "\u0d7b"),
        ("\u0d30", "\u0d7c"),
        ("\u0d31", "\u0d7c"),
        ("\u0d32", "\u0d7d"),
        ("\u0d33", "\u0d7e"),
        ("\u0d15", "\u0d7f"),
    ],
)
def test_legacy_chillu_becomes_atomic(cons, chillu):
    assert norm(f"\u0d05{cons}\u0d4d{ZWJ}") == f"\u0d05{chillu}"


def test_nta_forms_fold_to_one():
    for s in (
        "\u0d7b\u0d4d\u0d31",
        "\u0d7b\u0d31",
        NTA,
        f"\u0d28\u0d4d{ZWJ}\u0d31",
        f"\u0d7b{ZWNJ}\u0d31",
    ):
        assert norm(f"\u0d0e{s}\u0d46") == f"\u0d0e{NTA}\u0d46"


def test_nukta_dropped_in_composed_and_decomposed_forms():
    kitab = "\u0915\u093f\u0924\u093e\u092c"
    assert norm("\u0915\u093c\u093f\u0924\u093e\u092c") == kitab
    assert norm("\u0958\u093f\u0924\u093e\u092c") == kitab  # NFC would decompose it
    assert [norm(chr(c)) for c in range(0x0958, 0x0960)] == list(
        "\u0915\u0916\u0917\u091c\u0921\u0922\u092b\u092f"
    )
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


def test_latin_letters_that_do_not_decompose_fold_to_their_base():
    """Vietnamese đ and the Hausa hooked letters have no accent to strip: a plain one folds."""
    assert norm("đĐ ɗƊ ɓƁ ƙƘ ƴƳ") == "dD dD bB kK yY"
    assert norm("đường") == "dường"  # the rest of the word is as before
    assert norm(norm("Đƙ")) == norm("Đƙ") == "Dk"


@pytest.mark.parametrize(
    "s",
    [
        "\u0958\u093f\u0924\u093e\u092c",
        f"\u0d0e\u0d28\u0d4d{ZWJ}\u0d31\u0d46",
        f"\u0d46{ZWJ}\u0d3e",
        "\u0929",
        f"\u0d7b{ZWNJ}\u0d31",
        "भारत का इतिहास",
        "Café कुल केला",
        "e\u0301\u0d46\u0d3e",
    ],
)
def test_idempotent(s):
    assert norm(norm(s)) == norm(s)


def test_mostly_non_latin():
    for q in (
        "भारत का इतिहास",
        "കോഴിക്കോട് ബിരിയാണി 2024",
        "தமிழ்நாடு",
        KATABA,
        "Москва",
        "東京の天気",
        "বাংলাদেশ",
    ):
        assert mostly_non_latin(q), q
    for q in (
        "history of India",
        "bharat ka itihas",
        "",
        "123",
        "YouTube videos about भारत",
        "café crème brûlée",
    ):
        assert not mostly_non_latin(q), q


KTB = "\u0643\u062a\u0628"
KTB_PERSIAN = "\u06a9\u062a\u0628"  # the same word with the Persian kaf: norm folds ك to ک
SHALOM, SHALOM_POINTED = "\u05e9\u05dc\u05d5\u05dd", "\u05e9\u05c1\u05b8\u05dc\u05d5\u05b9\u05dd"


def test_arabic_and_hebrew_points_dropped():
    assert norm(KATABA) == norm(KTB) == KTB_PERSIAN
    assert norm("\u0643\u0640\u062a\u0640\u0628") == KTB_PERSIAN  # tatweel
    assert (
        norm("\u0643\u0651\u064f\u062a\u0670\u0628\u06e1") == KTB_PERSIAN
    )  # shadda, dagger alef, sukun
    assert norm(SHALOM_POINTED) == norm(SHALOM) == SHALOM
    assert norm("\u05e9\u0591\u05dc\u05bf\u05d5\u05c4\u05dd\u05c7") == SHALOM  # cantillation
    assert norm("\ufb2a") == "\u05e9"  # a presentation form: NFC decomposes, the point drops
    assert norm("\u05d0\u05be\u05d1") == "\u05d0\u05be\u05d1"  # the maqaf is punctuation
    # hamza: NFC composes it first, then the alef form folds
    assert norm("\u0627\u0654") == norm("\u0623") == "\u0627"
    for s in (KATABA, SHALOM_POINTED, f"{KATABA} café भारत", "\ufb2a"):
        assert norm(norm(s)) == norm(s)


@pytest.mark.parametrize("variant", ["أ", "إ", "آ", "ٱ", "أ", "إ", "آ", "أَ"])
def test_arabic_alef_forms_fold_to_the_bare_alef(variant):
    """أ إ آ ٱ (composed, decomposed or pointed) are ا, as people type them."""
    word = f"{variant}حمد"
    assert norm(word) == "احمد" == norm(norm(word))  # احمد


def test_other_hamza_letters_stay():
    # waw and yeh with hamza and the lone hamza are letters of their own
    for s in ("ؤ", "ئ", "ء"):
        assert norm(s) == s


def test_arabic_kaf_and_yeh_fold_to_the_persian_ones():
    """Persian and Urdu keyboards type ک and ی where Arabic text holds ك and ي or ى."""
    assert norm("كتاب") == norm("کتاب") == "کتاب"
    assert norm("ي") == norm("ى") == norm("ی") == "ی"
    assert norm("دانشجوي") == norm("دانشجوی") == "دانشجوی"
    assert norm(norm("كتابي مستشفى")) == norm("كتابي مستشفى") == "کتابی مستشفی"
    assert norm(KATABA) == "کتب"  # with the points dropped first
    assert norm("\u064a\u0654") == "\u0626"  # yeh + hamza composes to the hamza letter: stays


def test_arabic_digits_fold_to_ascii():
    arabic_indic, extended = "٠١٢٣٤٥٦٧٨٩", "۰۱۲۳۴۵۶۷۸۹"
    assert norm(arabic_indic) == norm(extended) == "0123456789"  # all of Nd: test_digit_fold.py


def test_han_text_is_bigrams_and_leaves_other_scripts_alone():
    from keepfold.textnorm import han_bigrams, han_text

    assert han_bigrams("数据库") == ["数据", "据库"] and han_bigrams("猫") == ["猫"]
    assert han_text("数据库") == "数据 据库 库"  # bigrams plus the final character
    assert han_text("猫") == "猫"
    # a Latin word glued to Han is its own token; one set off by spaces is left to unicode61
    assert han_text("我在学React框架") == "我在 在学 学 React 框架 架"
    assert han_text("学 react 框架") == "学 框架 架"
    for text in ("knapsack dp", "भारत का इतिहास", "കോഴിക്കോട് ബിരിയാണി", "café", ""):
        assert han_text(text) == ""


def test_the_traditional_table_maps_single_characters_to_simplified():
    from keepfold import textnorm

    t = textnorm._t2s()
    assert t[ord("資")] == "资" and t[ord("庫")] == "库" and t[ord("數")] == "数"
    assert len(t) > 3000 and ord("数") not in t  # Simplified stays
    assert textnorm.han_fold("數據庫索引") == "数据库索引"
    assert textnorm.han_text("數據庫") == textnorm.han_text("数据库")
    assert textnorm.han_text("貓") == "猫"  # a one-character run


def test_text_without_han_never_loads_the_table(monkeypatch):
    from keepfold import textnorm

    def boom():
        raise AssertionError("table loaded")

    monkeypatch.setattr(textnorm, "_t2s", boom)
    for text in ("knapsack dp", "भारत का इतिहास", "കോഴിക്കോട് ബിരിയാണി", "café", ""):
        assert textnorm.han_text(text) == ""


def test_full_width_latin_and_digits_fold_to_ascii():
    assert norm("ＡＰＩ ｒｅａｄ ２０２６") == "API read 2026"
    assert norm("ＡＰＩ数据") == "API数据"
    assert norm(norm("Ｚａ０")) == "Za0"
    assert norm("＠＿") == "＠＿"  # only letters and digits fold


def test_assamese_ra_and_wa_fold_to_the_bengali_letters():
    """Assamese ৰ and ৱ are typed as Bengali র and ব on a Bengali keyboard, and back."""
    assert norm("অসমৰ") == norm("অসমর") == "অসমর"
    assert norm("গুৱাহাটী") == norm("গুবাহাটী") == "গুবাহাটী"
    assert norm(norm("ৰৱ")) == norm("ৰৱ") == "রব"
    assert WORD_RE.findall(norm("অসমৰ ৱাইফাই")) == ["অসমর", "বাইফাই"]  # whole words, not cut at ৰ or ৱ
    assert norm("বাংলা রবীন্দ্রনাথ") == "বাংলা রবীন্দ্রনাথ"  # Bengali text is left as it is
