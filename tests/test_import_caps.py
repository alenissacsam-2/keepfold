"""The bulk-import caps: an exported chat not updated for a year or holding one question is left
out of the chat pages unless `everything`, the estimate says so first, and a Google Takeout
keeps only its last 12 months."""

import json
import os
from datetime import UTC, date, datetime, timedelta

import pytest
from test_chat_import import T0, dirs, u, write  # noqa: F401  (dirs is a fixture)
from typer.testing import CliRunner

from keepfold import chat_import, sources
from keepfold.cli import app
from keepfold.vault import Vault, VaultError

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


# ---- notes, documents and mail: the shared `sources.run` caps (L23) ----

TODAY = date(2026, 12, 29)
EDGE = (TODAY - timedelta(days=sources.CAP_DAYS)).isoformat()  # exactly 12 months back
BODY = "A note long enough to be worth a page of its own."


def _bulk(vault, *items, caps=None):
    src = sources.Source("test", "Test", "file", lambda: list(items), capped=True)
    return sources.run(vault, src, sources.Audience.CLOUD, True, caps)


def _item(title, day, text=BODY):
    return sources.Item(title, day, text)


def test_old_and_thin_items_are_left_out_and_counted(root_plain):
    r = _bulk(
        Vault(root_plain),
        _item("Recent", "2026-12-01"),
        _item("Old", "2025-01-01"),
        _item("Thin", "2026-12-02", "hi"),
        caps=sources.caps(today=TODAY),
    )
    assert (r["items"], r["capped"]) == (1, {"old": 1, "thin": 1})


def test_an_item_exactly_on_the_12_month_edge_is_kept(root_plain):
    before = (TODAY - timedelta(days=sources.CAP_DAYS + 1)).isoformat()
    r = _bulk(
        Vault(root_plain),
        _item("Edge", EDGE),
        _item("Just before", before, BODY + " different"),
        caps=sources.caps(today=TODAY),
    )
    assert (r["items"], r["capped"]["old"]) == (1, 1)


def test_all_since_and_keep_thin_override_each_cap(root_plain):
    v, old, thin = Vault(root_plain), _item("Old", "2020-05-05"), _item("Thin", "2026-12-02", "hi")
    run = lambda c: _bulk(v, old, thin, caps=c)["capped"]  # noqa: E731
    assert run(sources.caps(everything=True, today=TODAY)) == {"old": 0, "thin": 1}
    assert run(sources.caps(since="2020-05-05", today=TODAY)) == {"old": 0, "thin": 1}
    assert run(sources.caps(since="2020-05-06", today=TODAY)) == {"old": 1, "thin": 1}
    assert run(sources.caps(keep_thin=True, today=TODAY)) == {"old": 1, "thin": 0}


def test_no_caps_and_uncapped_sources_keep_everything(root_plain):
    v, old = Vault(root_plain), _item("Old", "2020-05-05", "hi")
    assert _bulk(v, old)["capped"] == {"old": 0, "thin": 0}
    src = sources.Source("test", "Test", "file", lambda: [old])  # not a bulk source
    r = sources.run(v, src, sources.Audience.CLOUD, True, sources.caps(today=TODAY))
    assert r["capped"] == {"old": 0, "thin": 0} and r["items"] == 1


def test_a_bad_since_is_refused():
    with pytest.raises(VaultError, match="--since must be a day"):
        sources.caps(since="last year")


def _notes(folder):
    folder.mkdir()
    (folder / "recent.md").write_text(BODY, encoding="utf-8")
    (folder / "thin.md").write_text("hi", encoding="utf-8")
    old = folder / "old.md"
    old.write_text(BODY + " from long ago", encoding="utf-8")
    long_ago = (datetime.now() - timedelta(days=800)).timestamp()
    os.utime(old, (long_ago, long_ago))
    return folder


def _import(folder, root, *flags):
    return runner.invoke(
        app, ["import", str(folder), "--tier", "normal", "--vault", str(root), *flags]
    ).output


def test_import_notes_dry_run_gives_the_estimate_and_flags_override(tmp_path, root_plain):
    notes = _notes(tmp_path / "notes")
    out = _import(notes, root_plain, "--dry-run")
    assert "Left out: 1 older than 12 months, 1 too short" in out
    assert "imported 1," in out
    assert "imported 3," in _import(notes, root_plain, "--dry-run", "--all", "--keep-thin")
    assert "imported 2," in _import(notes, root_plain, "--dry-run", "--since", "2020-01-01")


def test_a_big_import_prints_its_estimate_before_writing(tmp_path, root_plain, monkeypatch):
    monkeypatch.setattr(sources, "BIG_IMPORT", 3)
    out = _import(_notes(tmp_path / "notes"), root_plain)
    assert (
        "About to import 3 items: 1 skipped as older than 12 months, 1 skipped as too short" in out
    )
    assert len(list((root_plain / "resources").glob("*.md"))) == 1


def test_the_app_line_names_the_import_flags_and_the_cli_keeps_its_text():
    from keepfold import importers

    r = {"read": 2, "imported": 0, "private": 0, "duplicate": 0, "capped": {"old": 0, "thin": 2}}
    cli = importers.report_line("Notes", r)
    app = importers.report_line("Notes", r, reader="app")
    assert cli.endswith("(--all, --since DATE and --keep-thin keep them)")
    assert app.endswith(
        "(run keepfold import with --all, --since DATE or --keep-thin to keep them)"
    )
    assert "Left out: 0 older than 12 months, 2 too short " in app
