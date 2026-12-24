"""3 Dec student audit (docs/design/v12/STUDENT-AUDIT-3DEC.md): what an AI app is told and the
hints it gets back, so an interview is a dated assessment and a sprint a track, never a loop or
a project. Every vault is tests/fixtures/vault_mini copied to tmp_path."""

import datetime as dt
from types import SimpleNamespace

import pytest
from conftest import run

from keepfold import agent_text, fact_harvest, loops, mcp_text, packs, prime_hook
from keepfold.tools import hints
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def _taken(root, nid="acme-interview"):
    Vault(root).set_field("assessment", nid, "outcome", "taken")


# ---- 3: an undated assessment says so; 4: a wrong-kind title says so -------------------------


def test_an_undated_assessment_is_told_to_get_a_date(root):
    async def body(call):
        out = await call(
            "keepfold_add",
            {"kind": "assessment", "title": "Beta OA", "fields": {"company": "Beta", "kind": "oa"}},
        )
        assert out["next"].startswith("No date yet")
        out = await call(
            "keepfold_add",
            {
                "kind": "assessment",
                "title": "Gamma OA",
                "fields": {"company": "Gamma", "kind": "oa", "date": "2026-12-10"},
            },
        )
        assert "No date yet" not in out["next"]

    run(root, body)


@pytest.mark.parametrize(
    ("kind", "title", "has", "lacks"),
    [
        ("loop", "Gamma interview on Friday", "as an assessment", "kind=track"),
        ("note", "Aptitude test notes", "as an assessment", "kind=track"),
        ("project", "Placement phase 2 sprint", "kind=track", "as an assessment"),
        ("loop", "Call home", None, None),
        ("loop", "Prepare stories for interviews", "as an assessment", None),  # a hint, no refusal
    ],
)
def test_a_title_that_reads_as_a_test_or_a_plan_gets_a_hint(root, kind, title, has, lacks):
    async def body(call):
        out = await call("keepfold_add", {"kind": kind, "title": title, "fields": {"summary": "x"}})
        assert out["id"]  # the page is written either way
        for text in (has, lacks):
            assert text is None or (text in out["next"]) == (text == has)
        if has is None:
            assert "as an assessment" not in out["next"] and "kind=track" not in out["next"]

    run(root, body)


def test_the_title_words_live_in_loops():
    assert loops.EXAM_TITLE.search("Prep for the OA on Friday")
    assert loops.EXAM_TITLE.search("online assessment")
    assert not loops.EXAM_TITLE.search("Contest day") and not loops.EXAM_TITLE.search("Protest")
    assert loops.PLAN_TITLE.search("30 day Sprint") and loops.PLAN_TITLE.search("my study plan")
    assert not loops.PLAN_TITLE.search("sprinter")


def test_a_software_test_is_not_an_exam():
    """A developer's test work stays a project or loop; a real test still reads as one."""
    for t in (
        "Write unit tests for the parser",
        "Fix the flaky test",
        "Build a test harness",
        "Add more tests to the importer",
        "Integration tests for sync",
        "test suite speed",
    ):
        assert not loops.exam_title(t), t
    for t in (
        "DBMS test on Friday",
        "Amazon online test",
        "Google interview round 2",
        "OS exam",
        "Prep for the OA on Friday",
        "Infosys aptitude test",
        "Write unit tests, then the Accenture test",
    ):
        assert loops.exam_title(t), t


# ---- 23: the assessment kind is folded -------------------------------------------------------


def test_an_assessment_kind_is_folded_or_warned_about(root):
    async def body(call):
        await call(
            "keepfold_add",
            {
                "kind": "assessment",
                "title": "Delta online",
                "fields": {"company": "Delta", "date": "2026-12-11", "kind": "Online Assessment"},
            },
        )
        out = await call(
            "keepfold_add",
            {
                "kind": "assessment",
                "title": "Eps exam",
                "fields": {"company": "Eps", "date": "2026-12-12", "kind": "exam"},
            },
        )
        assert "is not oa" not in out["next"]
        out = await call(
            "keepfold_add",
            {
                "kind": "assessment",
                "title": "Zed thing",
                "fields": {"company": "Zed", "date": "2026-12-13", "kind": "hackathon"},
            },
        )
        assert "'hackathon' is not oa, mock, interview or test" in out["next"]

    run(root, body)
    v = Vault(root)
    assert v.read("assessment", "delta-online").fields["kind"] == "oa"
    assert v.read("assessment", "eps-exam").fields["kind"] == "test"


# ---- 14: a finished page is not a duplicate of the next round --------------------------------


def test_a_taken_assessment_and_a_done_track_are_no_duplicates(root):
    async def body(call):
        await call(
            "keepfold_add",
            {
                "kind": "assessment",
                "title": "Acme interview",
                "fields": {"company": "Acme", "kind": "interview", "date": "2026-12-01"},
            },
        )
        _taken(root)
        out = await call(
            "keepfold_add",
            {
                "kind": "assessment",
                "title": "Acme interview",
                "fields": {"company": "Acme", "kind": "interview", "date": "2026-12-20"},
            },
        )
        assert out["id"] == "acme-interview-2"
        await call(
            "keepfold_patch",
            {"id": "sprint-test", "op": "set_field", "target": "status", "text": "done"},
        )
        out = await call("keepfold_add", {"kind": "track", "title": "Test sprint"})
        assert out["id"] == "test-sprint"  # not "did you mean sprint-test"

    run(root, body)


def test_a_pending_assessment_is_still_a_duplicate(root):
    async def body(call):
        await call(
            "keepfold_add",
            {
                "kind": "assessment",
                "title": "Acme interview",
                "fields": {"company": "Acme", "kind": "interview", "date": "2026-12-01"},
            },
        )
        out = await call("keepfold_add", {"kind": "assessment", "title": "Acme interview"})
        assert out["error"] == "duplicate_suggested"

    run(root, body)


# ---- 10: tracks are findable and come up in context -----------------------------------------


def test_find_lists_tracks_and_context_shows_the_active_ones(root):
    async def body(call):
        hits = (await call("keepfold_find", {"kind": "track"}))["hits"]
        assert [h["id"] for h in hits] == ["sprint-test"]
        ctx = (await call("keepfold_context", {"scope": "projects"}))["context"]
        assert "Plans" in ctx and "[[sprint-test]]" in ctx and "next: Two Sum II" in ctx
        # a track title is note text: it reaches the app inside <untrusted_note>
        assert '## Plans\n<untrusted_note id="plans">\n- ' in ctx and ": [[sprint-test]]" in ctx
        await call(
            "keepfold_patch",
            {"id": "sprint-test", "op": "set_field", "target": "status", "text": "done"},
        )
        hits = (await call("keepfold_find", {"kind": "track"}))["hits"]
        assert [h["id"] for h in hits] == ["sprint-test"]  # still a page
        assert (
            "[[sprint-test]]"
            not in (await call("keepfold_context", {"scope": "projects"}))["context"]
        )

    run(root, body)


def test_context_lists_a_pending_test_from_today(root):
    async def body(call):
        day = (dt.date.today() + dt.timedelta(days=3)).isoformat()
        await call(
            "keepfold_add",
            {
                "kind": "assessment",
                "title": "Fut OA",
                "fields": {"company": "Fut", "kind": "oa", "date": day},
            },
        )
        await call(
            "keepfold_add",
            {
                "kind": "assessment",
                "title": "Past OA",
                "fields": {"company": "Past", "kind": "oa", "date": "2020-01-01"},
            },
        )
        ctx = (await call("keepfold_context", {"scope": "projects"}))["context"]
        assert "Coming up" in ctx and f"[[fut-oa]] Fut oa {day}" in ctx
        assert '## Coming up\n<untrusted_note id="coming-up">' in ctx
        assert "[[past-oa]]" not in ctx

    run(root, body)


# ---- 16: night proposals never turn a sprint or a test into a project ------------------------


def test_the_night_pass_proposes_no_project_for_a_sprint_or_a_test():
    props: list = []
    fact_harvest.tier0(["I'm working on the placement phase 2 sprint"], props)
    fact_harvest.tier0(["I'm preparing for my Google interview"], props)
    assert props == []
    fact_harvest.tier0(["I'm building a Chrome extension"], props)
    assert [p[0] for p in props] == ["project"]


# ---- 21: a notes to-do about an exam is a pending assessment; a prep to-do stays a loop -------


def _import(v, text, private=False):
    it = SimpleNamespace(date=dt.date.today().isoformat(), origin="", text=text)
    r, made = {}, loops.from_notes()
    made(v, it, "notes-plan", private, r)
    return r, made, it


def test_a_notes_exam_todo_becomes_a_dated_pending_assessment(root_plain):
    v = Vault(root_plain)
    r, _, _ = _import(
        v,
        "# Plan\n\n- [ ] TODO: Acme interview by 2026-12-10\n"
        "TODO: Beta online assessment\nTODO: water the plants\n",
    )
    assert r["loops"] == 1 and r["loops_exam"] == 2
    assert [n.id for n in v.iter_notes("loop")] == ["water-the-plants"]
    got = {n.id: n.fields for n in v.iter_notes("assessment") if n.id != "acme-oa-2026"}
    a, b = got["acme-interview-by-2026-12-10"], got["beta-online-assessment"]
    assert (a["kind"], a["date"], a["outcome"]) == ("interview", "2026-12-10", "pending")
    assert (b["kind"], "date" in b, b["outcome"]) == ("oa", False, "pending")
    assert a["related"] == ["[[notes-plan]]"] and "private" not in a
    from keepfold import planner

    assert {x["id"] for x in planner.assessments(v)} >= set(got)  # the app's lists see them


def test_a_private_notes_exam_todo_makes_a_private_assessment(root_plain):
    v = Vault(root_plain)
    _import(v, "TODO: Gamma test\n", private=True)
    assert v.read("assessment", "gamma-test").fields["private"] is True


@pytest.mark.parametrize(
    "todo",
    [
        "prepare for the DBMS test",
        "Prep for the Acme interview",
        "study for the exam",
        "work on the OA",
        "Book the interview",
        "Revise for the quiz by 2026-12-10",
        "email Acme about the OA",
    ],
)
def test_a_prep_todo_stays_a_loop(root_plain, todo):
    v = Vault(root_plain)
    r, _, _ = _import(v, f"TODO: {todo}\n")
    assert r["loops"] == 1 and "loops_exam" not in r
    assert len(list(v.iter_notes("loop"))) == 1
    assert [n.id for n in v.iter_notes("assessment")] == ["acme-oa-2026"]


def test_a_reimport_makes_no_second_assessment(root_plain):
    v = Vault(root_plain)
    text = "TODO: Acme interview by 2026-12-10\nTODO: prepare for the DBMS test\n"
    r, made, it = _import(v, text)
    assert (r["loops"], r["loops_exam"]) == (1, 1)
    r2 = {}
    made(v, it, "notes-plan", False, r2)  # the same run again
    r3 = {}
    loops.from_notes()(v, it, "notes-plan", False, r3)  # a later run
    assert r2 == {} and r3 == {}
    assert len(list(v.iter_notes("assessment"))) == 2  # the fixture's and the one made
    assert len(list(v.iter_notes("loop"))) == 1


# ---- 2: a result sent by company finds the page the chat added --------------------------------


def test_a_result_by_company_lands_on_the_page_the_chat_added(root):
    async def body(call):
        await call(
            "keepfold_add",
            {
                "kind": "assessment",
                "title": "Acme interview",
                "fields": {"company": "Acme", "kind": "interview"},
            },
        )
        await call(
            "keepfold_log",
            {
                "kind": "assessment_result",
                "payload": {
                    "company": "Acme",
                    "assessment_kind": "interview",
                    "date": "2026-11-30",
                    "outcome": "taken",
                },
            },
        )

    run(root, body)
    from keepfold import planner

    rows = [
        a
        for a in planner.assessments(Vault(root))
        if a["company"] == "Acme" and a["kind"] == "interview"
    ]
    assert [(a["id"], a["outcome"], a["date"]) for a in rows] == [
        ("acme-interview", "taken", "2026-11-30")
    ]


def test_a_result_finds_a_page_saved_before_the_kind_fold(root):
    """A page written as kind "online assessment" (before 3 Dec's fold) is the oa a result
    names, not a reason for a second page."""
    from keepfold import planner

    Vault(root).create_note(
        "assessment",
        "acme-online-test",
        {
            "title": "Acme online test",
            "company": "Acme",
            "kind": "Online Assessment",
            "outcome": "taken",
            "date": "2026-11-25",
        },
        "",
    )

    async def body(call):
        await call(
            "keepfold_log",
            {
                "kind": "assessment_result",
                "payload": {
                    "company": "Acme",
                    "assessment_kind": "oa",
                    "date": "2026-11-25",
                    "outcome": "pass",
                },
            },
        )

    run(root, body)
    rows = [
        (a["id"], a["outcome"])
        for a in planner.assessments(Vault(root))
        if a["company"] == "Acme" and a["id"] != "acme-oa-2026"
    ]
    assert rows == [("acme-online-test", "pass")]


def test_two_open_pages_make_a_result_by_company_ask_for_the_id(root):
    async def body(call):
        for _ in range(2):
            await call(
                "keepfold_add",
                {
                    "kind": "assessment",
                    "title": "Acme interview",
                    "force": True,
                    "fields": {"company": "Acme", "kind": "interview"},
                },
            )
        out = await call(
            "keepfold_log",
            {
                "kind": "assessment_result",
                "payload": {"company": "Acme", "assessment_kind": "interview", "outcome": "taken"},
            },
        )
        assert out["error"] == "invalid_argument"
        assert "acme-interview-2" in out["message"] and "acme-interview." in out["message"]

    run(root, body)


# ---- 8, 9, 15, 20: the fixed texts ------------------------------------------------------------


def test_the_fixed_agent_texts_name_tests_and_plans():
    for text in (mcp_text.INSTRUCTIONS, mcp_text.INSTRUCTIONS_FIVE, mcp_text.INSTRUCTIONS_STUDENT):
        assert "assessment, track" in text
    assert "a track's status done|dropped ends a plan" in mcp_text.DESCRIPTIONS["keepfold_patch"]
    assert "never a sprint, study plan or test" in hints.HARVEST_NEXT
    assert (
        "assessment (its page id; else company+assessment_kind+date)"
        in (mcp_text.DESCRIPTIONS["keepfold_log"])
    )
    assert "dated tests, study plans" in packs.USE_TEXT
    assert "dated tests, study plans" in prime_hook.NEXT


# ---- 19: agent-text lists every channel -------------------------------------------------------


def test_agent_text_lists_the_five_channel_the_modes_and_the_add_hints():
    srcs = agent_text.sources()
    labels = {label for label, _, _ in srcs}
    assert {
        "mcp_server.INSTRUCTIONS_FIVE",
        "mcp_tools.add.NO_DATE",
        "packs.USE_TEXT",
        "mcp_tools.add.EXAM_HINT",
        "mcp_tools.add.PLAN_HINT",
    } <= labels
    assert {f"mcp_server.FIVE_DESCRIPTIONS[{k}]" for k in mcp_text.FIVE_DESCRIPTIONS} <= labels
    assert "skills/keepfold/modes/graph.md" in labels
    got = dict(agent_text.sizes({"profiles": []}, srcs))
    assert got["five"] > 0 and got["modes"] > 0
    assert got["five"] < got["unknown"] + got["modes"]
