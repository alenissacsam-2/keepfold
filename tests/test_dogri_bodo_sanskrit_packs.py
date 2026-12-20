"""Dogri (`doi`), Bodo (`brx`) and Sanskrit (`sa`), the Devanagari packs gated like Bhojpuri,
Maithili and Konkani (the gate: `test_deva_gate.py`; Hindi, Marathi and Nepali reading as before:
`test_bhojpuri_pack.py`). Here: the packs follow the format, their words act on a text that holds a
marker and on no other (10 lines each that engage the pack, 5 Hindi lines each that must not and
that read exactly as they did before the packs), and the dates they read: Sanskrit's two-day
words, the Bodo and Dogri words CLDR gives for today, yesterday, tomorrow and the week."""

import unicodedata
from datetime import date, timedelta

import pytest

from keepfold import dates, langpack, nli_model, reldates
from keepfold.night import nli
from keepfold.semantic import query_words

TODAY = date(2026, 12, 18)  # a Friday
_D = timedelta(days=1)
NEW = ("doi", "brx", "sa")


def span(d: date, e: date | None = None) -> tuple[date, date]:
    return d, e or d


@pytest.mark.parametrize("code", NEW)
def test_the_pack_follows_the_format(code):
    pack = langpack.load(code)
    assert pack["@meta"]["scripts"] == ["Deva"] and pack["@meta"]["reviewed"] == []
    assert pack["@meta"]["status"] == "machine draft" and pack["@meta"]["sources"]["cldr"]
    assert pack["digits"] == "०१२३४५६७८९"  # CLDR's native digits, as the other packs hold them
    assert len(pack["dates"]["weekdays"]) == 7 and len(pack["dates"]["months"]) == 12
    assert len(pack["dates"]["weekdays_more"]) == 7
    for key, ws in pack["dates"].items():
        assert len(ws) == len({w.casefold() for w in ws}), key
        assert all(unicodedata.is_normalized("NFC", w) and w == w.strip() for w in ws), key
    assert code in langpack.deva_codes() and code in langpack.gated_codes()


@pytest.mark.parametrize("code", NEW)
def test_the_words_the_pack_leaves_out_are_not_in_it(code):
    """Left out because no source I could open holds them, or they clash. Dogri: "मैं" (Hindi "I";
    Dogri says "अऊं"), "कल्ल" (the Dogri text and CLDR write "कल") and "परसूं". Bodo: "बिसोर",
    "मा", "बबे", "बबेयाव", "माब्ला", "जाया", "नङा". Sanskrit: "मा", "पठति", "अस्मि", "असि",
    "तस्य", "अस्य". Hindi uses "अतः", "पुनः",
    "प्रायः", "अर्थात्", "तथा" and "एवं" too: they are never markers."""
    pack = langpack.load(code)
    every = {w for f in ("markers", "negators", "watch") for w in pack.get(f, [])}
    every |= set(pack.get("stopwords", {}).get("script", []))
    every |= {w for ws in pack["dates"].values() for w in ws}
    left_out = {
        "doi": "मैं कल्ल परसूं",
        "brx": "बिसोर मा बबे बबेयाव माब्ला जाया नङा",
        "sa": "मा पठति अस्मि असि तस्य अस्य अतः पुनः प्रायः अर्थात् तथा एवं",
    }[code]
    assert not every & set(left_out.split())


def test_a_word_that_hindi_uses_is_no_marker_of_the_new_packs():
    """The stopwords may be Hindi words (they act on an engaged text only), the markers never."""
    hindi = set("ऐ हा ही ते कि न दे दी दा च गी आं ओ की मैं बे मैया सा तत् अपि एव इति अद्य".split())
    hindi |= set("ह्यः श्वः अत्र तत्र यदा तदा ओह्".split())
    for code in NEW:
        assert not hindi & set(langpack.load(code)["markers"]), code


# ---- the lines: 10 that engage each pack, 5 Hindi ones that must not --------------------------

# (a line that holds a marker, the words `query_words` leaves of it)
DOGRI = [
    ("भौतिकी दे नोट कुत्थें ऐ", ["भौतिकी", "नोट"]),
    ("कोचिंग च गणित दी फीस केह् ऐ", ["कोचिंग", "गणित", "फीस"]),
    ("मिगी छात्रवृत्ति दा फार्म कदूं भरना ऐ", ["छात्रवृत्ति", "फार्म", "भरना"]),
    ("मेस दा बकाया कुसलै तकर जमा करना ऐ", ["मेस", "बकाया", "तकर", "जमा"]),
    ("बजट कियां बनाना ऐ", ["बजट", "बनाना"]),
    ("हास्टल च वाईफाई नेईं चलदा", ["हास्टल", "वाईफाई", "चलदा"]),
    ("अज्ज लैब ऐ", ["अज्ज", "लैब"]),
    ("तुस नोट केह् बनाए", ["नोट", "बनाए"]),
    ("एह् किताब थमां कुत्थें मिलग", ["किताब", "मिलग"]),
    ("ट्रेन दी टिकट कन्नै आस्तै कुसलै ऐ", ["ट्रेन", "टिकट"]),
]
BODO = [
    ("फिजिक्सनि प्रैक्टिकलआव माबोरै लानो नांगौ", ["फिजिक्सनि", "प्रैक्टिकलआव", "लानो", "नांगौ"]),
    ("लैब आरो लाइब्रेरी बेजों दं", ["लैब", "लाइब्रेरी"]),
    ("बे फीस थाखाय गणित जायो", ["फीस", "गणित"]),
    ("नोट जोहै लोगोसे दं", ["नोट"]),
    ("परीक्षा एबा प्रैक्टिकल जादों", ["परीक्षा", "प्रैक्टिकल"]),
    ("दिनै फीस आं नों", ["दिनै", "फीस"]),
    ("बेखौ आरो नोट माबोरै", ["नोट"]),
    ("गाबोन क्लास दं आं", ["गाबोन", "क्लास"]),
    ("बेयो नोट जायो", ["नोट"]),
    ("बे सप्थाह लैब जादों", ["सप्थाह", "लैब"]),
]
SANSKRIT = [
    ("भौतिकीनोट कुत्र अस्ति", ["भौतिकीनोट"]),
    ("पुस्तकानि सन्ति च", ["पुस्तकानि"]),
    ("छात्रवृत्तिः कथम् अस्ति", ["छात्रवृत्तिः"]),
    ("किम् अस्ति परीक्षा", ["परीक्षा"]),
    ("कथं नोट पठति", ["नोट", "पठति"]),
    ("सः नोट अपि पठति", ["नोट", "पठति"]),
    ("तत् पुस्तकं कथम् आसीत्", ["पुस्तकं"]),
    ("यदा कदा पाठः सन्ति", ["पाठः"]),
    ("अद्य नोट अस्ति सन्ति", ["नोट"]),
    ("किं नोट अस्ति", ["नोट"]),
]
LINES = {"doi": DOGRI, "brx": BODO, "sa": SANSKRIT}

# (a Hindi line with the pack's other words, the words `query_words` left of it before the packs)
HINDI_DOGRI = [
    ("ऐ दोस्त वह ही तो कल आएगा", ["ऐ", "दोस्त", "कल", "आएगा"]),
    ("मैं कहता हूँ कि यह किताब दे दो", ["कहता", "किताब", "दे", "दो"]),
    ("मेरी परीक्षा की तैयारी हा हा ही ही", ["परीक्षा", "तैयारी", "हा", "हा"]),
    ("ते बात ही क्या है न दा दी", ["ते", "बात", "न", "दा", "दी"]),
    ("उसके साथ आं ओ कौन गी", ["उसके", "साथ", "आं", "ओ", "गी"]),
]
HINDI_BODO = [
    ("बे दिन मैया की याद है", ["बे", "दिन", "मैया", "याद"]),
    ("आरो बे बात सुनो नों आं दं", ["आरो", "बे", "बात", "सुनो", "नों", "आं", "दं"]),
    ("बे बे आरो जायो", ["बे", "बे", "आरो", "जायो"]),
    ("मैया ने बुलाया दं नहीं", ["मैया", "बुलाया", "दं", "नहीं"]),
    ("आं नों बे दं बात", ["आं", "नों", "बे", "दं", "बात"]),
]
HINDI_SANSKRIT = [
    ("यह किताब तत् सा अपि नहीं", ["किताब", "तत्", "सा", "अपि", "नहीं"]),
    ("अत्र तत्र सर्वत्र अद्य अतः पुनः", ["अत्र", "तत्र", "सर्वत्र", "अद्य", "अतः", "पुनः"]),
    ("तत् कथन के बाद सा और एवं", ["तत्", "कथन", "बाद", "सा", "एवं"]),
    ("प्रायः अर्थात् तथा एवं इति न", ["प्रायः", "अर्थात्", "तथा", "एवं", "इति", "न"]),
    ("मा सा च तु हि वा", ["मा", "सा", "च", "तु", "हि", "वा"]),
]
HINDI = {"doi": HINDI_DOGRI, "brx": HINDI_BODO, "sa": HINDI_SANSKRIT}


@pytest.mark.parametrize("code", NEW)
def test_ten_lines_engage_the_pack_and_lose_their_function_words(code):
    assert len(LINES[code]) == 10
    for line, words in LINES[code]:
        assert langpack.engaged(query_words.WORD_RE.findall(line.lower())) == {code}, line
        assert query_words._words(line) == words, line


@pytest.mark.parametrize("code", NEW)
def test_five_hindi_lines_with_the_packs_other_words_read_as_before(code):
    """ "ऐ", "हा", "ही", "ते", "आरो" ... are stopwords of the pack, so they act on a text with a
    marker only: these lines have none, and keep every word they kept before the pack."""
    assert len(HINDI[code]) == 5
    for line, words in HINDI[code]:
        assert not langpack.engaged(query_words.WORD_RE.findall(line.lower())), line
        assert query_words._words(line) == words, line


def test_a_bodo_suffix_is_part_of_the_word_no_stemmer_cuts_it():
    """Bodo writes its case endings (`-आव`, `-नि`, `-जों`) on the noun: only the stopword forms
    are listed, so a noun with its ending stays whole."""
    assert query_words._words("फिजिक्सनि प्रैक्टिकलआव माबोरै") == ["फिजिक्सनि", "प्रैक्टिकलआव"]


# ---- Dogri ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "want"),
    [
        ("अज्ज क्लास ऐ", span(TODAY)),
        ("जंदा कल नेईं आया", span(TODAY - _D)),
        ("पिछला हफ्ता केह् लिखेआ", span(date(2026, 12, 7), date(2026, 12, 13))),
        ("एह् हफ्ता क्रिकेट ऐ", span(date(2026, 12, 14), TODAY)),
        ("पिछला म्हीना केह् हा", span(date(2026, 11, 1), date(2026, 11, 30))),
        ("एह् म्हीना केह् ऐ", span(date(2026, 12, 1), TODAY)),
        ("पिछला बीरबार केह् हा", span(date(2026, 12, 17))),
        ("जनवरी 2025 केह् ऐ", span(date(2025, 1, 1), date(2025, 1, 31))),
    ],
)
def test_a_dogri_date_is_read(line, want):
    assert dates.when(line, TODAY) == want


def test_dogri_tomorrow_is_read_by_reldates_and_kal_by_the_hindi_rule():
    """CLDR writes tomorrow "औंदे कल" and yesterday "जंदा कल" (no "कल्ल": CLDR and the Dogri text
    write "कल"). Hindi `कल` is read first in `dates.when` (it says yesterday), so only `reldates`,
    which reads the phrases first, gets "औंदे कल" right: no either-day list is needed."""
    assert [f.days for f in reldates.resolve("औंदे कल परीक्षा ऐ.", TODAY)] == [(TODAY + _D,)]
    assert [f.days for f in reldates.resolve("जंदा कल नेईं आया.", TODAY)] == [(TODAY - _D,)]


def test_a_dogri_date_word_is_no_date_in_a_text_with_no_marker():
    assert dates.when("अज्ज क्लास", TODAY) == span(TODAY)  # "अज्ज" is a marker: engaged
    assert dates.when("एह् हफ्ता", TODAY) == span(date(2026, 12, 14), TODAY)
    assert dates.when("इस हफ्तै क्लास", TODAY) is None  # CLDR's other spelling, no marker


def test_dogri_negator_and_form():
    yes = "अऊं रोज चा पींदा आं"
    assert nli._core(f"{yes} नेईं", True)[1] and not nli._core(yes, True)[1]
    assert nli_model.form_of("अऊं फोन घर च नेईं लेआया ऐ") == "doi-deva"
    assert nli_model.form_of("फोन घर च ऐ") == "hi-deva"


# ---- Bodo -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "want"),
    [
        ("दिनै क्लास दं", span(TODAY)),
        ("गाबोन परीक्षा दं", span(TODAY + _D)),
        ("थांनाय सप्थाह जोहै", span(date(2026, 12, 7), date(2026, 12, 13))),
        ("बे सप्थाह क्रिकेट जादों", span(date(2026, 12, 14), TODAY)),
        ("थांनाय दान जोहै", span(date(2026, 11, 1), date(2026, 11, 30))),
        ("बे दान जादों", span(date(2026, 12, 1), TODAY)),
        ("3 सान सिगां जायो", span(TODAY - 4 * _D, TODAY - 2 * _D)),
        ("थांनाय सनिबार जायो", span(date(2026, 12, 12))),
        ("जानुवारी 2025 जायो", span(date(2025, 1, 1), date(2025, 1, 31))),
    ],
)
def test_a_bodo_date_is_read(line, want):
    assert dates.when(line, TODAY) == want


def test_bodo_yesterday_is_read_only_where_a_marker_is():
    """`मैया` is Hindi "mother" too, so the pack's yesterday acts on an engaged text only."""
    assert dates.when("मैया क्लास जादों", TODAY) == span(TODAY - _D)
    assert dates.when("मैया ने बुलाया", TODAY) is None
    assert nli_model.form_of("बेयो फोन घरआव") == "brx-deva"


# ---- Sanskrit ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "want"),
    [
        ("अद्य क्लास सन्ति", span(TODAY)),
        ("ह्यः नोट सन्ति", span(TODAY - _D)),
        ("गतदिनम् नोट सन्ति", span(TODAY - _D)),
        ("श्वः परीक्षा सन्ति", span(TODAY + _D)),
        ("परह्यः नोट सन्ति", span(TODAY - 2 * _D)),
        ("परश्वः परीक्षा सन्ति", span(TODAY + 2 * _D)),
        ("जनवरी 2025 सन्ति", span(date(2025, 1, 1), date(2025, 1, 31))),
    ],
)
def test_a_sanskrit_date_is_read(line, want):
    assert dates.when(line, TODAY) == want


@pytest.mark.parametrize(
    ("line", "day"),
    [("ह्यः नोट सन्ति", -1), ("श्वः परीक्षा सन्ति", 1), ("परह्यः नोट सन्ति", -2)],
)
def test_reldates_reads_the_sanskrit_day_words(line, day):
    assert [f.days for f in reldates.resolve(line + ".", TODAY)] == [(TODAY + day * _D,)]


def test_a_sanskrit_date_word_is_no_date_in_a_text_with_no_marker():
    assert dates.when("अद्य क्लास", TODAY) is None  # "अद्य" is a Hindi word too: no marker
    assert dates.when("श्वः परीक्षा", TODAY) is None


def test_sanskrit_weekdays_carry_the_visarga_the_cldr_thursday_lacks():
    """CLDR 49 writes Thursday "गुरुवासर:" with an ASCII colon: the pack's spelling list gives the
    day with its visarga and without, like the other six."""
    more = langpack.load("sa")["dates"]["weekdays_more"]
    assert [g.split()[0] for g in more][3] == "गुरुवासरः"
    assert all(g.split()[0].endswith("ः") for g in more)


def test_sanskrit_negators_and_form():
    yes = "सः नित्यं चायं पिबति"
    assert nli._core(yes.replace("चायं", "चायं न"), True)[1] and not nli._core(yes, True)[1]
    assert nli_model.form_of("सः गृहे अस्ति") == "sa-deva"


@pytest.mark.xfail(
    strict=True, reason="Nepali `अस्ति` (the day before yesterday) is read in every Devanagari text"
)
def test_sanskrit_asti_is_no_date():
    """Sanskrit "is" is Nepali "the day before yesterday", and Nepali is not gated, so a Sanskrit
    sentence with `अस्ति` is read as a date: the day before yesterday. Gating Nepali's date words
    would fix it; this test then passes and the mark goes."""
    assert dates.when("शिक्षणकेन्द्रे गणितस्य शुल्कं किम् अस्ति", TODAY) is None
