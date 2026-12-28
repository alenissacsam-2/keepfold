"""E2.13: the STN date-conflict lint. Synthetic notes only (tests/fixtures/dates_stn.jsonl)."""

import json
from pathlib import Path

import pytest
from test_home import _note

from keepfold import taint
from keepfold.lint import lint_report
from keepfold.lint_dates import conflicts
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
ROWS = [
    json.loads(x)
    for x in (Path(__file__).parent / "fixtures" / "dates_stn.jsonl")
    .read_text(encoding="utf-8")
    .splitlines()
]


def test_fixture_finds_every_planted_conflict_and_no_false_one():
    group = {r["id"]: r["group"] for r in ROWS}
    got = conflicts((r["id"], r["body"]) for r in ROWS)
    groups = [{group[p] for p in pages} for pages in got]
    assert all(len(g) == 1 and next(iter(g)).startswith("c") for g in groups)  # no false one
    assert set().union(*groups) == {f"c{i:02d}" for i in range(1, 11)}


@pytest.mark.parametrize(
    "bodies",
    [
        ["Exam is on 2026-03-10.", "Exam is on 10 March 2026."],  # same day, two forms
        ["Quiz is on Friday.", "Quiz is on Monday."],  # no anchor: no constraint
        ["Open day is on 12 Nov.", "Open day is on 14 Nov."],  # year-less: not read
        ["Camp is 1 month after test.", "Test is on 2026-01-10.", "Camp is on 2026-02-10."],
    ],
)
def test_consistent_dates_report_nothing(bodies):
    assert conflicts((f"p{i}", b) for i, b in enumerate(bodies)) == []


def test_a_note_can_disagree_with_itself():
    assert conflicts([("a", "Exam is on 2026-03-10. Exam is on 2026-03-12.")]) == [("a",)]


def test_lint_reports_the_conflict_and_escapes_ids(root):
    _note(root, "notes", "one", {"title": "One"}, "The exam is on 2026-03-10.\n")
    _note(root, "notes", "two", {"title": "Two"}, "The exam is on 2026-03-12.\n")
    with taint.pinned({"lint": {"date_conflicts": True}}):
        found = [f for f in lint_report(Vault(root))[0] if f["kind"] == "date_conflict"]
    assert len(found) == 1
    assert "[[" in found[0]["detail"]


def test_the_finding_is_off_by_default(root):
    _note(root, "notes", "one", {"title": "One"}, "The exam is on 2026-03-10.\n")
    _note(root, "notes", "two", {"title": "Two"}, "The exam is on 2026-03-12.\n")
    assert not [f for f in lint_report(Vault(root))[0] if f["kind"] == "date_conflict"]
