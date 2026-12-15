"""CAPTURE: the prime says once, in one short line, that an app's chats stopped saving: its
newest automatic chat_saved is over 3 days old while one of its transcripts changed inside
those days. Shown once per stall; again only after the app saves again and then stalls again;
an app never saved, or no longer used, gets nothing; the prime caps hold."""

import json
import os
from datetime import UTC, datetime, timedelta

import pytest

from keepfold import prime, prime_hook
from keepfold.events import EventLog
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


@pytest.fixture
def v(root, monkeypatch, tmp_path):
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
    return Vault(root)


@pytest.fixture
def transcripts(monkeypatch, tmp_path):
    """The apps' transcript files, all under tmp_path: `use(source, days_ago)` makes one;
    `use.scans` lists each app whose files were listed."""
    files, scans = [], []

    def lister(src):
        scans.append(src)
        return iter([p for s, p in files if s == src])

    monkeypatch.setattr(prime, "_capture_files", lister)

    def use(source, days_ago):
        p = tmp_path / f"{source}-{len(files)}.jsonl"
        p.write_text("{}", encoding="utf-8")
        t = (NOW - timedelta(days=days_ago)).timestamp()
        os.utime(p, (t, t))
        files.append((source, p))

    use.scans = scans
    return use


def saved(v, source, days_ago, n=0):
    EventLog(v).append(
        session="import",
        kind="log",
        source="imported",
        key=f"k-{source}-{days_ago}-{n}",
        now=NOW - timedelta(days=days_ago),
        fields={
            "payload": {
                "kind": "chat_saved",
                "source": source,
                "chat_id": f"c{n}",
                "title": "SECRET-TITLE",
                "pages": ["p"],
                "auto": True,
                "hash": "h",
            }
        },
    )


def line(v, mark=True, room=500):
    return prime.capture_line(v, list(EventLog(v).iter_events()), NOW, room, mark)


def test_stalled_app_in_use_shows_the_line(v, transcripts):
    saved(v, "codex", 6)
    transcripts("codex", 1)
    out = line(v)
    assert out == (
        "## Chat capture\nChats from Codex stopped saving on 2026-12-08; "
        "run `keepfold doctor` to check."
    )
    assert "SECRET-TITLE" not in out and len(out) < 120


def test_shown_once_per_stall(v, transcripts):
    saved(v, "codex", 6)
    transcripts("codex", 1)
    assert line(v) and line(v) == ""
    assert (v.root / prime.CAPTURE_FILE).is_file()


def test_dry_run_does_not_use_it_up(v, transcripts):
    saved(v, "codex", 6)
    transcripts("codex", 1)
    assert line(v, mark=False) and line(v)


def test_fresh_save_then_new_stall_shows_again(v, transcripts):
    saved(v, "codex", 8)
    transcripts("codex", 1)
    assert line(v) and line(v) == ""
    saved(v, "codex", 5, 1)  # it saved again, then stalled again
    assert "stopped saving on 2026-12-09" in line(v)


def test_recent_save_shows_nothing(v, transcripts):
    saved(v, "codex", 1)
    transcripts("codex", 0)
    assert line(v) == ""


def test_app_no_longer_used_shows_nothing(v, transcripts):
    saved(v, "codex", 20)
    transcripts("codex", 15)  # its newest transcript is old too: the user moved on
    assert line(v) == ""


def test_app_never_saved_shows_nothing(v, transcripts):
    transcripts("gemini-cli", 0)
    assert line(v) == ""


def test_no_room_drops_it_and_keeps_it_for_later(v, transcripts):
    saved(v, "codex", 6)
    transcripts("codex", 1)
    assert line(v, room=40) == "" and not (v.root / prime.CAPTURE_FILE).exists()
    assert line(v)


def test_mcp_prime_serves_it_once_within_the_cap(v, transcripts, monkeypatch):
    saved(v, "codex", 6)
    transcripts("codex", 1)
    monkeypatch.setattr(Keepfold, "_now", lambda self: NOW)
    c = Keepfold(v)
    first = c.keepfold_prime("hello there")["context"]
    assert "Chats from Codex stopped saving" in first and len(first) <= prime.PRIME_MAX
    assert "stopped saving" not in Keepfold(v).keepfold_prime("hello there")["context"]


def test_idle_stalled_app_is_scanned_once_a_day(v, transcripts):
    saved(v, "codex", 20)
    transcripts("codex", 15)  # abandoned: no live file
    assert line(v) == "" and line(v) == "" and transcripts.scans == ["codex"]
    tomorrow = NOW + timedelta(days=1)
    prime.capture_line(v, list(EventLog(v).iter_events()), tomorrow, 500)
    assert transcripts.scans == ["codex", "codex"]


def test_a_shown_stall_never_scans_and_a_fresh_app_is_not_listed(v, transcripts):
    saved(v, "codex", 6)
    saved(v, "gemini-cli", 1)
    transcripts("codex", 1)
    assert line(v)
    transcripts.scans.clear()
    assert line(v) == "" and transcripts.scans == []  # shown: no scan; gemini is fresh


def test_quiet_when_chat_import_is_off(v, transcripts, monkeypatch):
    saved(v, "codex", 6)
    transcripts("codex", 1)
    monkeypatch.setattr("keepfold.chat_import.enabled", lambda: False)
    assert line(v) == "" and transcripts.scans == []


def test_hook_first_prompt_shows_it_once(v, transcripts, monkeypatch):
    saved(v, "codex", 6)
    transcripts("codex", 1)
    real = prime.capture_line
    monkeypatch.setattr(prime, "capture_line", lambda *a, **k: real(a[0], a[1], NOW, *a[3:], **k))

    def hook(sid):
        out = prime_hook.run(
            json.dumps(
                {
                    "session_id": sid,
                    "cwd": str(v.root),
                    "hook_event_name": "UserPromptSubmit",
                    "prompt": "tell me about graphs",
                }
            )
        )
        return json.loads(out)["hookSpecificOutput"]["additionalContext"]

    sid = "019a7c3e-55b1-7d42-9e0a-2f6c1b8d4e2{}"
    assert "Chats from Codex stopped saving on 2026-12-08" in hook(sid.format(1))
    assert "stopped saving" not in hook(sid.format(2))
