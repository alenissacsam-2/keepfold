"""`--json` on `doctor`, `recall` and `today`: one JSON document on stdout and nothing else, the
documented keys, and the same hits, rows and exit code as the text form. (`model status --json`
is in test_cli_contract.py's JSON_COMMANDS.)"""

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from keepfold import planner
from keepfold.cli import app, health

runner = CliRunner()
FIXTURES = Path(__file__).parent / "fixtures"
HIT_KEYS = {"score", "match", "id", "title", "via", "anchor_for"}
ROW_KEYS = {"status", "name", "detail", "fix"}
TODAY_KEYS = {"id", "title", "state", "why"}


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    return root


def test_doctor_json_rows_have_the_documented_keys_and_the_text_exit_code(vault):
    r = runner.invoke(app, ["doctor", "--json", "--vault", str(vault)])
    text = runner.invoke(app, ["doctor", "--vault", str(vault)])
    rows = json.loads(r.stdout)  # nothing on stdout but the JSON list
    assert r.exit_code == text.exit_code
    assert rows and all(set(row) == ROW_KEYS for row in rows)
    lines = [ln[:4].strip() for ln in text.stdout.splitlines()]
    assert [row["status"] for row in rows] == [s for s in lines if s in ("PASS", "WARN", "FAIL")]


def test_doctor_json_exits_1_on_fail_and_fix_is_null_when_there_is_none(vault, monkeypatch):
    rows = [("FAIL", "Vault", "broken", "Fix it."), ("PASS", "Python", "fine", "")]
    monkeypatch.setattr(health, "doctor_results", lambda *a, **k: rows)
    r = runner.invoke(app, ["doctor", "--json", "--vault", str(vault)])
    assert r.exit_code == 1
    assert json.loads(r.stdout) == [
        {"status": "FAIL", "name": "Vault", "detail": "broken", "fix": "Fix it."},
        {"status": "PASS", "name": "Python", "detail": "fine", "fix": None},
    ]


def test_doctor_json_refuses_the_other_modes(vault):
    r = runner.invoke(app, ["doctor", "--json", "--report", "--vault", str(vault)])
    assert r.exit_code == 1 and r.stdout == ""


def test_recall_json_lists_the_text_hits_with_the_documented_keys(vault):
    r = runner.invoke(app, ["recall", "two pointers", "--json", "--vault", str(vault)])
    text = runner.invoke(app, ["recall", "two pointers", "--vault", str(vault)])
    assert r.exit_code == 0, r.output
    hits = json.loads(r.stdout)  # nothing on stdout but the JSON list
    assert hits and all(set(h) == HIT_KEYS for h in hits)
    for h in hits:
        assert f"{h['id']} — {h['title']}" in text.stdout


def test_recall_json_no_hits_is_an_empty_list(vault):
    r = runner.invoke(app, ["recall", "zzqxvjw", "--json", "--vault", str(vault)])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout) == []


def test_recall_json_leaves_out_a_private_page_the_text_leaves_out(vault):
    r = runner.invoke(app, ["recall", "private concept", "--json", "--vault", str(vault)])
    text = runner.invoke(app, ["recall", "private concept", "--vault", str(vault)])
    assert "secret-diary" not in text.stdout
    assert "secret-diary" not in r.stdout


def test_recall_json_refuses_the_trace_views(vault):
    r = runner.invoke(app, ["recall", "two pointers", "--json", "--explain", "--vault", str(vault)])
    assert r.exit_code == 2 and "--json" in r.output and r.stdout == ""  # invalid_argument


def test_today_json_has_the_text_items_and_nothing_else(vault):
    r = runner.invoke(app, ["today", "--json", "--vault", str(vault)])
    text = runner.invoke(app, ["today", "--vault", str(vault)])
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)  # nothing on stdout but the JSON object
    assert set(doc) == {"items", "budget"} and doc["budget"] is None
    assert doc["items"] and all(set(it) == TODAY_KEYS for it in doc["items"])
    for it in doc["items"]:
        assert f"[{it['why']}]" in text.stdout
    assert (vault / "Today.md").is_file()  # the text form's side effect is kept


def test_today_json_budget_is_the_time_note(vault):
    args = ["today", "--json", "--minutes", "30", "--vault", str(vault)]
    doc = json.loads(runner.invoke(app, args).stdout)
    assert isinstance(doc["budget"], str) and doc["items"]


def test_today_json_with_nothing_planned(vault, monkeypatch):
    monkeypatch.setattr(planner, "today", lambda *a, **k: [])
    r = runner.invoke(app, ["today", "--json", "--minutes", "30", "--vault", str(vault)])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout) == {"items": [], "budget": None}
