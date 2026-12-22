"""Manipuri (`mni`), the pack in Meitei Mayek. Its script is its own, so no word of it can be a word
of Hindi, Bengali or English and those words need no marker gate (the Bengali-script words it also
holds are gated: `test_manipuri_bengali.py`); what is left to hold is that its dates, stopwords and
frames read through the shared consumers, and every word is Meitei Mayek or Bengali script."""

import re
import unicodedata
from datetime import date, timedelta

import pytest

from keepfold import dates, langpack, nli_model, reldates
from keepfold.semantic import query_words

TODAY = date(2026, 12, 18)  # a Friday
_D = timedelta(days=1)
PACK = langpack.load("mni")
BENGALI = re.compile("[\u0980-\u09ff]+")
MEITEI = re.compile("[\uaae0-\uaaf6\uabc0-\uabed\uabf0-\uabf9 {}n]+")


def words(pack: dict):
    for field, value in pack.items():
        if field in ("@meta", "script", "digits"):
            continue
        for part, ws in value.items() if isinstance(value, dict) else [(None, value)]:
            if isinstance(ws, list) and part != "roman":  # the Latin-letter words: tested below
                yield from ((field, w) for w in ws)


def test_every_word_of_the_pack_is_meitei_mayek_or_bengali_script():
    """So no Hindi, Bengali or English text can hold a Meitei Mayek one: those are read for every
    text and need no gate. The Bengali-script words are gated (`test_manipuri_bengali.py`)."""
    got = [(f, p) for f, w in words(PACK) for p in w.split() if not BENGALI.fullmatch(p)]
    assert len(got) > 60
    assert [(f, w) for f, w in got if not MEITEI.fullmatch(w)] == []


def test_the_meta_names_the_script_the_sources_and_the_digits():
    meta = PACK["@meta"]
    assert meta["scripts"] == ["Mtei", "Beng"] and meta["status"] == "machine draft"
    assert meta["reviewed"] == [] and meta["sources"]["cldr"] == "49.0.0"
    assert PACK["script"]["ranges"] == ["ABC0-ABFF", "AAE0-AAFF"]
    assert [unicodedata.digit(d) for d in PACK["digits"]] == list(range(10))
    assert PACK["digits"] == "".join(map(chr, range(0xABF0, 0xABFA)))


# the weekdays, Monday first, as Wiktionary's Meitei day names and Wikivoyage's phrasebook give them
DAYS = {
    "\uabc5\uabe4\uabe1\uabca\uabe7\uabc0\uabe5\uabd5": 0,  # Ningthoukaba
    "\uabc2\uabe9\uabd5\uabe5\uabdb\uabc4\uabe3\uabdb\uabc4": 1,  # Leibakpokpa
    "\uabcc\uabe8\uabdd\uabc1\uabc0\uabe9\uabc1": 2,  # Yumsakeisa
    "\uabc1\uabd2\uabe3\uabdc\uabc1\uabe6\uabdf": 3,  # Sagolsen
    "\uabcf\uabd4\uabe5\uabcf": 4,  # Eerai
    "\uabca\uabe5\uabe1\uabd6": 5,  # Thangja
    "\uabc5\uabe3\uabe1\uabc3\uabe5\uabcf\uabd6\uabe4\uabe1": 6,  # Nongmaijing
}


def test_the_seven_weekdays_are_those_of_wiktionary_in_order():
    assert PACK["dates"]["weekdays"] == sorted(DAYS, key=DAYS.get)


@pytest.mark.parametrize("variant, day", [("ꯅꯤꯡꯊꯧꯀꯥꯄ", 0), ("ꯂꯩꯄꯥꯛꯄꯣꯛꯄ", 1), ("ꯁꯀꯣꯜꯁꯦꯟ", 3)])
def test_the_spellings_wikivoyage_adds_read_as_the_same_day(variant, day):
    last = PACK["dates"]["last"][0]
    monday = date(2026, 12, 14)
    assert dates.when(f"{last} {variant}", TODAY) == (monday + day * _D,) * 2


def test_a_last_weekday_and_a_month_with_a_year_read_as_dates():
    d = PACK["dates"]
    assert dates.when(f"{d['last'][0]} {d['weekdays'][0]}", TODAY) == (date(2026, 12, 14),) * 2
    assert dates.when(f"{d['months'][0]} 2026", TODAY) == (date(2026, 1, 1), date(2026, 1, 31))
    assert dates.when(f"15 {d['months'][11]} 2025", TODAY) == (date(2025, 12, 15),) * 2
    assert dates.when(f"{d['months'][4]} 2025", TODAY) == (date(2025, 5, 1), date(2025, 5, 31))
    assert dates.when(d["weekdays"][4], TODAY) is None  # a bare weekday is no date
    assert dates.when(d["months"][2], TODAY) is None  # nor a bare month


def test_meitei_digits_count_the_days_of_a_date():
    january = PACK["dates"]["months"][0]
    assert (
        dates.when(f"\uabf1\uabf5 {january} \uabf2\uabf0\uabf2\uabf5", TODAY)
        == (date(2025, 1, 15),) * 2
    )


@pytest.mark.parametrize(
    "text, want",
    [
        ("ꯉꯁꯤ", (TODAY, TODAY)),
        ("ꯉꯔꯥꯡ", (TODAY - _D,) * 2),
        ("ꯍꯌꯦꯡ", (TODAY + _D,) * 2),
        ("ꯃꯃꯥꯡꯒꯤ ꯆꯌꯣꯜ", (date(2026, 12, 7), date(2026, 12, 13))),
        ("ꯍꯟꯗꯛꯀꯤ ꯆꯌꯣꯜ", (date(2026, 12, 14), TODAY)),
    ],
)
def test_the_day_and_week_words_read_as_those_days(text, want):
    assert dates.when(text, TODAY) == want
    assert dates.when(f"ꯑꯩꯒꯤ ꯅꯣꯠ {text}", TODAY) == want


def test_reldates_reads_yesterday_and_tomorrow_of_a_turn_and_next_weekday():
    assert [f.days for f in reldates.resolve("ꯉꯔꯥꯡ.", TODAY)] == [(TODAY - _D,)]
    assert [f.days for f in reldates.resolve("ꯍꯌꯦꯡ.", TODAY)] == [(TODAY + _D,)]
    nxt, monday = PACK["dates"]["next"][0], PACK["dates"]["weekdays"][0]
    assert [f.days for f in reldates.resolve(f"{nxt} {monday}.", TODAY)] == [(date(2026, 12, 21),)]


def test_stopwords_and_frames_leave_the_topic_words():
    assert query_words._words("ꯃꯁꯤ ꯐꯤꯖꯤꯛꯁ ꯅꯣꯠ ꯀꯗꯥꯏ") == ["ꯐꯤꯖꯤꯛꯁ", "ꯅꯣꯠ"]
    assert query_words._words("ꯀꯅꯥ ꯀꯔꯤ ꯐꯤꯖꯤꯛꯁ ꯅꯣꯠ ꯃꯍꯥꯛ") == ["ꯐꯤꯖꯤꯛꯁ", "ꯅꯣꯠ"]
    assert query_words._words("ꯃꯇꯧ ꯀꯔꯝꯅ ꯐꯤꯖꯤꯛꯁ ꯅꯣꯠ") == ["ꯐꯤꯖꯤꯛꯁ", "ꯅꯣꯠ"]
    assert query_words._words("ꯐꯤꯖꯤꯛꯁ ꯀꯔꯝꯕ ꯃꯇꯝꯗ ꯅꯣꯠ") == ["ꯐꯤꯖꯤꯛꯁ", "ꯅꯣꯠ"]


def test_a_text_with_one_marker_is_in_manipuri_and_others_keep_their_form():
    assert nli_model.form_of("ꯑꯩꯒꯤ ꯐꯣꯟ ꯌꯨꯝꯗ ꯅꯠꯇꯦ") == "mni-mtei"
    assert nli_model.form_of("मेरा फोन घर पर है") == "hi-deva"
    assert nli_model.form_of("the phone is at home") == "en"


def test_the_pack_is_in_the_index_fingerprint():
    assert "mni" in langpack.index_fields()
    assert {"weekdays", "yesterday", "tomorrow", "next", "last"} <= set(
        langpack.index_fields()["mni"]["dates"]
    )


def test_romanised_stopwords_leave_a_query_typed_in_latin_letters():
    assert query_words._words("amasung physics natte algebra") == ["physics", "algebra"]
    assert query_words._words("physics algebra amasung") == ["physics", "algebra"]


def test_a_romanised_meitei_word_stays_in_a_query_that_is_not_meitei():
    assert query_words._words("the amasung algebra") == ["amasung", "algebra"]  # an English word
    assert query_words._words("is natte physics") == ["natte", "physics"]  # as is that of "is"
