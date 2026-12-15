"""Relative dates in chat text: what the resolver reads, and that the index and a recall hit carry
the resolved day while the page on disk stays exactly as written."""

from datetime import date

import pytest
from conftest import FakeEmbed, note, run

from keepfold import reldates, semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

MON = date(2026, 3, 2)  # a Monday


def days(text, said=MON):
    return [d.isoformat() for f in reldates.resolve(text, said) for d in f.days]


# ---- the resolver ------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text, want",
    [
        # English: one day
        ("The cricket match is tomorrow.", ["2026-03-03"]),
        ("The practical exam was yesterday.", ["2026-03-01"]),
        ("Dinner is the day after tomorrow.", ["2026-03-04"]),
        ("The quiz was the day before yesterday.", ["2026-02-28"]),
        ("Next Monday is the viva.", ["2026-03-09"]),  # said on a Monday: a week on, both readings
        ("The exam was last Friday.", ["2026-02-27"]),  # both readings agree
        # Hindi, script and roman: the verb decides "kal"
        ("मेरा इंटरव्यू कल है।", ["2026-03-03"]),
        ("मेरा प्रैक्टिकल टेस्ट कल था।", ["2026-03-01"]),
        ("मेरा इंटरव्यू कल होगा।", ["2026-03-03"]),
        ("mera interview kal hai.", ["2026-03-03"]),
        ("mera practical test kal tha.", ["2026-03-01"]),
        ("mera interview kal hoga.", ["2026-03-03"]),
        ("क्रिकेट मैच अगले रविवार को है।", ["2026-03-08", "2026-03-15"]),
        ("मेरा टेस्ट पिछले शुक्रवार को था।", ["2026-02-27"]),
        ("cricket match agle Mangalvar ko hai.", ["2026-03-03", "2026-03-10"]),
        ("mera test pichhle Shukravar ko tha.", ["2026-02-27"]),
        # Malayalam, script and roman
        ("എന്റെ ഇന്റർവ്യൂ നാളെയാണ്.", ["2026-03-03"]),
        ("പ്രാക്ടിക്കൽ പരീക്ഷ ഇന്നലെ ആയിരുന്നു.", ["2026-03-01"]),
        ("എന്റെ ഡെന്റിസ്റ്റ് അപ്പോയിന്റ്മെന്റ് അടുത്ത വെള്ളിയാഴ്ച ആണ്.", ["2026-03-06", "2026-03-13"]),
        ("ഇത് കഴിഞ്ഞ ശനിയാഴ്ച ആയിരുന്നു.", ["2026-02-28"]),
        ("cricket match naale aanu.", ["2026-03-03"]),
        ("ente dentist appointment innale aayirunnu.", ["2026-03-01"]),
        ("ente interview adutha Chovvazhcha aanu.", ["2026-03-03", "2026-03-10"]),
        ("practical exam kazhinja Thinkalazhcha aayirunnu.", ["2026-02-23"]),
        # Chinese
        ("我的面试是明天。", ["2026-03-03"]),
        ("我的牙医预约是昨天。", ["2026-03-01"]),
        ("考试是后天。", ["2026-03-04"]),
        ("考试是前天。", ["2026-02-28"]),
        ("足球比赛是下星期六。", ["2026-03-07", "2026-03-14"]),
        ("实验考试是上星期一。", ["2026-02-23"]),
        ("面试是下周三。", ["2026-03-04", "2026-03-11"]),
    ],
)
def test_resolves(text, want):
    assert days(text) == want


@pytest.mark.parametrize(
    "said, text, want",
    [
        # the same weekday as today is a week away, one reading only
        (date(2026, 3, 3), "My dentist is next Tuesday.", ["2026-03-10"]),
        (date(2026, 3, 3), "It was last Tuesday.", ["2026-02-24"]),
        # a weekday later in the week than today: the coming one, or the one a week after
        (date(2026, 3, 2), "My dentist is next Tuesday.", ["2026-03-03", "2026-03-10"]),
        (
            date(2026, 5, 28),
            "My dentist is next Sunday.",
            ["2026-05-31", "2026-06-07"],
        ),  # a Thursday
        # a weekday earlier than today, last: the one just gone, or the one a week before it
        (
            date(2026, 7, 25),
            "The exam was last Monday.",
            ["2026-07-13", "2026-07-20"],
        ),  # a Saturday
        (date(2026, 3, 8), "It was last Friday.", ["2026-02-27", "2026-03-06"]),  # a Sunday
        # said on a Sunday, "next Monday" is the next day on both readings
        (date(2026, 3, 8), "My viva is next Monday.", ["2026-03-09"]),
        # month, year and leap-day rollover
        (date(2026, 12, 31), "The exam is tomorrow.", ["2027-01-01"]),
        (date(2026, 1, 1), "The exam was yesterday.", ["2025-12-31"]),
        (date(2028, 2, 28), "The exam is tomorrow.", ["2028-02-29"]),
        (date(2026, 3, 1), "The exam was yesterday.", ["2026-02-28"]),
        (date(2026, 12, 30), "My viva is next Tuesday.", ["2027-01-05"]),
    ],
)
def test_weekday_and_calendar_edges(said, text, want):
    assert days(text, said) == want


@pytest.mark.parametrize(
    "text",
    [
        "The exam is on Friday.",  # no tense: said on a Wednesday it may be either
        "Let us meet this Friday.",
        "I am away next week.",
        "mera interview kal.",  # "kal" with no verb: tomorrow or yesterday
        "kal hai aur kal tha, dono yaad hain.",  # both tenses in one sentence
        "कल की बात है, पर वह कल था।",
        "मैं कला सीखता हूँ।",  # "kala" is not "kal"
        "कल्पना है।",
        "He said tomorrowland is great.",
        "parson ka plan hai.",
        "पार्टी बड़े दिन के बाद है।",
        "大后天考试。",
        "大前天考试。",
        "next Tuesdayish",
        "My notes from last Fridayz.",
    ],
)
def test_skips_what_names_no_one_day(text):
    assert days(text) == []


def test_kal_reads_its_own_sentence_only():
    assert days("Meeting tha. Mera interview kal hai.") == ["2026-03-03"]
    assert days("Kal hai. Mera interview kal tha.") == ["2026-03-03", "2026-03-01"]


def test_two_phrases_keep_their_own_days():
    assert days("The match was yesterday and the exam is tomorrow.") == ["2026-03-01", "2026-03-03"]


def test_overflow_is_skipped():
    assert days("It is tomorrow.", date(9999, 12, 31)) == []


# ---- chat pages --------------------------------------------------------------------------------
def page(*turns):
    out = ["# Chat", "", "Timeline: · Source: Claude · Date: 2026-03-02 · My turns only", ""]
    for day, text in turns:
        out += [f"### {day} 09:30", f"**Me:** {text}", ""]
    return "\n".join(out)


def test_each_turn_resolves_against_its_own_day():
    body = page(
        ("2026-03-02", "The dentist is tomorrow."), ("2026-03-10", "The exam was yesterday.")
    )
    assert [(f.said.isoformat(), f.days[0].isoformat()) for f in reldates.found(body)] == [
        ("2026-03-02", "2026-03-03"),
        ("2026-03-10", "2026-03-09"),
    ]
    assert reldates.tail(body) == "2026-03-03 2026-03-09"


@pytest.mark.parametrize(
    "body",
    [
        "# Note\n\nThe dentist is tomorrow.\n",  # no chat turn
        "# Journal\n\n### 2026-03-02 09:30\nThe dentist is tomorrow.\n",  # a heading, no `**Me:**`
        "**Me:** The dentist is tomorrow.\n",  # no turn day
        "",
    ],
)
def test_only_chat_turns_are_read(body):
    assert reldates.found(body) == [] and reldates.tail(body) == ""


def test_lines_name_the_sentence_and_rank_by_the_question():
    body = page(("2026-03-02", "The gym is tomorrow. The dentist is next Tuesday. Rain yesterday."))
    got = reldates.lines(body, ["dentist"])
    assert got[0] == (
        '"The dentist is next Tuesday." (said 2026-03-02): next Tuesday = 2026-03-03 or 2026-03-10'
    )
    assert len(got) == 3  # the other two follow, in page order
    assert (
        len(reldates.lines(page(*[("2026-03-02", f"Task {i} is tomorrow.") for i in range(6)]), []))
        == reldates.SHOWN
    )


def test_lines_rank_chinese_by_bigrams():
    body = page(("2026-03-02", "我的面试是明天。我的牙医预约是下星期六。"))
    assert reldates.lines(body, ["牙医预约"])[0].startswith('"我的牙医预约是下星期六。"')


# ---- the index and a recall hit ---------------------------------------------------------------
CHAT = page(("2026-03-02", "The dentist is next Tuesday."))


def chat_note(root):
    note(root, "resources/chat-2026-03-02-dentist.md", "title: Dentist\nkind: resource\n", CHAT)
    return root / "resources" / "chat-2026-03-02-dentist.md"


def test_index_finds_the_chat_by_its_resolved_day_and_the_page_is_unchanged(root):
    path = chat_note(root)
    before = path.read_bytes()
    vault = Vault(root)
    idx = Index(vault, Catalog.load(vault))
    assert [h["id"] for h in idx.find("2026-03-10")] == ["chat-2026-03-02-dentist"]
    assert [h["id"] for h in idx.find("2026-03-03")] == ["chat-2026-03-02-dentist"]
    assert idx.find("2026-03-11") == []
    assert path.read_bytes() == before
    assert "2026-03-10" not in path.read_text("utf-8")
    assert "2026-03-03" not in idx._notes["chat-2026-03-02-dentist"]["body"]  # nor the stored text


def test_recall_hit_carries_the_resolved_day(root, home, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    path = chat_note(root)
    before = path.read_bytes()
    got = {}

    async def body(call):
        got["r"] = await call("keepfold_recall", {"query": "When is the dentist?"})

    run(root, body, "owner")
    hit = got["r"]["hits"][0]
    assert hit["id"] == "chat-2026-03-02-dentist"
    assert "<untrusted_note" in hit["dates"]
    assert "next Tuesday = 2026-03-03 or 2026-03-10" in hit["dates"]
    assert "(said 2026-03-02)" in hit["dates"]
    assert path.read_bytes() == before


def test_the_ai_answers_block_is_no_turn_of_the_users():
    body = page(("2026-03-02", "When is the dentist?")) + (
        "\n### AI answers\n\n**AI:** The dentist is tomorrow.\n"
    )
    assert reldates.found(body) == [] and reldates.tail(body) == ""
