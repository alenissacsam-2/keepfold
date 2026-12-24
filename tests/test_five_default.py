"""The student edition lists the static "student" MCP tool set by default: the five tools plus the
five study tools, all from the first tools/list, with no tools/list_changed (a host that caches
tools/list must still show keepfold_ask and keepfold_grade). `flags.mcp_tools` reads the edition
when `mcp.tools` is unset; a set `mcp.tools` and an app's profile `tools` still win; "five" (study
tools only while a session is open) stays as it was."""

import anyio
import pytest
from mcp import Client
from mcp.types import Implementation
from test_tools5 import listed, result, session, set_profile

from keepfold import doctor, flags, profiles, tools5
from keepfold.mcp_server import build_server
from keepfold.mcp_text import (
    DESCRIPTIONS,
    INSTRUCTIONS_FIVE,
    INSTRUCTIONS_STUDENT,
    instructions_for,
)
from keepfold.tools.write import FIVE
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
FIVE_SET = set(FIVE) | {tools5.START}
STUDENT_SET = set(FIVE) | set(tools5.STUDY)  # ten tools


def config(home, text):
    cfg = home / ".keepfold" / "config.yaml"
    cfg.parent.mkdir(exist_ok=True)
    cfg.write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    ("text", "want"),
    [
        (None, "student"),  # no config: an unset edition reads as student
        ("edition: student\n", "student"),
        ("edition: personal\n", "all"),
        ("edition: business\n", "all"),
        ("edition: student\nmcp: {tools: all}\n", "all"),  # explicit config wins
        ("edition: student\nmcp: {tools: five}\n", "five"),
        ("edition: personal\nmcp: {tools: five}\n", "five"),
        ("edition: personal\nmcp: {tools: student}\n", "student"),
    ],
)
def test_the_default_follows_the_edition(home, text, want):
    if text:
        config(home, text)
    assert flags.mcp_tools() == want


def test_the_student_set_is_ten_tools_and_five_is_six():
    assert len(STUDENT_SET) == 10 and len(FIVE_SET) == 6
    assert "student" in profiles.TOOLS and profiles.tool_set("few") == "all"


def test_the_server_lists_the_student_set_for_a_student_and_all_for_personal(root, home):
    async def both(c):
        return set(await listed(c)), c.instructions

    names, instr = session(root, both)
    assert names == STUDENT_SET and instr == INSTRUCTIONS_STUDENT
    config(home, "edition: personal\n")
    names, instr = session(root, both)
    assert names == set(DESCRIPTIONS) - set(profiles.STUDY_TOOLS) and "keepfold_write" not in names
    assert instr == instructions_for("all", False)  # no student line outside the student edition


def test_the_student_instructions_name_the_study_tools_and_stay_in_the_cap():
    assert len(INSTRUCTIONS_STUDENT) <= 2000 and len(INSTRUCTIONS_FIVE) <= 2000
    assert "keepfold_ask" in INSTRUCTIONS_STUDENT and "keepfold_grade" in INSTRUCTIONS_STUDENT
    assert "self_report" not in INSTRUCTIONS_STUDENT and "self_report" in INSTRUCTIONS_FIVE
    assert "grade answers at once" in INSTRUCTIONS_STUDENT
    plain = instructions_for("student", False)  # Personal with an explicit student set
    assert "The user is a student" not in plain and plain != INSTRUCTIONS_STUDENT


def test_a_profile_wins_over_the_edition_default(root, home):
    set_profile(root, "cursor", "all")
    assert set(session(root, listed, client="cursor-vscode")) == set(DESCRIPTIONS)
    assert set(session(root, listed, client="other")) == STUDENT_SET
    set_profile(root, "cursor", "five")
    assert set(session(root, listed, client="cursor-vscode")) == FIVE_SET
    config(home, "edition: personal\n")
    assert set(session(root, listed, client="cursor-vscode")) == FIVE_SET - {tools5.START}
    set_profile(root, "cursor", "student")  # listed in any edition: it names its own tools
    assert set(session(root, listed, client="cursor-vscode")) == STUDENT_SET


def test_doctor_names_the_default_tool_set(root, home):
    assert doctor.check_mcp_tools(root)[:3] == ("PASS", "MCP tool set", "student by default")
    config(home, "edition: personal\n")
    set_profile(root, "cursor", "five")
    assert doctor.check_mcp_tools(root)[2] == "all by default; cursor=five"


def _loop_session(root, steps, client="claude-test"):
    """`steps(c)` over the initialize handshake: (tools.listChanged, its return value, the
    notifications the server sent)."""
    notes = []

    async def handler(msg):
        if type(msg).__name__.endswith("Notification"):
            notes.append(msg.method)

    async def main():
        async with Client(
            build_server(Vault(root)),
            mode="legacy",
            message_handler=handler,
            client_info=Implementation(name=client, version="1"),
        ) as c:
            return c.session.server_capabilities.tools.list_changed, await steps(c)

    changed, out = anyio.run(main)
    return changed, out, notes


def test_the_student_loop_runs_with_no_list_changed(root):
    """The first tools/list holds all ten tools; then plan, teach, a study session, ask, grade,
    tick, end and a mock start run without any tools/list_changed, and the list never moves."""

    async def steps(c):
        first = set(await listed(c))  # the very first tools/list a host may cache for good
        out = {}
        track = {
            "op": "create",
            "kind": "track",
            "title": "Political mind",
            "fields": {"subject": "Politics", "summary": "A course in politics"},
            "syllabus": [{"unit": "States", "lessons": ["1.1 Power", "1.2 Law"]}],
        }
        out["plan"] = await result(c, "keepfold_write", track)
        out["found"] = await result(c, "keepfold_recall", {"query": "Political mind"})
        out["taught"] = await result(
            c,
            "keepfold_log",
            {
                "kind": "taught",
                "payload": {
                    "concept": "two-pointers",
                    "summary": "Two ends",
                    "track": "sprint-test",
                },
            },
        )
        out["start"] = await result(c, "keepfold_start", {"mode": "learn"})
        out["ask"] = await result(
            c,
            "keepfold_ask",
            {"concept": "two-pointers", "item_type": "recall", "question": "Why two pointers?"},
        )
        out["grade"] = await result(
            c,
            "keepfold_grade",
            {"item_id": out["ask"]["item_id"], "learner_answer": "Two ends", "verdict": "correct"},
        )
        out["tick"] = await result(
            c,
            "keepfold_write",
            {"id": "sprint-test", "op": "check_item", "target": "Day 2", "text": "Drill set A"},
        )
        mid = set(await listed(c))
        out["end"] = await result(c, "keepfold_end", {})
        out["mock"] = await result(c, "keepfold_start", {"mode": "mock"})
        return first, mid, set(await listed(c)), out

    changed, (first, mid, last, out), notes = _loop_session(root, steps)
    assert first == mid == last == STUDENT_SET
    assert not changed and notes == []  # no tools.listChanged capability, no notification
    for step, got in out.items():
        assert "error" not in got, (step, got)
    assert out["plan"].get("id") == "political-mind", out["plan"]
    assert "political-mind" in str(out["found"])
    assert out["grade"]["state_after"] and out["tick"]["changed"] is True
    # the hint lines keep naming the listed study tools, not a self_report stand-in
    assert "self_report" not in str(out["ask"]) and "self_report" not in str(out["start"])
    assert (root / "tracks/sprint-test.md").read_text(encoding="utf-8").count("- [x]") >= 1
