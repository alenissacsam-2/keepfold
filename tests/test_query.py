"""keepfold.query.parse: one reading of a search question for every path, and the
Hindi and Malayalam date words it reads through keepfold.dates."""

import re
from datetime import date

import pytest

from keepfold import dates, query

TODAY = date(2026, 11, 29)  # a Sunday


def p(text, today=TODAY):
    return query.parse(text, today)


@pytest.mark.parametrize(
    "text, topic",
    [
        ("what did I watch about transformers", "watch about transformers"),
        ("show me the pasta recipe", "the pasta recipe"),
        ("can you find my notes on heaps?", "my notes on heaps"),
        ("tell me about binary search", "binary search"),
        ("do you remember the car motor page", "the car motor page"),
        ("heaps last week", "heaps"),
        ("pichle hafte ke notes", "notes"),
        ("earliest note about heaps", "note about heaps"),
    ],
)
def test_wrappers_dates_and_sort_words_leave_the_topic(text, topic):
    assert p(text).topic == topic


@pytest.mark.parametrize("text", ["what did I", "yesterday", "show me", "latest", "?", "आज"])
def test_the_topic_is_never_empty(text):
    q = p(text)
    assert q.topic == text.strip() and q.bare


def test_a_sort_word_inside_the_date_phrase_is_not_a_sort():
    assert p("notes from last week").sort is None  # "last" is the date's
    assert p("the latest note from last week").sort == "new"
    assert p("the first video I watched last month").sort == "old"
    assert p("what did I read last").sort == "new"


@pytest.mark.parametrize(
    "text, lo, hi",
    [
        # Hindi, romanised and in Devanagari
        ("aaj kya padha", "2026-11-29", "2026-11-29"),
        ("आज क्या पढ़ा", "2026-11-29", "2026-11-29"),
        ("kal kya dekha", "2026-11-28", "2026-11-28"),  # past by default
        ("कल क्या देखा", "2026-11-28", "2026-11-28"),
        ("parson", "2026-11-27", "2026-11-29"),  # no tense: both sides, cut at today
        ("parson pariksha thi", "2026-11-27", "2026-11-27"),
        ("परसों क्या पढ़ा", "2026-11-27", "2026-11-27"),
        ("pichle hafte ke notes", "2026-11-16", "2026-11-22"),  # Monday to Sunday
        ("पिछले हफ्ते के नोट्स", "2026-11-16", "2026-11-22"),
        ("पिछले हफ़्ते", "2026-11-16", "2026-11-22"),  # with a nukta
        ("pichle mahine", "2026-10-01", "2026-10-31"),
        ("पिछले महीने", "2026-10-01", "2026-10-31"),
        ("is hafte", "2026-11-23", "2026-11-29"),
        ("इस हफ्ते", "2026-11-23", "2026-11-29"),
        ("3 din pehle", "2026-11-25", "2026-11-27"),  # as "3 days ago": a day each side
        ("do din pehle", "2026-11-26", "2026-11-28"),
        ("मई में", "2026-05-01", "2026-05-31"),
        ("may mein kya padha", "2026-05-01", "2026-05-31"),
        # Malayalam, romanised and in its script
        ("innu", "2026-11-29", "2026-11-29"),
        ("ഇന്ന്", "2026-11-29", "2026-11-29"),
        ("innale entha kandath", "2026-11-28", "2026-11-28"),
        ("ഇന്നലെ എന്താണ് കണ്ടത്", "2026-11-28", "2026-11-28"),
        ("mininjaannu", "2026-11-27", "2026-11-27"),
        ("മിനിഞ്ഞാന്ന്", "2026-11-27", "2026-11-27"),
        ("kazhinja aazhcha", "2026-11-16", "2026-11-22"),
        ("കഴിഞ്ഞ ആഴ്ച", "2026-11-16", "2026-11-22"),
        ("കഴിഞ്ഞ ആഴ്ചയിൽ", "2026-11-16", "2026-11-22"),
        ("kazhinja maasam", "2026-10-01", "2026-10-31"),
        ("കഴിഞ്ഞ മാസം", "2026-10-01", "2026-10-31"),
        ("ee aazhcha", "2026-11-23", "2026-11-29"),
        ("ഈ ആഴ്ച", "2026-11-23", "2026-11-29"),
        ("2 divasam munpu", "2026-11-26", "2026-11-28"),
        ("രണ്ട് ദിവസം മുമ്പ്", "2026-11-26", "2026-11-28"),
        ("നവംബറിൽ", "2026-11-01", "2026-11-29"),
        ("ഡിസംബർ", "2025-12-01", "2025-12-31"),  # past-biased
        # English additions
        ("in May", "2026-05-01", "2026-05-31"),
        ("between 3 and 10 Nov", "2026-11-03", "2026-11-10"),
        ("between 25 Oct and 2 Nov", "2026-10-25", "2026-11-02"),
        ("from May to July", "2026-05-01", "2026-07-31"),
        ("since May", "2026-05-01", "2026-11-29"),
        ("after 20 Nov", "2026-11-21", "2026-11-29"),
        ("before 3 Nov", "1900-01-01", "2026-11-02"),
        ("last weekend", "2026-11-21", "2026-11-22"),  # a Sunday: the finished one before
        ("during March 2025", "2025-03-01", "2025-03-31"),
        ("the 3rd of may", "2026-05-03", "2026-05-03"),
    ],
)
def test_date_words(text, lo, hi):
    q = p(text)
    assert (q.lo, q.hi) == (lo, hi)


def test_a_bare_month_asked_before_it_comes_is_last_years():
    assert (p("in May", date(2026, 2, 10)).lo, p("कब मई में", date(2026, 2, 10)).lo) == (
        "2025-05-01",
        "2025-05-01",
    )


@pytest.mark.parametrize(
    "text",
    [
        "what may break",
        "you may 2x the speed",
        "may I ask",
        "notes on market research",
        "the march of progress",
        "mail it: മെയിൽ",
        "kalam",
    ],
)
def test_no_date(text):
    assert p(text).lo is None


def test_script_words_need_whole_words():
    # a vowel sign is a mark: \b would split "पिछले"; the lookarounds keep words whole
    assert re.search(r"\bछले", "पिछले")  # the trap: a boundary after the vowel sign
    assert p("कलम").lo is None and p("आजकल").lo is None  # pen, nowadays
    assert p("ഇന്നലത്തെ").lo == "2026-11-28"  # yesterday's
    assert dates._when("अगस्त", TODAY)[:2] == (date(2026, 8, 1), date(2026, 8, 31))


def test_kal_is_tomorrow_only_with_a_future_cue():
    assert p("kal ka exam kab hoga").lo == "2026-11-30"
    assert p("kal exam hai, due kya hai").future
    assert p("कल क्या होगा").lo == "2026-11-30"
    assert p("kal college mein kya hua").lo == "2026-11-28"


def test_a_future_range_is_kept_but_never_searched():
    q = p("what is due tomorrow")
    assert (q.lo, q.hi, q.future, q.between) == ("2026-11-30", "2026-11-30", True, None)
    assert q.explain() == ""


def test_a_range_past_today_stops_at_today():
    q = p("this month")
    assert (q.lo, q.hi) == ("2026-11-01", "2026-11-29") and not q.future
    assert p("since 1 Nov").hi == "2026-11-29"


@pytest.mark.parametrize(
    "text, sites",
    [
        ("what did I watch on YouTube", ("YouTube",)),
        ("youtube videos about attention", ("YouTube",)),  # a video word
        ("kal youtube par kya dekha", ("YouTube",)),
        ("कल यूट्यूब पर क्या देखा", ("YouTube",)),
        ("ഇന്നലെ യൂട്യൂബിൽ എന്താണ് കണ്ടത്", ("YouTube",)),
        ("notes about the YouTube API", ()),
        ("the hotstar outage postmortem", ()),
        ("latest show on JioHotstar", ("JioHotstar",)),
    ],
)
def test_a_named_site_filters_only_when_scoped_or_watched(text, sites):
    assert p(text).sites == sites


@pytest.mark.parametrize(
    "text, intent",
    [
        ("how many videos did I watch", "count"),
        ("number of notes in May", "count"),
        ("kitne video dekhe", "count"),
        ("कितने वीडियो देखे", "count"),
        ("ethra video kandu", "count"),
        ("എത്ര വീഡിയോ കണ്ടു", "count"),
        ("list the notes from May", "list"),
        ("what did I watch", "list"),
        ("kya dekha", "list"),
        ("क्या देखा", "list"),
        ("entha kandath", "list"),
        ("എന്താണ് കണ്ടത്", "list"),
        ("binary search notes", "search"),
    ],
)
def test_intent(text, intent):
    assert p(text).intent == intent


@pytest.mark.parametrize(
    "text, sort",
    [
        ("earliest note on heaps", "old"),
        ("sabse pehle kya dekha", "old"),
        ("सबसे पहले क्या देखा", "old"),
        ("pehli baar", "old"),
        ("aadyam kandath", "old"),
        ("ആദ്യം കണ്ടത്", "old"),
        ("aakhri video", "new"),
        ("आखिरी वीडियो", "new"),
        ("avasanam kandath", "new"),
        ("അവസാനം കണ്ടത്", "new"),
        ("heaps", None),
    ],
)
def test_sort_words(text, sort):
    assert p(text).sort == sort


def test_explain_says_what_was_searched():
    assert (
        p("what did I watch on YouTube last week, newest first?").explain()
        == "Searched: YouTube, 16-22 Nov 2026, newest first"
    )
    assert p("earliest note in May").explain() == "Searched: May 2026, oldest first"
    assert p("yesterday").explain() == "Searched: 28 Nov 2026"
    assert p("between 25 Oct and 2 Nov").explain() == "Searched: 25 Oct - 2 Nov 2026"
    assert p("before 3 Nov").explain() == "Searched: up to 2 Nov 2026"
    assert p("binary search").explain() == ""


def test_order_and_keeps():
    q = p("earliest note last week")
    rows = [{"day": "2026-11-20"}, {"day": ""}, {"day": "2026-11-17"}]
    assert q.order(rows) == [rows[2], rows[0], rows[1]]  # undated last
    assert q.keeps("2026-11-16") and not q.keeps("2026-11-23") and not q.keeps("")
    assert p("heaps").keeps("")  # no range: an undated page passes
