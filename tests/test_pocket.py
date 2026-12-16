"""G27: the pocket review file: export the due cards, grade them on a phone, import."""

import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from keepfold import events, pocket
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.planner import daily as planner_daily
from keepfold.planner import practice as planner_practice
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"
LONG_AGO = datetime(2026, 1, 5, 12, tzinfo=UTC)
NOW = datetime(2026, 11, 15, 12, tzinfo=UTC)


@pytest.fixture
def v(tmp_path, monkeypatch):
    utc_day = lambda ts, tz=None: ts.astimezone(UTC).strftime("%Y-%m-%d")  # noqa: E731
    monkeypatch.setattr(events, "local_day", utc_day)
    monkeypatch.setattr(planner_daily, "local_day", utc_day)
    monkeypatch.setattr(planner_practice, "local_day", utc_day)
    monkeypatch.setattr(pocket, "local_day", utc_day)
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    vault = Vault(root)
    log = EventLog(vault)
    hostile = "What is [a link](http://evil.example)?\n![img](x.png) <b>x</b>"
    for c, q in (("arrays-basics", hostile), ("two-pointers", "Why two pointers?")):
        log.append(
            session="cli",
            kind="grade",
            source="tutor",
            now=LONG_AGO,
            fields={"object": f"concept:{c}", "verdict": "correct", "question": q},
        )
    return vault


def fill(path, grades, when=""):
    text = path.read_text(encoding="utf-8")
    for card, g in grades.items():
        text = re.sub(
            rf"(<!-- card: {card} export: \S+ -->\nGrade: )(\nWhen: )",
            rf"\g<1>{g}\g<2>{when}",
            text,
        )
    path.write_text(text, encoding="utf-8", newline="\n")


def grades(v):
    return [
        e
        for e in EventLog(v).iter_events()
        if e["kind"] == "grade" and "pocket_export" in (e.get("payload") or {})
    ]


def test_export_due_only_and_escaped(v):
    path, n = pocket.export(v, now=NOW)
    text = path.read_text(encoding="utf-8")
    assert path == v.root / "Pocket review.md" and n == 2
    assert "secret-diary" not in text and text.count("<!-- card:") == 2
    assert "evil.example" not in text and "![" not in text and "<b>" not in text
    assert "Grade: \nWhen: " in text and "<details><summary>Answer</summary>" in text


def test_nothing_due_after_a_fresh_review(v):
    EventLog(v).append(
        session="cli",
        kind="grade",
        source="tutor",
        now=NOW,
        fields={"object": "concept:two-pointers", "verdict": "correct"},
    )
    _, n = pocket.export(v, now=NOW)
    assert n == 1


def test_round_trip_and_idempotent(v):
    path, _ = pocket.export(v, now=NOW)
    fill(path, {"arrays-basics": "Good", "two-pointers": "1"}, when="on the bus")
    n = pocket.import_(v, path)
    assert n["graded"] == 2
    ev = {e["object"]: e for e in grades(v)}
    assert ev["concept:two-pointers"]["verdict"] == "wrong"
    assert ev["concept:arrays-basics"]["payload"]["claimed_at"] == "on the bus"
    assert ev["concept:arrays-basics"]["ts"].startswith(datetime.now(UTC).strftime("%Y"))
    assert "Imported:" in path.read_text(encoding="utf-8")
    again = pocket.import_(v, path)
    assert again["graded"] == 0 and again["already"] == 2 and len(grades(v)) == 2


def test_blank_unknown_and_foreign_export_refused(v):
    path, _ = pocket.export(v, now=NOW)
    fill(path, {"arrays-basics": "easy"})
    text = path.read_text(encoding="utf-8")
    eid = text.split("Pocket export: ")[1].split()[0]
    text += f"<!-- card: nope export: {eid} -->\nGrade: good\nWhen: \n"
    text += "<!-- card: two-pointers export: OTHER -->\nGrade: good\nWhen: \n"
    path.write_text(text, encoding="utf-8", newline="\n")
    n = pocket.import_(v, path)
    assert (n["graded"], n["blank"], n["unknown"], n["wrong_export"]) == (1, 1, 1, 1)
    assert "refused" in pocket.summary(n)


def test_pocket_file_is_not_a_page(v):
    from keepfold.index import Index

    pocket.export(v, now=NOW)
    idx = Index(v, Catalog.load(v))
    idx.refresh()
    assert not any("Pocket" in str(k) for k in idx._notes)


def test_out_outside_vault(v, tmp_path):
    path, _ = pocket.export(v, tmp_path / "phone" / "p.md", now=NOW)
    assert path.is_file() and not (v.root / "Pocket review.md").exists()


def test_cli_round_trip_with_nothing_due(tmp_path):
    from typer.testing import CliRunner

    from keepfold.cli import app

    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)  # no grades yet, so no card is due
    r = CliRunner()
    out = r.invoke(app, ["pocket", "export", "--vault", str(root)])
    assert out.exit_code == 0 and "0 cards" in out.output
    back = r.invoke(app, ["pocket", "import", "--vault", str(root)])
    assert back.exit_code == 0 and back.output.strip() == "0 graded, 0 blank"
    gone = r.invoke(app, ["pocket", "import", str(tmp_path / "nope.md"), "--vault", str(root)])
    assert gone.exit_code != 0 and "does not exist" in gone.output
