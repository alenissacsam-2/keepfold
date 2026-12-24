"""P1-08 small search fixes: the score-multiplier bound and identifiers that no page holds."""

import pytest
from conftest import note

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
