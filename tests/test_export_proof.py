"""`keepfold export proof`: levels as the fold computes them, the checked evidence behind each,
honest wording, no private topic, escaped HTML, and a file outside the vault."""

from datetime import UTC, datetime

import pytest
from typer.testing import CliRunner

from keepfold import levels, planner, proof_export
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
runner = CliRunner()
NOW = datetime(2026, 6, 1, tzinfo=UTC)


def _grade(root, concept, verdict, source):
    EventLog(Vault(root)).append(
        session="cli" if source == "external" else "import",
        kind="grade",
        source=source,
        fields={"object": f"concept:{concept}", "verdict": verdict, "hints": 0},
    )


def _rows(root):
    return {r.title: r for r in proof_export.build_rows(Vault(root), NOW)[0]}


def test_levels_and_evidence_match_the_fold(root):
    _grade(root, "two-pointers", "correct", "external")
    _grade(root, "arrays-basics", "correct", "imported")
    _grade(root, "arrays-basics", "wrong", "imported")
    v = Vault(root)
    states, _ = planner.current_states(v, "2026-06-01")
    rows = _rows(root)
    assert rows["Two pointers"].level == levels.label(states["two-pointers"])
    assert rows["Two pointers"].checked == 1 and rows["Two pointers"].last_checked
    assert (rows["Array basics"].imported, rows["Array basics"].imported_passes) == (2, 1)
    assert rows["Array basics"].checked == 0


def test_a_topic_with_no_checked_pass_is_never_solid(root, monkeypatch):
    _grade(root, "arrays-basics", "correct", "imported")
    monkeypatch.setattr(proof_export.levels, "label", lambda st: "Solid")  # the worst case
    row = _rows(root)["Array basics"]
    assert row.level == "Practiced" and row.wording == proof_export.WORDING["hedged"]


def test_private_topics_and_topics_without_evidence_are_left_out(root, tmp_path):
    _grade(root, "secret-diary", "correct", "external")
    _grade(root, "two-pointers", "correct", "external")
    out = tmp_path / "work" / "proof.md"
    out.parent.mkdir()
    r = runner.invoke(app, ["export", "proof", "--out", str(out), "--vault", str(root)])
    assert r.exit_code == 0, r.output
    text = out.read_text("utf-8")
    assert "Private concept" not in text and "secret-diary" not in text
    assert "Array basics" not in text and "## Two pointers" in text
    assert "Review it before you share it." in r.output and str(out) in r.output.replace("\n", "")


def test_html_escapes_a_script_title_and_has_no_link(root, tmp_path):
    cat = root / "catalog.yaml"
    cat.write_text(
        cat.read_text("utf-8").replace('"Array basics"', '"<script>alert(1)</script>"'),
        encoding="utf-8",
    )
    _grade(root, "arrays-basics", "correct", "imported")
    out = tmp_path / "proof.html"
    r = runner.invoke(
        app, ["export", "proof", "--format", "html", "--out", str(out), "--vault", str(root)]
    )
    assert r.exit_code == 0, r.output
    text = out.read_text("utf-8")
    assert "<script" not in text and "href" not in text and "<img" not in text
    assert "default-src 'none'" in text


def test_it_refuses_a_path_inside_the_vault(root):
    r = runner.invoke(app, ["export", "proof", "--out", str(root / "p.md"), "--vault", str(root)])
    assert r.exit_code != 0 and not (root / "p.md").exists()


def test_a_key_checked_topic_is_labelled_key_checked_not_checked(root, monkeypatch):
    _grade(root, "arrays-basics", "correct", "imported")
    real = planner.current_states

    def keyed(*a, **k):
        states, rest = real(*a, **k)
        states["arrays-basics"].key_only = True  # as the fold sets it for key-only passes
        return states, rest

    monkeypatch.setattr(proof_export.planner, "current_states", keyed)
    row = _rows(root)["Array basics"]
    assert row.checked == 0 and row.wording == proof_export.WORDING["key"]
    assert "no checked pass" in row.wording
