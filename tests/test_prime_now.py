"""W1-4: the next question skips imported placeholder grades and can prefer concepts, a goals
page with no `## Now` still primes a derived Goals line, and the profile line names the course
before an account handle."""

from datetime import UTC, datetime

import pytest

from keepfold import planner, prime
from keepfold.catalog import Catalog
from keepfold.events import EventLog, local_day
from keepfold.levels import ConceptState
from keepfold.prime import profile
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
NOW = datetime(2026, 11, 20, 12, tzinfo=UTC)


def _grade(v, concept, question, source="tutor"):
    EventLog(v).append(
        session="cli",
        kind="grade",
        source=source,
        now=datetime(2026, 1, 5, tzinfo=UTC),
        fields={"object": f"concept:{concept}", "verdict": "correct", "question": question},
    )


def _due(*concepts):
    return {c: ConceptState(c, "learning", next_due="2026-01-09") for c in concepts}


def test_imported_placeholder_grades_give_no_next_question(root_committed):
    v = Vault(root_committed)
    _grade(v, "two-pointers", "Imported hand-off score (hand-off line 7)", source="imported")
    _grade(v, "arrays-basics", "Any real text", source="imported")
    cat, day = Catalog.load(v), local_day(datetime.now(UTC))
    assert planner.last_questions(v) == {}
    assert planner.next_question(v, cat, _due("two-pointers", "arrays-basics"), day) is None
    _grade(v, "two-pointers", "Why does the window shrink?")  # a real question still counts
    assert planner.next_question(v, cat, _due("two-pointers"), day)["id"] == "two-pointers"


def test_next_question_prefers_a_concept_and_its_prerequisites(root_committed):
    v = Vault(root_committed)
    for c in ("arrays-basics", "two-pointers"):
        _grade(v, c, f"Question on {c}?")
    cat, day = Catalog.load(v), local_day(datetime.now(UTC))
    st = _due("arrays-basics", "two-pointers")
    st["two-pointers"].next_due = "2026-01-01"  # the more overdue one wins by default
    assert planner.next_question(v, cat, st, day)["id"] == "two-pointers"
    assert planner.next_question(v, cat, st, day, prefer={"nothing"})["id"] == "two-pointers"
    assert planner.next_question(v, cat, st, day, prefer={"arrays-basics"})["id"] == "arrays-basics"
    # a prerequisite counts as preferred too: it ties with its dependant, the older due wins
    st["arrays-basics"].next_due = "2025-12-31"
    st["two-pointers"].next_due = "2026-02-01"
    assert planner.next_question(v, cat, st, day, prefer={"two-pointers"})["id"] == "arrays-basics"


def _goals_block(root):
    parts, _ = prime.core(Vault(root), "hello there", [], NOW)
    return next((p for p in parts if p.startswith("## Goals\n")), None)


def test_a_goals_page_without_now_primes_a_derived_line(root_committed):
    (root_committed / "me").mkdir(exist_ok=True)
    goals = root_committed / "me" / "goals.md"
    goals.write_text("# My goals\n\n## Later\n- Write a game engine\n", encoding="utf-8")
    block = _goals_block(root_committed)
    assert "Test sprint" in block and "Acme" in block and "2026-11-20" in block
    assert "game engine" not in block
    assert "Test sprint" not in goals.read_text("utf-8")  # computed, never written
    goals.write_text("# My goals\n\n## Now\n- Run a half marathon\n", encoding="utf-8")
    block = _goals_block(root_committed)
    assert "half marathon" in block and "Test sprint" not in block  # a live Now line wins


def test_the_profile_names_the_course_before_a_handle(root_committed):
    (root_committed / "me" / "profile.md").write_text(
        "# Profile\n\n## Accounts\n- GitHub handle: octo-cat\n"
        "\n## Background\n- B.Tech CS, year 3\n",
        encoding="utf-8",
    )
    parts, _ = prime.core(Vault(root_committed), "hello there", [], NOW)
    profile = next(p for p in parts if p.startswith("## Profile\n"))
    assert profile.index("B.Tech") < profile.index("octo-cat")


def test_a_profile_summary_is_served_up_to_300_characters(root_committed):
    (root_committed / "me" / "profile.md").write_text(
        f"---\nsummary: {'x' * 400}\n---\n# Profile\n", encoding="utf-8"
    )
    text = profile.profile_summary(Vault(root_committed), "2026-11-20")
    assert text == "x" * 299 + "…"  # cut to 300 characters, the cut marked
