"""Indonesian affixes meet their root words in a keyword query (`keepfold.idaffix`).

The rule acts only on a query `langpack.engaged` reads as Indonesian. These tests hold the root of
each affixed form (all five meN- sound rules, di-, ber-, ter-, ke-...-an, pe(N)-...-an, -kan, -i,
the clitics), the words that must stay whole, the forms a root grows, and the one fact the
bench cannot show: an English query takes the exact path it took before."""

import sqlite3

import pytest
import test_latin_packs

from keepfold import idaffix, langpack
from keepfold.semantic import query_words

ROOTS = [
    ("membaca", "baca"),  # mem + b
    ("membeli", "beli"),
    ("memakai", "pakai"),  # mem + p dropped
    ("memasak", "masak"),
    ("menulis", "tulis"),  # men + t dropped
    ("mendengar", "dengar"),  # men + d
    ("mencari", "cari"),  # men + c
    ("menyapu", "sapu"),  # meny + s dropped
    ("mengirim", "kirim"),  # meng + k dropped
    ("mengambil", "ambil"),  # meng + vowel
    ("mengecat", "cat"),  # menge + one-syllable root
    ("melihat", "lihat"),  # me + l
    ("dibaca", "baca"),
    ("dikirimkan", "kirim"),
    ("belajar", "ajar"),
    ("bekerja", "kerja"),
    ("berjalan", "jalan"),
    ("terbaca", "baca"),
    ("pelajaran", "ajar"),
    ("pembelajaran", "ajar"),
    ("pembaca", "baca"),
    ("penulis", "tulis"),
    ("pengiriman", "kirim"),
    ("pertemuan", "temu"),
    ("kebersihan", "bersih"),
    ("bacaan", "baca"),
    ("membacakan", "baca"),
    ("tulisannya", "tulis"),
    ("bukunya", "buku"),
    ("tulislah", "tulis"),
    ("mengunjungi", "kunjung"),
]
WHOLE = ["makan", "pertama", "kantor", "berita", "bapak", "teman", "kamar", "dingin"]
GROWN = {
    "baca": "membaca dibaca bacaan pembaca membacakan terbaca",
    "ajar": "belajar pelajaran mengajar pembelajaran pelajar",
    "tulis": "menulis ditulis tulisan penulis menuliskan",
    "pakai": "memakai dipakai pakaian pemakai",
    "kirim": "mengirim dikirim kiriman pengirim",
    "sapu": "menyapu disapu penyapu",
    "beli": "membeli dibeli pembeli",
}


@pytest.mark.parametrize(("word", "root"), ROOTS)
def test_an_affixed_word_has_its_root(word, root):
    assert root in idaffix.roots(word)


@pytest.mark.parametrize("word", WHOLE)
def test_a_word_that_only_looks_affixed_stays_whole(word):
    assert idaffix.roots(word) == {word}


@pytest.mark.parametrize("root", GROWN)
def test_a_root_grows_its_common_forms(root):
    assert set(GROWN[root].split()) <= set(idaffix.forms(root))


def test_a_root_with_a_vowelless_or_short_stem_grows_nothing():
    assert idaffix.forms("ke") == []
    assert idaffix.forms("brt") == []


def test_a_word_in_no_latin_letters_is_left_alone():
    assert idaffix.roots("东京") == {"东京"}
    assert idaffix.roots("ab12") == {"ab12"}


ID_QUERY = "apa itu pembelajaran mesin untuk saya"


def _terms(query):
    return query_words._terms(query)


def test_an_indonesian_query_asks_for_the_root_and_its_forms():
    got = " ".join(_terms(ID_QUERY))
    for form in ("belajar", "pelajaran", "pembelajaran", "mengajar"):
        assert f'"{form}"' in got


def test_each_query_word_stays_one_term_for_the_cover():
    plain = query_words._quoted(query_words._words(ID_QUERY))
    assert len(_terms(ID_QUERY)) == len(plain)


@pytest.mark.parametrize("word", ["mereka", "menara", "melati", "diskusi", "dinding", "berlian"])
def test_a_real_root_that_looks_affixed_stays_whole(word):
    assert idaffix.roots(word) == {word}


@pytest.mark.parametrize(
    "query",
    [
        "learning machine translation with attention",
        "Dan Ada notes",  # collisions and one marker: no gate
        "terminal for members of the dibble committee",
        "the berlian and mereka and menara notes",
        "kirim",
        "",
    ],
)
def test_a_query_that_is_not_indonesian_is_asked_as_before(query):
    assert _terms(query) == query_words._quoted(query_words._words(query))


def test_an_english_line_is_asked_as_before():
    for line in test_latin_packs.ENGLISH:
        assert _terms(line) == query_words._quoted(query_words._words(line)), line


def test_a_two_word_query_has_no_two_markers_yet_expands_by_its_root():
    assert not langpack.engaged(["belajar", "mesin"])
    got = " ".join(_terms("belajar mesin"))
    assert '"pembelajaran"' in got
    assert '"mesin"*' in got and "OR" not in _terms("belajar mesin")[1]


def test_a_short_query_expands_only_a_word_whose_root_is_listed():
    got = _terms("pembelajaran terminal")  # terminal: 'ter' + 'minal', not a listed root
    assert got[1] == '"terminal"*'
    assert '"belajar"' in got[0]


def _hits(terms, docs):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE VIRTUAL TABLE t USING fts5(body, tokenize='unicode61')")
    db.executemany("INSERT INTO t(body) VALUES (?)", [(d,) for d in docs])
    rows = db.execute("SELECT body FROM t WHERE t MATCH ?", (" OR ".join(terms),)).fetchall()
    return [r[0] for r in rows]


DOCS = [
    "catatan pembelajaran mesin minggu ini",
    "daftar belanja dan makanan",
    "aku membeli buku baru kemarin",
    "tulisan tentang kereta",
]


def test_the_terms_find_a_doc_that_has_another_form_of_the_word():
    got = _hits(_terms("apa itu belajar mesin untuk saya"), DOCS)
    assert DOCS[0] in got
    assert DOCS[1] not in got
    assert _hits(_terms("kapan aku harus beli buku untuk kuliah"), DOCS) == [DOCS[2]]
    assert _hits(_terms("siapa yang menulis tentang kereta untuk saya"), DOCS) == [DOCS[3]]


def test_a_two_word_query_finds_the_doc_with_the_affixed_word():
    assert _hits(_terms("belajar mesin"), DOCS) == [DOCS[0]]


def test_a_query_with_a_real_root_that_looks_affixed_finds_it_whole():
    docs = ["mereka pergi ke menara itu", "para pemeran dan peran utama"]
    assert _hits(_terms("apa itu menara untuk mereka"), docs) == [docs[0]]


def test_a_query_with_no_word_to_expand_is_quoted_in_one_call():
    calls = []

    def quote(words):
        calls.append(words)
        return query_words._quoted(words)

    words = ["graph", "theory", "notes"]
    assert idaffix.terms(words, quote, engaged=False) == query_words._quoted(words)
    assert calls == [words]
