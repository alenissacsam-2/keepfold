# ruff: noqa: F401, F811  (path_vault is the test_paths fixture, imported to be used)
"""The learning paths on the CLI and the MCP tools: `keepfold paths`, the plan list after a test
result, the Plans lines of keepfold_context and the `path` of a track row in keepfold_find. Uses
the vault of tests/test_paths.py."""

import json
import shutil
from datetime import date

import pytest
from conftest import run
from test_paths import root as path_vault  # the fixture
from typer.testing import CliRunner

from keepfold.cli import app
from keepfold.cli.paths import _next_test

pytestmark = pytest.mark.usefixtures("home")
runner = CliRunner()


def cli(*args):
    r = runner.invoke(app, [str(a) for a in args])
    assert r.exit_code == 0, r.output
    return r.output


def test_paths_lists_one_line_per_path(path_vault):
    out = cli("paths", "--vault", path_vault).splitlines()
    placement = next(line for line in out if line.startswith("placement:"))
    assert "Placement prep" in placement and "phase 2" in placement
    assert "steps 0 done, 0 left" not in placement and "Solid of" in placement
    assert len(out) == len({line.split(":")[0] for line in out})


def test_one_path_in_detail_names_phases_and_companies(path_vault):
    out = cli("paths", "placement", "--vault", path_vault)
    assert "Phases:" in out and "<- you are here" in out
    assert "Company Acme" in out and "Company Globex" in out
    assert "Solid of" in out


def test_paths_json_and_unknown_id(path_vault):
    rows = json.loads(cli("paths", "--json", "--vault", path_vault))
    assert {"id", "title", "status", "steps", "concepts", "next_test"} <= set(rows[0])
    r = runner.invoke(app, ["paths", "nope", "--vault", str(path_vault)])
    assert r.exit_code == 1 and "No learning path 'nope'" in r.output


def test_a_vault_with_no_paths_says_so(tmp_path):
    from conftest import FIXTURES

    v = tmp_path / "v"
    shutil.copytree(FIXTURES / "vault_mini", v)
    for f in (v / "tracks").glob("*.md") if (v / "tracks").is_dir() else ():
        f.unlink()
    for d in ("applications", "assessments"):
        shutil.rmtree(v / d, ignore_errors=True)
    assert "No learning paths yet" in cli("paths", "--vault", v)


def test_next_test_is_the_soonest_pending_one_ahead():
    tests = {
        "a": {"id": "a", "title": "A", "company": None, "kind": None, "date": "2026-12-01"},
        "b": {"id": "b", "title": "B", "company": None, "kind": None, "date": "2026-12-30"},
        "c": {"id": "c", "title": "C", "company": None, "kind": None, "date": "2026-12-24"},
    }
    for t in tests.values():
        t["outcome"] = "pending"
    path = type("P", (), {"tests": ["a", "b", "c"]})
    assert _next_test(path, tests, date(2026, 12, 21)) == "C (2026-12-24)"


def test_plan_line_after_a_result_names_the_path(path_vault):
    async def body(call):
        out = await call(
            "keepfold_log",
            {
                "kind": "assessment_result",
                "payload": {
                    "company": "Acme",
                    "assessment_kind": "oa",
                    "date": "2026-12-20",
                    "outcome": "taken",
                },
            },
        )
        assert "(Placement prep, phase" in out["next"]

    run(path_vault, body)


def test_context_groups_plans_by_path_and_find_rows_carry_the_path(path_vault):
    async def body(call):
        ctx = (await call("keepfold_context", {"scope": "projects"}))["context"]
        assert "- Placement prep: [[placement-phase-2-sprint]]" in ctx
        assert "- Political mind master syllabus: [[political-syllabus]]" in ctx
        hits = (await call("keepfold_find", {"kind": "track"}))["hits"]
        assert hits and all(h["path"] for h in hits)
        assert {h["path"] for h in hits if h["id"].startswith("placement")} == {"placement"}

    run(path_vault, body)
