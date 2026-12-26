"""//pref, //fact and //forget typed in the app's Chat (B3-027), and the "Saved in this chat" Undo
(B2-022): the same save path and refusals as the prime hook, no model for a message of tag lines,
and an Undo that goes through the receipts route, never a deleted file."""

import pytest
from _app_helpers import app as app
from _app_helpers import call, chat_stream
from _app_helpers import embed as embed
from _app_helpers import fakes as fakes
from _app_helpers import llm as llm
from _app_helpers import unlocked as unlocked
from _app_helpers import vault as vault

from keepfold import prime_hook
from keepfold.chat import tag_turn

pytestmark = pytest.mark.usefixtures("home")


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("//pref: answers in tables", True),
        ("//pref: tables\n\n//fact: I study CS", True),
        ("  //forget: the old plan  ", True),
        ("//pref:", False),  # an empty tag saves nothing
        ("what is a heap?", False),
        ("//pref: tables\nand what is a heap?", False),  # a question goes to the model
        ("//off", False),
    ],
)
def test_only_tag_lines_are_a_tag_turn(text, want):
    assert tag_turn.only(text) is want


def _prefs(vault) -> str:
    page = vault / "me" / "preferences.md"
    return page.read_text(encoding="utf-8") if page.is_file() else ""


def test_a_tag_line_is_saved_with_no_model_and_shown_as_saved(app, unlocked, embed, llm, vault):
    code, _, ev = chat_stream(app, {"text": "//pref: answer in short tables"})
    assert code == 200
    assert [e["t"] for e in ev] == ["start", "saved", "text", "done"]
    saved = ev[1]["saved"]
    assert len(saved) == 1 and saved[0]["events"] and "saved to me/preferences" in saved[0]["say"]
    assert "answer in short tables" in _prefs(vault)
    assert llm.bodies == []  # no model was asked
    got = call(app, "GET", f"/api/chat/get?id={ev[-1]['id']}")[1]["messages"]
    assert [m["role"] for m in got] == ["user", "assistant"] and got[1]["saved"] == saved


def test_a_slow_turn_keepalive_does_not_reorder_the_events(app, unlocked, embed, llm, monkeypatch):
    from keepfold.app import server as srv

    monkeypatch.setattr(srv, "KEEPALIVE_S", 0.001)  # a wait line lands in every quiet moment
    ev = chat_stream(app, {"text": "//pref: answer in short tables"})[2]
    assert [e["t"] for e in ev] == ["start", "saved", "text", "done"]


def test_chat_refuses_a_tag_the_way_the_hook_does(app, unlocked, embed, llm, vault):
    text = "//pref: my token is sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789"
    hook = prime_hook._tags(vault, text)[1][0]  # the hook's own refusal is the reference
    ev = chat_stream(app, {"text": text})[2]
    saved = ev[1]["saved"]
    assert saved[0]["say"] == hook and saved[0]["events"] == []
    assert "sk-ant" not in _prefs(vault)


def test_undo_of_a_saved_line_goes_through_the_receipts_route(app, unlocked, embed, llm, vault):
    ev = chat_stream(app, {"text": "//pref: answer in short tables"})[2]
    events = ev[1]["saved"][0]["events"]
    code, out, _, _ = call(app, "POST", "/api/receipts/undo", {"events": events})
    assert code == 200 and out["undone"]
    assert "answer in short tables (rejected" in _prefs(vault)  # the line is Not me now


def test_a_question_with_a_tag_is_saved_and_still_answered(app, unlocked, embed, llm, vault):
    ev = chat_stream(app, {"text": "//fact: I study CS\nwhat is a heap?"})[2]
    kinds = [e["t"] for e in ev]
    assert kinds.index("start") < kinds.index("saved") < kinds.index("done")
    assert llm.bodies  # the model answered the question
    assert "I study CS" in (vault / "me" / "profile.md").read_text(encoding="utf-8")
    got = call(app, "GET", f"/api/chat/get?id={ev[-1]['id']}")[1]["messages"]
    assert got[1]["saved"][0]["events"]
