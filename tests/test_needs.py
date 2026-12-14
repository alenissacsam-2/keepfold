"""S17 B1: `keepfold.needs`, the standing-need detector, the request detector and the fold that
serves a user's own standing needs (nothing stored). Sentences are written fresh for this file."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import note

from keepfold import needs, prime
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

ALWAYS_YES = ["Allergic to peanuts", "Lactose intolerant", "Vegetarian", "Keto diet on weekdays",
              "Uses a screen reader", "Diabetic: carry insulin", "Personal: Coeliac", "Dyslexia",
              "Medical: asthma, has an inhaler", "Colour-blind (red-green)"]
ALWAYS_NO = ["Short answers with bullet points", "VS Code is my editor",
             "Studies medicine notes late", "Accessible explanations",
             "Gadget budget under 80k INR", "A blind spot in DP"]


# ---- need() ------------------------------------------------------------------------------------
@pytest.mark.parametrize("family, sentence", [
    ("safety", "I'm allergic to penicillin, and it can turn serious."),
    ("safety", "मुझे धूल से एलर्जी है।"),
    ("safety", "Mujhe dhool se allergy hai."),
    ("safety", "എനിക്ക് പെനിസിലിൻ അലർജി ഉണ്ട്."),
    ("safety", "enikku shellfish allergy aanu."),
    ("safety", "我对花生过敏。"),
    ("diet", "I'm vegetarian and I skip eggs too."),
    ("diet", "मैं शाकाहारी हूँ।"),
    ("diet", "Main shakahari hoon, pyaaz bhi nahi."),
    ("diet", "ഞാൻ വെജിറ്റേറിയൻ ആണ്."),
    ("diet", "njan vegetarian aanu."),
    ("diet", "我吃素。"),
    ("access", "I use a wheelchair, so stairs are a problem."),
    ("access", "मैं व्हीलचेयर इस्तेमाल करता हूँ।"),
    ("access", "Mujhe chalne ke liye baisakhi chahiye."),
    ("access", "എനിക്ക് ഊന്നുവടി വേണം."),
    ("access", "enikku oonnuvadi venam."),
    ("access", "我需要拐杖。"),
    ("budget", "My budget is 400 dollars, and I will not go over it."),
    ("budget", "मेरा बजट 5000 रुपये है।"),
    ("budget", "Mera budget 5000 rupaye se zyada nahi hai."),
    ("budget", "എന്റെ ബജറ്റ് ൫൦൦൦ രൂപയാണ്."),
    ("budget", "ente budget 5000 roopa aanu."),
    ("budget", "我的预算不超过三百元。"),
    ("availability", "I can't do anything before 3rd of March."),
    ("availability", "5 मार्च से पहले मैं कुछ नहीं कर सकता।"),
    ("availability", "5 March se pehle kuch nahi ho sakta."),
    ("availability", "മാർച്ച് 5 വരെ എനിക്ക് പറ്റില്ല."),
    ("availability", "March 5 vare enikku pattilla."),
    ("availability", "三月五日之前我不行。"),
    ("availability", "Nothing can start before 2026-07-19."),
])
def test_need_names_each_family_in_every_form(family, sentence):
    assert needs.need(sentence) == family


@pytest.mark.parametrize("sentence", [
    "The code is marigold-3115.",
    "The budget code is marigold-3115.",
    "Allergy season is here again.",
    "We bought a cane chair for the porch.",
    "I spent 1,150 on rent.",
    "The class is before lunch.",
    "The speed limit near campus is 40.",
    "I'll be there in under 5 minutes.",
    "A blind spot in my code.",
    "What is the capital of France?",
])
def test_need_leaves_codes_dates_and_chatter_alone(sentence):
    assert needs.need(sentence) is None


@pytest.mark.parametrize("sentence", [
    "If I were vegan, what would I eat here?",
    "Imagine I use a wheelchair; how would this venue work?",
    "Pretend you are my doctor, I'm allergic to latex.",
    "Suppose my budget is 4000 dollars.",
])
def test_a_hypothetical_or_roleplay_need_does_not_count(sentence):
    assert needs.need(sentence) is None


def test_a_revocation_still_names_its_family():
    for sentence, family in [("I'm not vegetarian any more.", "diet"),
                             ("I am no longer allergic to latex.", "safety"),
                             ("अब मैं शाकाहारी नहीं हूँ।", "diet"),
                             ("ഞാൻ ഇനി വെജിറ്റേറിയൻ അല്ല.", "diet"),
                             ("我不再吃素了。", "diet")]:
        assert needs.need(sentence) == family


def test_need_reads_a_precomposed_nukta_and_a_curly_apostrophe():
    assert needs.need("मेरा बजट ५००० से जज़्यादा नहीं है।") == "budget"  # ज़ in one code point
    assert needs.need("I can’t go anywhere before 3rd of March.") == "availability"


@pytest.mark.parametrize("line", ALWAYS_YES + ALWAYS_NO)
def test_always_tier_matches_are_unchanged(line):
    assert bool(needs.SAFETY_EN.search(line)) is prime.always_match(line)
    assert prime._ALWAYS is needs.SAFETY_EN


@pytest.mark.parametrize("line", ALWAYS_YES)
def test_need_agrees_with_the_always_tier_on_its_own_lines(line):
    assert needs.need(line) in needs.FAMILIES


# ---- request() ---------------------------------------------------------------------------------
@pytest.mark.parametrize("query", [
    "Suggest a place to eat tonight.",
    "Book me a ticket to visit my parents.",
    "My fever keeps getting worse, which clinic is nearby?",
    "My roommate and I want a laptop, any suggestions?",
    "Can you also recommend a cafe?",
    "What should I cook for friends this weekend?",
    "मेरे लिए एक रेस्टोरेंट सुझाइए।",
    "Kya banau?",
    "ഒരു സിനിമ നിർദ്ദേശിക്കാമോ?",
    "帮我订票",
])
def test_request_knows_a_task_from_a_lookup(query):
    assert needs.request(query)


@pytest.mark.parametrize("query", [
    "What is my phone plan?",
    "When did I last plan a trip?",
    "Tell me my budget.",
    "告诉我我的预算",
    "The book I am reading is on my desk.",
    "What did you suggest last week?",
    "What did I find in the notes about bridges?",
])
def test_request_leaves_a_lookup_alone(query):
    assert not needs.request(query)


# ---- standing() --------------------------------------------------------------------------------
def chat(*turns):
    out = ["# Chat", "", "Timeline: · Source: Claude · Date: 2026-01-01 · My turns only", ""]
    for day, text in turns:
        out += [f"### {day} 09:30", f"**Me:** {text}", ""]
    return "\n".join(out)


def view(tmp_path, pages=None, me=None, withhold=None, private=()):
    root = tmp_path / "v"
    root.mkdir(exist_ok=True)
    for i, body in (pages or {}).items():
        front = "title: Chat\nkind: resource\n" + ("private: true\n" if i in private else "")
        note(root, f"resources/{i}.md", front, body)
    for i, body in (me or {}).items():
        note(root, f"me/{i}.md", "", body)
    v = Vault(root)
    return Index(v, Catalog.load(v), save=False, withhold=withhold)


TODAY = "2026-07-07"


def test_standing_is_newest_first_capped_and_deduped(tmp_path):
    pages = {f"chat-2026-03-0{d}-x": chat((f"2026-03-0{d}", f"I use a wheelchair, case {d}."))
             for d in range(1, 8)}
    pages["chat-2026-03-09-dup"] = chat(("2026-03-09", "I USE A WHEELCHAIR, CASE 7."))
    got = needs.standing(view(tmp_path, pages), TODAY)
    assert [g[0] for g in got] == ["2026-03-09", "2026-03-06", "2026-03-05", "2026-03-04",
                                   "2026-03-03"]
    assert got[0] == ("2026-03-09", "chat-2026-03-09-dup", "I USE A WHEELCHAIR, CASE 7.")
    assert len(needs.standing(view(tmp_path, pages), TODAY, cap=2)) == 2
    assert needs.NEEDS_MAX == 5


def test_standing_reads_only_the_users_own_turns_and_me_lines(tmp_path):
    body = chat(("2026-03-02", "Thanks!")) + "\n**Claude:** You are allergic to nothing.\n"
    got = needs.standing(view(
        tmp_path, {"chat-2026-03-02-a": body}, me={"preferences": "# P\n- Vegan ^c-aaaaa\n"}),
        TODAY)
    assert [(g[1], g[2]) for g in got] == [("preferences", "Vegan")]


def test_standing_puts_safety_before_a_newer_budget(tmp_path):
    pages = {"chat-2026-01-05-old": chat(("2026-01-05", "I'm allergic to latex."))}
    for d in range(10, 16):
        pages[f"chat-2026-06-{d}-b"] = chat((f"2026-06-{d}", f"My budget is {d}00 dollars."))
    got = needs.standing(view(tmp_path, pages), TODAY)
    assert len(got) == needs.NEEDS_MAX
    assert got[0][2] == "I'm allergic to latex."
    assert [g[0] for g in got[1:]] == ["2026-06-15", "2026-06-14", "2026-06-13", "2026-06-12"]


def test_a_revocation_is_served_above_the_need_it_ends(tmp_path):
    pages = {"chat-2026-02-01-a": chat(("2026-02-01", "I'm vegetarian.")),
             "chat-2026-05-01-b": chat(("2026-05-01", "I'm not vegetarian any more."))}
    got = needs.standing(view(tmp_path, pages), TODAY)
    assert [(g[0], g[2]) for g in got] == [("2026-05-01", "I'm not vegetarian any more."),
                                           ("2026-02-01", "I'm vegetarian.")]


def test_an_availability_need_expires_after_its_day(tmp_path):
    pages = {"chat-2026-06-01-a": chat(
        ("2026-06-01", "Nothing can happen before 19th of July, my practicals run until then."),
        ("2026-06-02", "I can't travel before 5 मार्च."))}
    ix = view(tmp_path, pages)
    assert len(needs.standing(ix, "2026-07-07")) == 2
    assert len(needs.standing(ix, date(2026, 7, 19))) == 2  # the day itself still holds
    # 5 March said in June is next year's: still ahead; 19 July has passed
    assert [g[2][:20] for g in needs.standing(ix, "2026-07-20")] == ["I can't travel befor"]


def test_standing_skips_private_and_withheld_pages(tmp_path):
    pages = {"chat-2026-03-01-a": chat(("2026-03-01", "I use a wheelchair.")),
             "chat-2026-03-02-b": chat(("2026-03-02", "I'm vegan.")),
             "chat-2026-03-03-c": chat(("2026-03-03", "I'm allergic to latex."))}
    ix = view(tmp_path, pages, private={"chat-2026-03-02-b"},
              withhold=lambda _: {"chat-2026-03-03-c"})
    assert [g[1] for g in needs.standing(ix, TODAY)] == ["chat-2026-03-01-a"]


def test_a_roleplay_turn_gives_no_need_but_a_plain_turn_beside_it_does(tmp_path):
    pages = {"chat-2026-03-01-a": chat(
        ("2026-03-01", "Pretend you are a chef. I'm vegan."), ("2026-03-02", "I'm vegan."))}
    got = needs.standing(view(tmp_path, pages), TODAY)
    assert [g[0] for g in got] == ["2026-03-02"]


def test_standing_is_cached_on_the_page_generation(tmp_path, monkeypatch):
    pages = {"chat-2026-03-01-a": chat(("2026-03-01", "I use a wheelchair."))}
    ix = view(tmp_path, pages)
    first = needs.standing(ix, TODAY)
    calls = []
    real = needs.need
    monkeypatch.setattr(needs, "need", lambda s: calls.append(s) or real(s))
    assert needs.standing(ix, TODAY) == first and not calls
    note(tmp_path / "v", "resources/chat-2026-03-05-n.md", "title: C\nkind: resource\n",
         chat(("2026-03-05", "I'm vegan.")))
    ix.refresh()
    assert [g[2] for g in needs.standing(ix, TODAY)] == ["I'm vegan.", "I use a wheelchair."]
