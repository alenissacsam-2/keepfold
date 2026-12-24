"""The bulk-import caps: an exported chat not updated for a year or holding one question is left
out of the chat pages unless `everything`, the estimate says so first, and a Google Takeout
keeps only its last 12 months."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from test_chat_import import T0, dirs, u, write  # noqa: F401  (dirs is a fixture)
from typer.testing import CliRunner

from keepfold import chat_import
from keepfold.cli import app
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
runner = CliRunner()
YEAR = 366 * 86_400


def _exports(exp):
    two = [u("Explain tides"), u("and the moon?")]
    write(exp / "chatgpt" / "recent.jsonl", two)
    write(exp / "chatgpt" / "one-question.jsonl", [u("Explain tides")])
    write(exp / "chatgpt" / "old.jsonl", two, age=YEAR)


def test_the_age_and_one_turn_caps_leave_exported_chats_out(root_committed, dirs):  # noqa: F811
    _, exp = dirs
    _exports(exp)
    v = Vault(root_committed)
    assert chat_import.estimate(v) == {"waiting": 2, "older": 1}
    assert chat_import.run(v, everything=False) == {"saved": 1, "one_turn": 1}


def test_library_callers_keep_everything_by_default(root_committed, dirs):  # noqa: F811
    _, exp = dirs
    _exports(exp)
    assert chat_import.run(Vault(root_committed)) == {"saved": 3}


def test_everything_keeps_them(root_committed, dirs):  # noqa: F811
    _, exp = dirs
    _exports(exp)
    assert chat_import.run(Vault(root_committed), everything=True) == {"saved": 3}


def test_a_code_session_with_one_request_is_not_capped(root_committed, dirs):  # noqa: F811
    code, _ = dirs
    write(code / "D--Dev-proj" / "s.jsonl", [u("Fix the login bug")], age=YEAR)
    assert chat_import.run(Vault(root_committed), everything=False) == {"saved": 1}


def test_import_chats_says_what_the_caps_leave_out_first(root_committed, dirs):  # noqa: F811
    _, exp = dirs
    _exports(exp)
    out = runner.invoke(app, ["import-chats", "--auto", "--vault", str(root_committed)]).output
    assert "2 chats to save; 1 exported chats older than 12 months are left out" in out
    assert "1 chat page written" in out


def _takeout(path, days_ago: list[int]):
    now = datetime.now(UTC)
    rows = [
        {
            "header": "YouTube",
            "title": f"Watched Video {d}",
            "titleUrl": f"https://www.youtube.com/watch?v=v{d}",
            "time": (now - timedelta(days=d)).isoformat().replace("+00:00", "Z"),
            "products": ["YouTube"],
        }
        for d in days_ago
    ]
    path.write_text(json.dumps(rows), encoding="utf-8")
    return path


def test_a_takeout_keeps_its_last_12_months_unless_all(tmp_path):
    from keepfold.cli import browse

    f = _takeout(tmp_path / "MyActivity.json", [3, 30, 400, 900])
    assert len(browse._read_takeout(f, everything=False)) == 2
    assert len(browse._read_takeout(f, everything=True)) == 4
