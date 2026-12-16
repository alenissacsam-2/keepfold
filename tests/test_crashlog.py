"""G04: crash.log, the local record of what the hooks and the stdio server swallow: one line per
error, its type and place, never its message; the hooks' and server's `except` blocks write
it; doctor's "Hidden process errors" row reads it."""

from __future__ import annotations

import json
import sys
import time

import pytest

from keepfold import crashlog, doctor, entry, prime_hook, tags, taint
from keepfold import mcp_server as mcp
from keepfold import vault as vault_mod

SECRET = "sk-LIVE-4f9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c a note quote: my diary"


def _boom():
    raise ValueError(SECRET)


def _caught(fn=_boom) -> ValueError:
    try:
        fn()
    except ValueError as e:
        return e


def lines(home) -> list[str]:
    p = home / ".keepfold" / "logs" / "crash.log"
    return p.read_text(encoding="utf-8").splitlines() if p.exists() else []


def test_a_line_is_the_time_the_place_and_the_type_never_the_message(home):
    crashlog.record("prime_hook", _caught())
    (line,) = lines(home)
    ts, where, typ, *_ = line.split(" ")
    assert time.strptime(ts, "%Y-%m-%dT%H:%M:%S") and where == "prime_hook" and typ == "ValueError"
    assert "test_crashlog.py" in line and SECRET not in line and "sk-LIVE" not in line
    assert "\n" not in line


def test_the_log_rotates_to_one_older_file_past_256_kb(home):
    log = home / ".keepfold" / "logs" / "crash.log"
    log.parent.mkdir(parents=True)
    log.write_text("x" * (crashlog.MAX_BYTES + 1), encoding="utf-8")
    crashlog.record("taint", _caught())
    assert (log.parent / "crash.log.1").stat().st_size == crashlog.MAX_BYTES + 1
    assert len(lines(home)) == 1 and " taint " in lines(home)[0]


def test_record_never_raises_when_the_folder_is_unwritable(home):
    (home / ".keepfold").write_text("a file where the folder goes", encoding="utf-8")
    crashlog.record("prime_hook", _caught())  # mkdir fails: swallowed
    crashlog.record("prime_hook", None)  # not even an exception: swallowed


def test_recent_counts_only_the_last_seven_days(home):
    log = home / ".keepfold" / "logs" / "crash.log"
    log.parent.mkdir(parents=True)
    old = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 9 * 86400))
    log.write_text(f"{old} taint OSError (a.py:1)\nnot a line\n", encoding="utf-8")
    assert crashlog.recent() == []
    crashlog.record("mcp_server", _caught())
    assert crashlog.recent() == [("mcp_server", "ValueError")]


def test_doctor_row_is_pass_without_lines_and_warns_with_count_and_newest(home):
    assert doctor.check_hidden_errors()[:2] == ("PASS", "Hidden process errors")
    crashlog.record("taint", _caught())
    crashlog.record("prime_hook", _caught())
    status, name, detail, fix = doctor.check_hidden_errors()
    assert (status, name) == ("WARN", "Hidden process errors")
    assert "2 in the last 7 days" in detail and "prime_hook, ValueError" in detail
    assert "crash.log" in fix and SECRET not in detail + fix


# the hooks: each swallowing `except` writes one line, and the hook still answers as before


def _only(home, where: str, typ: str = "ValueError") -> None:
    (line,) = lines(home)
    assert f" {where} {typ} " in line and SECRET not in line


def test_a_garbage_payload_records_and_the_prime_hook_answers_nothing(home):
    assert prime_hook.answer("not json {")[0] == ""
    _only(home, "prime_hook", "JSONDecodeError")


@pytest.fixture
def chat(root, tmp_path, monkeypatch):
    monkeypatch.delenv("KEEPFOLD_VAULT", raising=False)
    raw = json.dumps(
        {
            "session_id": "chat-1",
            "hook_event_name": "UserPromptSubmit",
            "prompt": "How does a car motor work?",
        }
    )
    return lambda: prime_hook.answer(
        raw, dirs=(str(tmp_path), str(tmp_path)), vault_env=str(root), mark_first=True
    )


def test_a_failed_delta_save_records_and_the_prime_still_prints(home, chat, monkeypatch):
    monkeypatch.setattr(prime_hook, "_light", lambda *a, **k: None)
    monkeypatch.setattr(prime_hook, "_save", lambda *a: _boom())
    out, _ = chat()
    assert prime_hook.NUDGE in out
    _only(home, "prime_hook")


def test_a_failed_tag_save_records_and_gives_no_tags(home, root, monkeypatch):
    monkeypatch.setattr(tags, "find", lambda p: _boom())
    assert prime_hook._tags(root, "//pref: x") == ([], [])
    _only(home, "prime_hook")


def test_a_failed_ring_row_records(home, root, monkeypatch):
    monkeypatch.setattr(prime_hook, "ring", lambda r: _boom())
    prime_hook.ring_add(root, {"c": "cold", "ms": 1})
    _only(home, "prime_hook")


def test_a_failed_later_prompt_records_and_adds_nothing(home, root, monkeypatch):
    monkeypatch.setattr(prime_hook, "_sessions", lambda r: _boom())
    assert prime_hook._later(root, "chat-1", "How does a car motor work?") == []
    _only(home, "prime_hook")


def test_a_failed_prime_thread_records_and_the_hook_falls_back_to_the_nudge(
    home, root, monkeypatch
):
    from keepfold import prime

    monkeypatch.setattr(prime, "core", lambda *a, **k: _boom())
    assert prime_hook._light(root, "How does a car motor work?", None, budget=30) is None
    _only(home, "prime_hook")


def test_a_failed_taint_marker_records_and_run_returns_false(home, tmp_path, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_VAULT", str(tmp_path))
    monkeypatch.setattr(vault_mod.Vault, "write_text", lambda *a, **k: _boom())
    raw = json.dumps(
        {
            "session_id": "abc",
            "hook_event_name": "PostToolUse",
            "tool_name": "WebFetch",
            "tool_input": {},
            "tool_response": {},
        }
    )
    assert taint.run(raw) is False
    _only(home, "taint")


def test_a_failed_team_hook_records_and_exits_quietly(home, monkeypatch, capsys):
    from keepfold import migrate

    monkeypatch.setattr(sys, "argv", ["keepfold", "prime-hook"])
    monkeypatch.setattr(migrate, "at_start", lambda argv: None)
    monkeypatch.setattr(taint, "joined_team", lambda: True)
    monkeypatch.setattr(taint, "to_team", lambda argv: _boom())
    entry.main()
    assert capsys.readouterr().out == ""
    _only(home, "prime_hook")


def test_the_server_records_an_unexpected_crash_and_still_raises(home, root, monkeypatch):
    class Dead:
        class keepfold:  # noqa: N801  (the server's attribute)
            class sessions:  # noqa: N801
                current = None

        def run(self, transport):
            _boom()

    monkeypatch.setattr(mcp, "build_server", lambda *a, **k: Dead())
    monkeypatch.setattr("keepfold.forget.sweep_synced", lambda *a, **k: None)
    with pytest.raises(ValueError):
        mcp.serve(vault_mod.Vault(root))
    _only(home, "mcp_server")


def test_a_busy_vault_lock_is_not_recorded(home):
    crashlog.record("prime_hook", vault_mod.VaultError("vault_locked", "busy"))
    crashlog.record("prime_hook", vault_mod.VaultError("busy", "busy"))
    assert not crashlog.path().exists()
    crashlog.record("prime_hook", vault_mod.VaultError("invalid_argument", "x"))
    assert crashlog.recent() == [("prime_hook", "VaultError")]
