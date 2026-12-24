"""P1-08 small search fixes: the score-multiplier bound, identifiers that no page holds, and what a
recall says of its own index."""

import pytest
from conftest import FakeEmbed, note

from keepfold import semantic
from keepfold.mcp_server import Keepfold
from keepfold.semantic import fusion_table, page_weights
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

# The most any page's score can be multiplied by after the floors. Only `recency` is above 1
# (CURRENT_BOOST, +30%, for a "now" question); every other factor is a weight at or under 1.
MAX_MULTIPLIER = 1.3


def test_the_largest_possible_multiplier_stays_under_the_bound():
    weights = [
        page_weights.STALE_WEIGHT,
        page_weights.HUB_WEIGHT,
        page_weights.OVERDUE_WEIGHT,
        page_weights.FADED_WEIGHT,
        fusion_table.fusion().chat,
    ]
    assert all(w <= 1 for w in weights)  # a new weight above 1 needs a new bound here
    best = 1 + max(page_weights.RECENT_BOOST, page_weights.CURRENT_BOOST)
    assert best <= MAX_MULTIPLIER + 1e-9


@pytest.fixture
def brain(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", None)
    note(
        root,
        "notes/lab-sheet.md",
        "title: Lab sheet\ndate: 2026-03-04\n",
        "# Lab sheet\n\nRoll no 21CS045 submitted parse_config_v2 with notes.pdf attached.",
    )
    return Keepfold(Vault(root))


def test_an_identifier_no_page_holds_is_reported_a_held_one_is_not(brain):
    brain.keepfold_recall("lab")  # builds the index
    got = semantic.unmatched(brain.index, "21CS045 21CS054 parse_config_v2 parse_conf_v3 notes.pdf")
    assert got == ["21CS054", "parse_conf_v3"]
    assert semantic.unmatched(brain.index, "what did I submit") == []  # plain words are no ids


def test_recall_says_it_ran_keywords_only_without_the_model(brain):
    out = brain.keepfold_recall("lab sheet")
    assert out["index"] == {"arm": "keyword", "meaning_filled": None}


def test_recall_reports_how_much_of_the_meaning_index_is_filled(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    monkeypatch.setattr(semantic.vector_fill, "FILL_LATER", False)  # embed in the call
    note(root, "notes/car.md", "title: Car\n", "# Car\n\nMy vehicle is a car.")
    out = Keepfold(Vault(root)).keepfold_recall("vehicle")
    assert out["index"]["arm"] == "keyword + meaning"
    assert 0 < out["index"]["meaning_filled"] <= 1
