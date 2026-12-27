"""Indian languages typed in English letters, and mixed with English words.

A romanised stopword or frame of one of the ten Indian packs ("mane", "ide", "kon", "ahe") is
also a word people type in an English or Hinglish question, so it leaves a query only when the
query is in that pack: two distinct words of the pack's romanised vocabulary, or one such word
and a letter of the pack's script. The English words of such a query stay its terms.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from keepfold import dates
from keepfold.index import STOPWORDS
from keepfold.semantic import query_words
from keepfold.textnorm import WORD_RE, normalize_for_search

BENCH = Path(__file__).parent / "fixtures" / "bench"
TODAY = date(2026, 11, 29)  # a Sunday: this week began on Monday 23 Nov
words = query_words._words

# per language: a question typed in English letters with English words, then the same with a
# word or two in the language's script; what stays is the English content word
CODE_MIXED = {
    "bn": ("amar DSA notes kothay", "আমার DSA notes কোথায়"),
    "as": ("mor ML notes kitia ase", "মোৰ ML notes কেতিয়া"),
    "mr": ("maza DSA notes kuthe ahe", "माझे DSA notes कुठे आहेत"),
    "ne": ("mero DSA notes kahile thiyo", "मेरो DSA notes कहिले"),
    "gu": ("mara DSA notes kyan chhe", "મારા DSA notes ક્યાં છે"),
    "kn": ("nanna DSA notes elli ide", "ನನ್ನ DSA notes ಎಲ್ಲಿ"),
    "or": ("mora DSA notes kebe", "ମୋର DSA notes କେବେ"),
    "pa": ("tuhada DSA notes kithe haiga", "ਮੇਰਾ DSA notes ਕਿੱਥੇ"),
    "ta": ("intha DSA notes enna", "என் DSA notes எங்கே"),
    "te": ("naaku DSA notes ekkada undi", "నా DSA notes ఎక్కడ"),
}


@pytest.mark.parametrize("code", CODE_MIXED)
def test_a_code_mixed_question_keeps_its_english_content_word(code):
    for question in CODE_MIXED[code]:
        assert words(question) == [question.split()[1].lower()]


def test_a_romanised_word_of_a_pack_stays_in_an_english_question():
    assert words("which IDE do I use") == ["ide", "use"]  # kn "ide"
    assert words("what is the mane of the horse") == ["mane", "horse"]  # gu "mane"
    assert words("is DSA notes kon") == ["dsa", "kon"]  # bn, as, mr "kon": an English question
    assert words("kal ka DSA notes") == ["kal", "ka", "dsa"]  # Hinglish: no pack is in it


def test_one_word_of_a_pack_is_a_query_in_that_pack_with_no_english_function_word_or_a_script():
    assert words("DSA notes kothay") == ["dsa"]  # one long word of bn, and nothing English
    assert words("is DSA notes kothay") == ["dsa", "kothay"]  # "is": an English question
    assert words("is আমার DSA notes kothay") == ["dsa"]  # a Bengali-block word says bn or as
    assert words("is माझे DSA notes kuthe") == ["dsa"]  # Devanagari: mr and ne
    assert words("மெட்ரோ route kuthe") == ["மெட்ரோ", "route", "kuthe"]  # Tamil is no mr
    assert words("DSA notes ni") == ["dsa", "ni"]  # two letters engage nothing alone: Swahili "ni"
    assert words("ganpati la gavi jaycha ahe tikit")[-2:] == ["jaycha", "tikit"]  # mr marker "ahe"


def test_a_short_word_of_a_pack_does_not_touch_a_latin_pack_query():
    assert "ni" in words("mwisho wa kulipa ada ya muhula ni lini")  # Swahili "ni": gu "ni" too


def test_every_english_bench_question_keeps_the_words_a_pack_would_drop():
    gated = frozenset().union(*(p.stop for p in query_words._ROMAN.values()))
    n = 0
    for line in (BENCH / "questions.jsonl").read_text("utf-8").splitlines():
        q = json.loads(line)
        if q["lang"] != "en":
            continue
        tokens = WORD_RE.findall(normalize_for_search(q["q"].lower()))
        kept = words(q["q"])
        lost = {t for t in tokens if t not in kept and t not in STOPWORDS}
        assert not lost & gated, q["id"]
        n += 1
    assert n > 60


# ---- romanised date words -----------------------------------------------------------------

DATE_WORDS = [  # (text, the same day or range in a phrase that read before)
    ("aj ki likhechilam", "ajke ki likhechilam"),
    ("gotokaal DSA notes", "gotokal DSA notes"),
    ("gato saptahe ki likhechilam", "goto soptahe ki likhechilam"),
    ("aja k lekhe", "aaja k lekhe"),
    ("pachhillo hapta", "gat hapta"),
    ("gaikal shu lakhyu", "gaikale shu lakhyu"),
    ("inniki enna", "indru enna"),
    ("ivvala em rasanu", "ee roju em rasanu"),
    ("gata saptaha", "gata saptahare"),
    ("3 days agote", "3 din agote"),
    ("3 diwas aadhi", "3 divsanpurvi"),
    ("3 days aghi", "3 din aghi"),
    ("3 days pehla", "3 divas pehla"),
    ("3 days hinde", "3 dina hinde"),
    ("3 divasa hinde", "3 dina hinde"),
    ("3 days purbe", "3 dina purbe"),
    ("3 days pehlan", "3 din pehlan"),
    ("3 days munbu", "3 naal munbu"),
    ("3 days kritham", "3 rojula kritham"),
    ("3 weeks kritham", "3 varala kritham"),
]


@pytest.mark.parametrize(("text", "earlier"), DATE_WORDS)
def test_a_romanised_date_word_is_read_like_its_spelling_that_read_before(text, earlier):
    assert dates.when(text, TODAY) == dates.when(earlier, TODAY) is not None


def test_an_english_unit_in_a_pack_template_is_no_gate_for_english_text():
    # "3 days agote" holds "days", but every English text does: the pack rules must not run
    assert dates._pack_rules("what did I do in the last 3 days or weeks and months") == ()
    assert dates._pack_rules("my age in days") == ()


def test_sinhala_words_leave_only_a_query_that_is_in_sinhala():
    # "mama", "oya", "mage" are English names too: an English question keeps them
    assert "oya" in words("What did Oya lend me?")
    assert "mama" in words("What did Mama explain at the study group?")
    assert "mage" in words("What did Mage lend me?")
    # a romanised Sinhala question (two words of its vocabulary) still drops them
    assert words("oya mama thiyenawa fees") == ["fees"]
