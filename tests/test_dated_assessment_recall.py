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


# "kal" is tomorrow or yesterday by tense (dates._kal): an exam that "is" tomorrow is the
# question's date, so the dated assessments lead without a "kab" (30 Dec 2026: prime said
# "Searched: <yesterday>" and listed no exam)
KAL = [  # prompt, the day it names (offset from today), whether the dated assessments lead
    ("kal pariksha hai", (1, 1), True),
    ("kal exam hai", (1, 1), True),
    ("कल परीक्षा है", (1, 1), True),
    ("کل امتحان ہے", (1, 1), True),
    ("parson interview hai", (2, 2), True),
    ("kal test tha", (-1, -1), False),
    ("kal kya padha", (-1, -1), False),
    ("कल क्या पढ़ा था", (-1, -1), False),
    ("کل امتحان تھا", (-1, -1), False),
    ("kal", (-1, 1), False),
]


@pytest.mark.parametrize(("prompt", "days", "lead"), KAL)
def test_kal_reads_by_tense_and_a_dated_exam_ahead_leads(prompt, days, lead):
    from datetime import date, timedelta

    from keepfold import query

    today = date(2026, 12, 5)
    q = query.parse(prompt, today)
    day = lambda n: (today + timedelta(days=n)).isoformat()  # noqa: E731
    assert q.when is lead
    if days[0] > 0:
        assert q.future and (q.lo, q.end) == (day(days[0]), day(days[1]))
    else:
        assert not q.future and (q.lo, q.hi) == (day(days[0]), min(day(days[1]), day(0)))


@pytest.mark.parametrize("query", ["kal pariksha hai", "कल परीक्षा है", "کل امتحان ہے"])
def test_prime_puts_tomorrows_exam_first_for_kal_pariksha_hai(vault, query):
    from datetime import date, timedelta

    note(
        vault,
        "4-knowledge/assessments/ds-viva.md",
        'id: "ds-viva"\ntitle: "DS viva"\n'
        f'date: "{(date.today() + timedelta(days=1)).isoformat()}"\nkind: "test"\n'
        'summary: "Viva tomorrow"\nexposed: true\noutcome: "pending"\n',
        "# DS viva\n\n## Notes",
    )
    got = Keepfold(Vault(vault)).keepfold_prime(query)
    related = got["context"].split("## Related")[1]
    assert related.index("[[ds-viva]]") < related.index("[[dsa-midterm]]")
    assert "Searched" not in got.get("explain", "")


@pytest.mark.parametrize("word", ["امتحان", "परीक्षा", "pariksha", "imtihan", "exam"])
def test_a_lone_kind_word_is_a_word_to_find_but_with_a_date_it_is_a_kind(word):
    from datetime import date

    from keepfold import query

    today = date(2026, 12, 5)
    assert not query.parse(word, today).bare
    assert query.parse(f"{word} yesterday", today).bare
