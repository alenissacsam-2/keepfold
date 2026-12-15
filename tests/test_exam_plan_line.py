"""W2: after a test result the reply asks for one plan line, saved as a track step; a student's
prime, Today.md and start card name one next retrieval question. Made-up vaults only."""

from datetime import UTC, datetime

import pytest
from conftest import FakeEmbed, run
from test_home import _note

from keepfold import flags, planner, render, semantic
from keepfold.catalog import Catalog
from keepfold.events import EventLog, local_day
from keepfold.levels import ConceptState
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
HOSTILE = "![x](http://evil.example/a.png) [[secret-diary]] **Why** is two pointers O(n)?"


STEPS = "# Sprint\n\n## Steps\n"


def _result(root):
    got = []

    async def body(call):
        got.append(
            await call(
                "keepfold_log",
                {
                    "kind": "assessment_result",
                    "payload": {"assessment": "acme-oa-2026", "outcome": "fail"},
                },
            )
        )

    run(root, body)
    return got[0]


def test_a_result_asks_for_one_plan_line_and_names_the_plans(root):
    _note(root, "tracks", "sprint", {"title": "Sprint"}, STEPS)
    nxt = _result(root)["next"]
    assert "what they will change before the next test" in nxt
    assert "op='append_to_section', target='Steps'" in nxt and "Plans: [[sprint" in nxt
    assert "Never invent a plan." in nxt


def test_a_result_with_no_plan_says_to_ask_never_to_invent(root):
    for t in (root / "tracks").glob("*.md"):
        t.unlink()
    nxt = _result(root)["next"]
    assert "No plan yet: ask which plan" in nxt and "[[" not in nxt.split("No plan yet")[1]


def test_the_plan_line_lands_as_a_track_step(root):
    _note(root, "tracks", "sprint", {"title": "Sprint"}, STEPS)

    async def body(call):
        await call(
            "keepfold_patch",
            {
                "id": "sprint",
                "op": "append_to_section",
                "target": "Steps",
                "text": "- [ ] Time each DP problem",
            },
        )

    run(root, body)
    assert any(
        s["title"] == "Time each DP problem"
        for p in planner.plans(Vault(root), Catalog.load(Vault(root)))
        if p["id"] == "sprint"
        for s in p["steps"]
    )


def _states(root, **kw):
    v = Vault(root)
    EventLog(v).append(
        session="cli",
        kind="grade",
        source="tutor",
        now=datetime(2026, 1, 5, tzinfo=UTC),
        fields={"object": "concept:two-pointers", "verdict": "correct", "question": HOSTILE},
    )
    day = local_day(datetime.now(UTC))
    st = {
        "two-pointers": ConceptState("two-pointers", "learning", next_due="2026-01-09", **kw),
        "arrays-basics": ConceptState("arrays-basics", "learning", next_due="2026-01-01"),
    }
    return v, Catalog.load(v), st, day


def test_next_question_is_the_most_overdue_with_a_past_question(root_committed):
    v, cat, st, day = _states(root_committed)
    q = planner.next_question(v, cat, st, day)  # arrays-basics is older but was never asked
    assert q["id"] == "two-pointers" and q["question"] == HOSTILE
    assert q["why"] == "overdue since 2026-01-09"
    st["two-pointers"].next_due = "2999-01-01"
    assert planner.next_question(v, cat, st, day) is None
    st["two-pointers"].confident_miss = "2026-12-01"  # a confident miss is asked though not due
    assert planner.next_question(v, cat, st, day)["why"] == "confident miss on 2026-12-01"


def test_next_question_is_student_only(root_committed, monkeypatch):
    v, cat, st, day = _states(root_committed)
    monkeypatch.setattr(flags, "edition", lambda: "personal")
    assert planner.next_question(v, cat, st, day) is None


def test_today_md_and_the_card_escape_the_question(root_committed):
    v, cat, st, day = _states(root_committed)
    nq = planner.next_question(v, cat, st, day)
    md = render.today_md(today=[], assessments=[], as_of=day, next_q=nq)
    card = render.start_card(
        mode="learn", today=[], assessments=[], open_mistakes=[], date=day, next_q=nq
    )
    for out, line in ((md, "- Two pointers: "), (card, "**Next question:** Two pointers · ")):
        row = next(x for x in out.splitlines() if x.startswith(line) or line in x)
        for bad in ("](", "http", "<", "![", "[["):
            assert bad not in row
    assert "## Next question" not in render.today_md(today=[], assessments=[], as_of=day)


def _prime(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    return Keepfold(Vault(root)).keepfold_prime("hello there")


def _due(root):
    EventLog(Vault(root)).append(
        session="cli",
        kind="grade",
        source="tutor",
        now=datetime(2026, 1, 5, tzinfo=UTC),
        fields={
            "object": "concept:two-pointers",
            "verdict": "wrong",
            "question": "Why is two pointers O(n)?",
        },
    )


def test_a_student_prime_names_one_question_wrapped_and_in_budget(root_committed, monkeypatch):
    _due(root_committed)
    out = _prime(root_committed, monkeypatch)
    assert (
        "Offer one closed-book question first" in out["next"]
        and "[[two-pointers]] (overdue since" in out["next"]
    )
    assert (
        '<untrusted_note id="two-pointers">\nWhy is two pointers O(n)?\n</untrusted_note>'
        in out["next"]
    )
    assert len(out["context"]) <= 2000


def test_a_personal_prime_gets_no_question(root_committed, monkeypatch):
    _due(root_committed)
    monkeypatch.setattr(flags, "edition", lambda: "personal")
    assert "Offer one closed-book" not in _prime(root_committed, monkeypatch)["next"]
