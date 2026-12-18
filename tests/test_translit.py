"""The Brahmic scripts to Latin, and the loose skeleton both sides share."""

import unicodedata

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold.textnorm import normalize_for_search
from keepfold.translit import columns, fold, skeleton, to_latin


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
    assert words == "englis text" and fold("here") == "her"  # "her": under VARIANT_MIN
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
    ("ਪੰਜਾਬੀ", "panjabi"),
    ("ਕਿਤਾਬ", "kitab"),
    ("ਕਿਤਾਬ", "kitaab"),
    ("ਲੁਧਿਆਣਾ", "ludhiana"),
    ("ਰੋਟੀ", "roti"),
    ("ਜਮਾਤ", "jamat"),
    ("ਚਾਹ", "chah"),
    # Gujarati
    ("ગુજરાત", "gujarat"),
    ("ગાંધી", "gandhi"),
    ("ગુજરાતી", "gujarati"),
    ("પુસ્તક", "pustak"),
    ("પરીક્ષા", "pariksha"),
    ("પરીક્ષા", "parixa"),  # x for ksh, as it is typed
    ("શાળા", "shala"),
    ("શાળા", "shaala"),
    ("વિદ્યાર્થી", "vidyarthi"),
    ("સુરત", "surat"),
    ("નાસ્તો", "nasto"),
    ("હોસ્ટેલ", "hostel"),
    # Odia (its nukta ଡ଼ dropped)
    ("ଓଡ଼ିଆ", "odia"),
    ("ଜଗନ୍ନାଥ", "jagannath"),
    ("ପରୀକ୍ଷା", "pariksha"),
    ("ପୁସ୍ତକ", "pustaka"),
    ("ପୁସ୍ତକ", "pustak"),
    ("କଟକ", "katak"),
    ("ଛାତ୍ର", "chhatra"),
    ("ଛାତ୍ର", "chatra"),  # one h less
    ("ବହି", "bahi"),
    ("ରସଗୋଲା", "rasagola"),
    ("ପୁରୀ", "puri"),
    # Kannada
    ("ಕನ್ನಡ", "kannada"),
    ("ಬೆಂಗಳೂರು", "bengaluru"),
    ("ಪುಸ್ತಕ", "pustaka"),
    ("ಪುಸ್ತಕ", "pustak"),
    ("ಪರೀಕ್ಷೆ", "pareekshe"),
    ("ಪರೀಕ್ಷೆ", "parikshe"),
    ("ವಿದ್ಯಾರ್ಥಿ", "vidyarthi"),
    ("ನಿಲ್ದಾಣ", "nildana"),
    ("ದೋಸೆ", "dose"),
    ("ಶಾಲೆ", "shale"),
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
        ("ગુજરાતી", "gandhinagar"),
        ("ಪುಸ್ತಕ", "pareekshe"),
        ("ପରୀକ୍ଷା", "pustaka"),
        ("ਕਿਤਾਬ", "roti"),
    ],
)
def test_different_words_stay_apart_in_every_brahmic_block(script, typed):
    assert not meets(script, typed)


@pytest.mark.parametrize(
    ("gurmukhi", "devanagari"),
    [
        ("ਕਿਤਾਬ", "किताब"),
        ("ਪੰਜਾਬ", "पंजाब"),
        ("ਰੋਟੀ", "रोटी"),
        ("ਲੁਧਿਆਣਾ", "लुधियाना"),
        ("ਹਿੰਦੀ", "हिंदी"),
    ],
)
def test_punjabi_in_gurmukhi_and_hindi_in_devanagari_share_a_skeleton(gurmukhi, devanagari):
    """Punjabi and Hindi share many words: one note in either script answers the other."""
    assert sk(gurmukhi) == sk(devanagari)


# ---- Sinhala: its block is laid out its own way, so it has its own table ----------------------
# (script word, the Singlish spelling, a common variant of it): w/v, aa/a, th/t, dh/d, ee/ii, sh/s
SINHALA_PAIRS = [
    ("කොහොමද", "kohomada", "kohomadha"),
    ("ගෙදර", "gedara", "gedhara"),
    ("යනවා", "yanawa", "yanava"),
    ("පාසල", "paasala", "pasala"),
    ("විභාගය", "vibhagaya", "wibhagaya"),
    ("පොත", "potha", "pota"),
    ("පරීක්ෂණය", "pareekshanaya", "parikshanaya"),
    ("හෙට", "heta", "hetta"),
    ("දුරකථනය", "durakathanaya", "durakatanaya"),
    ("ගණිතය", "ganithaya", "ganitaya"),
    ("උදේ", "ude", "udhe"),
    ("ලංකා", "lanka", "lankaa"),
    ("ශ්\u200dරී", "sri", "shri"),
    ("ඇත", "aetha", "aeta"),
    ("අඹ", "amba", "ambaa"),
    ("කඳ", "kanda", "kandha"),
    ("අඟහරුවාදා", "angaharuwadha", "angaharuwada"),
    ("විශ්වවිද්\u200dයාලය", "viswavidyalaya", "vishwavidyalaya"),
]


@pytest.mark.parametrize(("script", "typed", "variant"), SINHALA_PAIRS)
def test_sinhala_and_its_singlish_spellings_share_a_skeleton(script, typed, variant):
    assert sk(script) == sk(typed) == sk(variant)


def test_sinhala_words_in_latin():
    assert to_latin(normalize_for_search("ශ්\u200dරී ලංකා")) == "shrii lankaa"
    assert to_latin("ගෙදර") == "gedara"
    assert to_latin("ඟ ඬ ඳ ඹ") == "nga nda nda mba"  # the prenasalised letters, an inherent a each
    assert to_latin("ඇ ඈ ඥ") == "ae ae gna"
    assert to_latin("සිංහල") == "sinhala"  # anusvara n; no inherent a dropped


@pytest.mark.parametrize(
    ("with_zwj", "without"),
    [("ශ්\u200dරී", "ශ්රී"), ("ක්\u200dරම", "ක්රම"), ("ක්\u200dෂ", "ක්ෂ")],
)
def test_a_sinhala_conjunct_reads_the_same_with_and_without_the_zwj(with_zwj, without):
    assert sk(with_zwj) == sk(without)
    assert sk("ක්\u200dරම") == sk("krama")


def test_sinhala_meets_the_hindi_and_marathi_spelling_of_a_shared_word():
    assert sk("ලංකා") == sk("लंका")
    assert sk("ශ්\u200dරී") == sk("श्री")
    assert sk("විද්\u200dයා") == sk("विद्या")
    assert sk("සභා") == sk("सभा")


def test_every_assigned_sinhala_letter_and_sign_reads_as_latin():
    for cp in range(0x0D80, 0x0DCA):  # the letters, then the signs, which follow a consonant
        if unicodedata.category(chr(cp)) in ("Lo", "Mc", "Mn"):
            assert to_latin(chr(cp)).strip(), hex(cp)
    for cp in [*range(0x0DCF, 0x0DE0), 0x0DF2, 0x0DF3]:
        if unicodedata.category(chr(cp)) in ("Mc", "Mn"):
            assert to_latin("ක" + chr(cp)) not in ("ka", " "), hex(cp)
    assert to_latin("ක්") == "k"  # al-lakuna kills the inherent a


def test_sinhala_words_stay_apart_and_stay_words_of_the_block():
    assert not meets("පොත", "pasala")
    assert columns("", "ගෙදර යනවා")[1] == f"{sk('ගෙදර')} {sk('යනවා')}"
    assert not columns("ගෙදර යනවා", "")[2].strip()  # the latin column drops Sinhala words
    assert to_latin("മലയാളം ගෙදර") == "malayaalam gedara"  # two blocks, two words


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


@settings(max_examples=300, deadline=None)
@given(st.text(alphabet=st.characters(min_codepoint=0x0D80, max_codepoint=0x0DFF), max_size=40))
def test_to_latin_of_what_it_returned_is_unchanged_over_the_sinhala_block(text):
    once = to_latin(text)
    assert to_latin(once) == once
    assert skeleton(once) == skeleton(text)


def test_words_of_two_blocks_with_no_space_between_stay_two_words():
    assert to_latin("भारतമലയാളം") == "bhaaratmalayaalam"
    assert columns("", "भारतമലയാളം")[1] == "barat malaialam"
