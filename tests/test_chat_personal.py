"""The personal-questions bench: what was done, studied, watched, visited and liked, asked of a
made-up vault (fixtures/chat_personal.json) through `chat.reply` with no chat model, in
English, Hindi and Malayalam. Each answer is right, an honest "nothing" (abstained) or WRONG; a
wrong answer (a fact not true of the fixture, or items that do not answer the question) fails
the bench. Run with the search model off and with a fake one on; no model is loaded."""

import json
import os
import re
import threading
from datetime import date, datetime

import numpy as np
import pytest
from conftest import FakeEmbed

from keepfold import ask, chat, chat_eval, life_sources, localllm, semantic, sources, taint

pytestmark = pytest.mark.usefixtures("home")
SPEC = json.loads(
    (chat_eval.Path(__file__).parent / "fixtures" / "chat_personal.json").read_text(
        encoding="utf-8"
    )
)
TODAY = date.fromisoformat(SPEC["meta"]["today"])
ALL_ON = {"notes": True, "chats": True, "browsing": True, "private": True}
# an honest "nothing": Keepfold's own no-data lines, the search's, or no search model at all
NOTHING = re.compile(
    r"^(?:I couldn't find that in Keepfold|Keepfold has nothing|Keepfold has no "
    r"study (?:recorded|path)|No (?:\w+ )?videos you watched|No sites are stored|No liked "
    r"songs)"
)


@pytest.fixture
def bench(tmp_path):
    """The made-up vault, with Spotify's liked songs imported as the importer writes them."""
    with taint.pinned(SPEC["meta"]["config"]):
        v = chat_eval.build(tmp_path / "vault", SPEC)
        lib = tmp_path / "spotify" / "YourLibrary.json"
        lib.parent.mkdir()
        lib.write_text(json.dumps({"tracks": SPEC["liked"]["tracks"]}), encoding="utf-8")
        t = datetime.fromisoformat(SPEC["liked"]["mtime"] + "T12:00").timestamp()
        os.utime(lib, (t, t))  # the page's date: the file's, as Spotify gives none
        sources.run(v, life_sources.spotify_source(lib.parent))
        yield v
    chat_eval.forget(v.root)


def ask_chat(v, text: str) -> tuple[str, list]:
    events: list = []
    with taint.pinned(SPEC["meta"]["config"]):
        chat.reply(
            v,
            None,
            text,
            None,
            events.append,
            threading.Event(),
            dict(chat.get_settings({}), sources=ALL_ON),
            today=TODAY,
        )
    out = ""
    for e in events:
        if e["t"] in ("tok", "text"):
            out = (out if e["t"] == "tok" else "") + e["s"]
    return out.strip(), events


def judge(q: dict, answer: str, events: list) -> str:
    """right, abstained or wrong. An err (no search model) or a NOTHING line abstains; an
    answer must hold every `has` term and no `not` term."""
    if any(e["t"] == "err" for e in events) or NOTHING.match(answer):
        return "right" if q["expect"] == "abstain" else "abstained"
    if q["expect"] == "abstain":
        return "wrong"  # it answered a question the fixture holds no answer to
    ok = all(chat_eval.has(t, answer) for t in q.get("has", [])) and not any(
        chat_eval.has(t, answer) for t in q.get("not", [])
    )
    return "right" if ok else "wrong"


def run_bench(v) -> dict:
    rows = []
    for q in SPEC["questions"]:
        answer, events = ask_chat(v, q["q"])
        rows.append({**q, "answer": answer, "got": judge(q, answer, events)})
    return {k: sum(r["got"] == k for r in rows) for k in ("right", "abstained", "wrong")} | {
        "rows": rows
    }


def _report(r: dict) -> str:
    bad = [
        f"  {x['id']} {x['got']}: {x['q']!r} -> {' '.join(x['answer'].split())[:300]!r}"
        for x in r["rows"]
        if x["got"] != ("right")
    ]
    return f"right {r['right']}, abstained {r['abstained']}, WRONG {r['wrong']}\n" + "\n".join(bad)


@pytest.mark.parametrize("search", ["off", "fake"])
def test_personal_questions_bench_has_no_wrong_answer(bench, monkeypatch, search):
    if search == "fake":
        monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    r = run_bench(bench)
    assert len(SPEC["questions"]) >= 40
    assert r["wrong"] == 0, _report(r)
    # with the search model the questions answered by passages are answered too (but not a
    # `semantic_only` one: the fake model cannot find it); without it they abstain (Chat says
    # the search model is missing), never a wrong list
    want = {
        x["id"]
        for x in r["rows"]
        if not x.get("search") or (search == "fake" and not x.get("semantic_only"))
    }
    assert all(x["got"] == "right" for x in r["rows"] if x["id"] in want), _report(r)


# ---- by meaning, when no rule routes: a keyword fake stands in for the search model -----------

AXES = (("clips", "videos", "watched"), ("songs", "tracks"), ("spend", "recap"))


class KeywordEmbed:
    """Each text on one axis per keyword group it holds, else on a last "other" axis."""

    def __call__(self, texts):
        out = np.zeros((len(texts), len(AXES) + 1), dtype=np.float32)
        for k, t in enumerate(texts):
            words = set(re.findall(r"\w+", t.lower()))
            hit = [i for i, group in enumerate(AXES) if words & set(group)]
            for i in hit or [len(AXES)]:
                out[k, i] = 1.0
        return out


def test_a_question_no_rule_routes_is_routed_by_meaning_only_clear_of_the_bars(bench, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", KeywordEmbed())
    assert chat.intent(bench, "Any clips I opened?") == "watch"  # no rule reads "clips"
    assert chat.intent(bench, "What is the capital of France?") is None  # "none" wins
    assert chat.intent(bench, "clips or songs?") is None  # two intents tie: under the margin
    answer, events = ask_chat(bench, "Any clips I opened?")
    assert [e["model"] for e in events if e["t"] == "start"] == ["Keepfold"]
    assert "Binary search in 10 minutes" in answer and "Hash tables explained" in answer
    answer, _ = ask_chat(bench, "How did I spend yesterday?")  # a digest needs its own dates
    assert answer.startswith("**Your day** on 2 Dec") and "stackoverflow.com" in answer
    answer, _ = ask_chat(bench, "How did I spend my time?")  # no dates: the search
    assert not answer.startswith("**Your")
    monkeypatch.setattr(semantic, "_embedder", None)
    assert chat.intent(bench, "Any clips I opened?") is None  # no search model: rules only


def test_the_bars_are_per_model_and_strict_for_an_unknown_one():
    assert max(chat.INTENT_BARS.values()) <= chat.INTENT_BAR
    assert all(m >= 0.05 for _, m in chat.INTENT_BARS.values())
    labels = json.loads(chat.INTENTS.read_text(encoding="utf-8"))
    assert set(labels) == {"digest", "range", "paths", "watch", "sites", "likes", "none"}


# ---- the no-model line --------------------------------------------------------------------


def test_the_no_model_line_says_why_and_offers_one_action(monkeypatch, tmp_path):
    def find():  # the app's lookup, never called for a data answer
        raise AssertionError("not called")

    runner = localllm.Runner("openai", "http://127.0.0.1:1234", "qwen3.5-2b")
    assert chat.model_off(None, None) is None and chat.model_off(runner, runner) is None
    with taint.pinned({}):
        assert chat.model_off(find, find) == {"say": chat.MODEL_OFF, "act": "on"}
    up = {"localllm": {"enabled": True, "runner": "lmstudio", "model": "qwen3.5-2b"}}
    monkeypatch.setattr(localllm, "status", lambda config=None, lms=False: {"runner": None})
    monkeypatch.setattr(localllm, "_lms_exe", lambda cfg: tmp_path / "lms.exe")
    with taint.pinned(up):
        assert chat.model_off(find, find) == {
            "say": chat.MODEL_DOWN.format(name="LM Studio"),
            "act": "lms",
            "model": "qwen3.5-2b",
        }
        assert chat.model_off(find, runner) is None  # the turn found a model
    monkeypatch.setattr(localllm, "_lms_exe", lambda cfg: None)  # no lms: no button
    with taint.pinned(up):
        assert chat.model_off(find, None) == {"say": chat.MODEL_DOWN.format(name="The local model")}
    monkeypatch.setattr(localllm, "status", lambda config=None, lms=False: {"runner": runner})
    with taint.pinned(up):
        assert chat.model_off(find, find) is None  # running, though this answer needed none


def test_a_data_answer_carries_the_line_and_the_search_results_drop_their_own(bench, monkeypatch):
    def find():
        return None  # nothing answers

    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    for text in ("What did I do yesterday?", "What did I ask ChatGPT today?"):
        events: list = []
        with taint.pinned({**SPEC["meta"]["config"], "localllm": {"enabled": False}}):
            chat.reply(
                bench,
                None,
                text,
                find,
                events.append,
                threading.Event(),
                dict(chat.get_settings({}), sources=ALL_ON),
                today=TODAY,
            )
        (src,) = [e for e in events if e["t"] == "src"]
        said = "".join(e["s"] for e in events if e["t"] == "tok")
        assert src["model_off"] == {"say": chat.MODEL_OFF, "act": "on"}
        assert "No local model answered" not in said  # one line says it, not two
    assert said.startswith(ask.FOUND.format(why=""))
    msgs = chat.load(bench, events[0]["id"])
    assert "model_off" not in msgs[-1]  # it holds for now, so it is never saved


# ---- the search results with no model ----------------------------------------------------------


def test_results_skip_noise_and_navigation_lines():
    found = [
        {
            "path": "journal/2026-12-01.md",
            "title": "Journal 2026-12-01",
            "kind": "note",
            "day": "2026-12-01",
            "text": "Journal 2026-12-01\nUp: [[2026-12]]\n\n## Log\n- 09:00 Revised heaps.",
        },
        {
            "path": "notes/push.md",
            "title": "Push 0.6.2 today",
            "kind": "note",
            "day": "2026-11-26",
            "text": "Pushed it.",
            "noise": True,
        },
    ]
    out = ask.results(found, "what did I revise on 1 Dec?", TODAY)
    assert "Revised heaps" in out and "Up:" not in out and "Push 0.6.2" not in out
    assert [p["title"] for p in found] == ["Journal 2026-12-01"]
    none = ask.results(
        found[1:],
        "what did I push today?",
        TODAY,
        sources={"notes": True, "chats": False, "browsing": True},
    )
    assert (
        none == "I couldn't find that in Keepfold.\nLooked in your notes and browsing.\n"
        "Searched: 3 Dec 2026"
    )
