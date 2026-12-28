"""`keepfold statusline`: the line, and the one-time offer that never overwrites a status line."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from keepfold.cli import app
from keepfold.cli import statusline as sl

pytestmark = pytest.mark.usefixtures("home")


def test_line_for_a_fresh_vault_is_ready(root):
    from keepfold.vault import Vault

    assert sl.line(Vault(root)) == "Keepfold: ready"


def test_the_command_prints_the_line(root):
    r = CliRunner().invoke(app, ["statusline", "--vault", str(root)])
    assert r.exit_code == 0 and r.output.strip().startswith("Keepfold:")


def test_setup_shows_first_then_adds_with_a_backup(tmp_path):
    f = tmp_path / "cc" / "settings.json"
    f.parent.mkdir()
    f.write_text('{"model": "opus"}', encoding="utf-8")
    assert "Would add" in sl.setup(f, False) and "statusLine" not in f.read_text(encoding="utf-8")
    assert "backup" in sl.setup(f, True)
    data = json.loads(f.read_text(encoding="utf-8"))
    assert data == {"model": "opus", "statusLine": {"type": "command", "command": sl.COMMAND}}
    assert len(list(f.parent.glob("settings.json.keepfold-*.bak"))) == 1


def test_setup_writes_nothing_when_a_status_line_exists_or_the_file_is_bad(tmp_path):
    f = tmp_path / "cc" / "settings.json"
    f.parent.mkdir()
    mine = '{"statusLine": {"type": "command", "command": "mine"}}'
    f.write_text(mine, encoding="utf-8")
    assert "left alone" in sl.setup(f, True) and f.read_text(encoding="utf-8") == mine
    assert list(f.parent.iterdir()) == [f]
    f.write_text("{ // comment", encoding="utf-8")
    with pytest.raises(ValueError):
        sl.setup(f, True)
    assert f.read_text(encoding="utf-8") == "{ // comment"


def test_the_command_setup_yes_writes_only_the_fixture_home_with_a_backup(tmp_path):
    settings = Path.home() / ".claude" / "settings.json"
    assert settings.resolve().is_relative_to(tmp_path.resolve())  # never the real ~/.claude
    settings.parent.mkdir(parents=True)
    settings.write_text('{"model": "opus"}', encoding="utf-8")
    r = CliRunner().invoke(app, ["statusline", "--setup", "--yes"])
    assert r.exit_code == 0 and "backup" in r.output, r.output
    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data == {"model": "opus", "statusLine": {"type": "command", "command": sl.COMMAND}}
    assert len(list(settings.parent.glob("settings.json.keepfold-*.bak"))) == 1
