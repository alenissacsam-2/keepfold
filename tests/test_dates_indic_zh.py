"""Date phrases in Hindi, Malayalam and Chinese: each language's relative words, month
names and numerals read to the same days the English words give, and English is unchanged."""

import random
from datetime import date, timedelta

import pytest

from keepfold import dates, langpack, query

TODAY = date(2026, 12, 5)  # a Saturday
D = timedelta(days=1)
LAST_WEEK = (date(2026, 11, 23), date(2026, 11, 29))
MONDAY = date(2026, 11, 30)


def day(*a):
    return (date(*a),) * 2


CASES = [
    # Chinese
    ("昨天我做了什么", day(2026, 12, 4)),
    ("前天", day(2026, 12, 3)),
    ("大前天", day(2026, 12, 2)),
    ("今天", (TODAY, TODAY)),
    ("昨晚", day(2026, 12, 4)),
    ("明天要交什么", day(2026, 12, 6)),
    ("后天", day(2026, 12, 7)),
    ("上周", LAST_WEEK),
    ("上个星期", LAST_WEEK),
    ("上礼拜", LAST_WEEK),
    ("这周", (date(2026, 11, 30), TODAY)),
    ("上个月", (date(2026, 11, 1), date(2026, 11, 30))),
    ("这个月", (date(2026, 12, 1), TODAY)),
    ("三月", (date(2026, 3, 1), date(2026, 3, 31))),
    ("3月", (date(2026, 3, 1), date(2026, 3, 31))),
    ("十二月", (date(2026, 12, 1), date(2026, 12, 31))),
    ("2026年3月5日", day(2026, 3, 5)),
    ("2026年三月五号", day(2026, 3, 5)),
    ("二〇二六年三月五日", day(2026, 3, 5)),
    ("3月5日", day(2026, 3, 5)),
    ("12月25日", day(2025, 12, 25)),
    ("2026年3月", (date(2026, 3, 1), date(2026, 3, 31))),
    ("周一", day(2026, 11, 30)),
    ("星期一", day(2026, 11, 30)),
    ("礼拜日", day(2026, 11, 29)),
    ("上周一", day(2026, 11, 23)),
    ("这周一", day(2026, 11, 30)),
    ("下周一", day(2026, 12, 7)),
    ("三天前", (date(2026, 12, 1), date(2026, 12, 3))),
    ("两周前", (date(2026, 11, 18), date(2026, 11, 24))),
    ("三个月前", (date(2026, 8, 30), date(2026, 9, 13))),
    ("最近三天", (date(2026, 12, 3), TODAY)),
    ("过去十天", (date(2026, 11, 26), TODAY)),
    ("最近一周", (date(2026, 11, 29), TODAY)),
    ("上周末", (date(2026, 11, 28), date(2026, 11, 29))),
    ("周末", (date(2026, 12, 5), TODAY)),
    ("2026年9月之前", (None, date(2026, 8, 31))),
    ("2026年9月以前", (None, date(2026, 8, 31))),
    ("三月之后", (date(2026, 4, 1), TODAY)),
    ("2026年3月以来", (date(2026, 3, 1), TODAY)),
    # Hindi, in script and romanised
    ("कल था", day(2026, 12, 4)),
    ("kal raat maine kya dekha", day(2026, 12, 4)),
    ("कल जमा करना होगा", day(2026, 12, 6)),
    ("परसों था", day(2026, 12, 3)),
    ("आज", (TODAY, TODAY)),
    ("पिछले हफ्ते", LAST_WEEK),
    ("pichle hafte", LAST_WEEK),
    ("तीन दिन पहले", (date(2026, 12, 1), date(2026, 12, 3))),
    ("2 haftay pehle", (date(2026, 11, 18), date(2026, 11, 24))),
    ("पिछले 3 दिन", (date(2026, 12, 3), TODAY)),
    ("पिछले दस दिन", (date(2026, 11, 26), TODAY)),
    ("सोमवार को क्या किया", day(2026, 11, 30)),
    ("पिछले सोमवार", day(2026, 11, 30)),
    ("shanivar", day(2026, 12, 5)),
    ("रविवार", day(2026, 11, 29)),
    ("5 अगस्त 2026 को क्या लिखा था", day(2026, 8, 5)),
    ("सितंबर 2026 से पहले", (None, date(2026, 8, 31))),
    ("September 2026 se pehle", (None, date(2026, 8, 31))),
    ("सितंबर के बाद", (date(2026, 10, 1), TODAY)),
    ("मार्च में", (date(2026, 3, 1), date(2026, 3, 31))),
    # month first, as the as-of questions write it; a year after the month stays the month
    ("मई 29 को", day(2026, 5, 29)),
    ("मार्च 10 को मेरे फोन का बिल", day(2026, 3, 10)),
    ("मई 2026", (date(2026, 5, 1), date(2026, 5, 31))),
    ("दिसंबर 25 को", day(2025, 12, 25)),
    # Malayalam, in script and romanised
    ("ഇന്നലെ", day(2026, 12, 4)),
    ("innale njan enthokke kandu", day(2026, 12, 4)),
    ("കഴിഞ്ഞ ആഴ്ച", LAST_WEEK),
    ("kazhinja aazhcha", LAST_WEEK),
    ("മൂന്ന് ദിവസം മുമ്പ്", (date(2026, 12, 1), date(2026, 12, 3))),
    ("രണ്ട് ആഴ്ച മുമ്പ്", (date(2026, 11, 18), date(2026, 11, 24))),
    ("കഴിഞ്ഞ 3 ദിവസം", (date(2026, 12, 3), TODAY)),
    ("ഒക്ടോബറിൽ", (date(2026, 10, 1), date(2026, 10, 31))),
    ("ജൂൺ 22 ആയപ്പോൾ", day(2026, 6, 22)),
    ("മാർച്ച് 24", day(2026, 3, 24)),
    ("ജൂൺ", (date(2026, 6, 1), date(2026, 6, 30))),
    ("2026 ഒക്ടോബറിന് മുമ്പ്", (None, date(2026, 9, 30))),
    ("ഒക്ടോബറിന് ശേഷം", (date(2026, 11, 1), TODAY)),
    ("5 ഓഗസ്റ്റ് 2026", day(2026, 8, 5)),
    ("3 August 2026-il njan enthu ezhuthi", day(2026, 8, 3)),
    ("ശനിയാഴ്ച", day(2026, 12, 5)),
    ("കഴിഞ്ഞ തിങ്കളാഴ്ച", day(2026, 11, 30)),
    # English, unchanged
    ("yesterday", day(2026, 12, 4)),
    ("last week", LAST_WEEK),
    ("3 days ago", None),
    ("before September 2026", (None, date(2026, 8, 31))),
    ("in May", None),
    ("on 12 November 2025", day(2025, 11, 12)),
    ("last Monday", day(2026, 11, 30)),
]


@pytest.mark.parametrize("text,want", CASES)
def test_reads(text, want):
    got = dates.when(text, TODAY, date(1900, 1, 1))
    if want is None:  # English phrases here only pin that something is read, as before
        assert got is not None
        return
    lo, hi = want
    assert got == ((lo or date(1900, 1, 1)), hi)


@pytest.mark.parametrize(
    "text",
    [
        "上海的天气",
        "每周一开会",
        "几月几号",
        "三个月",
        "我的最新想法",
        "2026年的计划",
        "明白了",
        "月亮",
        "अगस्त्य ऋषि",
        "सोमवार्",
        "ഇന്നലെകൾ",
        "the may be",
        "what may break",
    ],
)
def test_not_a_date(text):
    assert dates.when(text, TODAY) is None


ZH_DIGITS = "〇一二三四五六七八九"


def zh_num(n: int) -> str:
    if n < 10:
        return ZH_DIGITS[n]
    return ("" if n < 20 else ZH_DIGITS[n // 10]) + "十" + (ZH_DIGITS[n % 10] if n % 10 else "")


HI = "जनवरी फरवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर".split()
ML = ("ജനുവരി ഫെബ്രുവരി മാർച്ച് ഏപ്രിൽ മേയ് ജൂൺ ജൂലൈ ഓഗസ്റ്റ് സെപ്റ്റംബർ ഒക്ടോബർ നവംബർ ഡിസംബർ").split()


def test_a_day_round_trips_through_each_language():
    """A day written out in each language's words reads back as that day; the month alone as
    its whole month."""
    rnd = random.Random(13)
    for _ in range(400):
        d = date(2020, 1, 1) + rnd.randrange(2600) * D  # up to 2027: some past `TODAY`
        y, m, n = d.year, d.month, d.day
        month = date(y + (m == 12), m % 12 + 1, 1) - D
        for text in (
            f"{y}年{m}月{n}日",
            f"{y}年{zh_num(m)}月{zh_num(n)}号",
            f"{n} {HI[m - 1]} {y} को",
            f"{n} {ML[m - 1]} {y}",
        ):
            assert dates.when(text, TODAY) == (d, d), text
        for text in (
            f"{y}年{m}月",
            f"{y}年{zh_num(m)}月",
            f"{HI[m - 1]} {y}",
            f"{ML[m - 1]} {y}",
            f"{y} {ML[m - 1]}",
        ):
            assert dates.when(text, TODAY) == (d.replace(day=1), month), text


def test_a_count_round_trips_through_each_language():
    for n in range(1, 31):
        mid = TODAY - n * D
        want = (mid - D, min(mid + D, TODAY))
        assert dates.when(f"{zh_num(n)}天前", TODAY) == want
        assert dates.when(f"{n} din pehle", TODAY) == want
        assert dates.when(f"{n} ദിവസം മുമ്പ്", TODAY) == want
        assert dates.when(f"过去{zh_num(n)}天", TODAY)[1] == TODAY
        assert dates.when(f"पिछले {n} दिन", TODAY)[0] == TODAY - (n - 1) * D


def test_chinese_numerals():
    assert [
        dates._zn(s)
        for s in ("0", "三", "十", "十二", "二十三", "三十一", "两", "二〇二六", "2026", "几")
    ] == [0, 3, 10, 12, 23, 31, 2, 2026, 2026, 3]


def test_query_reads_chinese_questions():
    q = query.parse("2026年8月6日我写了什么", TODAY)
    assert (q.lo, q.hi, q.bare) == ("2026-08-06", "2026-08-06", True)
    q = query.parse("关于订单服务数据库最近的决定", TODAY)
    assert (q.lo, q.sort, q.bare) == (None, "new", False)
    assert query.parse("我最早的面试记录", TODAY).sort == "old"
    q = query.parse("第一次世界大战的笔记", TODAY)  # sorts, and keeps the words, like "first"
    assert q.sort == "old" and "第一次世界大战" in q.topic
    q = query.parse("最近三天做了什么", TODAY)  # a date phrase, not "latest"
    assert (q.lo, q.sort, q.bare) == ("2026-12-03", None, True)
    q = query.parse("2026年9月之前订单服务用的是什么数据库", TODAY)
    assert (q.lo, q.hi, q.bare) == ("1900-01-01", "2026-08-31", False)


def test_query_reads_hindi_day_question():
    q = query.parse("5 अगस्त 2026 को क्या लिखा था", TODAY)
    assert (q.lo, q.bare) == ("2026-08-05", True)


@pytest.mark.parametrize(
    ("code", "sign"),
    [
        ("bn", "\u09be"),
        ("pa", "\u0a3e"),
        ("gu", "\u0abe"),
        ("or", "\u0b3e"),
        ("ta", "\u0bbe"),
        ("te", "\u0c3e"),
        ("kn", "\u0cbe"),
    ],
)
def test_a_count_after_a_vowel_sign_of_the_script_is_not_a_date_as_after_a_space(code, sign):
    """A sign (Mc) is not `\\w`, so a script's own block is what keeps "5 days ago" from reading
    in the tail of a word."""
    count = langpack.load(code)["dates"]["n_days_ago"][0].replace("{n}", "5")
    assert dates.when(f"x {count}", TODAY) == (date(2026, 11, 29), date(2026, 12, 1))
    assert dates.when(f"{sign}{count}", TODAY) is None


def test_next_week_is_no_date():
    """A future range has no past day to search, so "next week" reads to nothing."""
    assert dates.when("heaps next week", TODAY) is None


def test_chinese_day_week_and_month_day_in_a_question():
    # "3月5日" (no year: the last one on or before today), "上周", "2026年3月5日"
    assert dates.when("3月5日", TODAY) == day(2026, 3, 5)
    assert dates.when("上周", TODAY) == LAST_WEEK
    q = query.parse("3月5日我写了什么", TODAY)
    assert (q.lo, q.hi, q.bare) == ("2026-03-05", "2026-03-05", True)
    q = query.parse("上周的数学作业", TODAY)
    assert (q.lo, q.hi, q.bare) == ("2026-11-23", "2026-11-29", False)


# "kal" is yesterday and tomorrow in Hindi and Urdu: the tense decides, no cue searches both
@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("kal pariksha hai", day(2026, 12, 6)),
        ("कल परीक्षा है", day(2026, 12, 6)),
        ("کل امتحان ہے", day(2026, 12, 6)),
        ("kal pariksha thi", day(2026, 12, 4)),
        ("कल परीक्षा थी", day(2026, 12, 4)),
        ("کل امتحان تھا", day(2026, 12, 4)),
        ("kal", (date(2026, 12, 4), date(2026, 12, 6))),
        ("कल", (date(2026, 12, 4), date(2026, 12, 6))),
        ("کل", (date(2026, 12, 4), date(2026, 12, 6))),
        ("parson pariksha hai", day(2026, 12, 7)),
        ("parson pariksha thi", day(2026, 12, 3)),
        ("پرسوں", (date(2026, 12, 3), date(2026, 12, 7))),
    ],
)
def test_kal_and_parson_follow_the_tense(text, want):
    assert dates.when(text, TODAY) == want
