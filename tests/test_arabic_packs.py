"""Urdu and Persian, the two packs in Arabic script. They share most letters and many words with
each other and with Arabic (which has no pack), so a pack's script words act on a text only when
it holds a marker of the pack (`langpack.engaged`), and a marker is a word that only that language
uses. These tests hold the gate (Urdu lines read as before Persian existed, Arabic lines read by
neither pack, Persian lines read by Persian only), the Persian pack through every consumer, how
Persian is typed (with and without ZWNJ, with Arabic kaf and yeh), Solar Hijri dates, the lists."""

import re
import unicodedata
from datetime import date, timedelta

import pytest
from test_langpack_consumers import lists, old_words

from keepfold import cascade, dates, implicit, langpack, nli_model, reldates
from keepfold.chat import watch_answers
from keepfold.night import nli
from keepfold.semantic import query_words
from keepfold.textnorm import normalize_for_search

TODAY = date(2026, 12, 18)  # a Friday
_D = timedelta(days=1)
ZWNJ = "\u200c"


def tokens(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


# What query_words, dates.when, cascade.names, reldates, the negation check and the watch check made
# of these Urdu lines on b6252201, before Persian and the Arabic-script gate existed:
# (line, query words, when, names, relative days, says no, is a watch question).
URDU_BEFORE = [
    (
        "لیپ ٹاپ بہت گرم کیوں ہو جاتا ہے",
        ["لیپ", "ٹاپ", "بہت", "گرم", "جاتا"],
        None,
        ["بہت گرم", "لیپ ٹاپ", "ٹاپ بہت"],
        [],
        False,
        False,
    ),
    (
        "انگریزی بولنے کی پریکٹس کیسے کروں",
        ["انگریزی", "بولنے", "پریکٹس", "کروں"],
        None,
        ["انگریزی بولنے"],
        [],
        False,
        False,
    ),
    (
        "کالج میں خون کے عطیے کا کیمپ کب ہے",
        ["کالج", "خون", "عطیے", "کیمپ"],
        None,
        [],
        [],
        False,
        False,
    ),
    (
        "پچھلے سال مارچ میں لیب کے وائیوا کے بارے میں کیا لکھا تھا",
        ["پچھلے", "سال", "مارچ", "لیب", "وائیوا", "بارے", "لکھا"],
        ["2025-03-01", "2025-03-31"],  # DATEGRAM: "last year March" (28 Dec 2026)
        ["سال مارچ", "پچھلے سال"],
        [],
        False,
        False,
    ),
    (
        "اکتوبر ۲۰۲۵ میں پارسل پیک کرنے کے کام کے بارے میں کیا لکھا",
        # textnorm folds native digits to ASCII, so the year is a plain number
        ["اکتوبر", "2025", "پارسل", "پیک", "کرنے", "کام", "بارے", "لکھا"],
        ["2025-10-01", "2025-10-31"],
        ["پارسل پیک", "پیک کرنے"],
        [],
        False,
        False,
    ),
    ("اردو قواعد کے نوٹس", ["اردو", "قواعد", "نوٹس"], None, ["اردو قواعد"], [], False, False),
    (
        "ڈھابے پر دودھ پتی کتنے کی ہے",
        ["ڈھابے", "دودھ", "پتی"],
        None,
        ["دودھ پتی"],
        [],
        False,
        False,
    ),
    ("تھریڈ اور پروسیس میں کیا فرق ہے", ["تھریڈ", "پروسیس", "فرق"], None, [], [], False, False),
    (
        "گزشتہ کل میں نے کیا دیکھا",
        ["گزشتہ", "کل", "دیکھا"],
        ["2026-12-17", "2026-12-17"],
        ["گزشتہ کل"],
        [["گزشتہ کل", ["2026-12-17"]]],
        False,
        True,
    ),
    (
        "میں نے کتاب نہیں پڑھی",
        ["کتاب", "نہیں", "پڑھی"],
        None,
        ["نہیں پڑھی", "کتاب نہیں"],
        [],
        True,
        False,
    ),
    (
        "3 دن پہلے میرا امتحان تھا",
        ["3", "دن", "پہلے", "امتحان"],
        ["2026-12-14", "2026-12-16"],
        ["دن پہلے"],
        [],
        False,
        False,
    ),
    (
        "اس ہفتے میری کلاس کب ہے",
        ["ہفتے", "کلاس"],
        ["2026-12-14", "2026-12-18"],
        [],
        [],
        False,
        False,
    ),
    ("میرا فزکس نوٹ کہاں ہے", ["فزکس", "نوٹ"], None, ["فزکس نوٹ"], [], False, False),
    (
        "پچھلے ہفتے میں نے کیا دیکھا",
        ["پچھلے", "ہفتے", "دیکھا"],
        ["2026-12-07", "2026-12-13"],
        ["پچھلے ہفتے"],
        [],
        False,
        True,
    ),
]
URDU = [row[0] for row in URDU_BEFORE]

PERSIAN = [
    "امتحان آمار چه ساعتی میشود و در کدام سالن",
    "برای رفتن به دانشگاه با مترو کجا باید خط عوض کنم",
    "نمی\u200cدانم کتاب را کجا گذاشتم",
    "دیروز چه فیلمی دیدم",
    "من هفته پیش امتحان دادم",
    "می\u200cخواهم بدانم قورمه\u200cسبزی چطور درست می\u200cشود",
    "كتاب را از كتابخانه گرفتم",
    "کلاس آیلتس هر هفته چند جلسه دارد",
    "در فروردین ۱۴۰۳ دربارهٔ شهریهٔ خوابگاه چه نوشتم",
    "۳ روز پیش چه کار کردم",
    "هفته گذشته چه تماشا کردم",
    "اینجا نیست و نمی\u200cدانم کجاست",
]
# Arabic has no pack: neither Urdu nor Persian may read these
ARABIC = [
    "ما هو موعد الامتحان القادم في الجامعة",
    "أين تقع مكتبة الجامعة المركزية",
    "كتبت ملاحظات عن الفيزياء أمس",
    "كم سعر تذكرة الحافلة إلى المطار",
    "لم أفهم درس الإحصاء اليوم",
    "متى يبدأ امتحان منتصف الفصل",
    "هل لديك كتاب الرياضيات",
    "ذهبت إلى المكتبة في مارس 2025",
    "كيف أكتب تقريرا عن المختبر",
    "الأسبوع الماضي شاهدت فيلما",
    "أين الاجتماع غدا",  # أين folds to Persian این, a word of Persian but no marker of it
    "أما الامتحان فهو في الصباح",  # أما folds to اما
    "حضر ولي أمر الطالب اليوم",  # ولي folds to ولی
    "شد الحبل بقوة",  # شد
    "سافرت في مي الماضي",  # مي (May) folds to می
    "في اليوم الأول من الأسبوع",
]
MIXED = [  # English with Persian or Urdu: the language of the words that are not English
    ("Konkur exam notes دیروز چه نوشتم", "fa"),
    ("the Tehran metro line 4 نمی\u200cدانم کجا عوض کنم", "fa"),
    ("Urdu grammar notes میرا نوٹ کہاں ہے", "ur"),
    ("meeting with the dean is at 5 هست", "fa"),
]


def readings(line: str) -> tuple:
    """What every consumer makes of `line`."""
    implicit.subject.cache_clear()
    return (
        query_words._words(line),
        dates.when(line, TODAY),
        [(f.phrase, f.days) for f in reldates.resolve(line, TODAY)],
        cascade.names(line),
        cascade._words(line),
        implicit.subject(line),
        nli._core(line, True),
        nli_model.form_of(line),
        watch_answers.asks_watch(line, TODAY),
    )


@pytest.fixture
def without(monkeypatch):
    """A function that reads lines as if the packs it names never engaged."""
    real = langpack.engaged

    def hide(*codes):
        monkeypatch.setattr(langpack, "engaged", lambda words: real(words) - set(codes))

    return hide


# ---- the gate -----------------------------------------------------------------------------


@pytest.mark.parametrize("line", URDU)
def test_an_urdu_line_engages_urdu_only(line):
    assert langpack.engaged(tokens(line)) == {"ur"}


@pytest.mark.parametrize("line", PERSIAN)
def test_a_persian_line_engages_persian_only(line):
    assert langpack.engaged(tokens(line)) == {"fa"}
    assert nli_model.form_of(line) == "fa-arab"


@pytest.mark.parametrize("line", ARABIC)
def test_an_arabic_line_engages_neither_pack(line):
    assert langpack.engaged(tokens(line)) == frozenset()
    assert nli_model.form_of(line) == "en"


@pytest.mark.parametrize(("line", "code"), MIXED)
def test_english_with_persian_or_urdu_words_is_read_in_that_language(line, code):
    assert langpack.engaged(tokens(line)) == {code}


@pytest.mark.parametrize("line", ARABIC)
def test_an_arabic_line_reads_as_if_no_arabic_script_pack_existed(line, monkeypatch):
    now = readings(line)
    monkeypatch.setattr(langpack, "engaged", lambda words: frozenset())
    assert readings(line) == now


@pytest.mark.parametrize("row", URDU_BEFORE, ids=URDU)
def test_an_urdu_line_reads_as_it_did_before_persian_existed(row):
    line, words, when, names, rel, no, watch = row
    assert query_words._words(line) == words
    got = dates.when(line, TODAY)
    assert (got and [d.isoformat() for d in got[:2]]) == when
    assert sorted(cascade.names(line)) == names
    assert [
        [f.phrase, [d.isoformat() for d in f.days]] for f in reldates.resolve(line, TODAY)
    ] == rel
    assert nli._core(line, True)[1] is no
    assert (watch_answers.asks_watch(line, TODAY) is not None) is watch


@pytest.mark.parametrize("line", URDU)
def test_an_urdu_line_reads_the_same_without_the_persian_pack(line, without):
    now = readings(line)
    without("fa")
    assert readings(line) == now


@pytest.mark.parametrize("line", PERSIAN)
def test_a_persian_line_takes_nothing_from_the_urdu_pack(line, without):
    now = readings(line)
    without("ur")
    assert readings(line) == now


@pytest.mark.parametrize("line", PERSIAN)
def test_a_persian_line_reads_with_its_own_pack_and_not_without_it(line, without):
    now = readings(line)
    without("fa")
    assert readings(line) != now


def test_a_text_with_markers_of_both_is_read_in_the_one_with_more():
    both = tokens("میرا نوٹ کہاں ہے لیکن این کتاب را نیست")  # 4 Urdu, 3 Persian, one shared
    assert langpack.engaged(both) == {"ur"}
    assert langpack.engaged(tokens("این کتاب را از ما نیست ہے")) == {"fa"}


# ---- Persian through the consumers --------------------------------------------------------


def test_persian_stopwords_and_frames_leave_the_topic_words():
    assert query_words._words("امتحان آمار چه ساعتی میشود و در کدام سالن") == [
        "امتحان",
        "امار",
        "ساعتی",
        "میشود",
        "سالن",
    ]
    assert query_words._words("به من بگو قورمه\u200cسبزی چطور درست می\u200cشود") == [
        "قورمهسبزی",
        "درست",
        "میشود",
    ]
    assert cascade._words("كتاب را از كتابخانه گرفتم") == {"كتاب", "كتابخانه", "گرفتم"}
    assert cascade.names("كتاب را از كتابخانه گرفتم") == {"كتابخانه گرفتم"}


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("دیروز چه فیلمی دیدم", -1),
        ("فردا امتحان دارم و نمی\u200cدانم کجاست", 1),
        ("پریروز چه نوشتم", -2),
        ("پس\u200cفردا است", 2),
        ("پس فردا است", 2),
        ("امروز چه کار باید بکنم", 0),
    ],
)
def test_a_relative_day_is_read_in_persian(text, days):
    day = TODAY + days * _D
    assert dates.when(text, TODAY) == (day, day)
    assert [f.days for f in reldates.resolve(text, TODAY)][:1] == [(day,)] or days == 0


@pytest.mark.parametrize(
    ("text", "span"),
    [
        ("۳ روز پیش چه کار کردم", (TODAY - 3 * _D - _D, TODAY - 3 * _D + _D)),
        ("هفته گذشته چه تماشا کردم", (date(2026, 12, 7), date(2026, 12, 13))),
        ("هفته\u200cی پیش چه نوشتم", (date(2026, 12, 7), date(2026, 12, 13))),
        ("ماه گذشته چه نوشتم", (date(2026, 11, 1), date(2026, 11, 30))),
        ("این ماه چه کردم", (date(2026, 12, 1), TODAY)),
        (
            "اکتبر ۲۰۲۵ دربارهٔ جریمهٔ کتاب\u200cخانه چه نوشتم",
            (date(2025, 10, 1), date(2025, 10, 31)),
        ),
        ("۵ مارس ۲۰۲۵ چه کردم", (date(2025, 3, 5), date(2025, 3, 5))),
    ],
)
def test_a_window_is_read_in_persian(text, span):
    assert dates.when(text, TODAY) == span


def test_persian_gregorian_months_and_digits_are_read_as_typed():
    assert dates.when("۵ مارس ۲۰۲۵ چه کردم", TODAY) == dates.when("5 مارس 2025 چه کردم", TODAY)
    assert dates.when("۵ مارس ۲۰۲۵ چه کردم", TODAY) == dates.when("۵ مارس ۲۰۲۵ چه كردم", TODAY)
    assert dates.when("ماه گذشته چه نوشتم", TODAY) == dates.when(
        "ماه گذشته چه نوشتم".replace("ک", "ك"), TODAY
    )


@pytest.mark.parametrize(
    ("text", "span"),
    [
        ("فروردین ۱۴۰۳ چه نوشتم", (date(2024, 3, 20), date(2024, 4, 19))),
        ("فروردین 1403 چه نوشتم", (date(2024, 3, 20), date(2024, 4, 19))),
        ("در مهر ۱۴۰۴ چه نوشتم", (date(2025, 9, 23), date(2025, 10, 22))),
        ("در فروردین ۱۴۰۴ دربارهٔ شهریهٔ خوابگاه چه نوشتم", (date(2025, 3, 21), date(2025, 4, 20))),
        ("۱ فروردین ۱۴۰۴ چه نوشتم", (date(2025, 3, 21), date(2025, 3, 21))),
        ("۵ اسفند ۱۴۰۳ چه نوشتم", (date(2025, 2, 23), date(2025, 2, 23))),
        ("30 اسفند 1403 چه نوشتم", (date(2025, 3, 20), date(2025, 3, 20))),  # 1403 is a leap year
        ("اسفند ۱۳۹۹ چه نوشتم", (date(2021, 2, 19), date(2021, 3, 20))),
        ("آذر ۱۴۰۵ چه نوشتم", (date(2026, 11, 22), date(2026, 12, 21))),
    ],
)
def test_a_solar_hijri_month_is_read_with_its_year(text, span):
    assert dates.when(text, TODAY) == span


@pytest.mark.parametrize(
    "text",
    [
        "اسفند چه نوشتم",  # no year: never a Gregorian month either
        "فروردین چه نوشتم",
        "30 اسفند 1404 چه نوشتم",  # 1404 is not a leap year
        "فروردین ۱۲۰۰ چه نوشتم",  # not a year of this calendar
        "فروردین ۲۰۲۵ چه نوشتم",
        "آذر ۱۴۰۵۰ چه نوشتم",
    ],
)
def test_a_solar_hijri_month_with_no_solar_year_is_no_date(text):
    assert dates.when(text, TODAY) is None


def test_a_negator_says_no_in_persian_and_urdu_only_in_its_own_text(without):
    assert nli._core("کتاب را نمی\u200cدانم", True)[1] is True
    assert nli._core("کتاب را میدانم", True)[1] is False
    assert nli._core("این کتاب را نیست", True)[1] is True
    assert nli._core("میں نے کتاب نہیں پڑھی", True)[1] is True
    assert nli._core("كتاب را نمیدانم", True)[1] is True  # Arabic keyboard, no ZWNJ


def test_a_persian_watch_question_names_the_own_watching():
    assert watch_answers.asks_watch("هفته گذشته چه تماشا کردم", TODAY)["count"] is False
    assert watch_answers.asks_watch("دیروز چه دیدم", TODAY) is not None
    assert watch_answers.asks_watch("دیروز چه دیدم کریکت", TODAY) is None  # a topic: the passages


def test_the_subject_of_a_persian_line_loses_its_function_words():
    implicit.subject.cache_clear()
    assert implicit.subject("امتحان آمار چه ساعتی میشود و در کدام سالن") == implicit.subject(
        "امتحان آمار ساعتی میشود سالن"
    )


# ---- how Persian is typed -----------------------------------------------------------------


def test_the_index_and_query_fold_kaf_yeh_and_zwnj():
    for typed in ("می" + ZWNJ + "خواهم", "میخواهم"):
        assert normalize_for_search(typed) == "میخواهم"
    assert normalize_for_search("كتاب") == normalize_for_search("کتاب") == "کتاب"
    assert normalize_for_search("ي") == normalize_for_search("ی") == "ی"


@pytest.mark.parametrize(
    "line",
    [
        "می" + ZWNJ + "خواهم بدانم",
        "میخواهم بدانم",
        "نمی" + ZWNJ + "دانم",
        "نمیدانم",
        "كجا نيست",  # Arabic kaf and yeh: کجا نیست
        "نيست",
    ],
)
def test_a_word_typed_with_or_without_zwnj_or_on_an_arabic_keyboard_is_one_marker(line):
    assert langpack.engaged(tokens(line)) == {"fa"}
    assert query_words._words(line + " کتاب") == ["کتاب"] or "کتاب" in query_words._words(
        line + " کتاب"
    )


def test_typed_gives_each_way_a_word_is_typed():
    got = set(langpack.typed("نمی" + ZWNJ + "دانم"))
    assert {"نمی" + ZWNJ + "دانم", "نمیدانم", "نمی دانم", "نميدانم", "نمي دانم"} <= got
    assert "انے" in langpack.typed("آنے")  # as normalize_for_search leaves it
    assert langpack.typed("kyunke") == ("kyunke",)


# ---- the packs' lists ---------------------------------------------------------------------


def test_the_arabic_script_packs_are_urdu_and_persian_and_gated():
    arab = {"ur", "fa", "sd", "ks"}  # Sindhi and Kashmiri share the script and the gate
    assert langpack.arab_codes() == arab
    gated = langpack.latin_codes() | arab | langpack.deva_codes() | langpack.beng_codes()
    assert langpack.gated_codes() == gated
    assert langpack.ARAB_MIN == 1


def test_a_gated_pack_s_script_words_are_not_read_everywhere_but_its_roman_ones_are():
    every = langpack.merged("stopwords", "script")
    assert "کے" not in every and "است" not in every  # Urdu and Persian words
    assert "کے" in langpack.latin_words(["ur"], "stopwords", "script")
    assert "است" in langpack.latin_words(["fa"], "stopwords", "script")
    assert {"kyunke", "kyunkay"} <= langpack.merged("stopwords", "roman")  # Roman Urdu: as before
    assert nli_model.form_of("kyunke ghar") == "ur-roman"
    assert "کے" in langpack.per_pack("stopwords", "script")["ur"]  # the data view keeps them


def test_no_word_is_a_marker_of_urdu_and_persian_and_each_marker_is_its_own():
    ur, fa = (set(langpack.load(c)["markers"]) for c in ("ur", "fa"))
    assert not ur & fa
    # every Urdu marker has a letter Persian and Arabic do not write the same way (ہ ھ ں ے ٹ ڈ ڑ),
    # but the few Urdu question words below that Persian and Arabic do not use either
    own = set("ہھںےٹڈڑۃ")
    plain = {w for w in ur if w.isascii() is False and not own & set(w)}
    assert plain <= set("اور کیا کب کون کیسے کیوں لیکن میرا میری آج کو کا کی".split())
    # "پر" (Persian "full") is no Urdu marker; no Persian marker is an Urdu word
    assert "پر" not in ur
    urdu_words = {
        w for ws in langpack.per_pack("stopwords", "script").get("ur", ()) for w in ws.split()
    }
    assert not {w for w in fa if w.isascii() is False} & urdu_words


def test_every_script_word_of_the_urdu_pack_with_an_urdu_letter_is_a_marker():
    """Else an Urdu line of dates or function words alone would not be Urdu to the gate."""
    pack = langpack.load("ur")
    own = set("ہھںےٹڈڑۃ")
    markers = set(pack["markers"])
    words = {
        w
        for path, ws in lists(pack)
        if path.split(".")[0] in ("stopwords", "negators", "watch", "dates", "frames")
        for x in ws
        for w in x.replace("{n}", " ").split()
        if not w.isascii() and own & set(w)
    }
    assert words <= markers | {"پر"}


def test_persian_is_a_machine_draft_with_the_consumers_fields():
    pack = langpack.load("fa")
    assert pack["@meta"]["scripts"] == ["Arab"] and pack["@meta"]["status"] == "machine draft"
    assert pack["@meta"]["reviewed"] == [] and pack["@meta"]["code"] == "fa"
    for field in ("markers", "stopwords", "frames", "negators", "watch"):
        assert pack[field], field
    assert pack["stopwords"]["script"] and pack["frames"]["script"]
    assert "roman" not in pack["stopwords"]  # Finglish is not read
    assert len(pack["stopwords"]["script"]) <= 80 and len(pack["markers"]) >= 40
    d = pack["dates"]
    assert len(d["weekdays"]) == 7 and len(d["months"]) == 12 and len(d["solar_months"]) == 12
    assert d["solar_months"][0] == "فروردین" and d["solar_months"][-1] == "اسفند"
    assert d["months"][0] == "ژانویه" and pack["digits"] == "۰۱۲۳۴۵۶۷۸۹"
    for key in ("n_days_ago", "n_weeks_ago", "n_months_ago"):
        assert all(w.startswith("{n} ") for w in d[key]), key


def test_persian_lists_are_non_empty_nfc_strings_without_duplicates():
    seen = 0
    for path, ws in lists(langpack.load("fa")):
        seen += 1
        assert ws, path
        assert all(isinstance(w, str) and w and w == w.strip() for w in ws), path
        assert all(unicodedata.is_normalized("NFC", w) for w in ws), path
        assert len(ws) == len({w.casefold() for w in ws}), path
    assert seen >= 9


def test_no_persian_word_is_one_english_hindi_or_malayalam_already_use():
    old = old_words()
    clash = {
        w
        for path, ws in lists(langpack.load("fa"))
        if path.split(".")[0] in ("markers", "stopwords", "negators", "watch")
        for w in ws
        if w.casefold() in old
    }
    assert not clash


def test_the_index_hashes_the_arabic_script_markers_and_the_gate():
    fields = langpack.index_fields()
    assert fields["fa"]["markers"] and fields["ur"]["markers"]
    assert fields["@gate"]["arab"] == langpack.ARAB_MIN


def test_the_gate_costs_a_text_with_no_marker_one_check():
    assert langpack.engaged(["the", "exam", "is", "on", "friday"]) == frozenset()
    assert langpack.engaged(["امتحان", "کتاب"]) == frozenset()  # Arabic-script words, no marker
