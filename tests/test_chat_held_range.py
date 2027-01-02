"""Chat's date questions find what was TRUE in the range (a claim's valid time), not only pages
written in it (event time): "what was my rent in March" finds the 18,000 line that held from
10 Jan to 1 Apr 2026, though me/profile was only written in January and April."""

# ruff: noqa: F811  (fixtures taken as arguments)
import pytest
from _chat_helpers import _turn, stream  # noqa: F401  (fixture)
from conftest import FakeEmbed
from test_demo_three_answers import demo  # noqa: F401  (fixture: rent 18,000 -> 21,000 on 1 Apr)

from keepfold import semantic
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home", "relayed_yes_counts")


def _ask(demo, stream, monkeypatch, text):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    s = stream("ollama", ["Your rent was 18,000 [1]."])
    return _turn(Vault(demo.root), None, text, s.runner())[1]


def test_a_past_month_finds_the_claim_that_held_then(demo, stream, monkeypatch):
    ev = _ask(demo, stream, monkeypatch, "what was my rent in March")
    said = " ".join(str(e.get("s", "")) for e in ev)
    assert "has nothing" not in said, ev
    src = next(e for e in ev if e["t"] == "src")
    assert any(p["path"].endswith("me/profile.md") for p in src["sources"] + src["searched"]), src


def test_a_month_before_the_claim_began_still_has_nothing(demo, stream, monkeypatch):
    ev = _ask(demo, stream, monkeypatch, "what was my rent in November 2025")
    assert any("has nothing" in str(e.get("s", "")) for e in ev), ev
