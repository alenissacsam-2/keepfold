"""`keepfold sync resolve`: the CLI around sync_resolve.resolve."""

import json

import pytest
from test_sync_resolve import add, copy_of, edit, heads, page, snapshot
from typer.testing import CliRunner

from keepfold.cli import app

pytestmark = pytest.mark.usefixtures("home")
runner = CliRunner()


def run(root, *args):
    return runner.invoke(app, ["sync", "resolve", *args, "--vault", str(root)])


def same_copy(root):
    cp = copy_of(root)
    cp.write_bytes((root / "notes/trip.md").read_bytes())
    return cp


def test_dry_run_changes_nothing_and_says_would_settle(root_committed):
    root = root_committed
    page(root)
    same_copy(root)
    before, n = snapshot(root), heads(root)
    r = run(root, "--dry-run")
    assert r.exit_code == 0, r.output
    assert "would settle" in r.output and "same 1" in r.output
    assert snapshot(root) == before and heads(root) == n


def test_a_real_run_removes_the_same_copy_and_prints_the_commit(root_committed):
    root = root_committed
    page(root)
    cp = same_copy(root)
    r = run(root)
    assert r.exit_code == 0, r.output
    assert "settled" in r.output and "same 1" in r.output and "commit " in r.output
    assert not cp.exists()


def test_json_has_the_keys(root_committed):
    root = root_committed
    page(root)
    same_copy(root)
    r = run(root, "--json", "--dry-run")
    assert r.exit_code == 0, r.output
    out = json.loads(r.output)
    assert set(out) == {"applied", "left", "counts", "commit", "dry_run"}
    assert out["dry_run"] is True and out["counts"]["same"] == 1


def test_no_copies_says_so(root_committed):
    r = run(root_committed)
    assert r.exit_code == 0 and "no sync conflict copies" in r.output


def test_a_left_conflict_copy_is_listed_with_why_and_stays(root_committed):
    root = root_committed
    page(root)
    edit(root, "notes/trip.md", "- item 1\n", "- item 1 mine\n")
    cp = copy_of(root, edit=lambda t: t.replace("- item 1\n", "- item 1 theirs\n"))
    r = run(root)
    assert r.exit_code == 0, r.output
    assert f"left notes/{cp.name}" in r.output and "conflict 1" in r.output
    assert cp.exists()


def test_merge_copy_is_settled(root_committed):
    root = root_committed
    page(root)
    edit(root, "notes/trip.md", "- item 1\n", "- item 1\n- mine\n")
    cp = copy_of(root, edit=lambda t: add(t, "- item 6", "- theirs"))
    r = run(root)
    assert r.exit_code == 0 and "(merge)" in r.output and not cp.exists()
