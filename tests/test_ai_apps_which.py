"""`files._which` remembers an answer for 30 s per (command, PATH): the app's setup and connect
routes ask for a dozen commands each, and every miss walks PATH x PATHEXT on disk."""

import shutil

import pytest

from keepfold.ai_apps import files


@pytest.fixture
def which(monkeypatch):
    calls = []
    monkeypatch.setattr(
        shutil, "which", lambda cmd, path=None: calls.append((cmd, path)) or f"C:/bin/{cmd}.exe"
    )
    monkeypatch.setattr(files, "_env", lambda: {"PATH": "p1"})
    monkeypatch.setattr(files, "_which_seen", {})
    return calls


def test_a_second_ask_within_the_window_does_not_walk_path(which):
    assert files._which("claude") == "C:/bin/claude.exe"
    assert files._which("claude") == "C:/bin/claude.exe"
    assert files._which("git") == "C:/bin/git.exe"
    assert [c for c, _ in which] == ["claude", "git"]


def test_a_miss_is_remembered_too(monkeypatch, which):
    monkeypatch.setattr(shutil, "which", lambda cmd, path=None: which.append(cmd))
    assert files._which("nope") is None
    assert files._which("nope") is None
    assert which == ["nope"]


def test_the_answer_expires_after_the_window(which):
    files._which("claude")
    (key,) = files._which_seen
    stamp, found = files._which_seen[key]
    files._which_seen[key] = (stamp - files.WHICH_TTL_S - 1, found)
    files._which("claude")
    assert len(which) == 2


def test_a_changed_path_asks_again(monkeypatch, which):
    files._which("claude")
    monkeypatch.setattr(files, "_env", lambda: {"PATH": "p1;p2"})
    files._which("claude")
    assert [p for _, p in which] == ["p1", "p1;p2"]


def test_running_a_command_forgets_what_was_found(monkeypatch, which):
    files._which("claude")
    monkeypatch.setattr(
        files.subprocess,
        "run",
        lambda *a, **k: type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})(),
    )
    files._run(["claude", "mcp", "add"])  # an install may have put a new command on PATH
    files._which("claude")
    assert len(which) == 2
