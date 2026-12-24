"""Compaction liveness: after a compact the hook serves the open mistakes, the playbook's current
step and the (ask) lines on touched files again, capped and framed (keepfold.compact_live)."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import note

from keepfold import compact_live, delta, prime_hook
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def _transcript(tmp_path, *paths):
    f = tmp_path / "t.jsonl"
    rows = [{"tool_use": {"input": {"file_path": p}}} for p in paths]
    f.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return str(f)


def _open_mistake(root, id="dsa.slip"):
    note(root, f"mistakes/{id}.md", f'id: "{id}"\ntitle: "Slip"\nsummary: "off by one"\n', "# Slip")
    EventLog(Vault(root)).append(
        session="cli",
        kind="grade",
        source="tutor",
        now=datetime.now(UTC) - timedelta(days=2),
        fields={"object": "concept:loops", "verdict": "wrong", "mistakes": [id]},
    )


def test_touched_names_come_from_the_transcript_tail(tmp_path):
    t = _transcript(tmp_path, "D:\\\\Dev\\\\a.py", "/x/b.py", "/x/a.py")
    assert compact_live.touched(t) == ["a.py", "b.py"]  # newest first, each once
    assert compact_live.touched(str(tmp_path / "none")) == []


def test_ask_lines_need_a_touched_file_name():
    text = "- keep a.py tidy (ask)\n- other (ask)\n- a.py fine\n"
    assert compact_live.ask_lines(text, ["a.py"]) == ["- keep a.py tidy (ask)"]
    assert compact_live.ask_lines(text, []) == []


def test_the_three_kinds_are_served_again_framed_and_capped(root, monkeypatch):
    _open_mistake(root)
    v = Vault(root)
    monkeypatch.setattr(delta, "_books", lambda vault: {"pb": {}})
    note(root, "notes/pb.md", "title: Release\n", "# Release\n\n## Steps\n- [x] a\n- [ ] tag it\n")
    out = compact_live.block(v, ["c-1", "pb"], ["a.py"], "- keep a.py tidy (ask)")
    assert "[[dsa.slip]]" in out and "off by one" in out
    assert "[[pb]] next step: tag it" in out and "keep a.py tidy (ask)" in out
    assert "<untrusted_note" in out and len(out) <= compact_live.CAP + len(compact_live.HEAD)
    assert compact_live.block(v, [], [], "") != ""  # the mistake alone
    many = [f"- {'x' * 150} (ask) a.py {i}" for i in range(30)]
    big = compact_live.block(v, [], ["a.py"], "\n".join(many))
    assert len(big) <= compact_live.CAP


def test_nothing_open_serves_nothing(root):
    assert compact_live.block(Vault(root), [], [], "") == ""


def test_the_hook_adds_it_after_a_compact_only(root, monkeypatch, tmp_path):
    _open_mistake(root)
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))

    def hook(source):
        raw = {"session_id": "chat-1", "hook_event_name": "SessionStart", "source": source}
        raw["transcript_path"] = _transcript(tmp_path, "/x/a.py")
        return prime_hook.run(json.dumps(raw))

    ctx = json.loads(hook("compact"))["hookSpecificOutput"]["additionalContext"]
    assert "[[dsa.slip]]" in ctx and ctx.endswith(prime_hook.AGAIN_NEXT)
    assert (
        "[[dsa.slip]]" not in json.loads(hook("resume"))["hookSpecificOutput"]["additionalContext"]
    )
