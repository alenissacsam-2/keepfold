"""The student edition lists the "five" MCP tools by default: `flags.mcp_tools` reads the edition
when `mcp.tools` is unset; a set `mcp.tools` and an app's profile `tools` still win; and the
five tools plus the five instructions cover the student's teach, answer, tick loop."""

import pytest
from test_tools5 import listed, result, session, set_profile

from keepfold import doctor, flags, profiles, tools5
from keepfold.mcp_text import DESCRIPTIONS, INSTRUCTIONS_FIVE, instructions_for
from keepfold.tools.write import FIVE

pytestmark = pytest.mark.usefixtures("home")
FIVE_SET = set(FIVE) | {tools5.START}


def config(home, text):
    cfg = home / ".keepfold" / "config.yaml"
    cfg.parent.mkdir(exist_ok=True)
    cfg.write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    ("text", "want"),
    [
        (None, "five"),  # no config: an unset edition reads as student
        ("edition: student\n", "five"),
        ("edition: personal\n", "all"),
        ("edition: business\n", "all"),
        ("edition: student\nmcp: {tools: all}\n", "all"),  # explicit config wins
        ("edition: personal\nmcp: {tools: five}\n", "five"),
    ],
)
def test_the_default_follows_the_edition(home, text, want):
    if text:
        config(home, text)
    assert flags.mcp_tools() == want


def test_the_server_lists_five_for_a_student_and_all_for_personal(root, home):
    async def both(c):
        return set(await listed(c)), c.instructions

    names, instr = session(root, both)
    assert names == FIVE_SET and instr == INSTRUCTIONS_FIVE
    config(home, "edition: personal\n")
    names, instr = session(root, both)
    assert names == set(DESCRIPTIONS) - set(profiles.STUDY_TOOLS) and "keepfold_write" not in names
    assert instr == instructions_for(False, False)  # no student line outside the student edition


def test_a_profile_wins_over_the_edition_default(root, home):
    set_profile(root, "cursor", "all")
    assert set(session(root, listed, client="cursor-vscode")) == set(DESCRIPTIONS)
    assert set(session(root, listed, client="other")) == FIVE_SET
    config(home, "edition: personal\n")
    set_profile(root, "cursor", "five")
    assert set(session(root, listed, client="cursor-vscode")) == set(FIVE)


def test_doctor_names_the_default_tool_set(root, home):
    assert doctor.check_mcp_tools(root)[:3] == ("PASS", "MCP tool set", "five by default")
    config(home, "edition: personal\n")
    set_profile(root, "cursor", "five")
    assert doctor.check_mcp_tools(root)[2] == "all by default; cursor=five"


def test_the_student_loop_runs_on_the_five_tools(root):
    """Teach, answer, tick, find the plan again, then a study session and a mock start: each
    step INSTRUCTIONS_FIVE gives, with only the tools a default student client lists."""

    async def steps(c):
        listed_now = set(await listed(c))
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
        for kind, payload in (
            ("taught", {"concept": "two-pointers", "summary": "Two ends", "track": "sprint-test"}),
            ("self_report", {"concept": "two-pointers", "verdict": "correct"}),
            ("stuck", {"concept": "two-pointers", "why": "pointer moves"}),
            ("touch", {"ids": ["two-pointers"]}),
            ("skill_use", {"task": "teach", "used": ["skill:impeccable"]}),
        ):
            out[kind] = await result(c, "keepfold_log", {"kind": kind, "payload": payload})
        out["tick"] = await result(
            c,
            "keepfold_write",
            {"id": "sprint-test", "op": "check_item", "target": "Day 2", "text": "Drill set A"},
        )
        out["mock"] = await result(c, "keepfold_start", {"mode": "mock"})
        return listed_now, out

    names, out = session(root, steps)
    assert names == FIVE_SET
    assert out["plan"].get("id") == "political-mind", out["plan"]
    assert "political-mind" in str(out["found"])
    assert out["tick"]["changed"] is True
    for step, got in out.items():
        assert "error" not in got, (step, got)
    assert (root / "tracks/sprint-test.md").read_text(encoding="utf-8").count("- [x]") >= 1
