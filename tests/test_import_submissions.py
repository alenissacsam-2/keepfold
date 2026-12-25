"""`keepfold import submissions`: made-up LeetCode, HackerRank and generic exports become one
resource page per platform and dated grade evidence; re-import and dry run add nothing."""

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
FIX = Path(__file__).parent / "fixtures" / "submissions"
runner = CliRunner()


def _import(root, name, *extra):
    return runner.invoke(
        app, ["import", "submissions", str(FIX / name), "--vault", str(root), *extra]
    )


def _grades(root):
    return [e for e in EventLog(Vault(root)).iter_events() if e["kind"] == "grade"]


def _page(root, name):
    return next(root.rglob(name)).read_text("utf-8")


def test_leetcode_json_links_concepts_and_dates_the_evidence(root):
    r = _import(root, "leetcode.json")
    assert r.exit_code == 0, r.output
    assert "LeetCode: 4 submissions, 3 new evidence" in r.output
    assert "1 rows skipped" in r.output
    got = sorted((e["ts"][:10], e["object"], e["verdict"]) for e in _grades(root))
    assert got == [
        ("2026-01-01", "concept:two-pointers", "wrong"),
        ("2026-01-02", "concept:two-pointers", "correct"),
        ("2026-01-03", "concept:arrays-basics", "correct"),
    ]
    assert {e["source"] for e in _grades(root)} == {"imported"}
    page = _page(root, "leetcode-practice-imported.md")
    assert 'kind: "resource"' in page and "[[two-pointers]]" in page
    assert "Wrong Answer" in page and "Mystery" in page


def test_a_hostile_title_is_escaped_in_the_page(root):
    _import(root, "leetcode.json")
    page = _page(root, "leetcode-practice-imported.md")
    assert "<script>" not in page and "evil.example" not in page


def test_hackerrank_json(root):
    r = _import(root, "hackerrank.json")
    assert "HackerRank: 2 submissions, 2 new evidence" in r.output
    verdicts = {e["object"]: e["verdict"] for e in _grades(root)}
    assert verdicts == {"concept:arrays-basics": "correct", "concept:two-pointers": "wrong"}
    assert (root / "resources").exists() and _page(root, "hackerrank-practice-imported.md")


def test_generic_csv_matches_a_concept_by_title(root):
    r = _import(root, "generic.csv")
    assert "Coding: 2 submissions, 1 new evidence" in r.output and "1 with no concept" in r.output
    assert "Hard graph" in _page(root, "coding-practice-imported.md")


def test_unknown_shape_names_the_expected_columns(root):
    r = _import(root, "unknown.csv")
    assert r.exit_code != 0
    assert "Expected LeetCode" in r.output and "mood" in r.output
    assert _grades(root) == []


def test_reimport_adds_nothing(root):
    _import(root, "leetcode.json")
    before = (len(_grades(root)), _page(root, "leetcode-practice-imported.md"))
    r = _import(root, "leetcode.json")
    assert "0 new evidence, 3 already imported" in r.output
    assert (len(_grades(root)), _page(root, "leetcode-practice-imported.md")) == before


def test_dry_run_writes_nothing(root, tmp_path):
    shutil.rmtree(root / ".keepfold", ignore_errors=True)
    r = _import(root, "leetcode.json", "--dry-run")
    assert "3 new evidence" in r.output and "dry run" in r.output.lower()
    assert _grades(root) == []
    assert not list(root.rglob("leetcode-practice-imported.md"))


def test_imported_passes_never_make_a_concept_solid(root):
    from keepfold import levels, planner

    _import(root, "leetcode.json")
    v = Vault(root)
    states, _ = planner.current_states(v, "2026-06-01")
    assert levels.label(states["two-pointers"]) != "Solid"
