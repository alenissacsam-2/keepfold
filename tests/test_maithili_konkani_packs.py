"""Maithili (`mai`) and Konkani (`kok`, Devanagari only), the gated Devanagari packs beside
Bhojpuri (the gate: `test_deva_gate.py`; Hindi, Marathi and Nepali reading as before:
`test_bhojpuri_pack.py`). Here: the packs follow the format, their words act on a text that holds a
marker and on no other, the dates they read, and Maithili `काल्हि`, which is both yesterday and
tomorrow (the verb says which)."""

import shutil
import unicodedata
from datetime import date, timedelta
from pathlib import Path

import pytest
from conftest import note

from keepfold import dates, kokstem, langpack, nli_model, reldates, semantic
from keepfold.catalog import Catalog
from keepfold.chat import watch_answers
from keepfold.index import Index
from keepfold.night import nli
from keepfold.semantic import query_words
from keepfold.vault import Vault

TODAY = date(2026, 12, 18)  # a Friday
_D = timedelta(days=1)


def span(d: date, e: date | None = None) -> tuple[date, date]:
    return d, e or d


@pytest.mark.parametrize("code", ["mai", "kok"])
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


@pytest.mark.parametrize("code", ["mai", "kok"])
def test_the_words_the_pack_leaves_out_are_not_in_it(code):
    """Hindi, Marathi or Nepali words, or ambiguous ones: "आइ" (an English I typed in Devanagari),
    "कोना" (Hindi "corner"), "नाका" (Hindi "checkpoint"), "छल" (Hindi "deceit") and "आनी" (Hindi
    "to come": Konkani "and") are stopwords at most, never markers; "परसू" and "परवां" are the day
    after tomorrow and the day before yesterday both, which no rule here can tell apart."""
    pack = langpack.load(code)
    assert not set(pack["markers"]) & set("आइ कोना नाका छल आनी ना नहि".split())
    dated = {w for ws in pack["dates"].values() for w in ws}
    assert not dated & {"परसू", "परवां"}


# ---- Maithili ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "words"),
    [
        ("हमर भौतिकी नोट कतय अछि", ["भौतिकी", "नोट"]),
        ("मखानक खीर कोना बनैत अछि", ["मखानक", "खीर", "बनैत"]),
        ("कोचिंग मे गणितक फीस कतेक अछि", ["कोचिंग", "गणितक", "फीस"]),
        ("मेसक बकाया कहिया धरि जमा करबाक अछि", ["मेसक", "बकाया", "धरि", "जमा", "करबाक"]),
        ("पछिला साल मार्च मे मोबाइल रिचार्जक बारे मे की लिखलहुँ", None),  # a frame, then topics
    ],
)
def test_maithili_stopwords_and_frames_leave_the_topic_words(line, words):
    got = query_words._words(line)
    if words is None:
        assert "की" not in got and "लिखलहुँ" not in got and "रिचार्जक" in got
    else:
        assert got == words


def test_a_maithili_stopword_that_is_no_marker_leaves_only_a_text_with_a_marker():
    assert query_words._words("किताब आ भेल") == ["किताब", "आ", "भेल"]
    assert query_words._words("किताब आ भेल अछि") == ["किताब"]


@pytest.mark.parametrize(
    ("line", "want"),
    [
        ("आइ क्लास अछि", span(TODAY)),
        ("बीतल काल्हि हम गेलहुँ", span(TODAY - _D)),
        ("अगिला काल्हि अछि", span(TODAY + _D)),
        ("पछिला सप्ताह की लिखलहुँ", span(date(2026, 12, 7), date(2026, 12, 13))),
        ("पछिला हफ्ता की भेल अछि", span(date(2026, 12, 7), date(2026, 12, 13))),
        ("एहि सप्ताह क्रिकेट अछि", span(date(2026, 12, 14), TODAY)),
        ("पछिला महीना की भेल अछि", span(date(2026, 11, 1), date(2026, 11, 30))),
        ("एहि महीना की भेल अछि", span(date(2026, 12, 1), TODAY)),
        ("3 दिन पहिने छलहुँ", span(TODAY - 4 * _D, TODAY - 2 * _D)),
        ("बीतल शनि अछि", span(date(2026, 12, 12))),
        ("पछिला सोम की भेल अछि", span(date(2026, 12, 14))),
    ],
)
def test_a_maithili_date_is_read(line, want):
    assert dates.when(line, TODAY) == want


def test_a_maithili_date_word_is_no_date_in_a_text_with_no_marker():
    assert dates.when("आइ क्लास", TODAY) is None
    assert dates.when("बीतल शनि", TODAY) is None  # Bhojpuri's `बीतल` is not Maithili's marker


@pytest.mark.parametrize("line", ["काल्हि परीक्षा हेतैक", "काल्हि हम जायब", "काल्हि फिल्म देखब"])
def test_kalhi_with_a_future_verb_is_tomorrow(line):
    assert dates.when(line, TODAY) == span(TODAY + _D)
    assert [f.days for f in reldates.resolve(line, TODAY)] == [(TODAY + _D,)]


@pytest.mark.parametrize("line", ["काल्हि परीक्षा छल", "काल्हि हम गेलहुँ", "काल्हि मैच भेल"])
def test_kalhi_with_a_past_verb_is_yesterday(line):
    assert dates.when(line, TODAY) == span(TODAY - _D)
    assert [f.days for f in reldates.resolve(line, TODAY)] == [(TODAY - _D,)]


@pytest.mark.parametrize("line", ["काल्हि परीक्षा", "काल्हि परीक्षा हेतैक आ पर्चा छल"])
def test_kalhi_with_no_verb_or_both_is_a_window_from_yesterday_to_tomorrow(line):
    assert dates.when(line, TODAY) == span(TODAY - _D, TODAY + _D)
    assert [f.days for f in reldates.resolve(line, TODAY)] == [(TODAY - _D, TODAY + _D)]


def test_maithili_negators_watch_and_form():
    yes = "हम रोज चाह पिबैत छलहुँ"
    assert nli._core(f"{yes} नै", True)[1] and not nli._core(yes, True)[1]
    got = watch_answers.asks_watch("बीतल सप्ताह हमर कोन फिल्म देखलहुँ", TODAY)
    assert got is not None and got["count"] is False
    assert nli_model.form_of("हमर फोन घर मे अछि") == "mai-deva"
    assert nli_model.form_of("फोन घर मे") != "mai-deva"


# ---- Konkani ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "words"),
    [
        ("म्हजें भौतिकी नोट खंय आसा", ["भौतिकी", "नोट"]),
        ("सोलकढी करपाक कितें जाय", ["सोलकढी", "करपाक"]),
        ("मेसाची बाकी केन्ना मेरेन भरपाची आसा", ["मेसाची", "बाकी", "मेरेन", "भरपाची"]),
        ("कितें बरयलें भौतिकी नोट", ["भौतिकी", "नोट"]),
    ],
)
def test_konkani_stopwords_and_frames_leave_the_topic_words(line, words):
    assert query_words._words(line) == words


def test_konkani_and_stays_in_a_text_with_no_marker():
    """ "आनी" is Hindi "to come" too ("चिट्ठी आनी है"): a Konkani stopword, read as one only where a
    marker says the text is Konkani."""
    assert "आनी" in query_words._words("चिट्ठी आनी है")
    assert query_words._words("सोलकढी आनी भात आसा") == ["सोलकढी", "भात"]


@pytest.mark.parametrize(
    ("line", "want"),
    [
        ("आयज क्लास आसा", span(TODAY)),
        ("काल हांव आसलों", span(TODAY - _D)),
        ("फाल्यां परीक्षा आसा", span(TODAY + _D)),
        ("फाटलो हप्तो कितें बरयलें", span(date(2026, 12, 7), date(2026, 12, 13))),
        ("हो हप्तो क्रिकेट आसा", span(date(2026, 12, 14), TODAY)),
        ("फाटलो म्हयनो कितें बरयलें", span(date(2026, 11, 1), date(2026, 11, 30))),
        ("हो म्हयनो कितें बरयलें", span(date(2026, 12, 1), TODAY)),
        ("3 दिसां फाटीं आसलें", span(TODAY - 4 * _D, TODAY - 2 * _D)),
        ("फाटलो शेनवार आसा", span(date(2026, 12, 12))),
        ("फाटलो सोमार आसलो", span(date(2026, 12, 14))),
        ("जानेवारी 2025 आसा", span(date(2025, 1, 1), date(2025, 1, 31))),
    ],
)
def test_a_konkani_date_is_read(line, want):
    assert dates.when(line, TODAY) == want


def test_konkani_kal_is_yesterday_only_in_a_konkani_text():
    """`काल` is Hindi "era" too, so the pack's yesterday acts only where a marker is."""
    assert dates.when("काल हांव आसलों", TODAY) == span(TODAY - _D)
    assert dates.when("इतिहास का काल विभाजन समझना है", TODAY) is None


def test_konkani_negators_watch_and_form():
    yes = "हांव दर दीस चा पितां"
    assert nli._core(f"{yes} ना", True)[1] and not nli._core(yes, True)[1]
    assert watch_answers.asks_watch("फाटलो हप्तो हांवें कितें पळयलें", TODAY) is not None
    assert nli_model.form_of("म्हजो फोन घरांत ना") == "kok-deva"


# ---- Konkani case endings (kokstem) -----------------------------------------------------------


@pytest.mark.parametrize(
    ("word", "stem"),
    [("लग्नाक", "लग्न"), ("गांवांत", "गांव"), ("शिवपाचें", "शिवप")],
)
def test_a_konkani_word_is_cut_to_its_stem(word, stem):
    assert kokstem.stem(word) == stem


def test_a_word_whose_stem_would_be_under_four_letters_stays_whole():
    for word in ("घरांत", "अंत", "मेसाची"):
        assert kokstem.stem(word) == word


def test_a_konkani_query_looks_for_the_stem_of_each_word_too():
    got = query_words._terms("लग्नाक घालपाक कितें शिवपाचें आसा")
    assert got == ['("लग्नाक"* OR "लग्न"*)', '("घालपाक"* OR "घालप"*)', '("शिवपाचें"* OR "शिवप"*)']


def test_a_query_with_no_konkani_marker_keeps_its_words_whole():
    assert query_words._terms("लग्नाक घालपाक") == ['"लग्नाक"*', '"घालपाक"*']


def test_a_konkani_page_is_found_by_the_inflected_word_only_in_a_konkani_query(tmp_path, home):
    """The bench's held-out h-kok-03: the page says `लग्न`, the question `लग्नाक`."""
    root = tmp_path / "vault"
    shutil.copytree(Path(__file__).parent / "fixtures" / "vault_mini", root)
    note(root, "notes/lagn.md", 'title: "मामाचें लग्न"\n', "# मामाचें लग्न\n\nलग्न दिसेंबरांत आसा.")
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    assert [h["id"] for h in semantic.recall(idx, "लग्नाक कितें आसा", None, hops=0)] == ["lagn"]
    assert semantic.recall(idx, "लग्नाक तारीख", None, hops=0) == []  # no marker: no stem
