"""Chat in the question's language: the model is told to answer in it, the fixed no-model lines
have hi and ml entries, rollup pages never answer, person pages are found by meaning, and a
silent model leaves the passages it read, not an error."""
# ruff: noqa: F811  (the helper module's fixtures are taken as arguments)

import pytest
from _chat_helpers import Silent, _turn, stream, vault  # noqa: F401  (fixtures)
from conftest import FakeEmbed, note

from keepfold import ask, askfile, i18n, semantic
from keepfold.chat import turn_words
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

# every fixed line Chat says with no model reading, in English (the i18n keys)
NO_MODEL_LINES = [
    turn_words.NO_ANSWER,
    turn_words.SAID_NOTHING,
    turn_words.NO_SEARCH_MODEL,
    *turn_words.PARTIAL.values(),
    ask.NO_MODEL,
    ask.SHOWN,
    ask.FOUND,
    ask.SHOWN_NONE,
    askfile.NO_MODEL,
    askfile.LOCAL_ONLY,
    askfile.NO_MATCH,
]


def test_the_model_is_told_to_answer_in_the_questions_language(vault, stream):
    s = stream("ollama", ["Engines [1]."])
    _turn(vault, None, "car motor", s.runner())
    system = s.bodies[0]["messages"][0]["content"]
    assert "Answer in the language of the user's question" in system


@pytest.mark.parametrize("code", ["hi", "ml"])
def test_every_no_model_line_has_a_translation_with_its_placeholders(code):
    table = i18n._read(i18n.DIR / f"{code}.json")
    for line in NO_MODEL_LINES:
        got = table.get(line)
        assert got and got != line, line
        assert sorted(i18n._PLACEHOLDER.findall(got)) == sorted(i18n._PLACEHOLDER.findall(line))


def test_chat_says_its_fixed_lines_in_the_app_language(vault, stream, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    monkeypatch.setattr(ask, "_passages", lambda *a, **k: [])
    s = stream("ollama", ["never asked"])
    _, ev = _turn(vault, None, "the moon", s.runner())
    said = [e["s"] for e in ev if e["t"] == "tok"]
    assert said == [i18n.t(turn_words.NO_ANSWER)] and said[0] != turn_words.NO_ANSWER
    _, ev = _turn(vault, None, "car motor", None)  # no model, nothing found: that line in hi
    assert "Keepfold में नहीं मिला" in "".join(e["s"] for e in ev if e["t"] == "tok")


def test_a_silent_model_leaves_the_passages_it_read(vault):
    s = Silent(["</think>"], ["<|eot_id|>"])
    try:
        _, ev = _turn(vault, None, "car motor", s.runner())
    finally:
        s.close()
    text = "".join(e["s"] for e in ev if e["t"] == "tok")
    assert "gave no answer" in text and "Engines" in text
    assert ev[-2]["sources"] and ev[-2]["certainty"] == "thin"


def test_a_rollup_page_is_never_an_answer_source(vault):
    note(
        vault.root,
        "rollups/rollup-2026-11.md",
        "kind: rollup\ntitle: November 2026\n",
        "# November 2026\n\nCar motor engines, 3 notes written.",
    )
    paths = [p["path"] for p in ask._passages(vault, "car motor engines", 10)]
    assert "notes/engines.md" in paths
    assert not [p for p in paths if p.startswith("rollups/")]


@pytest.mark.parametrize("private", [False, True])
def test_a_person_page_is_found_by_meaning(root, monkeypatch, private):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    note(
        root,
        "people/ravi.md",
        f"kind: person\ntitle: Ravi\nrelation: friend\nprivate: {str(private).lower()}\n",
        "# Ravi\n\nHe repairs the automobile motor.",
    )
    sources = {"private": True} if private else {}
    got = ask._passages(Vault(root), "who fixes my car", 5, sources=sources)
    assert [p["path"] for p in got] == ["people/ravi.md"]
