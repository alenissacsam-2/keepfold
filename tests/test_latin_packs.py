"""The Latin-script packs: Swahili, Indonesian and Vietnamese. They share their letters with
English, so a pack's words (Indonesian `apa`, `dan`, `di`, Swahili `si`, `ya`, Vietnamese `la`,
`co`, `cho`, the month `Mei`) act on a text only when it is in that language: at least two
distinct markers of the pack. These tests hold the gate (the language it names, and the English
lines it must leave alone), the words of each pack through every consumer, and the pack lists."""

import itertools
import re
import sqlite3
import unicodedata
from datetime import date, timedelta

import pytest
from test_langpack_consumers import lists, old_words

from keepfold import cascade, dates, implicit, index_cols, langpack, nli_model, reldates
from keepfold.chat import watch_answers
from keepfold.index import STOPWORDS
from keepfold.night import nli
from keepfold.semantic import query_words
from keepfold.textnorm import normalize_for_search

TODAY = date(2026, 12, 18)  # a Friday
_D = timedelta(days=1)
LATIN = ("sw", "id", "vi")


def tokens(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


# ---- the gate -----------------------------------------------------------------------------

ENGAGED = [
    ("apa itu format APA untuk daftar pustaka", "id"),
    ("kapan harus bayar uang kos dan ke siapa", "id"),
    ("gak boleh telat bayar UKT, batas transfernya kapan", "id"),
    ("kodi ya chumba inalipwa lini na kwa nani", "sw"),
    ("jinsi ya kuunganisha Wi-Fi ya chuo na VPN", "sw"),
    ("tôi muốn biết lịch thi của trường", "vi"),
    ("toi muon biet khi nao thi, khong duoc nghi", "vi"),
]
# English lines that hold one or no marker, or only words of COLLISIONS (the words of a pack that
# English and names use too): the gate stays shut for every one of them
ENGLISH = [
    "APA citation format for the thesis",
    "Ada Lovelace notes for the history of computing class",
    "Dan said the exam moved to Friday",
    "Mei's birthday on the 5th",
    "LA trip budget for spring break",
    "si units table for physics",
    "ya know the formula for kinetic energy",
    "Dan and Ada met Mei in LA yesterday",
    "APA or MLA, which one did Dan pick?",
    "Sana and Pia are visiting Leo on Saturday",
    "Juni moved out last week, Juli moves in tomorrow",
    "wiki page for the OSI model, edited last week",
    "Jana's phone number, saved yesterday",
    "Di said no, Ada said yes, Apa did not come",
    "the Safari browser keeps crashing",
    "Hakuna matata lyrics for the school play",
    "Rafiki's role in the Lion King",
    "co-op placement: I did not get it",
    "Cho's lab report is due tomorrow",
    "the den light is broken, call the electrician today",
    "how do I cite a book in APA style on 12 March",
    "Mei 2025 budget for the trip",
    "Dong exchange rate at the bank 3 days ago",
    "do I need a visa for Vietnam in December",
    "the Ada programming language was named after her",
    "dan brown books to read this month",
    "apa style guide I read 2 weeks ago",
    "Ya Ya and Na Na went to La Paz last month",
    "I did not watch the match on YouTube last night",
    "what did I watch yesterday on Netflix",
    "I haven't finished the report and he can't help",
    "In Indonesian, tapi means but",
    "Bayar the rent? Kos is a small island in Greece",
    "Saya means I in Malay",
    "no, the exam is not on Monday",
    "remember to buy milk tomorrow and email Dan about the APA draft",
]


@pytest.mark.parametrize(("text", "code"), ENGAGED)
def test_two_markers_name_the_language(text, code):
    assert langpack.engaged(tokens(text)) == {code}


@pytest.mark.parametrize("text", ENGLISH)
def test_an_english_line_engages_no_pack(text):
    assert langpack.engaged(tokens(text)) == frozenset()
    assert nli_model.form_of(text) == "en"


def test_a_marker_typed_with_and_without_its_accents_counts_once():
    assert langpack.engaged(["không", "được"]) == {"vi"}
    assert langpack.engaged(["khong", "duoc"]) == {"vi"}
    assert langpack.engaged(["không", "khong"]) == frozenset()  # one marker, two spellings
    assert langpack.engaged(["đã", "da", "ngày"]) == frozenset()  # đã is not a marker; one is


def test_a_script_pack_keeps_its_one_marker_rule_and_form():
    assert nli_model.form_of("ami school jabo") == "bn-roman"  # one marker is enough, as before
    assert nli_model.form_of("the phone is at home") == "en"


def test_the_latin_packs_are_the_ones_that_are_only_latin():
    assert langpack.latin_codes() == set(LATIN)
    assert not set(LATIN) & set(langpack.per_pack("markers"))
    assert set(langpack.per_pack("markers", latin=True)) == set(LATIN)


def test_a_marker_in_two_packs_names_none():
    """No two packs share a marker, typed with or without accents (one pack may: "nhưng" and
    "những" are one marker to the gate), and no Latin marker is also a script pack's."""
    folded = {c: {langpack._fold(m.casefold()) for m in langpack.load(c)["markers"]} for c in LATIN}
    for a, b in itertools.combinations(LATIN, 2):
        assert not folded[a] & folded[b], (a, b)
    script = {m.casefold() for ws in langpack.per_pack("markers").values() for m in ws}
    assert not script & set().union(*folded.values())


# ---- English lines read exactly as before -------------------------------------------------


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


@pytest.mark.parametrize("line", ENGLISH)
def test_an_english_line_reads_as_if_no_latin_pack_existed(line, monkeypatch):
    now = readings(line)
    monkeypatch.setattr(langpack, "engaged", lambda words: frozenset())
    assert readings(line) == now


def test_the_collisions_keep_their_english_readings():
    assert query_words._words("APA citation format") == ["apa", "citation", "format"]
    assert query_words._words("Ada Lovelace notes") == ["ada", "lovelace"]
    assert query_words._words("Dan said the exam moved") == ["dan", "exam", "moved"]
    assert dates.when("Mei's birthday on the 5th", TODAY) is None
    assert dates.when("Mei 2025 budget for the trip", TODAY) is None
    assert dates.when("yesterday", TODAY) == (TODAY - _D, TODAY - _D)
    assert cascade.names("dan ada di apa") == {"dan ada", "ada di", "di apa"}
    assert nli._core("si units table", True)[1] is False


# ---- the same words in their own language -------------------------------------------------

TOPIC = [
    ("apa itu format APA untuk daftar pustaka", ["format", "daftar", "pustaka"]),
    ("kapan harus bayar uang kos dan ke siapa", ["bayar", "uang", "kos"]),
    ("buku perpus yg blm dikembalikan dendanya berapa per hari", ["buku", "perpus"]),
    ("kodi ya chumba inalipwa lini na kwa nani", ["kodi", "chumba", "inalipwa"]),
    ("niambie kuhusu mtihani wa kesho", ["mtihani", "kesho"]),
    ("bao nhiêu tiền trọ và khi nào đóng", ["tiền", "trọ", "dóng"]),
    ("cho toi biet gio thi cua truong", ["gio", "thi", "truong"]),
]


@pytest.mark.parametrize(("question", "kept"), TOPIC)
def test_stopwords_and_frames_leave_the_topic_words(question, kept):
    assert query_words._words(question)[: len(kept)] == kept


def test_a_question_of_stopwords_only_keeps_its_words():
    assert query_words._words("apa yang kita") == ["apa", "yang", "kita"]


def test_the_same_word_is_a_stopword_in_one_language_and_a_term_in_another():
    assert "apa" not in query_words._words("apa itu format untuk daftar pustaka")
    assert "apa" in query_words._words("apa citation format")
    assert "ya" not in query_words._words("kodi ya chumba inalipwa lini")
    assert "den" in query_words._words("mua den cho xe dap o dau, gia bao nhieu")


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("kemarin saya belajar fisika", -1),
        ("besok saya ada ujian, jadwal ada di catatan", 1),
        ("jana nilikuwa na mtihani wa hisabati", -1),
        ("hôm qua tôi không được nghỉ", -1),
        ("hom qua toi khong duoc nghi", -1),
        ("ngày mai tôi có bài kiểm tra", 1),
    ],
)
def test_a_relative_day_is_read_in_its_language(text, days):
    day = TODAY + days * _D
    assert dates.when(text, TODAY) == (day, day)
    assert [f.days for f in reldates.resolve(text, TODAY)] == [(day,)]


@pytest.mark.parametrize(
    ("text", "span"),
    [
        ("catatan minggu lalu tentang jadwal ujian", (date(2026, 12, 7), date(2026, 12, 13))),
        ("catatan bulan ini tentang jadwal ujian", (date(2026, 12, 1), TODAY)),
        ("tugas kuliah 3 hari yang lalu", (TODAY - 4 * _D, TODAY - 2 * _D)),
        ("tôi đã ghi gì về lịch thi vào tháng 3 năm 2025", (date(2025, 3, 1), date(2025, 3, 31))),
        ("tôi đã ghi gì về lịch thi ngày 5 tháng 3 năm 2025", (date(2025, 3, 5), date(2025, 3, 5))),
        ("lịch thi của tôi tuần trước", (date(2026, 12, 7), date(2026, 12, 13))),
        ("nilichoandika kuhusu mtihani tarehe 5 Machi 2025", (date(2025, 3, 5), date(2025, 3, 5))),
        ("maelezo kuhusu mtihani wiki iliyopita", (date(2026, 12, 7), date(2026, 12, 13))),
        ("catatan tentang jadwal ujian bulan Maret 2025", (date(2025, 3, 1), date(2025, 3, 31))),
        ("catatan tentang jadwal ujian 5 Mei 2025", (date(2025, 5, 5), date(2025, 5, 5))),
    ],
)
def test_a_window_is_read_in_its_language(text, span):
    assert dates.when(text, TODAY) == span


@pytest.mark.parametrize(
    "text",
    [
        "nilichoandika mwaka jana kuhusu mtihani",  # last year, not yesterday
        "catatan tahun kemarin tentang jadwal ujian",
    ],
)
def test_a_day_word_after_a_year_word_is_no_day(text):
    assert dates.when(text, TODAY) is None
    assert reldates.resolve(text, TODAY) == []


def test_a_week_or_month_phrase_with_a_day_word_is_the_week_or_month():
    week = (date(2026, 12, 7), date(2026, 12, 13))
    assert dates.when("catatan minggu kemarin tentang jadwal ujian", TODAY) == week
    assert dates.when("catatan bulan kemarin tentang jadwal ujian", TODAY) == (
        date(2026, 11, 1),
        date(2026, 11, 30),
    )
    assert reldates.resolve("minggu kemarin saya belajar fisika", TODAY) == []


def test_a_bare_month_or_weekday_is_no_date_and_vietnamese_years_take_nam():
    assert dates.when("catatan tentang jadwal ujian Maret", TODAY) is None
    assert dates.when("lịch thi của tháng 3", TODAY) is None
    assert dates.when("lịch thi của tôi tháng 3 2025", TODAY) == (
        date(2025, 3, 1),
        date(2025, 3, 31),
    )


NEGATED = [
    ("saya suka kopi setiap hari", "saya tidak suka kopi setiap hari"),
    ("saya suka kopi setiap hari", "saya gak suka kopi setiap hari"),
    ("nataka kitabu cha mtihani kesho", "nataka kitabu cha mtihani kesho hakuna"),
    ("tôi thích cà phê mỗi ngày", "tôi không thích cà phê mỗi ngày"),
    ("toi thich ca phe moi ngay", "toi khong thich ca phe moi ngay"),
]


@pytest.mark.parametrize(("yes", "no"), NEGATED)
def test_a_negated_line_reads_as_negated(yes, no):
    assert nli._core(no, True)[1] and not nli._core(yes, True)[1]


def test_a_negator_says_no_in_its_own_language_only():
    assert nli._core("saya tidak suka kopi setiap hari", True)[1]
    assert not nli._core("tidak", True)[1]  # one marker is no Indonesian line
    assert not nli._core("si units table", True)[1]
    assert nli.clash("saya suka kopi setiap hari", "saya tidak suka kopi setiap hari")


@pytest.mark.parametrize(
    "question",
    [
        "apa yang aku tonton kemarin",
        "yang kutonton kemarin apa saja",
        "nimeangalia nini jana, niambie kuhusu",
        "hôm qua tôi đã xem những gì",
        "hom qua minh da xem nhung gi",
    ],
)
def test_a_watch_question_names_the_own_watching(question):
    got = watch_answers.asks_watch(question, TODAY)
    assert got is not None and got["count"] is False


def test_a_watch_form_is_no_watch_form_in_english():
    assert watch_answers.asks_watch("saya nonton", TODAY) is None  # one marker only


def test_the_subject_of_a_line_loses_its_languages_function_words():
    assert implicit.subject("yang saya pelajari tentang fisika") == implicit.subject(
        "pelajari fisika"
    )
    assert implicit.subject("apa dan di") != implicit.subject("")  # English: nothing is a stopword


def test_cascade_takes_no_name_from_a_stopword_of_the_language_the_line_is_in():
    assert not any("dan" in n.split() for n in cascade.names("bayar uang kos dan yang lainnya"))
    assert any("dan" in n.split() for n in cascade.names("bayar dan hitung"))  # English line
    assert "yang" not in cascade._words("bayar uang kos yang lainnya")


@pytest.mark.parametrize(
    ("text", "form"),
    [
        ("saya tidak tahu yang mana", "id-latn"),
        ("mimi sijui lakini nataka kuhusu", "sw-latn"),
        ("tôi không biết", "vi-latn"),
        ("toi khong biet", "vi-latn"),
        ("the phone is at home", "en"),
    ],
)
def test_the_markers_name_the_language(text, form):
    assert nli_model.form_of(text) == form


# ---- the pack files -----------------------------------------------------------------------


@pytest.mark.parametrize("code", LATIN)
def test_a_latin_pack_is_a_machine_draft_with_no_script_of_its_own(code):
    pack = langpack.load(code)
    assert pack["@meta"]["scripts"] == ["Latn"]
    assert pack["@meta"]["status"] == "machine draft" and pack["@meta"]["reviewed"] == []
    assert "script" not in pack  # script.ranges would claim the English letters
    assert len(pack["dates"]["weekdays"]) == 7 and len(pack["dates"]["months"]) == 12


@pytest.mark.parametrize("code", LATIN)
def test_latin_pack_lists_are_non_empty_nfc_strings_without_duplicates(code):
    seen = 0
    for path, ws in lists(langpack.load(code)):
        seen += 1
        assert ws, path
        assert all(isinstance(w, str) and w and w == w.strip() for w in ws), path
        assert all(unicodedata.is_normalized("NFC", w) for w in ws), path
        assert all(w == w.lower() or path.startswith("dates.") for w in ws), path
        assert len(ws) == len({w.casefold() for w in ws}), path
    assert seen >= 9


@pytest.mark.parametrize("code", LATIN)
def test_every_latin_pack_has_the_consumers_fields(code):
    pack = langpack.load(code)
    for field in ("markers", "stopwords", "frames", "negators", "watch"):
        assert pack[field], field
    assert pack["stopwords"]["script"] and pack["frames"]["script"]
    assert len(pack["markers"]) >= 40
    for part in ("script", "roman"):
        assert len(pack["stopwords"].get(part, [])) <= 70
    for key in ("today", "yesterday", "tomorrow", "last_week", "this_month"):
        assert pack["dates"][key], key
    for key in ("n_days_ago", "n_weeks_ago", "n_months_ago"):
        assert all(w.startswith("{n} ") for w in pack["dates"].get(key, [])), key


def test_vietnamese_has_each_word_with_tone_marks_and_without():
    vi = langpack.load("vi")
    for part in ("stopwords", "frames"):
        assert all(w.isascii() for w in vi[part]["roman"])
    plain = set(vi["stopwords"]["roman"])
    marked = {langpack._fold(w) for w in vi["stopwords"]["script"]}
    assert plain <= marked  # every toneless stopword is a toned one typed without tone marks
    for typed in ("khong", "duoc", "nhu the nao"):
        assert typed in vi["negators"] + vi["stopwords"]["roman"] + vi["frames"]["roman"]


def test_indonesian_has_the_chat_abbreviations():
    pack = langpack.load("id")
    roman = pack["stopwords"]["roman"] + pack["negators"] + pack["markers"]
    for abbreviation in ("yg", "gak", "ga", "nggak", "dgn", "utk", "tdk", "sdh", "blm"):
        assert abbreviation in roman, abbreviation


@pytest.mark.parametrize("code", LATIN)
def test_a_marker_is_no_english_hindi_or_malayalam_word_nor_a_collision(code):
    old = old_words() | {w.casefold() for w in STOPWORDS}
    for marker in langpack.load(code)["markers"]:
        for typed in {marker, langpack._fold(marker)} - langpack.COLLISIONS:
            assert typed.casefold() not in old, marker


def test_every_collision_is_a_word_a_latin_pack_holds():
    """The list is built from what was found: a word no pack holds any more goes out."""
    held = {
        t.casefold()
        for c in LATIN
        for path, ws in lists(langpack.load(c))
        for w in ws
        for t in re.findall(r"[^\W\d_]+", langpack._fold(w) + " " + w)
    }
    assert held >= langpack.COLLISIONS, sorted(langpack.COLLISIONS - held)


def test_a_collision_is_never_a_marker_as_it_stands_in_the_pack():
    """(A toned marker whose accent-free spelling is a collision, "học" and "hoc", stays a marker
    as written; the gate drops only the collision's spelling.)"""
    markers = {m.casefold() for c in LATIN for m in langpack.load(c)["markers"]}
    assert not markers & langpack.COLLISIONS
    marks, _ = langpack.marker_forms()
    assert "học" in marks and "hoc" not in marks


def test_the_index_folds_tone_marks_and_a_latin_pack_adds_only_its_gate():
    """The index folds tone marks itself (`remove_diacritics 2`), and `normalize_for_search` folds
    đ: a Vietnamese question typed without tone marks finds the toned note, and the new packs add
    no `fold` or `script` field, only their `dates` and, for the gate, their `markers`."""
    db = sqlite3.connect(":memory:")
    db.execute(f'CREATE VIRTUAL TABLE t USING fts5(a, tokenize="{index_cols.FTS_TOKENIZE}")')
    db.execute(
        "INSERT INTO t VALUES (?)", (normalize_for_search("Hạn đóng học phí là mười tháng Tám"),)
    )
    for typed in ("han dong hoc phi", "hạn đóng học phí", "HẠN ĐÓNG"):
        got = db.execute("SELECT count(*) FROM t WHERE t MATCH ?", (_terms(typed),)).fetchone()
        assert got == (1,), typed
    for code in LATIN:
        assert set(langpack.index_fields()[code]) <= {"dates", "markers"}  # no fold, no script


def _terms(question: str) -> str:
    return " ".join(f'"{w}"' for w in re.findall(r"\w+", normalize_for_search(question.lower())))
