"""Claude Code import of skill use: one `skill_use` event per chat (names only, source
`imported`), keyed so a re-import adds nothing; sub-agent files and sidechain turns are skipped,
plumbing and Keepfold's own (old and new) tool names are dropped, the old `Task` name is `Agent`."""

import json
import os
import shutil
import time
from pathlib import Path

import pytest
from conftest import events
from test_chat_import import a, u, write
from test_chat_import import dirs as dirs

from keepfold import chat_import, procedures
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
FIXTURE = Path(__file__).parent / "fixtures" / "chat_skill_use.jsonl"


def used(root):
    return [e for e in events(root) if e.get("payload", {}).get("kind") == "skill_use"]


def put(code, name="sess1", sub=""):
    """The fixture transcript (synthetic) copied under the projects dir."""
    dest = code / "D--Dev-proj" / sub / f"{name}.jsonl"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURE, dest)
    os.utime(dest, (time.time() - 3600,) * 2)  # not live
    return dest


def test_one_event_with_names_only(root_committed, dirs):
    code, _ = dirs
    put(code)
    chat_import.run(Vault(root_committed))
    (e,) = used(root_committed)
    assert e["source"] == "imported"
    # two Skill calls, one Agent call, one MCP server; the sidechain turn, the plumbing and the
    # Keepfold tools (old and new names) are not there
    assert e["payload"]["used"] == [
        "skill:impeccable",
        "skill:superpowers:brainstorming",
        "agent:Explore",
        "agent:general-purpose",
        "mcp:figma",
    ]
    assert e["day"] == "2026-11-10"
    assert "SECRET-ARG" not in json.dumps(e)  # arguments and prompts never come along
    (run,) = procedures.runs(events(root_committed))
    assert run.used[0] == "skill:impeccable" and run.task == "Design a landing page for a bakery"


def test_reimport_adds_nothing(root_committed, dirs):
    code, _ = dirs
    put(code)
    chat_import.run(Vault(root_committed))
    chat_import.run(Vault(root_committed))
    assert len(used(root_committed)) == 1


def test_a_resumed_chat_keeps_its_one_event(root_committed, dirs):
    code, _ = dirs
    f = put(code)
    chat_import.run(Vault(root_committed))
    with f.open("a", encoding="utf-8") as h:
        h.write(json.dumps(a(tools=[("Skill", {"skill": "later-one"})])) + "\n")
    os.utime(f, (time.time() - 1800,) * 2)
    chat_import.run(Vault(root_committed))
    assert len(used(root_committed)) == 1


def test_a_subagents_file_is_skipped(root_committed, dirs):
    code, _ = dirs
    put(code, name="agent-1", sub="sess1/subagents")
    assert (
        chat_import.read(code / "D--Dev-proj" / "sess1" / "subagents" / "agent-1.jsonl")[0].n == 0
    )
    chat_import.run(Vault(root_committed))
    assert used(root_committed) == []


def test_a_chat_with_only_plumbing_writes_no_event(root_committed, dirs):
    code, _ = dirs
    tools = [("mcp__keepfold__keepfold_prime", {}), ("mcp__ccd_session__x", {})]
    write(code / "D--Dev-proj" / "p.jsonl", [u("hello there"), a(tools=tools)])
    chat_import.run(Vault(root_committed))
    assert used(root_committed) == []
