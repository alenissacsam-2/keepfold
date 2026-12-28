"""The `keepfold toolkit` commands through the CLI: scan, list, tag, decline, taste, report.
Path.home is the fixture home under tmp_path, so nothing reads or writes the real ~/.claude or
~/.keepfold."""

import json
from pathlib import Path

import pytest
from toolkit_battery import copy_home
from typer.testing import CliRunner

from keepfold.cli import app
from keepfold.toolkit import store
from keepfold.vault import Vault


@pytest.fixture
def toolkit_home(tmp_path, monkeypatch):
    h = copy_home(tmp_path / "thome")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: h))
    assert Path.home().resolve().is_relative_to(tmp_path.resolve())
    return h


def cli(root, *args, ok=True):
    r = CliRunner().invoke(app, ["toolkit", *args, "--vault", str(root)])
    assert (r.exit_code == 0) is ok, r.output
    return r.output


def scanned(root):
    cli(root, "scan")
    return store.load(Vault(root))


def test_scan_then_list_counts_the_fixture_skills(root, toolkit_home):
    out = cli(root, "scan")
    assert "116 skills" in out and "116 added" in out
    listed = json.loads(cli(root, "list", "--json"))
    assert len(listed["skills"]) == 116
    assert len(cli(root, "list").strip().splitlines()) == 116


def test_tag_sets_kinds_and_list_shows_them(root, toolkit_home):
    scanned(root)
    assert "caveman: write" in cli(root, "tag", "caveman", "write")
    assert store.load(Vault(root))["tags"] == {"caveman": ["write"]}
    row = next(
        s for s in json.loads(cli(root, "list", "--json"))["skills"] if s["name"] == "caveman"
    )
    assert row["kinds"] == ["write"]
    assert "caveman | write |" in cli(root, "list", "--kind", "write")


def test_decline_stores_and_lifts_the_decision(root, toolkit_home):
    scanned(root)
    assert "never for slides" in cli(root, "decline", "impeccable", "slides")
    assert store.load(Vault(root))["declined"] == {"impeccable": ["slides"]}
    assert "decline lifted" in cli(root, "decline", "impeccable")
    assert store.load(Vault(root))["declined"] == {}


def test_taste_save_puts_the_questions_in_review(root, toolkit_home):
    scanned(root)
    assert cli(root, "taste").strip()  # candidates print, or "No new taste questions."
    saved = cli(root, "taste", "--save")
    assert "Gets UI components from figma" in saved
    assert "No new taste questions." in cli(root, "taste", "--save")  # now waiting in Review


def test_report_reads_served_counts_from_the_x_ray_rows(root, toolkit_home):
    from keepfold import logwriter, xray

    scanned(root)
    assert "Nothing served yet." in cli(root, "report")
    v = Vault(root)
    xray.record(v, "keepfold_prime", "test", {}, {}, 1, extra={"toolkit": ["impeccable"]})
    logwriter.flush(v)
    out = json.loads(cli(root, "report", "--json"))["skills"]
    assert [(r["name"], r["served"], r["status"]) for r in out] == [("impeccable", 1, "unmeasured")]
