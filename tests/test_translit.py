"""The Brahmic scripts to Latin, and the loose skeleton both sides share."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold.textnorm import normalize_for_search
from keepfold.translit import (
    _arabic_readings,
    arabic_keys,
    columns,
    cons_key,
    fold,
    latin_key,
    skeleton,
    to_latin,
)


def sk(s: str) -> str:
    return skeleton(normalize_for_search(s))


@pytest.mark.parametrize(
    "script, latin",
    [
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
    ],
)
def test_common_words_in_latin(script, latin):
    assert to_latin(normalize_for_search(script)) == latin


def test_other_text_is_left_alone_and_danda_is_a_space():
    assert to_latin("Two Pointers, café") == "Two Pointers, café"
    assert to_latin("नमस्ते। bye") == "namaste  bye"


@pytest.mark.parametrize(
    "script, typed",
    [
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
    ],
)
def test_script_and_its_romanised_spelling_share_a_skeleton(script, typed):
    assert sk(script) == sk(typed)


@pytest.mark.parametrize(
    "a, b",
    [
        ("bhaarat", "bharat"),
        ("kshama", "xama"),
        ("phal", "fal"),
        ("veedu", "vidu"),
        ("pooja", "puja"),
        ("zhi", "li"),
        ("khana", "kana"),
        ("wada", "vada"),
        ("kozhikode", "kolikot"),
        ("pattu", "patu"),
        ("Bharat", "BHARAT"),
    ],
)
def test_fold_rules(a, b):
    assert fold(a) == fold(b)


def test_fold_keeps_what_tells_words_apart():
    assert fold("ki") != fold("ka") and fold("bharat") != fold("barik")
    assert fold("a") == "a" and fold("") == ""


@pytest.mark.parametrize(
    "s",
    [
        "bharat ka itihas",
        "kozhikode biryani",
        "the quick brown fox",
        "kssh pph zhh ooo eee aue dd",
        "yyy eye aye yea eeo iyo",
        "idea video stereo they",
        "भारत का इतिहास",
        "എന്റെ കുറിപ്പുകൾ",
        "Two Pointers 42",
    ],
)
def test_idempotent(s):
    once = skeleton(normalize_for_search(s))
    assert fold(once) == once and skeleton(once) == once


def test_columns_hold_script_skeletons_and_latin_names():
    names, body, latin, words = columns("भारत notes", "## इतिहास\nEnglish text here")
    assert (names, body) == ("barat", "itihas") and latin == fold("  notes")
    # "her": under VARIANT_MIN; then the keys of the Devanagari words
    assert words == "englis text 0brt 0ths" and fold("here") == "her"
    assert columns("Two Pointers", "plain English body") == (
        "",
        "",
        fold("Two Pointers"),
        "plain englis boty",
    )


def test_words_column_keeps_each_long_latin_skeleton_once():
    """The Latin words' skeletons, each once, of VARIANT_MIN+ letters, ASCII only
    (no numbers, no Arabic or accented words, no Hindi or Malayalam: those have their own)."""
    words = columns("", "Biryani and biriyani, the BIRYANI! 2026 cafés كتاب वीडियो video")[3]
    assert words == "biriani vitio"


@pytest.mark.parametrize(
    "a, b",
    [
        ("biriyani", "biryani"),  # y against i, and a vowel run
        ("biryani", "बिरयानी"),
        ("biriyani", "ബിരിയാണി"),
        ("बिरयानी", "ബിരിയാണി"),
        ("video", "वीडियो"),
        ("video", "വീഡിയോ"),
        ("वीडियो", "വീഡിയോ"),  # an English loanword
        ("tayyari", "taiyari"),
        ("tayyari", "तैयारी"),  # doubled letters
        ("paayasam", "payasam"),
        ("paayasam", "പായസം"),
    ],
)
def test_spelling_and_script_variants_share_a_skeleton(a, b):
    assert sk(a) == sk(b)


@pytest.mark.parametrize(
    "a, b",
    [
        ("क्या", "किया"),
        ("क्या", "की"),
        ("किया", "की"),  # under 5 letters a y stays: kya, kiya, ki
        ("key", "की"),
        ("tea", "थी"),
        ("they", "थी"),  # nor do short English words become Hindi's
        ("yellow", "ellow"),  # a y starting a word stays a y
        ("kiyaa", "kaayaa"),
        ("video", "vidaa"),
        ("bread", "breed"),  # other vowels stay apart
    ],
)  # ("radio", "रेडियो") now meet through the loanword list: see test_phonetic_search
def test_variants_keep_their_vowels_apart(a, b):
    assert sk(a) != sk(b)


# ---- the other seven Brahmic blocks: Bengali, Gurmukhi, Gujarati, Odia, Tamil, Telugu, Kannada --
def meets(script: str, typed: str) -> bool:
    """The typed word's skeleton is one of the script word's (a letter of several sounds, Tamil's
    க, gives a skeleton for each)."""
    return sk(typed) in sk(script).split()


BRAHMIC_PAIRS = [
    # Bengali: the inherent vowel reads o and is dropped at the end, anusvara is ng
    ("বাংলা", "bangla"),
    ("কলকাতা", "kolkata"),
    ("ঢাকা", "dhaka"),
    ("ভালোবাসা", "bhalobasha"),
    ("বাংলাদেশ", "bangladesh"),
    ("কবিতা", "kobita"),
    # Tamil: one letter for k, g and h, for ch, s and j, for p and b; ழ is zh
    ("கணபதி", "ganapathi"),
    ("கணபதி", "kanapathi"),
    ("தமிழ்", "tamil"),
    ("சென்னை", "chennai"),
    ("சென்னை", "jennai"),
    ("மதுரை", "madurai"),
    ("வணக்கம்", "vanakkam"),
    ("தங்கம்", "thangam"),
    # Telugu: a final u, an anusvara that is n inside a word and m at its end
    ("తెలుగు", "telugu"),
    ("ఆంధ్ర", "andhra"),
    ("విశాఖపట్నం", "visakhapatnam"),
    ("బంగారం", "bangaram"),
    ("గురువు", "guruvu"),
    # Gurmukhi: tippi and addak
    ("ਪੰਜਾਬ", "panjab"),
    ("ਸਿੱਖ", "sikh"),
    ("ਹਿੰਦੀ", "hindi"),
    # Gujarati
    ("ગુજરાત", "gujarat"),
    ("ગાંધી", "gandhi"),
    # Odia (its nukta ଡ଼ dropped)
    ("ଓଡ଼ିଆ", "odia"),
    ("ଜଗନ୍ନାଥ", "jagannath"),
    # Kannada
    ("ಕನ್ನಡ", "kannada"),
    ("ಬೆಂಗಳೂರು", "bengaluru"),
]


@pytest.mark.parametrize(("script", "typed"), BRAHMIC_PAIRS)
def test_script_and_its_romanised_spelling_meet_in_every_brahmic_block(script, typed):
    assert meets(script, typed)


@pytest.mark.parametrize(
    ("script", "typed"),
    [
        ("বাংলা", "bangladesh"),
        ("কলকাতা", "dhaka"),
        ("கணபதி", "ganesh"),
        ("தமிழ்", "telugu"),
        ("తెలుగు", "tamil"),
        ("ગુજરાત", "gandhi"),
        ("ਪੰਜਾਬ", "hindi"),
        ("ಕನ್ನಡ", "kannadiga"),
    ],
)
def test_different_words_stay_apart_in_every_brahmic_block(script, typed):
    assert not meets(script, typed)


def test_a_tamil_word_is_one_spelling_a_sound_of_its_letters_and_a_doubled_letter_one_sound():
    assert to_latin("தமிழ்") == "tamizh"
    assert to_latin("கக") == "kaka kaga kaha gaka gaga gaha haka haga haha"
    assert to_latin("க்க") == "kka"  # a doubled letter is voiceless


def test_a_word_with_many_choices_keeps_two_spellings():
    word = "கசபகசபகசப"  # 3 letters with 3, 3 and 2 readings, three times
    assert len(to_latin(word).split()) == 2


def test_each_block_keeps_its_digits_and_punctuation_out_of_a_word():
    assert to_latin("১২৩ বাংলা ৳") == "১২৩ baanglaa ৳"  # digits, the taka sign
    assert to_latin("௧௨௩ தமிழ்") == "௧௨௩ tamizh"


@settings(max_examples=300, deadline=None)
@given(st.text(alphabet=st.characters(min_codepoint=0x0900, max_codepoint=0x0D7F), max_size=40))
def test_to_latin_of_what_it_returned_is_unchanged_over_the_nine_blocks(text):
    once = to_latin(text)
    assert to_latin(once) == once
    assert skeleton(once) == skeleton(text)
    assert skeleton(skeleton(text)) == skeleton(text)


def test_words_of_two_blocks_with_no_space_between_stay_two_words():
    assert to_latin("भारतമലയാളം") == "bhaaratmalayaalam"
    assert columns("", "भारतമലയാളം")[1] == "barat malaialam"


# the consonant key: Urdu, Hindi and Roman spellings of one word meet in one key
TRIPLES = [  # Urdu, Hindi, a Roman spelling, the key
    ("کتاب", "किताब", "kitab", "ktb"),
    ("نہاری", "निहारी", "nihari", "nhr"),
    ("بجلی", "बिजली", "bijli", "bjl"),
    ("ہیلمٹ", "हेलमेट", "helmet", "hlmt"),
    ("الماری", "अलमारी", "almari", "lmr"),
    ("بہت", "बहुत", "bahut", "bht"),
    ("کمرہ", "कमरा", "kamra", "kmr"),
    ("کھانا", "खाना", "khana", "kn"),
    ("دودھ", "दूध", "doodh", "t"),
    ("محبت", "मोहब्बत", "mohabbat", "mhbt"),
    ("وقت", "वक़्त", "waqt", "vkt"),
    ("اسکول", "स्कूल", "school", "skl"),
    ("پیکج", "पैकेज", "package", "pkj"),
    ("آپریشن", "ऑपरेशन", "operation", "prsn"),
    ("کرکٹ", "क्रिकेट", "cricket", "krkt"),
    ("کتابیں", "किताबें", "kitaben", "ktbn"),
]


def urdu_keys(w):
    return {cons_key(fold(r)) for r in _arabic_readings(normalize_for_search(w))}


@pytest.mark.parametrize("urdu, hindi, roman, key", TRIPLES)
def test_urdu_hindi_and_roman_spellings_share_a_key(urdu, hindi, roman, key):
    assert key in urdu_keys(urdu)
    assert key in {cons_key(s) for s in sk(hindi).split()}
    assert latin_key(roman) == key


def test_a_letter_of_two_sounds_gives_two_keys():
    assert urdu_keys("پڑھائی") == {"pr", "pt"}  # parhai and padhai
    assert latin_key("parhai") == "pr" and latin_key("padhai") == "pt"
    assert arabic_keys(normalize_for_search("لڑکا")) == ("lrk", "ltk")


def test_arabic_keys_keep_three_letters_or_more():
    assert arabic_keys("کتاب") == ("ktb",)
    assert arabic_keys("کھانا") == ()  # kn: too common to match by key


def test_a_key_keeps_a_leading_v_and_y_and_drops_other_vowels():
    assert [cons_key(fold(w)) for w in ("urdu", "yaad", "waqt", "qanun")] == [
        "rt",
        "yt",
        "vkt",
        "kn",
    ]


def test_columns_of_an_urdu_page_hold_its_keys():
    names, body, latin, words = columns("کتاب ہے", "یہ کتاب میری ہے")
    assert names == "0ktb" and "0ktb" in body.split() and latin == "کتاب ہے" and words == ""
    assert columns("Notes", "یہ کتاب ہے")[0] == ""
    assert columns("کتاب ہے", "")[1] == ""
    assert columns("کتاب", "")[0] == ""  # no Urdu-only letter: not gated


def test_a_page_in_urdu_and_hindi_keeps_both():
    assert columns("किताब کتابیں", "")[0].split() == ["kitab", "0ktbn"]


# pinned from the code before the key: a page without the Urdu-only letters changes in no byte
UNCHANGED = [
    (  # Arabic
        ("عبارات للسفر", "عبارات للسفر إلى دبي أنا آسف، أتكلم الإنجليزية فقط"),
        ("", "", "عبارات للسفر", ""),
    ),
    (  # Persian
        ("کتابخانه دانشگاه تهران", "کتابخانه دانشگاه تهران در خیابان انقلاب است"),
        ("", "", "کتابخانه دانشگاه تهران", ""),
    ),
    (
        ("Two Pointers", "plain English body about cricket and school"),
        ("", "", "tvo pointers", "plain englis boty about cricket scul"),
    ),
    (
        ("ബിരിയാണി", "കോഴിക്കോട് ബിരിയാണി, എന്റെ കുറിപ്പുകൾ."),
        ("biriani", "kolikot biriani ent kuripukal", " ", ""),
    ),
    (("বাংলা ভাষা", "আমি বাংলায় কথা বলি"), ("bangl bas", "ami banglaj kot boli", "   ", "")),
    (("தமிழ்", "நான் தமிழ் பேசுகிறேன்"), ("tamil", "nan tamil pecukiren besugiren", " ", "")),
    (("తెలుగు", "నేను తెలుగు మాట్లాడతాను"), ("telug", "nen telug matlatatan", " ", "")),
]


@pytest.mark.parametrize("page, want", UNCHANGED)
def test_pages_without_urdu_letters_keep_their_columns(page, want):
    assert columns(*map(normalize_for_search, page)) == want


def test_a_hindi_pages_phw_holds_its_words_keys():
    _, _, _, words = columns("किताबें", "मेरी किताबों की अलमारी")
    assert words.split() == ["0ktbn", "0lmr"]  # keys of 3+ letters, once each
    assert columns("", "plain English text here")[3] == "plain englis text"
    assert columns("", "बिजली")[3] == "0bjl"  # no ASCII word: phw holds just the key


def test_only_a_key_starts_with_a_digit_in_phw():
    words = columns("किताब", "Books about किताबें and cricket क्रिकेट")[3].split()
    assert [w for w in words if w[0].isdigit()] == ["0ktb", "0ktbn", "0crckt", "0krkt"]
    assert not any(w[0].isdigit() for w in columns("", "Books 2026 and 0abc")[3].split())


def test_a_bengali_page_with_a_danda_gets_no_key():
    assert columns("", "বাংলা ভাষা।")[3] == ""  # the danda sits in the Devanagari block
    assert "0ktb" in columns("", "বাংলা ভাষা। किताब")[3].split()
