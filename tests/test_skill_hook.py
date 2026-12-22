"""`keepfold skill-hook`: the PostToolUse hook that logs the name of each Skill or Agent call as one
`skill_use` event, names only, and never fails or prints."""

import json
import os
import re
import socket
import sys
import time
from pathlib import Path

import pytest
from conftest import events, note

from keepfold import entry, prime_hook, skill_hook, taint

pytestmark = pytest.mark.usefixtures("home")

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def vault(root, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
    return root


def payload(tool="Skill", tool_input=None, sid="chat-1", **kw):
    given = {"skill": "impeccable", "args": "secret plan text"} if tool == "Skill" else {}
    return json.dumps(
        {
            "session_id": sid,
            "hook_event_name": "PostToolUse",
            "tool_name": tool,
            "tool_input": given if tool_input is None else tool_input,
            **kw,
        }
    )


def uses(root):
    return [e for e in events(root) if (e.get("payload") or {}).get("kind") == "skill_use"]


def test_a_skill_call_appends_one_stamped_event_with_the_name_only(vault):
    skill_hook.run(payload())
    [e] = uses(vault)
    assert e["kind"] == "log" and e["source"] == "tutor"
    assert e["payload"] == {"kind": "skill_use", "used": ["skill:impeccable"]}
    assert e["grader"]["client"] == "claude-code" and e["id"] and e["ts"] and e["day"]
    assert "secret plan text" not in json.dumps(events(vault))


def serve(root, sid, ids):
    (root / ".keepfold").mkdir(exist_ok=True)
    (root / prime_hook.SERVED).write_bytes(json.dumps({sid: {"n": 1, "ids": ids}}).encode())


def test_the_first_served_playbook_is_set_on_the_event(vault):
    note(vault, "notes/cv-bullets.md", "title: cv\nkind: note\ntags: [playbook]\n", "# cv")
    note(vault, "notes/plain.md", "title: plain\nkind: note\ntags: [idea]\n", "# plain")
    note(vault, "notes/diary.md", "title: d\nkind: note\ntags: [playbook]\nprivate: true\n", "# d")
    serve(vault, "chat-1", ["^c-abc", "plain", "gone", "diary", "cv-bullets"])
    skill_hook.run(payload())
    [e] = uses(vault)
    assert e["payload"] == {
        "kind": "skill_use",
        "used": ["skill:impeccable"],
        "playbook": "cv-bullets",
    }


def test_served_non_playbook_missing_and_private_pages_are_ignored(vault):
    note(vault, "notes/plain.md", "title: plain\nkind: note\ntags: [idea]\n", "# plain")
    note(vault, "notes/diary.md", "title: d\nkind: note\ntags: [playbook]\nprivate: true\n", "# d")
    serve(vault, "chat-1", ["plain", "gone", "diary"])
    skill_hook.run(payload())
    skill_hook.run(payload(sid="other-chat"))  # no entry for this chat
    assert [e["payload"] for e in uses(vault)] == [
        {"kind": "skill_use", "used": ["skill:impeccable"]}
    ] * 2


def test_a_corrupt_served_sidecar_still_logs_the_event(vault):
    (vault / ".keepfold").mkdir(exist_ok=True)
    (vault / prime_hook.SERVED).write_bytes(b"{nope")
    skill_hook.run(payload())
    assert len(uses(vault)) == 1


def test_an_agent_call_appends_one_event(vault):
    skill_hook.run(payload("Agent", {"subagent_type": "Explore", "prompt": "find the secret"}))
    skill_hook.run(payload("Agent", {"prompt": "no type given"}))
    got = [e["payload"]["used"] for e in uses(vault)]
    assert got == [["agent:Explore"], ["agent:general-purpose"]]
    assert "find the secret" not in json.dumps(events(vault))


@pytest.mark.parametrize("tool", ["Bash", "Read", "mcp__figma__x", "Task", None])
def test_an_unknown_tool_appends_none(vault, tool):
    skill_hook.run(payload(tool, {"skill": "impeccable"}))
    assert uses(vault) == []


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "{not json",
        "[]",
        "null",
        "42",
        payload(sid="bad/id"),
        payload(tool_input=[]),
        payload(tool_input={"skill": 7}),
    ],
)
def test_bad_input_prints_nothing_and_appends_nothing(vault, capsys, raw):
    skill_hook.run(raw)
    assert capsys.readouterr().out == "" and uses(vault) == []


def test_off_skips_that_chat_only(vault):
    (vault / prime_hook.OFF).mkdir(parents=True)
    (vault / prime_hook.OFF / "chat-1").write_bytes(b"")
    skill_hook.run(payload(sid="chat-1"))
    assert uses(vault) == []
    skill_hook.run(payload(sid="chat-2"))
    assert len(uses(vault)) == 1


def test_plumbing_names_are_dropped(vault):
    for skill in ("keepfold", "keepfold:keepfold", "plugin:keepfold", "mcp__keepfold__x"):
        skill_hook.run(payload(tool_input={"skill": skill}))
    assert uses(vault) == []
    skill_hook.run(payload(tool_input={"skill": "superpowers:brainstorming"}))
    assert [e["payload"]["used"] for e in uses(vault)] == [["skill:superpowers:brainstorming"]]


def test_an_excluded_folder_or_no_vault_logs_nothing(vault, monkeypatch, tmp_path):
    monkeypatch.setattr(skill_hook, "excluded", lambda *a: "/client")
    skill_hook.run(payload())
    assert uses(vault) == []
    monkeypatch.setattr(skill_hook, "excluded", lambda *a: None)
    monkeypatch.setenv("KEEPFOLD_VAULT", str(tmp_path / "missing"))
    skill_hook.run(payload())  # prints nothing, raises nothing


def test_a_busy_vault_lock_skips_the_event_within_the_wait(vault, monkeypatch):
    monkeypatch.setattr(skill_hook, "LOCK_WAIT", 0.2)
    lock = vault / ".keepfold" / "lock"  # another live process's write, as the hook sees it
    lock.parent.mkdir(exist_ok=True)
    lock.write_text(f"{os.getppid()} {time.time():.3f} {socket.gethostname()}")
    start = time.monotonic()
    try:
        skill_hook.run(payload())
    finally:
        for _ in range(100):  # Windows: the log writer may have the lock file open for a try
            try:
                lock.unlink()
                break
            except PermissionError:
                time.sleep(0.1)
    assert time.monotonic() - start < 3 and uses(vault) == []


def test_console_entry_reads_stdin_and_prints_nothing(vault, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["keepfold", "skill-hook"])
    monkeypatch.setattr(taint, "read_stdin", lambda: payload())
    entry.main()
    assert capsys.readouterr().out == "" and len(uses(vault)) == 1


def test_hooks_json_runs_the_skill_hook_after_skill_and_agent_only():
    cfg = json.loads((ROOT / "plugin" / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    taint_entry, skill_entry = cfg["hooks"]["PostToolUse"]
    assert "matcher" in taint_entry  # the taint entry is untouched
    assert skill_entry["hooks"][0]["command"] == "keepfold skill-hook; exit 0"
    m = re.compile(skill_entry["matcher"])  # Claude Code tests it as an unanchored JS RegExp
    assert all(m.search(t) for t in ("Skill", "Agent"))
    assert not any(m.search(t) for t in ("Task", "SkillX", "MyAgent", "Bash", "mcp__figma__Skill"))
    assert 0 < skill_entry["hooks"][0]["timeout"] <= 10
