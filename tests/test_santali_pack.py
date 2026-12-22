"""Santali (`sat`), the pack in Ol Chiki. Ol Chiki letters (U+1C5A-1C7D) belong to no other
language, so, unlike a Devanagari pack, its words can never read a Hindi, Marathi or English text
differently (`tests/test_bhojpuri_pack.py` holds the other packs' readings fixed with the pack in).
The pack holds only words a public source gave: CLDR 49.0.0 (names, weekdays, months), Wikipedia's
"Santali language" tables (pronouns, question words, case markers) and Wiktionary's Santali
entries (negators, "yesterday", "tomorrow", the particles); the rest of a full pack is missing."""

import re
from datetime import date

from keepfold import langpack
from keepfold.dates import when
from keepfold.reldates import resolve
from keepfold.semantic import query_words
from keepfold.textnorm import normalize_for_search

TODAY = date(2026, 12, 18)  # a Friday
OLCK = re.compile("[\u1c5a-\u1c7d ]+")


def pack() -> dict:
    return langpack.load("sat")


def words(p: dict):
    for field in ("markers", "negators"):
        yield from p[field]
    yield from p["stopwords"]["script"]
    for key in ("yesterday", "tomorrow", "weekdays", "months"):
        yield from p["dates"][key]


def test_the_pack_follows_the_format():
    p = pack()
    assert p["@meta"]["scripts"] == ["Olck"] and p["@meta"]["reviewed"] == []
    assert p["@meta"]["status"] == "machine draft" and p["@meta"]["sources"]["cldr"] == "49.0.0"
    assert p["@meta"]["name"] == "ᱥᱟᱱᱛᱟᱲᱤ" and p["script"]["ranges"] == ["1C50-1C7F"]
    assert len(p["dates"]["weekdays"]) == 7 and len(p["dates"]["months"]) == 12
    assert "frames" not in p and "watch" not in p  # no source gave any


def test_every_word_is_ol_chiki_so_no_other_language_can_meet_it():
    bad = [w for w in words(pack()) if not OLCK.fullmatch(w)]
    assert not bad


def test_no_word_is_a_stopword_of_another_pack_or_one_english_reads():
    mine = set(words(pack()))
    others = {
        w for c, ws in langpack.per_pack("stopwords", "script").items() if c != "sat" for w in ws
    }
    assert not mine & others
    assert not {normalize_for_search(w) for w in mine} & query_words.QUESTION_WORDS


def test_the_day_words_read_as_dates():
    assert when("ᱜᱳᱞᱚ", TODAY) == (date(2026, 12, 17),) * 2
    assert when("ᱜᱳᱞᱚ ᱪᱮᱫ ᱚᱞ ᱠᱮᱜᱟ", TODAY) == (date(2026, 12, 17),) * 2
    assert [f.days for f in resolve("ᱜᱟᱯᱟ ᱞᱮ ᱥᱮᱱᱚᱜᱼᱟ.", TODAY)] == [(date(2026, 12, 19),)]


def test_a_month_with_a_year_or_a_day_is_a_date_and_a_bare_one_is_not():
    months = pack()["dates"]["months"]
    assert when(f"{months[9]} 2025", TODAY) == (date(2025, 10, 1), date(2025, 10, 31))
    assert when(f"15 {months[0]} 2026", TODAY) == (date(2026, 1, 15),) * 2
    assert when(months[9], TODAY) is None
    assert when(pack()["dates"]["weekdays"][4], TODAY) is None  # a bare weekday is none either


def test_a_day_word_inside_a_longer_word_is_no_date():
    assert when("ᱛᱮᱜᱳᱞᱚ", TODAY) is None and when("ᱜᱳᱞᱚᱠᱚ", TODAY) is None


def test_the_stopwords_leave_the_topic_and_the_negator_is_read():
    assert query_words._words("ᱯᱚᱛᱚᱵ ᱫᱚ ᱚᱠᱟᱨᱮ ᱢᱮᱱᱟᱜᱼᱟ") == ["ᱯᱚᱛᱚᱵ"]
    assert query_words._words("ᱪᱮᱫ ᱯᱚᱛᱚᱵ ᱨᱮ ᱢᱮᱱᱟᱜᱼᱟ ᱵᱟᱝ") == ["ᱯᱚᱛᱚᱵ", "ᱵᱟᱝ"]


def test_a_stopword_of_the_pack_is_dropped_from_a_query_in_any_company():
    assert query_words._words("physics ᱯᱚᱛᱚᱵ ᱨᱮ") == ["physics", "ᱯᱚᱛᱚᱵ"]


def test_romanised_stopwords_leave_a_query_typed_in_latin_letters():
    """One of the pack's Latin-letter words, of 3+ letters, in a query with no English function
    word shows the query is Santali, and the pack's romanised stopwords then leave it."""
    assert query_words._words("unkin physics algebra okare") == ["physics", "algebra"]
    assert query_words._words("physics algebra aben") == ["physics", "algebra"]


def test_a_romanised_santali_word_stays_in_a_query_that_is_not_santali():
    assert query_words._words("what aben means") == ["aben", "means"]  # an English function word
    assert query_words._words("physics algebra") == ["physics", "algebra"]
    # left out: English words and names (ale, uni, abo, cet, kin, ban, chet, khon, hon), English
    # and Hindi function words (do, ko)
    left_out = {"ale", "uni", "abo", "cet", "kin", "ban", "chet", "khon", "hon", "do", "ko"}
    assert not set(pack()["stopwords"]["roman"]) & left_out
