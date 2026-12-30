"""A student's "when is my exam" finds the dated assessment with no meaning model (lexical only):
the kind words and the date are searchable and a when-question about exams lifts the assessment
pages, soonest future first (found 30 Dec 2026: "pariksha kab hai" found nothing)."""

import pytest
from conftest import note

from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

QUERIES = ["pariksha kab hai", "exam kab hai", "my upcoming test date", "परीक्षा कब है"]


@pytest.fixture
def vault(root):
    note(
        root,
        "4-knowledge/assessments/dsa-midterm.md",
        'id: "dsa-midterm"\ntitle: "DSA midterm"\ndate: "2027-01-20"\nkind: "test"\n'
        'summary: "Midterm on searching and trees"\nexposed: true\noutcome: "pending"\n',
        "# DSA midterm\n\n## Notes",
    )
    note(
        root,
        "4-knowledge/assessments/dsa-quiz-old.md",
        'id: "dsa-quiz-old"\ntitle: "DSA quiz"\ndate: "2020-01-20"\nkind: "quiz"\n'
        'summary: "Old quiz"\nexposed: true\noutcome: "pending"\n',
        "# DSA quiz\n\n## Notes",
    )
    note(
        root,
        "2-wants/tracks/dsa-exam-prep.md",
        'id: "dsa-exam-prep"\ntitle: "DSA exam prep"\nkind: "track"\nsubject: "Data Structures"\n'
        'summary: "Prep for DSA midterm"\n',
        "# DSA exam prep\n\n## Searching\n- [ ] [[binary-search]] Binary search\n",
    )
    return root


@pytest.mark.parametrize("query", QUERIES)
def test_when_is_my_exam_finds_the_dated_assessment_first(vault, query):
    got = Keepfold(Vault(vault)).keepfold_recall(query)
    assert [h["id"] for h in got["hits"]][:1] == ["dsa-midterm"], got["hits"]


def test_the_one_still_ahead_leads_then_the_past_ones_newest_first(vault):
    got = Keepfold(Vault(vault)).keepfold_recall("exam kab hai")
    assert [h["id"] for h in got["hits"]][:3] == ["dsa-midterm", "acme-oa-2026", "dsa-quiz-old"]


def test_a_question_that_asks_no_when_is_not_lifted(vault):
    got = Keepfold(Vault(vault)).keepfold_recall("DSA exam prep")
    assert got["hits"][0]["id"] == "dsa-exam-prep"


def test_a_bare_final_is_not_an_exam_word():
    """'final' is everyday English ("my final draft"); only 'finals' names the exams."""
    from datetime import date

    from keepfold import query

    today = date(2026, 12, 30)
    assert query.parse("my final draft last week", today).kind is None
    assert query.parse("finals next week", today).kind == "assessment"
