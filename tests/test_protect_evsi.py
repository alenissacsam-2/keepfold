"""The tail rule (planner.protect) and the ask gate's maths (planner.evsi). Made-up numbers and
the vault_mini fixture only."""

import shutil
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from keepfold import prep_prompt, taint
from keepfold.catalog import Catalog
from keepfold.levels import ConceptState
from keepfold.planner import evsi, protect
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
NOW = datetime(2026, 12, 1, 8, tzinfo=UTC)


def test_tail_is_the_mean_of_the_worst_sittings_and_sits_below_the_mean():
    safe = protect.tail([0.9, 0.9], [1, 1])
    shaky = protect.tail([0.9, 0.3], [1, 1])
    assert 0 < shaky < safe < 1
    assert protect.tail([1.0, 1.0], [1, 3]) == 1.0 and protect.tail([0.0], [1]) == 0.0
    assert protect.tail([], []) == 0.0 and protect.tail([0.5], [0]) == 0.0
    assert protect.tail([0.9, 0.3], [1, 1]) == protect.tail([0.9, 0.3], [1, 1])  # seeded
    assert protect.tail([0.5, 0.5], [1, 1], alpha=1.0) == pytest.approx(0.5, abs=0.05)


def test_the_tail_prefers_the_weak_heavy_concept_where_the_mean_cannot_tell():
    # equal mean lift (+0.4 recall x weight), but only the heavy weak one lifts the worst case
    recalls = {"heavy": 0.4, "light": 0.4}
    refreshed = {"heavy": 0.8, "light": 0.8}
    got = protect.choose(recalls, refreshed, {"heavy": 3, "light": 1}, budget=2)
    assert got["concepts"] == ["heavy"] and got["minutes"] == 2
    assert got["after"] > got["before"]


def test_choose_spends_the_budget_and_never_picks_a_useless_refresh():
    w = {"a": 1, "b": 1, "c": 1}
    low = {"a": 0.2, "b": 0.3, "c": 0.9}
    up = {"a": 0.9, "b": 0.9, "c": 0.9, "x": 0.9}
    assert len(protect.choose(low, up, w, budget=4)["concepts"]) == 2  # 2 min each
    assert protect.choose(low, up, w, budget=3)["minutes"] == 2
    assert protect.choose(low, {}, w)["concepts"] == []  # nothing can be refreshed
    assert protect.choose(low, {"c": 0.9}, w)["concepts"] == []  # c is already at 0.9
    assert protect.choose(low, up, w, budget=1)["concepts"] == []  # under one refresh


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


def _state(cid, days_ago):
    return ConceptState(
        cid, state="learning", stability=2.0, last_review=NOW - timedelta(days=days_ago)
    )


def test_the_line_names_the_concepts_and_the_minutes(root):
    cat = Catalog.load(Vault(root))
    states = {
        "two-pointers": _state("two-pointers", 6),
        "arrays-basics": _state("arrays-basics", 5),
    }
    text = protect.line(Vault(root), cat, states, _quiz(), NOW)
    day = (NOW + timedelta(days=3)).date()
    assert text.startswith(f"4 minutes now protects {day:%A}'s Arrays quiz: refresh ")
    assert "Two pointers" in text and "Arrays" in text


def test_no_line_when_nothing_is_graded_or_the_date_is_missing(root):
    cat, v = Catalog.load(Vault(root)), Vault(root)
    assert protect.line(v, cat, {}, _quiz(), NOW) is None  # nothing graded to refresh
    states = {"two-pointers": _state("two-pointers", 6)}
    assert protect.line(v, cat, states, {**_quiz(), "date": None}, NOW) is None
    assert protect.line(v, cat, states, _quiz(tests={"concept:nope": 1}), NOW) is None


def test_a_fresh_concept_gains_nothing_from_a_refresh(root):
    cat, v = Catalog.load(Vault(root)), Vault(root)
    fresh = replace(_state("two-pointers", 0), last_review=NOW)
    assert protect.line(v, cat, {"two-pointers": fresh}, _quiz(days=0), NOW) is None


def test_the_prep_prompt_carries_the_line_under_its_own_heading(root, monkeypatch):
    assert "## Protect" not in prep_prompt.build(Vault(root), NOW)  # no test, no line
    day = (NOW + timedelta(days=3)).date().isoformat()
    page = root / "assessments" / "quiz.md"
    page.write_bytes(
        f'---\nid: "quiz"\ntitle: "Quiz"\ndate: "{day}"\noutcome: "pending"\n'
        'tests: {"concept:two-pointers": 1.0}\n---\n# Quiz\n'.encode()
    )
    monkeypatch.setattr(protect, "line", lambda *a, **k: "4 minutes now protects it.")
    assert "## Protect" not in prep_prompt.build(Vault(root), NOW)  # off by default
    with taint.pinned({"prime": {"protect": True}}):
        assert "## Protect\n4 minutes now protects it." in prep_prompt.build(Vault(root), NOW)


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
