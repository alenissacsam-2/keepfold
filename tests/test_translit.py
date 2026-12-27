"""The Brahmic scripts to Latin, and the loose skeleton both sides share."""

import unicodedata

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold import translit
from keepfold.textnorm import normalize_for_search
from keepfold.translit import (
    _arabic_readings,
    _latin,
    _skeleton,
    arabic_forms,
    arabic_keys,
    columns,
    cons_key,
    fold,
    is_arabizi,
    latin_arabic_keys,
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
    assert sk(devanagari) in sk(gurmukhi).split()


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
    assert columns("کتاب", "") == ("", "", "کتاب", "1ktb")  # no Urdu-only letter: mark 1, in phw


def test_a_page_in_urdu_and_hindi_keeps_both():
    assert columns("किताब کتابیں", "")[0].split() == ["kitab", "0ktbn"]


# pinned from the code before the key: a page with no Arabic-script word changes in no byte
UNCHANGED = [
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
def test_pages_without_arabic_script_keep_their_columns(page, want):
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


# ---- Gujarati and Gurmukhi speakers drop the inherent a as Hindi's do; Odia's ୱ ----------------
SCHWA_PAIRS = [
    # Gujarati: a medial and a final a dropped, or kept where the word is typed in full
    ("અમદાવાદ", "amdavad"),
    ("અમદાવાદ", "amdawad"),
    ("અમદાવાદ", "amadavad"),
    ("વડોદરા", "vadodra"),
    ("વડોદરા", "vadodara"),
    ("ગુજરાતી", "gujrati"),
    ("ગુજરાતી", "gujarati"),
    ("રાજકોટ", "rajkot"),
    ("ગાંધીનગર", "gandhinagar"),
    # Gurmukhi: the same, and a short a (a tippi after a letter) typed a or u
    ("ਇਮਤਿਹਾਨ", "imtihan"),
    ("ਇਮਤਿਹਾਨ", "imatihan"),
    ("ਮਤਲਬ", "matlab"),
    ("ਮਤਲਬ", "matalab"),
    ("ਕਮਰਾ", "kamra"),
    ("ਕਮਰਾ", "kamara"),
    ("ਸਕੂਲ", "sakool"),
    ("ਸਕੂਲ", "sakul"),
    ("ਸੰਗਰੂਰ", "sangrur"),
    ("ਜਲੰਧਰ", "jalandhar"),
    ("ਜਲੰਧਰ", "jalandar"),
    ("ਪੰਜਾਬੀ", "punjabi"),
    ("ਪੰਜਾਬੀ", "panjabi"),
    ("ਪੰਜਾਬ", "punjab"),
    # Odia: ୱ is a v, in a conjunct (ଶ୍ୱ, ଦ୍ୱ, ସ୍ୱ) and with a vowel sign
    ("ଭୁବନେଶ୍ୱର", "bhubaneswar"),
    ("ଭୁବନେଶ୍ୱର", "bhubaneshwar"),
    ("ଦ୍ୱାର", "dwar"),
    ("ସ୍ୱାଗତ", "swagat"),
    ("ସ୍ୱାଧୀନ", "swadhin"),
    ("ବିଶ୍ୱ", "biswa"),
]


@pytest.mark.parametrize(("script", "typed"), SCHWA_PAIRS)
def test_gujarati_gurmukhi_and_odia_words_meet_how_their_speakers_type_them(script, typed):
    assert meets(script, typed)


@pytest.mark.parametrize(
    ("script", "typed"),
    [("અમદાવાદ", "amdavid"), ("ਪੰਜਾਬੀ", "pinjabi"), ("ਮਤਲਬ", "matlib"), ("ଦ୍ୱାର", "dar")],
)
def test_the_dropped_a_does_not_join_different_words(script, typed):
    assert not meets(script, typed)


@pytest.mark.parametrize(
    ("script", "devanagari"),
    [("ਇਮਤਿਹਾਨ", "इम्तिहान"), ("અમદાવાદ", "अमदावाद"), ("ਕਮਰਾ", "कमरा"), ("ਮਤਲਬ", "मतलब")],
)
def test_a_word_hindi_shares_has_hindis_skeleton_among_its_own(script, devanagari):
    assert sk(devanagari) in sk(script).split()


def test_a_word_with_one_reading_has_one_skeleton_as_before():
    assert sk("ਕਿਤਾਬ") == "kitab"  # no medial a to drop or keep
    assert sk("ਲੁਧਿਆਣਾ") == sk("लुधियाना")


def test_a_gurmukhi_addak_is_no_unit_for_the_dropped_a():
    assert to_latin("ਕੱਮਲਾ").startswith("kamla")  # an addak ("") once reached the drop rule
    assert meets("ਸਿੱਖ", "sikh")


# ---- Assamese: Bengali script read as Assamese, Latin typed with x and w -----------------------
# (script word, the Latin spelling, a variant of it)
ASSAMESE_PAIRS = [
    ("অসমীয়া", "asomiya", "oxomiya"),
    ("অসম", "axom", "oxom"),
    ("ভাষা", "bhaxa", "bhasa"),
    ("গুৱাহাটী", "guwahati", "guwahaati"),
    ("মই", "moi", "mai"),
    ("তুমি", "tumi", "tumee"),
    ("বিদ্যালয়", "bidyalay", "bidyaloy"),
    ("পৰীক্ষা", "pariksha", "porixa"),
    ("সাহিত্য", "xahitya", "sahitya"),
    ("ৰাতিপুৱা", "ratipuwa", "raatipuwa"),
    ("বজাৰ", "bajar", "wajar"),
    ("শিক্ষক", "xikhyok", "sikhok"),
]


def as_sk(s: str) -> set[str]:
    """The skeletons Assamese script gives a word: one for each way it is typed."""
    return set(skeleton(normalize_for_search(s), assamese=True).split())


@pytest.mark.parametrize(("script", "typed", "variant"), ASSAMESE_PAIRS)
def test_assamese_and_its_latin_spellings_meet(script, typed, variant):
    assert {sk(typed), sk(variant)} <= as_sk(script)


def test_assamese_ra_and_wa_are_the_bengali_letters_and_are_not_lost_unnormalised():
    assert as_sk("অসমৰ") == as_sk("অসমর") and sk("axomor") in as_sk("অসমৰ")
    assert as_sk("গুৱাহাটী") == as_sk("গুবাহাটী") and sk("guwahati") in as_sk("গুবাহাটী")
    assert to_latin("ৰ ৱ") == "r w" and to_latin("ৰাতি ৱাই") == "raati waai"


def test_the_assamese_reading_is_only_for_a_page_that_holds_ra_or_wa():
    from keepfold.translit import assamese

    assert assamese("অসমৰ ভাষা") and assamese("ইংৰাজী") and assamese("x", "গুৱাহাটী")
    assert not assamese("অসমর ভাষা") and not assamese("English text", "বাংলা ভাষা", "")


def test_a_bengali_page_has_no_x_and_keeps_its_skeletons():
    assert sk("axom") not in sk("অসম").split() and sk("bhaxa") != sk("ভাষা")
    assert columns("অসম", "ভাষা") == columns("অসম", "ভাষা", False)
    names, body, *_ = columns("অসম", "ভাষা", True)
    assert sk("axom") in names.split() and sk("bhaxa") in body.split()


def test_an_assamese_page_reads_its_other_scripts_as_before():
    page = "অসম भारत"
    assert columns(page, page, True)[1].split()[-1] == columns(page, page)[1].split()[-1]


def test_an_assamese_word_gives_a_spelling_for_each_choice():
    spelled = to_latin(normalize_for_search("অসমীয়া"), True).split()
    assert len(spelled) == 12 and {"oxomiiyaa", "asamiiyaa", "asmiiyaa"} <= set(spelled)


# ---- Persian, Arabic and Arabizi keys: their own mark, "1" ---------------------------------------
def keys_of(names, body=""):
    """The distinct `1` keys a page stores: in its phon names and body, and in phw."""
    *phon, words = columns(*map(normalize_for_search, (names, body)))
    return {w for col in (*phon[:2], words) for w in col.split() if w[0] == "1"}


@pytest.mark.parametrize(
    "arabic, persian",
    [
        ("كتاب", "کتاب"),  # Arabic kaf
        ("أحمد", "احمد"),  # hamza on alef
        ("إمتحان", "امتحان"),  # hamza under alef
        ("آخرة", "اخرة"),  # alef with madda
        ("مستشفى", "مستشفی"),  # alef maksura
        ("يوميات", "یومیات"),  # Arabic yeh
        ("مدرسة", "مدرست"),  # ta marbuta reads as the Urdu letters read it
    ],
)
def test_arabic_letters_reach_the_key_table_as_the_persian_ones(arabic, persian):
    arabic = normalize_for_search(arabic)
    assert arabic_keys(arabic) and arabic_keys(arabic) == arabic_keys(persian.replace("ت", "ة"))


def test_a_persian_or_arabic_page_stores_its_keys_under_its_own_mark():
    assert keys_of("کتابخانه", "دانشگاه تهران") == {"1ktbkn", "1tnsg", "1thrn"}
    assert keys_of("اختبار", "الاختبار") == {"1ktbr", "1lktbr"}
    assert columns("کتاب", "")[3] == "1ktb"  # in phw: a phon column's average length moves scores
    assert not any(w[0] == "0" for w in columns("کتاب", "کتابها")[3].split())


def test_an_urdu_page_keeps_the_urdu_mark_alone():
    names, body, _, words = columns("کتاب ہے", "یہ کتاب میری ہے")
    assert names == "0ktb" and not any(w[0] == "1" for w in f"{names} {body} {words}".split())


def test_a_page_is_urdu_when_its_body_alone_holds_an_urdu_letter():
    assert keys_of("فزکس لیب", "وائیوا اٹھارہ مارچ کو ہے") == set()
    assert keys_of("فزکس لیب", "وائیوا") == {"1fjks"}  # no Urdu letter anywhere: Persian


def test_an_arabic_article_and_a_final_ta_marbuta_are_left_out_too():
    assert arabic_forms("الكتاب") == ["الكتاب", "كتاب"]
    assert arabic_forms("المدرسة") == ["المدرسة", "مدرسة", "المدرس", "مدرس"]
    assert arabic_forms("الف") == ["الف"]  # too short to be article and word
    assert keys_of("الكتاب") == {"1lktb", "1ktb"}
    assert keys_of("المدرسة") == {"1lmtrst", "1mtrst", "1lmtrs", "1mtrs"}


ARABIZI = [  # (word, keys), the keys of its script spelling in a comment
    ("wa7ed", ("vht",)),  # واحد
    ("ba7r", ("bhr",)),  # بحر
    ("5ales", ("kls",)),  # خالص
    ("ma7mod", ("mhmt",)),  # محمود
    ("mo7ammad", ("mhmt",)),
    ("ta3beer", ("tbr",)),  # تعبير: ع reads as nothing, as in script
    ("el7amdulillah", ("lhmtl", "hmtl")),  # with and without the article
    ("ba3d", ()),  # bd: too short
    ("2ana", ()),
]


@pytest.mark.parametrize("word, keys", ARABIZI)
def test_an_arabizi_word_reads_its_digits_as_the_arabic_letters(word, keys):
    assert is_arabizi(word) and latin_arabic_keys(word) == keys


@pytest.mark.parametrize(
    "latin, script",
    [
        ("wa7ed", "واحد"),
        ("ba7r", "بحر"),
        ("5ales", "خالص"),
        ("ma7mod", "محمود"),
        ("el7amd", "الحمد"),
        ("ketab", "کتاب"),  # Finglish, the silent final h too
        ("daneshgah", "دانشگاه"),
        ("emtehan", "امتحان"),
        ("madrasa", "مدرسة"),
        ("elkitab", "الكتاب"),
    ],
)
def test_a_latin_word_meets_the_keys_of_its_script_spelling(latin, script):
    got = {k for f in arabic_forms(normalize_for_search(script)) for k in arabic_keys(f)}
    assert got & set(latin_arabic_keys(latin))


# a tech token is no Arabizi: it holds 0, 1 or 4, ends in a digit, or has under 3 letters
TECH = (
    "mp3 h264 4g 5g b2b covid19 cs101 x86 ps5 iphone15 web3 3d 2fa i18n k8s utf8 p2p a11y 2nd 3rd "
    "5th 7pm 9am html5 css3 ipv6 sha256 base64 es6 md5 py3 gpt4 s3 ec2 vp9 mp4 h265 4k 8k 1080p "
    "python3 ubuntu22 windows11 log2 angular2 a4 f1 e3 2026 100 3000"
).split()


@pytest.mark.parametrize("token", TECH)
def test_a_tech_token_gets_no_arabizi_key(token):
    assert not is_arabizi(token)
    assert keys_of("Notes", f"using {token} daily") == set()


def test_a_page_stores_the_arabizi_keys_of_its_words_once_each():
    words = columns("Cairo", "ana wa7ed ba7r mp3 h264 web3 ba7r")[3]
    assert words.split() == ["1vht", "1bhr"]  # the skeletons are under 4 letters
    assert columns("", "plain English text here")[3] == "plain englis text"
    assert keys_of("ba7r", "") == {"1bhr"}  # a title too


MEITEI_HOSTEL = "ꯍꯣꯁ꯭ꯇꯦꯜ"  # a Meitei Mayek loanword


def test_a_meitei_word_reads_and_skeletonises_as_before():
    assert _latin(MEITEI_HOSTEL) == _skeleton(MEITEI_HOSTEL) == "hostel"
    assert _latin("ꯑꯗꯨ") == "adu"
    assert _skeleton("ꯑꯗꯨ") == ""  # under VARIANT_MIN letters: left out of the sound column


@pytest.mark.parametrize("word", ["한국어", "가", "\uf900"], ids=["hangul", "syllable", "cjk"])
def test_a_character_above_meitei_mayek_does_not_take_the_meitei_path(word, monkeypatch):
    def no_meitei(_):
        raise AssertionError("the Meitei path read a non-Meitei word")

    monkeypatch.setattr(translit, "_mtei_latin", no_meitei)
    _latin.cache_clear()
    _skeleton.cache_clear()
    # the Brahmic table reads no letter in these: a blank, which the Meitei short-word rule
    # would have emptied from the skeleton
    assert _latin(word) == _skeleton(word) == " "
    assert to_latin(word) == word  # and text outside the Indic blocks is never read at all
