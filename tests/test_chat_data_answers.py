"""The local chat, part 3: the questions code answers without the model (study, digest, site
lists), the router that picks one data answer, and the 4 a.m. day boundary. Loopback fakes
only; no model."""
# ruff: noqa: F811  (the helper module's fixtures are taken as arguments)

import threading
from datetime import date, datetime

import pytest
from _chat_helpers import ALL_ON, TODAY, _site_days, _study_events, _turn, stream, vault  # noqa: F401  (fixtures, taken as arguments)
from conftest import note

from keepfold import ask, chat, chat_study, semantic

pytestmark = pytest.mark.usefixtures("home")


# ---- study questions from the learner model --------------------------------------------------


@pytest.mark.parametrize(
    "text, want",
    [
        ("What should I study today?", "plan"),
        ("what's my plan", "plan"),
        ("What's next?", "plan"),
        ("what should i work on next", "plan"),
        ("Today's plan", "plan"),
        ("show me my study plan for today", "plan"),
        ("What's due?", "due"),
        ("what should I review today?", "due"),
        ("Is anything due for review?", "due"),
        ("what do I need to revise", "due"),
        ("What are my weak topics?", "weak"),
        ("Where am I weak?", "weak"),
        ("What mistakes do I keep making?", "weak"),
        ("what are my recurring mistakes", "weak"),
        ("What did I study yesterday?", "range"),
        ("what have I studied this week?", "range"),
        ("What did I study on 12 Nov?", "range"),
        ("which concepts did I practise last week", "range"),
        ("How am I doing?", "progress"),
        ("how's my progress so far", "progress"),
        ("what is my progress", "progress"),
        ("What is Dijkstra's algorithm?", None),
        ("What did I read about car motors yesterday?", None),
        ("what is due this week?", "due"),
        ("What's due tomorrow?", "due"),
        ("what should I review tomorrow", "due"),
        ("is anything due this week", "due"),
        ("What did I study about graphs yesterday?", None),
        ("What did I learn yesterday?", "digest"),  # studied and browsed: the digest has both
        ("what should I study for heaps", None),
        ("what's the plan for the Rust rewrite?", None),
        ("What is due process?", None),
        ("what are weak references in Java?", None),
        ("How am I doing on two pointers?", None),
        ("what did I study", None),
        ("which sites did I visit yesterday?", None),
        ("what mistakes do students make in DP?", None),
        ("plan a trip to Goa", None),
        ("how is progress measured in agile?", None),
    ],
)
def test_study_questions_caught_and_not(text, want):
    assert chat_study.kind(text, chat._when(text, TODAY), TODAY) == want


@pytest.mark.parametrize("text", ["What's next?", "what next", "so what next?"])
def test_what_next_is_the_plan_only_when_it_opens_the_chat(text):
    assert chat_study.kind(text, None, TODAY) == "plan"
    assert chat_study.kind(text, None, TODAY, first=False) is None


def test_study_answers_come_from_the_learner_model(vault):
    _study_events(vault)

    def ask_(q):
        return chat.study_answer(vault, q, chat._when(q, TODAY), TODAY)

    plan = ask_("What should I study today?")
    assert plan.startswith("**Today's plan**")
    assert "Drill set A" in plan and "Day 2" not in plan  # the plan's next steps, no days
    weak = ask_("Where am I weak?")
    assert "**Two pointers** · a confident miss on 2026-11-15, 1 open mistake" in weak
    assert "⚑ DSA: off-by-one at the loop end · seen 1×, last on 2026-11-15" in weak
    day = ask_("What did I study yesterday?")
    assert day.startswith("**2 concepts** studied on 17 Nov")
    assert "**Array basics** · taught; 1 answer graded (1 correct)" in day
    assert "**Two pointers** · asked 1 question" in day
    progress = ask_("How am I doing?")
    due = ask_("what's due?")
    assert "**2 concepts** in Keepfold" in progress
    for out in (plan, weak, day, progress, due):
        assert "Private concept" not in out and "secret" not in out  # D1: hidden as planned
        assert "predicted" not in out and "interval" not in out
    assert ask_("What is Dijkstra's algorithm?") is None
    assert ask_("What did I study on 3 Nov?") == "Keepfold has no study recorded on 3 Nov."


def test_reply_answers_a_study_question_without_the_model(vault, stream):
    _study_events(vault)
    s = stream("ollama", ["never used"])
    cid, events = _turn(vault, None, "What did I study yesterday?", s.runner())
    assert [e["s"] for e in events if e["t"] == "step"] == ["Reading what you studied from 17 Nov"]
    text = "".join(e["s"] for e in events if e["t"] == "tok")
    assert text.startswith("**3 concepts** studied on 17 Nov") and s.bodies == []
    assert "**Private concept**" in text  # the private switch (on by default): the local side
    saved = chat.load(vault, cid)
    assert saved[-1]["role"] == "assistant" and saved[-1]["text"] == text
    assert saved[-1]["sources"] == [] and "searched" not in saved[-1]
    off = dict(chat.get_settings(), sources=dict(ALL_ON, private=False))
    _, events = _turn(vault, None, "What did I study yesterday?", s.runner(), settings=off)
    text = "".join(e["s"] for e in events if e["t"] == "tok")
    assert text.startswith("**2 concepts** studied on 17 Nov") and "Private" not in text


def test_a_data_answer_needs_no_model(vault, monkeypatch):
    _site_days(vault, {"2026-11-17": {"github.com||0": {"n": 3}}})
    monkeypatch.setattr(semantic, "load_embedder", lambda *a, **k: None)
    _, events = _turn(vault, None, "which sites did I visit yesterday?", None)
    assert not [e for e in events if e["t"] == "err"]
    assert "github.com" in "".join(e["s"] for e in events if e["t"] == "tok")
    assert [e["model"] for e in events if e["t"] in ("start", "done")] == ["Keepfold", "Keepfold"]
    _, events = _turn(vault, None, "what is Dijkstra's algorithm?", None)
    assert [e["code"] for e in events if e["t"] == "err"] == ["not_set_up"]


# ---- the digest: a day or week from Keepfold's own data ----------------------------------------


@pytest.mark.parametrize(
    "text, want",
    [
        ("What did I do yesterday?", "digest"),
        ("summarize my day", "digest"),
        ("Summarize my week", "digest"),
        ("What happened this week?", "digest"),
        ("recap last week", "digest"),
        ("Give me a summary of yesterday", "digest"),
        ("What have I been up to?", "digest"),
        ("what have I been up to this week?", "digest"),
        ("so what did I do over the past week", "digest"),
        ("what have I done today", "digest"),
        ("What did I study yesterday?", "range"),
        ("What did I read about engines yesterday?", None),
        ("summarize this article", None),
        ("what did I do on reddit yesterday?", None),
        ("what happened", None),
        ("summarize", None),
        ("what did I do", None),
        ("recap the French revolution", None),
        ("what happened in the news yesterday?", None),
        ("what did I learn yesterday?", "digest"),
        ("what have I learnt this week?", "digest"),
        ("What did I learn last night?", "digest"),
        ("what did I do on Monday?", "digest"),
        ("recap last weekend", "digest"),
        ("what happened on 12 Dec 2025?", "digest"),
        ("what did I learn about Dijkstra?", None),
        ("what did I learn", None),
        # history, not the learner's days: the model answers
        ("what happened on 11 September 2001?", None),
        ("what happened in November 1918?", None),
        ("recap of 1 May 1886", None),
        ("what happened on 12 Nov 2025?", None),
    ],
)
def test_digest_questions_caught_and_not(text, want):
    assert chat_study.kind(text, chat._when(text, TODAY), TODAY) == want


def test_digest_days_default_to_today_or_this_week():
    def days(q):
        return chat_study.digest_days(q, chat._when(q, TODAY), TODAY)

    assert days("summarize my day") == (TODAY, TODAY, "day")
    assert (
        days("what have I been up to?")
        == days("summarize my week")
        == (date(2026, 11, 16), TODAY, "week")
    )
    assert days("recap last week") == (date(2026, 11, 9), date(2026, 11, 15), "week")
    assert days("summarize the last 3 days") == (date(2026, 11, 16), TODAY, "days")
    assert days("what did I do 2 days ago?")[2] == "days"
    assert days("what did I do two weeks ago?")[2] == "days"
    assert days("what did I do yesterday?")[2] == "day"
    assert days("what is Dijkstra's algorithm?") is None
    q = "what did I do yesterday?"  # chat.digest answers it, under the source switches
    assert chat.study_answer(None, q, chat._when(q, TODAY), TODAY) is None


def _digest_vault(vault):
    _study_events(vault)
    day = {f"site{i:02}.example||0": {"n": 20 - i} for i in range(12)}
    day["miruro.tv||1"] = {"n": 30}  # a private category: only with the private switch
    _site_days(vault, {"2026-11-17": day, "2026-11-10": {"old.example||0": {"n": 99}}})
    root = vault.root
    note(
        root,
        "notes/rust-ownership.md",
        "title: Rust **ownership**\ndate: 2026-11-17\n",
        "# Rust ownership\n\nBorrowing rules.",
    )
    note(
        root,
        "notes/diary-entry.md",
        "title: Diary entry\nprivate: true\ndate: 2026-11-17\n",
        "# Diary\n\nSecret things.",
    )
    note(
        root,
        "resources/chat-heaps.md",
        "title: Heaps chat\nkind: resource\n",
        "# Heaps chat\n\nTimeline: [[2026-11-01]] · Source: Gemini · Date: 2026-11-17\n",
    )
    note(
        root,
        "journal/2026-11-17.md",
        "title: Journal 2026-11-17\nkind: journal\ndate: 2026-11-17\n",
        "## Log\n- 09:30 Started **graphs** [revision](x)\n- 21:00 Tired\n",
    )
    return vault


def test_a_digest_lists_each_section_under_the_switches(vault):
    _digest_vault(vault)
    d = date(2026, 11, 17)
    out = chat.digest(vault, d, d, ALL_ON, TODAY)
    assert out.startswith("**Your day** on 17 Nov:")
    assert "**3 concepts** studied on 17 Nov" in out and "**Array basics**" in out
    assert "**Private concept**" in out  # the private switch: the local side names it
    assert "**13 sites** visited (204 visits), most first:" in out
    assert "- **miruro.tv** · video · 30 visits" in out
    assert "- and 3 more sites" in out and "site10.example" not in out  # capped at 10
    assert "old.example" not in out
    assert "**1 note** written or changed:\n\n- Rust ownership" in out  # markdown stripped
    assert "**1 private note** written or changed:\n\n- Diary entry" in out  # its own section
    assert "**1 saved AI chat**:\n\n- Heaps chat" in out
    assert "**Journal** (2 lines):\n\n- 09:30 Started graphs revision\n- 21:00 Tired" in out
    assert out.endswith("Not included: site categories set to Don't save (adult), never stored.")
    shut = chat.digest(vault, d, d, dict(ALL_ON, private=False), TODAY)
    assert "Diary entry" not in shut and "miruro" not in shut and "Rust ownership" in shut
    assert "**2 concepts** studied on 17 Nov" in shut and "Private concept" not in shut  # D1
    assert "private notes, subjects and browsing (switched off in Chat settings)" in shut
    only_private = chat.digest(vault, d, d, dict(ALL_ON, notes=False, chats=False), TODAY)
    assert "**1 private note** written or changed:\n\n- Diary entry" in only_private
    assert "**1 note**" not in only_private and "Rust" not in only_private
    assert "studied" not in only_private and "Journal" not in only_private
    assert only_private.endswith(
        "Not included: notes, studying and journal, saved AI chats "
        "(switched off in Chat settings); site categories set to "
        "Don't save (adult), never stored."
    )
    bare = chat.digest(
        vault, d, d, dict(ALL_ON, notes=False, chats=False, browsing=False, private=False), TODAY
    )
    assert "sites" not in bare and "Rust" not in bare and "Journal" not in bare
    assert "Heaps" not in bare and "studied" not in bare  # concepts are notes: switched off
    empty = chat.digest(vault, date(2026, 11, 3), date(2026, 11, 3), ALL_ON, TODAY)
    assert empty.startswith("Keepfold has nothing recorded on 3 Nov. Not included:")


def test_reply_answers_a_digest_without_a_runner_or_embedder(vault, monkeypatch):
    _digest_vault(vault)
    monkeypatch.setattr(semantic, "load_embedder", lambda *a, **k: None)
    _, events = _turn(vault, None, "What did I do yesterday?", None)
    assert not [e for e in events if e["t"] == "err"]
    assert [e["s"] for e in events if e["t"] == "step"] == ["Putting together your day on 17 Nov"]
    assert [e["model"] for e in events if e["t"] in ("start", "done")] == ["Keepfold", "Keepfold"]
    text = "".join(e["s"] for e in events if e["t"] == "tok")
    assert text.startswith("**Your day** on 17 Nov:") and "Rust ownership" in text
    _, events = _turn(vault, None, "summarize my week", None)
    assert [e["s"] for e in events if e["t"] == "step"] == [
        "Putting together your week from 16 Nov to 18 Nov"
    ]


def test_a_digest_in_chat_cites_the_pages_it_lists(vault, monkeypatch):
    """D20 D6 (the Chat test's Q10): a summary names its notes; each is cited [n] as a source."""
    _digest_vault(vault)
    monkeypatch.setattr(semantic, "load_embedder", lambda *a, **k: None)
    _, events = _turn(
        vault, None, "What did I do yesterday?", None, dict(chat.get_settings(), sources=ALL_ON)
    )
    text = "".join(e["s"] for e in events if e["t"] == "tok")
    assert "- Rust ownership [1]" in text and "- Heaps chat [2]" in text
    assert "- Diary entry [3]" in text
    src = next(e for e in events if e["t"] == "src")
    assert [(s["n"], s["title"]) for s in src["sources"]] == [
        (1, "Rust ownership"),
        (2, "Heaps chat"),
        (3, "Diary entry"),
    ]
    assert "[1]" not in chat.digest(vault, date(2026, 11, 17), date(2026, 11, 17), ALL_ON, TODAY)


def test_keepfolds_own_answer_gets_no_quote_check(vault, monkeypatch):
    """Audit 21 Nov C7: a quoted title in the digest is not flagged "Quote not found"."""
    note(
        vault.root,
        "notes/ddia.md",
        "title: 'Notes on \"Designing Data-Intensive Apps\"'\ndate: 2026-11-17\n",
        "# DDIA\n\nReplication.",
    )
    monkeypatch.setattr(semantic, "load_embedder", lambda *a, **k: None)
    cid, events = _turn(vault, None, "What did I do yesterday?", None)
    text = "".join(e["s"] for e in events if e["t"] == "tok")
    assert '"Designing Data-Intensive Apps"' in text
    assert "unquoted" not in events[-2] and "unquoted" not in chat.load(vault, cid)[1]


@pytest.mark.parametrize(
    "q,caught",
    [
        ("which sites did I visit yesterday?", True),
        ("list all the unique sites I visited", True),
        ("what websites did I go to?", True),
        ("sites I've been on this week", True),
        ("my most visited sites", True),
        ("What is the domain of every rational function?", False),
        ("List the binding sites used by hemoglobin", False),
        ("what is a website?", False),
        ("which sites did I visit in Comet last week?", True),
        ("which sites did I use on Edge?", True),
        ("how many sites did I visit in the past 4 to 5 months?", True),
        ("what's a good site I can use to practise SQL?", False),
        ("can you suggest websites I could use for revision?", False),
        ("which sites should I use?", False),
        ("which sites do I use for DSA?", False),
        ("which sites did I visit to learn edge detection?", False),
    ],
)
def test_only_a_first_person_browsing_question_gets_the_site_list(vault, q, caught):
    _site_days(vault, {"2026-11-17": {"github.com||0": {"n": 1}}})
    assert (chat.site_list(vault, q, None, ALL_ON) is not None) is caught


def test_a_visible_site_never_shows_the_private_side_description(vault):
    from pathlib import Path

    cfg = Path.home() / ".keepfold" / "config.yaml"  # the test's own home
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("browse:\n  visible_to_claude: true\n", encoding="utf-8")
    _site_days(
        vault,
        {"2026-11-17": {"x.example||0": {"n": 2}}},
        llm={"x.example": {"h": {"desc": "Made from private titles"}}},
    )
    out = chat.site_list(vault, "which sites did I visit?", None, ALL_ON)
    assert "x.example" in out and "private titles" not in out


def test_study_answers_follow_the_notes_switch(vault):
    off = dict(chat.get_settings(), sources=dict(ALL_ON, notes=False))
    _, events = _turn(vault, None, "where am I weak?", None, settings=off)
    text = "".join(e["s"] for e in events if e["t"] == "tok")
    assert text == chat.NOTES_OFF


def test_the_runner_is_only_looked_up_when_the_model_is_needed(vault):
    asked = []

    def find():
        asked.append(1)
        raise ValueError("only a loopback runner")

    _site_days(vault, {"2026-11-17": {"github.com||0": {"n": 1}}})
    _, events = _turn(vault, None, "which sites did I visit yesterday?", find)
    assert not asked and [e["model"] for e in events if e["t"] == "start"] == ["Keepfold"]
    _, events = _turn(vault, None, "what is Dijkstra's algorithm?", find)
    assert asked == [1] and not [e for e in events if e["t"] == "err"]
    said = "".join(e["s"] for e in events if e["t"] == "tok")
    assert (
        said == ask.SHOWN_NONE.format(why=" (only a loopback runner)") + "\nLooked in your "
        "notes, saved AI chats, browsing and private pages."
    )  # no page on Dijkstra: nothing


def test_a_site_the_model_filed_under_a_dont_save_category_is_never_listed(vault):
    _site_days(
        vault,
        {"2026-11-17": {"plain.example||0": {"n": 3}, "github.com||0": {"n": 1}}},
        llm={"plain.example": {"category": "adult"}},
    )
    out = chat.site_list(vault, "which sites did I visit?", None, ALL_ON)
    assert "github.com" in out and "plain.example" not in out
    d = date(2026, 11, 17)
    assert "plain.example" not in chat.digest(vault, d, d, ALL_ON, TODAY)


def test_a_browser_is_a_filter_only_after_in_or_on(vault):
    _site_days(vault, {"2026-11-17": {"github.com||0": {"n": 4, "w": {"chrome": 4}}}})
    assert chat.site_list(vault, "which sites did I visit on Edge?", None, ALL_ON).startswith(
        "No sites are stored in Edge"
    )
    assert chat.site_list(
        vault, "which sites did I use in Google Chrome?", None, ALL_ON
    ).startswith("**1 site** in Chrome")


def test_today_starts_at_four_in_the_morning(vault, monkeypatch):
    assert chat._today(datetime(2026, 11, 20, 1, 30).astimezone()) == date(2026, 11, 19)
    assert chat._today(datetime(2026, 11, 20, 4, 30).astimezone()) == date(2026, 11, 20)
    _study_events(vault)
    monkeypatch.setattr(chat, "_today", lambda now=None: date(2026, 11, 17))  # 01:30 on the 18th
    events = []
    chat.reply(
        vault,
        None,
        "What did I study today?",
        None,
        events.append,
        threading.Event(),
        chat.get_settings(),
    )
    assert [e["s"] for e in events if e["t"] == "step"] == ["Reading what you studied from 17 Nov"]
    # 3: the private switch is on by default, so the private concept counts too
    assert "**3 concepts** studied on 17 Nov" in "".join(e["s"] for e in events if e["t"] == "tok")


def test_an_undated_note_changed_before_four_counts_on_the_day_before(vault):
    import os

    note(vault.root, "notes/late.md", "kind: note\ntitle: Late\n", "# Late\n\nCar motor gears.")
    t = datetime(2026, 11, 16, 1, 30).timestamp()
    os.utime(vault.root / "notes/late.md", (t, t))
    found = ask._passages(
        vault, "car motor", 8, between=("2026-11-15", "2026-11-15"), topic="car motor"
    )
    assert next(p for p in found if p["path"] == "notes/late.md")["day"] == "2026-11-15"


def test_a_date_in_another_year_shows_its_year():
    assert chat._span(date(2001, 9, 11), date(2001, 9, 11), TODAY) == "11 Sep 2001"
    assert chat._span(date(2025, 12, 28), date(2026, 1, 3), TODAY) == "28 Dec 2025 to 3 Jan"
    assert chat._span(date(2026, 11, 10), date(2026, 11, 16), TODAY) == "10 Nov to 16 Nov"
    q = "what did I study on 3 Dec?"  # last year's 3 Dec
    assert chat_study.kind(q, chat._when(q, TODAY), TODAY) == "range"


def test_due_for_a_range_counts_reviews_due_by_its_last_day(vault):
    _study_events(vault)

    def ask_(q):
        return chat.study_answer(vault, q, chat._when(q, TODAY), TODAY)

    assert ask_("what's due?").startswith("**1 concept due for review** today:")
    assert ask_("what is due tomorrow?").startswith("**2 concepts due for review** by 19 Nov:")
    assert ask_("what is due this week?").startswith("**2 concepts due for review** by 22 Nov:")


def test_due_on_a_day_looks_forward(vault):
    _study_events(vault)  # TODAY is Wednesday 18 Nov 2026

    def by(q, today=TODAY):
        got = chat._when(q, today)
        assert chat_study.kind(q, got, today) == "due", q
        return chat_study._due_by(q, chat_study._ahead(q, got, today))

    assert by("what is due on Friday?") == date(2026, 11, 20)  # not last Friday
    assert by("what is due this weekend?") == date(2026, 11, 22)
    assert by("what is due this weekend?", date(2026, 11, 22)) == date(2026, 11, 22)  # Sunday
    assert by("what is due on 25 Nov?") == date(2026, 11, 25)  # not 2025
    assert by("what is due in December?") == date(2026, 12, 31)
    assert by("what is due on 17 Nov 2026?") == date(2026, 11, 17)  # a stated year stays
    # moved a year on, a month keeps its real days and 29 Feb finds the next 29 Feb
    assert by("what is due in February?", date(2027, 11, 18)) == date(2028, 2, 29)
    assert by("what is due in February?", date(2028, 11, 18)) == date(2029, 2, 28)
    assert by("what is due on 28 Feb?", date(2027, 11, 18)) == date(2028, 2, 28)
    assert by("what is due on 29 Feb?", date(2028, 3, 5)) == date(2032, 2, 29)
    got = chat._when("last Friday", TODAY)
    assert chat_study._ahead("last Friday", got, TODAY) == got
    assert chat.study_answer(
        vault, "what is due on Friday?", chat._when("what is due on Friday?", TODAY), TODAY
    ).startswith("**2 concepts due for review** by 20 Nov:")


def test_a_site_question_after_a_dated_one_shows_its_own_dates(vault):
    cid, _ = _turn(vault, None, "what did I study yesterday?", None)
    _, events = _turn(vault, cid, "which sites did I visit?", None)
    assert [e["s"] for e in events if e["t"] == "step"] == ["Counting the sites you visited"]


def test_a_week_digest_on_a_monday_is_your_week_so_far(vault, monkeypatch):
    monday = date(2026, 11, 16)
    _site_days(
        vault,
        {"2026-11-16": {"github.com||0": {"n": 1}}, "2026-11-10": {"github.com||0": {"n": 1}}},
    )
    assert chat.digest(vault, monday, monday, ALL_ON, monday, unit="week").startswith(
        "**Your week so far** on 16 Nov:"
    )  # the fixture's Kitchen day note and the site
    assert chat.digest(
        vault, date(2026, 11, 9), date(2026, 11, 15), ALL_ON, monday, unit="week"
    ).startswith("**Your week** from 9 Nov to 15 Nov:")
    monkeypatch.setattr(semantic, "load_embedder", lambda *a, **k: None)

    def steps(q, today=TODAY):
        events = []
        chat.reply(
            vault, None, q, None, events.append, threading.Event(), chat.get_settings(), today=today
        )
        return [e["s"] for e in events if e["t"] == "step"]

    assert steps("summarize this week", monday) == ["Putting together your week on 16 Nov"]
    assert steps("summarize the last 3 days") == [
        "Putting together your days from 16 Nov to 18 Nov"
    ]
    assert steps("what did I do 2 days ago?") == [
        "Putting together your days from 15 Nov to 17 Nov"
    ]
    assert steps("what did I do the day before yesterday?") == [
        "Putting together your day on 16 Nov"
    ]
