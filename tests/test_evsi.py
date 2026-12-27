"""The ask gate's maths (planner.evsi). Made-up numbers and the vault_mini fixture only."""

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from keepfold.catalog import Catalog
from keepfold.planner import evsi
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
NOW = datetime(2026, 12, 1, 8, tzinfo=UTC)


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(Path(__file__).parent / "fixtures" / "vault_mini", r)
    (r / ".keepfold").mkdir()
    return r


def _quiz(days=3, tests=None):
    day = (NOW + timedelta(days=days)).date().isoformat()
    return {
        "id": "quiz",
        "title": "Arrays quiz",
        "date": day,
        "tests": tests or {"concept:two-pointers": 0.6, "concept:arrays-basics": 0.4},
    }


def test_value_is_what_a_perfect_answer_wins_back():
    assert evsi.value(0.5, 4) == 2 and evsi.value(0.1, 4) == pytest.approx(0.4)
    assert evsi.value(0.0, 9) == 0 and evsi.value(1.0, 9) == 0  # nothing to learn


def test_worth_asking_needs_a_stake_that_beats_the_interruption():
    assert not evsi.worth_asking(0)  # the answer re-ranks nothing
    assert evsi.worth_asking(1)
    assert not evsi.worth_asking(1, p=0.05)  # near sure already
    assert not evsi.worth_asking(1, cost=1.0)


def test_stake_counts_the_known_concepts_a_test_names(root):
    cat = Catalog.load(Vault(root))
    assert evsi.stake(cat, {}) == 0 and evsi.stake(cat, None) == 0
    assert evsi.stake(cat, {"concept:nope": 1}) == 0
    assert evsi.stake(cat, _quiz()["tests"]) == 2
