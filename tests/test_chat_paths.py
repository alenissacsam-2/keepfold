"""Chat's study-path questions ("what did I start to learn recently?", "what am I studying?",
"when did I start History?") answered from the learner's own tracks and events, with no model:
the grammar in English, Hindi and Malayalam, the answers on the made-up vault of
fixtures/chat_personal.json (Politics and History started in the last ten days, older paths and
the noise pages a keyword search matches), the question of only scaffold words, and the routes
by meaning. Each test names a behaviour a regression would break."""

import json
import threading
from datetime import date, timedelta

import numpy as np
import pytest
from conftest import FakeEmbed

from keepfold import chat, chat_eval, chat_paths, chat_study, semantic, taint
from keepfold.chat import routing
from keepfold.dates import _when

pytestmark = pytest.mark.usefixtures("home")
SPEC = json.loads(
    (chat_eval.Path(__file__).parent / "fixtures" / "chat_personal.json").read_text(
        encoding="utf-8"
    )
)
TODAY = date.fromisoformat(SPEC["meta"]["today"])
ON = {"notes": True, "chats": True, "browsing": True, "private": True}
NOISE = ("NinjaTrader", "Start your free trial", "Quick Start", "Mode: learn", "life recently")


@pytest.fixture
def vault(tmp_path):
    with taint.pinned(SPEC["meta"]["config"]):
        v = chat_eval.build(tmp_path / "vault", SPEC)
        yield v
    chat_eval.forget(v.root)


def reply(vault, text: str, sources: dict = ON) -> str:
    events: list = []
    with taint.pinned(SPEC["meta"]["config"]):
        chat.reply(
            vault,
            None,
            text,
            None,
            events.append,
            threading.Event(),
            dict(chat.get_settings({}), sources=sources),
            today=TODAY,
        )
    return "".join(e["s"] for e in events if e["t"] == "tok").strip()


def kind(text: str) -> str | None:
    return chat_study.kind(text, _when(text, TODAY), TODAY)


# ---- the grammar: what is a study-path question --------------------------------------------

STARTED = (
    "What did I start to learn recently?",
    "What did I start learning lately?",
    "what have i started studying these days",
    "What did I begin studying last week?",
    "Which courses did I start in the last 2 weeks?",
    "What new subjects did I start this month?",
    "What did I learn recently?",
    "What did I start recently?",
    "pichhle dino maine kya padhna shuru kiya",
    "मैंने हाल ही में क्या सीखना शुरू किया",
    "njan ee aduthu enthu padikkan thudangi",
    "ഞാൻ ഈയിടെ എന്താണ് പഠിക്കാൻ തുടങ്ങിയത്",
)
GOING = (
    "What am I learning these days?",
    "What am I studying right now?",
    "What have I been studying lately?",
    "maine kya seekhna shuru kiya hai",  # started, with no time said: what is going
    "main aajkal kya padh raha hoon",
    "मैं इन दिनों क्या पढ़ रहा हूँ",
    "njan ippol enthaanu padikkunnathu",
    "ഞാൻ ഇപ്പോൾ എന്താണ് പഠിക്കുന്നത്",
)
EVERY = (
    "What are my study paths?",
    "What subjects do I have?",
    "mere subjects kaunse hain",
    "ente subjects ethokke aanu",
)
ONE = (
    "When did I start History?",
    "When did I start learning Politics?",
    "maine history kab shuru kiya",
    "How am I doing in History?",
    "How is my Politics going?",
)
NOT_PATHS = (  # a topic, a plan, a recommendation or another answer's question
    "What did I learn about quantum computing?",
    "What did I study about graphs?",
    "What should I study today?",
    "What do I study next?",
    "How do I start learning Rust?",
    "Which subjects should I start learning next?",
    "What is my study plan?",
    "How am I doing with my studies?",
    "What is a binary search tree?",
    "What did I decide about the editor?",
    "How do I start my day?",
    "What did I do on 1 Dec?",
    "What did I learn this week?",
    "What topics did I study yesterday?",
    "kal maine kya seekha",
    "aaj maine kya padha",
)


@pytest.mark.parametrize("text", STARTED)
def test_a_question_about_what_was_started_is_the_started_paths(text):
    got = _when(text, TODAY)
    asked = chat_paths.parse(chat_study._cut(text, got), dated=bool(got))
    assert asked is not None and asked.mode == "started" and not asked.subject
    assert kind(text) == "paths"


@pytest.mark.parametrize("text", GOING)
def test_a_question_about_what_is_being_studied_is_the_going_paths(text):
    asked = chat_paths.parse(text)
    assert asked is not None and asked.mode == "current"
    assert kind(text) == "paths"


@pytest.mark.parametrize("text", EVERY)
def test_a_question_about_my_subjects_is_every_path(text):
    assert chat_paths.parse(text) == chat_paths.PathAsk("all")
    assert kind(text) == "paths"


@pytest.mark.parametrize("text", ONE)
def test_a_when_or_how_am_i_doing_question_names_one_path(text):
    asked = chat_paths.parse(text)
    assert asked is not None and asked.mode in ("when", "doing") and asked.subject
    assert kind(text) is None  # `kind` knows no vault: `path_kind` checks the name


@pytest.mark.parametrize("text", NOT_PATHS)
def test_a_topic_a_plan_or_a_recommendation_is_not_a_paths_question(text):
    assert kind(text) not in ("paths", "path")


def test_what_topics_did_i_study_lately_is_a_range_over_the_last_30_days(vault):
    assert kind("What topics did I study lately?") == "range"
    answer = chat_study.study_answer(vault, "What topics did I study lately?", None, TODAY)
    first = TODAY - timedelta(chat_paths.RECENT_DAYS - 1)
    assert answer is not None and answer.startswith("**")
    assert f"from {first.day} {first:%b} to 3 Dec" in answer


def test_no_paraphrase_that_must_not_route_by_meaning_is_a_paths_question(vault):
    for text, want in SPEC["paraphrases"]:
        if want == "none":
            assert kind(text) != "paths", text
            # "when did I last study hashing?" names no path of the vault
            assert chat_study.path_kind(vault, text, _when(text, TODAY), TODAY) is None, text


# ---- the owner's question, with and without the search model --------------------------------


@pytest.mark.parametrize("search", ["off", "fake"])
def test_what_did_i_start_to_learn_recently_lists_the_two_new_paths_newest_first(
    vault, monkeypatch, search
):
    if search == "fake":
        monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    out = reply(vault, "What did I start to learn recently?")
    assert out.startswith("**2 study paths** started in the last 30 days, newest first:")
    assert out.index("**History**") < out.index("**Politics**")  # 1 Dec, then 28 Nov
    assert "started 1 Dec" in out and "started 28 Nov" in out
    assert "1 of 3 steps done" in out
    assert "Data structures prep" not in out and "Intro to Python" not in out  # older paths
    assert "**Federalism** · taught 2 Dec" in out  # the concepts first taught in the window
    assert "Binary search" not in out  # taught in September
    assert not any(noise in out for noise in NOISE)
    assert "pages Keepfold's search found" not in out


def test_the_window_is_the_question_own_date_phrase_when_it_has_one(vault):
    out = reply(vault, "What did I begin studying last week?")  # 23 to 29 Nov
    assert "**1 study path** started from 23 Nov to 29 Nov" in out and "**Politics**" in out
    assert "History" not in out
    assert reply(vault, "What did I start to learn in March?") == (
        "Keepfold has no study path started from 1 Mar to 31 Mar."
    )


def test_what_am_i_learning_lists_the_going_paths_with_when_each_was_last_studied(vault):
    out = reply(vault, "What am I learning these days?")
    assert out.startswith("**3 study paths** going, newest first:")
    assert "last studied 3 Dec" in out and "Intro to Python" not in out  # a finished path


def test_my_subjects_lists_every_path_going_ones_first_and_not_a_bare_exam_path(vault):
    out = reply(vault, "What are my study paths?")
    assert out.startswith("**4 study paths**, going ones first:")
    assert out.index("Intro to Python") > out.index("Data structures prep")
    assert "finished" in out and "Coursework" not in out


def test_one_path_says_when_it_began_and_how_it_is_going(vault):
    out = reply(vault, "When did I start History?")
    assert out.startswith("You started **History** on 1 Dec.")
    out = reply(vault, "How am I doing in History?")
    assert "◐ Learning: **French Revolution**" in out and "Next step: **Industrial" in out
    assert "Politics" not in out


def test_a_when_question_about_no_path_is_not_taken_for_one(vault):
    assert not chat_study.names_path(vault, "When did I start Rust?", None, TODAY)
    assert chat_study.names_path(vault, "When did I start History?", None, TODAY)
    assert not reply(vault, "When did I start Rust?").startswith("You started")


def test_a_private_study_path_is_in_no_answer(vault):
    vault.create_note(
        "track",
        "secret-path",
        {
            "title": "Secret plan",
            "kind": "track",
            "status": "active",
            "date": "2026-12-02",
            "private": True,
        },
        "# Secret plan\n\n- [ ] Something\n",
    )
    assert "Secret plan" not in reply(vault, "What did I start learning lately?")


# ---- a question of only scaffold words --------------------------------------------------------


@pytest.mark.parametrize("search", ["off", "fake"])
def test_a_question_of_only_scaffold_words_lists_no_noise_and_offers_the_closest_answer(
    vault, monkeypatch, search
):
    if search == "fake":
        monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    out = reply(vault, "What did I do lately?")
    assert out.startswith(chat_study.NO_TOPIC)
    assert "**2 study paths** started in the last 30 days" in out
    assert not any(noise in out for noise in NOISE)


def test_a_question_with_a_topic_still_searches_it_and_lists_the_recent_ones_first(
    vault, monkeypatch
):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    out = reply(vault, "What did I write about politics recently?")
    assert out.startswith("No local model answered") and "Searched: newest first" in out
    assert "Federalism: reading notes" in out
    assert not any(noise in out for noise in NOISE)


# ---- by meaning, when no rule reads it ------------------------------------------------------

AXES = (("enrolled",), ("songs", "tracks"))


class KeywordEmbed:
    """Each text on one axis per keyword group it holds, else on a last "other" axis."""

    def __call__(self, texts):
        out = np.zeros((len(texts), len(AXES) + 1), dtype=np.float32)
        for k, t in enumerate(texts):
            words = set(t.lower().replace("?", "").split())
            hit = [i for i, group in enumerate(AXES) if words & set(group)]
            for i in hit or [len(AXES)]:
                out[k, i] = 1.0
        return out


def test_a_paths_question_no_rule_reads_is_routed_by_meaning_to_the_paths_answer(
    vault, monkeypatch
):
    monkeypatch.setattr(semantic, "_embedder", KeywordEmbed())
    text = "Which courses have I enrolled in?"  # no rule: "enrolled" is no start word
    assert kind(text) is None and chat.intent(vault, text) == "paths"
    out = reply(vault, text)
    assert out.startswith("**3 study paths** going") and "Politics" in out
    assert chat.intent(vault, "What is the capital of France?") is None


def test_the_intents_file_has_the_paths_examples_and_the_bars_are_unchanged():
    labels = json.loads(routing.INTENTS.read_text(encoding="utf-8"))
    assert len(labels["paths"]) >= 10
    assert routing.INTENT_BARS["BAAI/bge-small-en-v1.5"] == (0.87, 0.05)
    assert routing.INTENT_BARS["onnx-community/embeddinggemma-2-ONNX"] == (0.88, 0.05)


# ---- "when is my next test?": chat_pages' schedule answer ----------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "When is my next test?",
        "What is the upcoming exam?",
        "What exams are coming up?",
        "any tests ahead",
    ],
)
def test_a_question_about_the_next_test_is_answered_from_the_dated_assessments(vault, text):
    assert kind(text) is None  # a typed facts answer, not a study one
    out = reply(vault, text)
    assert '"Politics unit test" on ' in out and "10 Dec" in out and "in 7 days" in out


@pytest.mark.parametrize(
    "text", ["What is the next step?", "What is a unit test?", "my test score"]
)
def test_a_question_that_only_holds_the_word_test_is_not_a_schedule_question(vault, text):
    assert not reply(vault, text).startswith("You have")
