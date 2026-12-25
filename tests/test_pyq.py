"""Previous-year papers (keepfold.pyq): the reader, the dry run, the keyed writes and Review."""

import json
import shutil
from pathlib import Path

import pytest
from _app_helpers import _serve, call
from typer.testing import CliRunner

from keepfold import pyq
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
runner = CliRunner()
FIXTURES = Path(__file__).parent / "fixtures"
PAPER = """# 2023
## Two pointers
1. Why do two pointers work on a sorted array? [5 marks]
   Give an example.
- Reverse an array in place (2m)

## 2022
Q3. What is an array?
"""
CSV = (
    "question,year,subject,marks\n"
    '"Define arrays, briefly",2021,Arrays basics,3\n'
    "Why two pointers?,2020,,\n"
)


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    (r / ".keepfold").mkdir()
    return r


def test_a_list_reads_year_subject_marks_and_wrapped_lines():
    got = pyq.parse(PAPER)
    assert [(q.year, q.subject, q.marks) for q in got] == [
        ("2023", "Two pointers", "5"),
        ("2023", "Two pointers", "2"),
        ("2022", "Two pointers", ""),  # a subject heading stays until the next one
    ]
    assert got[0].text == "Why do two pointers work on a sorted array? Give an example."
    assert got[1].text == "Reverse an array in place"  # (2m) is marks too
    assert got[0].asked().startswith("[2023 · Two pointers · 5 marks] Why do")


def test_a_csv_with_a_question_column_is_read_by_name():
    got = pyq.parse(CSV)
    assert [(q.text, q.year, q.subject, q.marks) for q in got] == [
        ("Define arrays, briefly", "2021", "Arrays basics", "3"),
        ("Why two pointers?", "2020", "", ""),
    ]


def test_a_subject_picks_its_concept_else_the_default(root):
    v = Vault(root)
    found, skipped = pyq.plan(v, pyq.parse(CSV), concept="two-pointers", year="", subject="")
    assert [c for c, _ in found] == ["arrays-basics", "two-pointers"] and not skipped
    found, skipped = pyq.plan(v, pyq.parse(CSV), concept=None, year="", subject="")
    assert [c for c, _ in found] == ["arrays-basics"] and "no concept for subject" in skipped[0]
    with pytest.raises(Exception, match="No concept named"):
        pyq.plan(v, [], concept="nope", year="", subject="")


def test_a_default_year_and_subject_fill_only_what_a_row_lacks(root):
    found, _ = pyq.plan(
        Vault(root), pyq.parse(CSV), concept="two-pointers", year="1999", subject="Maths"
    )
    assert [q.year for _, q in found] == ["2021", "2020"]
    assert found[1][1].subject == "Maths"


def test_apply_is_idempotent(root):
    v = Vault(root)
    found, _ = pyq.plan(v, pyq.parse(PAPER), concept=None, year="", subject="")
    assert pyq.apply(v, found) == (3, 0, [])
    assert pyq.apply(v, found) == (0, 3, [])


def test_every_question_of_a_paper_is_in_review_and_grading_one_leaves_the_rest(root):
    v = Vault(root)
    found, _ = pyq.plan(v, pyq.parse(PAPER), concept=None, year="", subject="")
    pyq.apply(v, found)  # three questions on two-pointers; the concept is not even due
    srv, served = _serve(root)
    try:
        got = call(served, "GET", "/api/study/review")[1]
        assert got["due"] == 3 and len(got["cards"]) == 3
        assert [c["id"].startswith("pyq:") for c in got["cards"]] == [True] * 3
        assert [("2023" in c["question"], "2022" in c["question"]) for c in got["cards"]] == [
            (True, False),
            (True, False),
            (False, True),
        ]  # the order of the paper
        first = got["cards"][0]["id"]
        assert call(served, "POST", "/api/study/review", {"id": first, "rating": 3})[1] == {
            "recorded": True,
            "due": 2,
        }
        left = call(served, "GET", "/api/study/review")[1]
        assert [c["id"] for c in left["cards"]] == [c["id"] for c in got["cards"][1:]]
        assert call(served, "POST", "/api/study/review", {"id": first, "rating": 3})[0] == 404
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_secret_in_a_question_is_refused_not_fatal(root):
    v = Vault(root)
    paper = "## Two pointers\n- What is AKIAIOSFODNN7EXAMPLE used for?\n- A fine question\n"
    found, _ = pyq.plan(v, pyq.parse(paper), concept=None, year="", subject="")
    added, _, refused = pyq.apply(v, found)
    assert added == 1 and len(refused) == 1


def test_the_command_dry_runs_then_writes(root, tmp_path):
    f = tmp_path / "paper.md"
    f.write_bytes(PAPER.encode())
    base = ["sheet", "pyq", str(f), "--vault", str(root)]
    before = len(list(EventLog(Vault(root)).iter_events()))
    out = runner.invoke(app, base)
    assert out.exit_code == 0 and "3 questions (dry run" in out.output
    assert len(list(EventLog(Vault(root)).iter_events())) == before
    out = runner.invoke(app, [*base, "--yes", "--json"])
    assert json.loads(out.stdout)["added"] == 3
    out = runner.invoke(app, [*base, "--yes", "--json"])
    assert json.loads(out.stdout)["already"] == 3
