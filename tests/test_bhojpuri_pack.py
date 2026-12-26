"""Bhojpuri (`bho`), the Devanagari pack beside Hindi, Marathi and Nepali. Its words act only on a
text that holds one of its markers (`langpack.engaged`; the gate itself is tested in
`test_deva_gate.py`), so the first job here is to hold that they change nothing for the other
three: `fixtures/deva_base.json` holds what every reader made of 80 Hindi, 18 Marathi and 18
Nepali lines, and of the sample lines of every other pack, on 2daa51d5 (before the gate; the lines
that are Hindi, Marathi and Nepali are also read the same on 6ed4088c, before the pack). The rest is
the pack through its readers: query words, dates, the word `काल्ह` that means both yesterday and
tomorrow, negators, the form."""

import json
import unicodedata
from datetime import date, timedelta
from pathlib import Path

import pytest

from keepfold import cascade, dates, implicit, langpack, nli_model, reldates
from keepfold.chat import watch_answers
from keepfold.night import nli
from keepfold.semantic import query_words

TODAY = date(2026, 12, 18)  # a Friday
_D = timedelta(days=1)
# The 34 Hindi `nli._core` readings were regenerated on 8f1eb7ec (P1-070 made Hindi है/हैं a
# clash-rule slot word, so it leaves the content bag); every other reader is unchanged.
GOLDEN = Path(__file__).parent / "fixtures" / "deva_base.json"


def canon(x):
    """`x` as JSON: sets sorted, days as ISO strings."""
    if isinstance(x, set | frozenset):
        return sorted((canon(i) for i in x), key=lambda i: json.dumps(i, ensure_ascii=False))
    if isinstance(x, tuple | list):
        return [canon(i) for i in x]
    if isinstance(x, dict):
        return {str(k): canon(v) for k, v in x.items()}
    return x.isoformat() if isinstance(x, date) else x


def readings(line: str) -> list:
    """What every reader makes of `line`."""
    implicit.subject.cache_clear()
    return canon(
        (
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
    )


def golden() -> dict:
    return json.loads(GOLDEN.read_text("utf-8"))


# ---- Hindi, Marathi, Nepali and the other packs read as before ----------------------------------


def test_the_lines_are_enough():
    g = golden()["lines"]
    assert len(g["hi"]) >= 60 and len(g["mr"]) >= 15 and len(g["ne"]) >= 15
    assert len(g["packs"]) >= 100


@pytest.mark.parametrize("group", ["hi", "mr", "ne", "packs"])
def test_a_line_reads_as_it_did_before_the_gate(group):
    g = golden()
    bad = [line for line in g["lines"][group] if readings(line) != g["readings"][line]]
    assert not bad


def test_no_bhojpuri_marker_negator_or_watch_word_is_one_of_the_hindi_function_words():
    """The Hindi words the readers hold in code (`query_words.QUESTION_WORDS`), none of which may
    be a Bhojpuri marker, negator or watch word. The stopwords may: they act on a Bhojpuri text
    only."""
    pack = langpack.load("bho")
    mine = {w for field in ("markers", "negators", "watch") for w in pack[field] if " " not in w}
    old = {w.casefold() for w in query_words.QUESTION_WORDS}
    assert not {query_words.normalize_for_search(w) for w in mine} & old


def test_the_words_left_out_for_a_collision_are_not_in_the_pack():
    pack = langpack.load("bho")
    every = {w for field in ("markers", "negators", "watch") for w in pack[field]} | set(
        pack["stopwords"]["script"]
    )
    # Hindi "enclosure" and "bitter gourd" and "web", an acre, Hindi "to be seen", the Hindi
    # negators ("ना", "मत") and Hindi "the day after tomorrow": still left out, since a Bhojpuri
    # text holds them as often as a Hindi one does. `बा` ("is") is left out for a measured cost:
    # as a stopword it moved Bhojpuri question q-bho-04 from rank 1 to 2 (the Maithili note on
    # the same coaching fee won on three shared topic words), nDCG@10 of the 15 .809 to .783
    left_out = "बाड़े करेला जाला एकर देखनी ना मत मति परसों बा".split()
    assert not every & set(left_out)


def test_the_words_the_gate_let_in_are_stopwords():
    """Left out while every Devanagari text read them (Nepali "father", Hindi "distribute" typed
    without its chandrabindu, Hindi "speech", "for the sake of", "why", Hindi "we", "of", "where",
    Nepali "perhaps"): they drop on a Bhojpuri text, and on no other."""
    stop = set(langpack.load("bho")["stopwords"]["script"])
    assert set("बाटे बानी खातिर काहे हम का कहाँ होला".split()) <= stop
    assert "बुध" in langpack.load("bho")["dates"]["weekdays_more"][2].split()


# ---- what the gate took back from Nepali -------------------------------------------------------


def test_a_weekday_spelling_both_bhojpuri_and_nepali_use_is_read_in_bhojpuri_only():
    """CLDR gives Bhojpuri `मंगलबार` (Nepali's own is `मङ्गलबार`, typed either way). Before the
    gate the pack's weekday names acted on every Devanagari text, so Nepali "गत मंगलबार" was a
    date; now only a text with a Bhojpuri marker reads it."""
    assert dates.when("गत मंगलबार के परीक्षा", TODAY) is None
    assert dates.when("गत मङ्गलबार के परीक्षा", TODAY) == (date(2026, 12, 15),) * 2
    assert dates.when("बीतल मंगलबार के परीक्षा", TODAY) == (date(2026, 12, 15),) * 2


# ---- the pack through the readers -------------------------------------------------------------


def test_the_pack_follows_the_format():
    pack = langpack.load("bho")
    assert pack["@meta"]["scripts"] == ["Deva"] and pack["@meta"]["reviewed"] == []
    assert pack["@meta"]["status"] == "machine draft" and pack["@meta"]["sources"]["cldr"]
    assert len(pack["dates"]["weekdays"]) == 7 and len(pack["dates"]["months"]) == 12
    assert len(pack["dates"]["weekdays_more"]) == 7
    for key, ws in pack["dates"].items():
        assert len(ws) == len({w.casefold() for w in ws}), key
        assert all(unicodedata.is_normalized("NFC", w) and w == w.strip() for w in ws), key
    for key in ("n_days_ago", "n_weeks_ago", "n_months_ago"):
        assert all(w.startswith("{n} ") for w in pack["dates"][key]), key


def test_the_dates_keys_reldates_reads_are_hashed_for_the_pack():
    got = langpack.index_fields()["bho"]["dates"]
    assert {"yesterday", "tomorrow", "either", "ahead", "back", "weekdays_more"} <= set(got)
    assert "today" not in got  # `dates.when` only


@pytest.mark.parametrize(
    ("line", "words"),
    [
        ("काल्ह के परीक्षा कइसे होई", ["काल्ह", "परीक्षा", "होई"]),
        ("हमार किताब कहवाँ बा", ["किताब", "बा"]),
        ("रउवा के कवन किताब चाही", ["किताब", "चाही"]),
        ("तोहार फीस केतना बा", ["फीस", "बा"]),
        ("मेस के बकाया केतना कहल गइल", ["मेस", "बकाया", "कहल"]),
    ],
)
def test_stopwords_leave_the_topic_words(line, words):
    assert query_words._words(line) == words


def test_a_frame_leaves_the_question():
    assert query_words._words("केतना बेर सत्तू खाईं") == ["सत्तू", "खाईं"]
    assert query_words._words("हमार का होला सत्तू के शरबत में") == ["सत्तू", "शरबत"]


@pytest.mark.parametrize("word", ["रहल", "गइल", "हमार", "कइसे", "केतना", "नइखे", "रउवा"])
def test_a_marker_names_bhojpuri_and_two_hold(word):
    line = f"{word} पढ़ाई"
    assert nli_model.form_of(line) == "bho-deva"
    assert nli_model.form_of("पढ़ाई") != "bho-deva"


def test_a_negator_says_no():
    yes = "हम रोज चाय पीएनी"
    no = f"{yes} नइखे"
    assert nli._core(no, True)[1] and not nli._core(yes, True)[1]
    assert nli.clash(yes, no) == "rule:polarity"


def test_the_stopwords_are_no_name_and_no_subject():
    word, mark = "कइसन", "हमार"  # a stopword, and a marker that is one too (it engages the pack)
    assert word not in cascade._words(f"{word} शब्द {mark}")
    assert not any(word in n for n in cascade.names(f"{word} {word} {mark}"))
    assert implicit.subject(f"{word} सत्तू शरबत {mark}") == implicit.subject("सत्तू शरबत")


def test_a_watch_form_names_the_own_watching():
    got = watch_answers.asks_watch("बीतल हफ्ता हमरा कवन फिल्म देखलीं", TODAY)
    assert got is not None and got["count"] is False
    assert watch_answers.asks_watch("बीतल हफ्ता हमरा कवन फिल्म देखलीं cricketzzz", TODAY) is None


# ---- dates ------------------------------------------------------------------------------------


def span(d: date, e: date | None = None) -> tuple[date, date]:
    return d, e or d


@pytest.mark.parametrize(
    ("line", "want"),
    [
        ("आजु के परीक्षा", span(TODAY)),
        ("बीतल काल्ह के परीक्षा", span(TODAY - _D)),
        ("अगिला काल्ह के परीक्षा", span(TODAY + _D)),
        ("3 दिन पहिले का भइल", span(TODAY - 4 * _D, TODAY - 2 * _D)),
        ("पिछिला हफ्ता का भइल", span(date(2026, 12, 7), date(2026, 12, 13))),
        ("बीतल हफ्ता का भइल", span(date(2026, 12, 7), date(2026, 12, 13))),
        ("एह हफ्ता क्रिकेट बा", span(date(2026, 12, 14), TODAY)),
        ("बीतल महीना के खर्चा", span(date(2026, 11, 1), date(2026, 11, 30))),
        ("एह महीना के खर्चा", span(date(2026, 12, 1), TODAY)),
        ("बीतल सनिचर के मैच", span(date(2026, 12, 12))),
        ("बीतल सोमार के क्लास", span(date(2026, 12, 14))),
        ("15 अगस्त को परीक्षा बा", span(date(2026, 8, 15))),
        ("अक्टूबर 2025 में टिकट", span(date(2025, 10, 1), date(2025, 10, 31))),
    ],
)
def test_a_bhojpuri_date_is_read(line, want):
    assert dates.when(line, TODAY) == want


def test_a_bare_weekday_is_no_date():
    assert dates.when("सोमार के क्लास", TODAY) is None
    assert dates.when("एतवार", TODAY) is None


@pytest.mark.parametrize("day", ["सोमार", "मंगर", "सुक्कर", "सनिचर", "एतवार", "बियफे"])
def test_a_spoken_weekday_after_a_last_word_is_read(day):
    assert dates.when(f"बीतल {day}", TODAY) is not None
    assert dates.when(f"पिछिला {day}", TODAY) is not None


def test_reldates_reads_next_and_last_weekday():
    got = reldates.resolve("हमार अगिला सोमार के परीक्षा रहे", TODAY)
    assert [f.days for f in got] == [(date(2026, 12, 21),)]
    got = reldates.resolve("बीतल सोमार के परीक्षा रहे", TODAY)
    assert [f.days for f in got] == [(date(2026, 12, 7), date(2026, 12, 14))]


# `काल्ह` is yesterday and tomorrow: the verb says which, else both


@pytest.mark.parametrize("line", ["काल्ह के परीक्षा कइसे होई", "काल्ह हम घरे जाईं", "काल्ह फिल्म देखब"])
def test_kalh_with_a_future_verb_is_tomorrow(line):
    assert dates.when(line, TODAY) == span(TODAY + _D)
    assert [f.days for f in reldates.resolve(line, TODAY)] == [(TODAY + _D,)]


@pytest.mark.parametrize(
    "line", ["काल्ह के परीक्षा रहल", "काल्ह हम घरे गइनी", "काल्ह मैच भइल", "काल्ह फॉर्म भरलीं कइलीं"]
)
def test_kalh_with_a_past_verb_is_yesterday(line):
    assert dates.when(line, TODAY) == span(TODAY - _D)
    assert [f.days for f in reldates.resolve(line, TODAY)] == [(TODAY - _D,)]


@pytest.mark.parametrize("line", ["काल्ह के परीक्षा", "काल्ह परीक्षा होई आ पर्चा रहल", "सत्तू के शरबत काल्ह"])
def test_kalh_with_no_verb_or_both_is_a_window_from_yesterday_to_tomorrow(line):
    assert dates.when(line, TODAY) == span(TODAY - _D, TODAY + _D)
    assert [f.days for f in reldates.resolve(line, TODAY)] == [(TODAY - _D, TODAY + _D)]


def test_kalh_after_a_word_that_fixes_its_side_is_that_day():
    assert dates.when("बीतल काल्ह", TODAY) == span(TODAY - _D)
    assert dates.when("अगिला काल्ह रहल", TODAY) == span(TODAY + _D)  # the phrase wins over the verb


def test_hindi_kal_is_still_read_by_hindi_rules():
    assert dates.when("कल क्या पढ़ा", TODAY) == span(TODAY - _D)
    assert dates.when("कल क्या होगा", TODAY) == span(TODAY + _D)
