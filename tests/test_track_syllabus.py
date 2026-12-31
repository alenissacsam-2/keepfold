"""keepfold_add kind=track with a `syllabus`: units become areas, lessons concepts and steps; a
repeat call on the open track appends; the cap, the name limits and the instruction text."""

import re
from datetime import date
from pathlib import Path

import anyio
from conftest import run
from mcp import Client

from keepfold import flags, levels, mcp_text, pending, planner
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.mcp_server import build_server
from keepfold.tools.limits import SYLLABUS_MAX
from keepfold.tools.write import route
from keepfold.vault import Vault, VaultError, read_notes

UNITS = [
    {
        "unit": "States and power",
        "lessons": [
            f"1.{n} Lesson {w}" for n, w in enumerate("one two three four five six".split(), 1)
        ],
    },
    {
        "unit": "Rights and law",
        "lessons": [
            f"2.{n} Lesson {w}" for n, w in enumerate("one two three four five six".split(), 1)
        ],
    },
]
TRACK = {
    "kind": "track",
    "title": "Political mind",
    "fields": {"subject": "Politics", "summary": "A course in politics"},
    "syllabus": UNITS,
}


def study_path(root, track_id):
    vault = Vault(root)
    pcs = levels.problem_concepts(vault)
    activity = planner.study_activity(list(EventLog(vault).iter_events()), pcs)
    paths = planner.paths(
        vault,
        Catalog.load(vault),
        hide=set(),
        pcs=pcs,
        today=date(2026, 12, 22),
        activity=lambda: activity,
    )
    return next(p for p in paths if any(ph.id == track_id for ph in p.phases))


def test_twelve_lessons_in_two_units_make_two_areas_twelve_concepts_and_twelve_steps(root):
    got = {}

    async def body(call):
        got.update(await call("keepfold_add", TRACK))

    run(root, body)
    assert got["id"] == "political-mind" and got["syllabus"] == {"lessons": 12, "appended": False}
    v = Vault(root)
    cat = Catalog.load(v)
    areas = [e for e in cat.entries.values() if e.kind == "area" and e.domain == "politics"]
    lessons = [e for e in cat.entries.values() if e.kind == "concept" and e.domain == "politics"]
    assert [a.title for a in areas] == ["States and power", "Rights and law"]
    assert len(lessons) == 12
    first, second = lessons[0], lessons[1]
    assert first.aliases == ["1.1"]
    assert all(e.requires == [] for e in lessons)  # the order is a suggestion, no prerequisite
    assert "Suggested order only" in (root / "concepts" / f"{second.id}.md").read_text("utf-8")
    page = (root / "tracks" / "political-mind.md").read_text(encoding="utf-8")
    assert 'subject: "politics"' in page
    assert page.count("- [ ] [[") == 12 and "## States and power" in page
    assert f"## Rights and law\n- [ ] [[{lessons[6].id}]] 2.1 Lesson one" in page
    [plan] = [p for p in planner.plans(v, cat) if p["id"] == "political-mind"]
    assert [s["id"] for s in plan["steps"]] == [e.id for e in lessons]
    # no lesson is a pending concept: the plan says where it belongs
    notes = read_notes(v, "concept")
    assert not {e.id for e in lessons} & pending.pending_ids(notes, EventLog(v).iter_events())


def test_the_study_path_of_the_track_lists_exactly_its_twelve_lessons(root):
    async def body(call):
        await call("keepfold_add", TRACK)

    run(root, body)
    path = study_path(root, "political-mind")
    cat = Catalog.load(Vault(root))
    lessons = {e.id for e in cat.entries.values() if e.kind == "concept" and e.domain == "politics"}
    assert len(lessons) == 12 and set(path.concepts) == lessons


def test_a_repeat_call_with_the_title_of_the_open_track_appends_and_is_no_duplicate(root):
    more = {
        "kind": "track",
        "title": "Political mind",
        "syllabus": [UNITS[1], {"unit": "Economy", "lessons": ["3.1 Markets", "3.2 Trade"]}],
    }
    got = {}

    async def body(call):
        await call("keepfold_add", TRACK)
        got.update(await call("keepfold_add", more))

    run(root, body)
    assert got["syllabus"] == {"lessons": 8, "appended": True}
    page = (root / "tracks" / "political-mind.md").read_text(encoding="utf-8")
    assert page.count("- [ ] [[") == 14  # the six repeated lessons are linked once, not twice
    assert page.count("## Rights and law") == 1 and "## Economy" in page
    assert not (root / "tracks" / "political-mind-2.md").exists()
    cat = Catalog.load(Vault(root))
    assert (
        len([e for e in cat.entries.values() if e.kind == "concept" and e.domain == "politics"])
        == 14
    )


def test_more_than_the_cap_is_refused_and_writes_nothing(root):
    lessons = [f"Lesson {chr(97 + n // 26)}{chr(97 + n % 26)}" for n in range(SYLLABUS_MAX + 1)]
    got = {}

    async def body(call):
        got.update(
            await call("keepfold_add", {**TRACK, "syllabus": [{"unit": "All", "lessons": lessons}]})
        )

    run(root, body)
    assert (
        got["error"] == "invalid_argument"
        and "61 lessons" in got["message"]
        and "60" in got["message"]
    )
    assert not (root / "tracks" / "political-mind.md").exists()
    assert "politics" not in Catalog.load(Vault(root)).entries


def test_every_bad_name_is_named_in_one_refusal(root):
    bad = [
        {"unit": "Ok", "lessons": ["one two three four five six seven", "fine", "[[x]]"]},
        {"unit": "", "lessons": ["Fine"]},
        {"unit": "Empty", "lessons": []},
    ]
    got = {}

    async def body(call):
        got.update(await call("keepfold_add", {**TRACK, "syllabus": bad}))

    run(root, body)
    msg = got["message"]
    assert got["error"] == "invalid_argument"
    assert "seven" in msg and "[[x]]" in msg and "unit 2" in msg and "syllabus[3]" in msg


def test_a_syllabus_is_only_for_a_track_and_a_long_subject_is_refused(root):
    got = []

    async def body(call):
        got.append(await call("keepfold_add", {**TRACK, "kind": "note"}))
        long = "History, politics and economics from zero to expert level"
        got.append(await call("keepfold_add", {**TRACK, "fields": {"subject": long}}))

    run(root, body)
    assert "only for kind track" in got[0]["message"]
    assert "one track per field" in got[1]["message"]


def test_keepfold_write_create_takes_the_same_syllabus():
    tool, args = route("keepfold_write", {"op": "create", **TRACK}, lambda: True)
    assert tool == "keepfold_add" and args["syllabus"] == UNITS


def test_the_instruction_text_names_the_syllabus_the_taught_log_and_the_study_tools():
    for text in (mcp_text.INSTRUCTIONS, mcp_text.INSTRUCTIONS_FIVE, mcp_text.INSTRUCTIONS_STUDENT):
        assert "syllabus" in text and "taught" in text and len(text) <= 2000
        assert "usually" in text and "must" not in text.lower().replace("mustn", "")
    for text in (mcp_text.INSTRUCTIONS, mcp_text.INSTRUCTIONS_STUDENT):
        assert "keepfold_ask" in text and "keepfold_grade" in text
    assert "keepfold_add(" not in mcp_text.INSTRUCTIONS_FIVE
    assert "keepfold_add(" not in mcp_text.INSTRUCTIONS_STUDENT


def test_a_catalog_batch_saves_what_was_added_even_when_a_later_add_fails(root):
    v = Vault(root)
    cat = Catalog.load(v)
    cat.add("domain", "Batch subject")
    try:
        with cat.batch():
            cat.add("area", "First unit", "batch-subject")
            cat.add("concept", "First lesson", "batch-subject.first-unit")
            cat.add("concept", "Lost lesson", "no-such-area")
    except VaultError:
        pass
    got = Catalog.load(v).entries
    assert "batch-subject.first-unit" in got and "first-lesson" in got and "lost-lesson" not in got


def test_a_taught_summary_is_noted_with_its_date_under_the_concepts_notes(root):
    async def body(call):
        await call(
            "keepfold_log",
            {
                "kind": "taught",
                "payload": {"concept": "two-pointers", "summary": "Two ends,\nmove in."},
            },
        )
        await call("keepfold_log", {"kind": "taught", "payload": {"concept": "arrays-basics"}})

    before = (root / "concepts" / "arrays-basics.md").read_text(encoding="utf-8")
    run(root, body)
    page = (root / "concepts" / "two-pointers.md").read_text(encoding="utf-8")
    assert re.search(r"\n## Notes\n(?:.*\n)*?\d{4}-\d{2}-\d{2}: Two ends, move in\.\n", page)
    assert (root / "concepts" / "arrays-basics.md").read_text(encoding="utf-8") == before


def test_only_the_student_edition_is_told_to_teach_and_every_edition_keeps_ask_and_grade(
    root, home
):
    async def text():
        async with Client(build_server(Vault(root))) as c:
            return c.instructions

    (Path.home() / ".keepfold").mkdir(exist_ok=True)
    (Path.home() / ".keepfold" / "config.yaml").write_text("mcp: {tools: all}\n", encoding="utf-8")
    for edition in ("student", "personal", "business"):
        flags.set_edition(edition)
        got = anyio.run(text)
        assert ("The user is a student" in got) == (edition == "student"), edition
        assert "keepfold_ask" in got and "keepfold_grade" in got and "skill_use" in got
        assert ("syllabus" in got) == (edition == "student")


def test_one_lesson_reads_as_singular_and_its_concept_reads_as_the_apps_write(root):
    from keepfold import origin

    got = {}

    async def body(call):
        got.update(await call("keepfold_add", {**TRACK, "syllabus": UNITS[:1]}))
        got["one"] = await call(
            "keepfold_add",
            {**TRACK, "title": "Tiny", "syllabus": [{"unit": "Unit", "lessons": ["Only lesson"]}]},
        )

    run(root, body)
    assert "Filed 6 lessons in order" in got["next"]
    assert "Filed 1 lesson in order" in got["one"]["next"]
    v = Vault(root)
    made = {
        e.id
        for e in Catalog.load(v).entries.values()
        if e.kind == "concept" and e.domain == "politics"
    }
    assert made and made <= origin.ai_pages(EventLog(v).iter_events())  # not typed by the user
