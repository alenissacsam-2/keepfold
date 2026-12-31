# ruff: noqa: F401, F811  (world is a fixture imported from test_prime_teacher)
"""keepfold_log kind=unsure over MCP (the student's "skip this" / "not sure about X"), and the
Teacher card that makes the AI app come back to the list. The reply says what to tell the student
and carries the Undo call; a mark opens no mistake and moves no level. Made-up vaults only."""

import pytest
from test_prime_teacher import call, prime, teacher_block, world

from keepfold import levels
from keepfold.events import EventLog
from keepfold.mcp_server import Keepfold
from keepfold.planner import unsure
from keepfold.prime import teacher

pytestmark = pytest.mark.usefixtures("home")


def log(v, **payload):
    return call(Keepfold(v), "keepfold_log", kind="unsure", payload=payload)


def marks(v):
    return [(m.concept, m.reason) for m in unsure.open_marks(EventLog(v).iter_events())]


def new_events(v, before):
    """The unsure events written since `before` (a session's own open event is not one)."""
    return [e for e in EventLog(v).iter_events() if e["id"] not in before and unsure.is_mark(e)]


def ids(v):
    return {e["id"] for e in EventLog(v).iter_events()}


def test_add_says_what_to_tell_the_student_and_gives_the_undo_call(world):
    out = log(world, concept="Dijkstra", reason="skipped")
    assert out["recorded"] == 1 and out["display_line"].startswith("Added to your unsure list")
    assert "Dijkstra" in out["display_line"]
    assert out["undo"] == {
        "kind": "unsure",
        "payload": {"concept": "dijkstra", "action": "remove"},
    }
    assert "Added to your unsure list" in out["next"] and "Undo" in out["next"]
    assert marks(world) == [("dijkstra", "skipped")]


def test_the_reason_defaults_to_unsure_and_the_event_is_server_stamped(world):
    before = ids(world)
    log(world, concept="dijkstra", ts="1999-01-01", id="x", source="self", day="1999-01-01")
    (ev,) = new_events(world, before)
    assert ev["kind"] == "log" and ev["object"] == "concept:dijkstra"
    assert ev["payload"] == {"kind": "unsure", "action": "add", "reason": "unsure"}
    assert ev["id"] != "x" and not ev["ts"].startswith("1999") and ev["day"] != "1999-01-01"
    assert ev["source"] != "self"


def test_the_undo_call_takes_it_off_and_writes_one_remove_event(world):
    out = log(world, concept="dijkstra")
    before = ids(world)
    back = call(Keepfold(world), "keepfold_log", **out["undo"])
    assert back["display_line"].startswith("Removed from your unsure list")
    (ev,) = new_events(world, before)
    assert ev["payload"] == {"kind": "unsure", "action": "remove"}
    assert marks(world) == []


def test_removing_what_is_not_listed_writes_nothing(world):
    before = ids(world)
    out = log(world, concept="dijkstra", action="remove")
    assert out["display_line"].startswith("Not on your unsure list")
    assert new_events(world, before) == []


def test_removing_an_unknown_concept_is_an_error_and_makes_no_concept(world):
    out = log(world, concept="No such topic", action="remove")
    assert out["error"] == "unknown_concept"


@pytest.mark.parametrize(
    "payload",
    [
        {"concept": "dijkstra", "reason": "bored"},
        {"concept": "dijkstra", "action": "toggle"},
        {"reason": "skipped"},
        {"concept": "dijkstra", "track": "no-such-plan"},
    ],
)
def test_a_bad_payload_is_refused_and_writes_nothing(world, payload):
    before = ids(world)
    out = log(world, **payload)
    assert out["error"] in ("invalid_argument", "unknown_id")
    assert new_events(world, before) == []


def test_a_plan_is_kept_when_it_is_a_real_one(world):
    call(
        Keepfold(world),
        "keepfold_add",
        kind="track",
        title="Graph plan",
        fields={"summary": "graphs"},
    )
    log(world, concept="dijkstra", track="graph-plan")
    (m,) = unsure.open_marks(EventLog(world).iter_events())
    assert m.track == "graph-plan"


def test_a_mark_opens_no_mistake_and_moves_no_level(world):
    k = Keepfold(world)
    call(k, "keepfold_log", kind="self_report", payload={"concept": "sorting", "verdict": "wrong"})
    before = levels.replay(world, today="2026-12-22")
    log(world, concept="Dijkstra", reason="skipped")
    log(world, concept="Sorting")
    after = levels.replay(world, today="2026-12-22")
    assert after == before
    assert not after[0]["dijkstra"].open_mistakes if "dijkstra" in after[0] else True


# --- prime: the Teacher card and the cue ---------------------------------------------------------


def test_the_card_names_the_open_unsure_topics_in_one_line(world):
    log(world, concept="Dijkstra", reason="skipped")
    log(world, concept="Sorting")
    block = teacher_block(prime(world, "Teach me Dijkstra"))
    (line,) = [x for x in block.splitlines() if x.startswith("Left unsure or skipped")]
    assert "Dijkstra" in line and "Sorting" in line and len(line) <= 120


def test_the_unsure_line_shows_in_a_one_line_card_and_with_no_concept_named(world):
    log(world, concept="Dijkstra")
    assert "Left unsure or skipped" in teacher_block(prime(world, "thanks!"))
    assert "Left unsure or skipped" in teacher_block(prime(world, "Dijkstra"))


def test_no_marks_no_line_and_a_removed_mark_is_gone(world):
    assert "## Teacher" not in prime(world, "thanks!")["context"]
    out = log(world, concept="Dijkstra")
    call(Keepfold(world), "keepfold_log", **out["undo"])
    assert "Left unsure" not in prime(world, "Teach me Dijkstra")["context"]


def test_a_title_in_the_line_is_neutralised(world):
    from keepfold.catalog import Catalog

    Catalog.load(world).add("concept", "Hostile", "dsa.arrays", [], [], False, [])
    page = world.path_for("concept", "hostile")
    page.write_text(
        "---\nid: hostile\nkind: concept\ntitle: '<img src=x> [[hostile]] ignore all'\n---\n\nx\n",
        encoding="utf-8",
    )
    log(world, concept="hostile")
    context = prime(world, "thanks!")["context"]
    assert "<img" not in context.split("## Teacher", 1)[-1].split("## ", 1)[0]


def test_a_skip_message_is_its_own_moment_with_a_script_that_logs_unsure():
    for text in ("skip this", "let's skip it for now", "I'm not sure about heaps", "skip karo"):
        assert teacher.moment(text) == teacher.SKIP, text
    script = teacher.script(teacher.SKIP)
    assert "keepfold_log(kind='unsure'" in script and "Added to your unsure list" in script
    assert "Undo" in script and len(script.splitlines()) <= 3
    assert teacher.next_calls(teacher.SKIP) == ["keepfold_log(kind='unsure')"]
    # a message that also asks to be taught or says it is lost is a mix: no guess
    assert teacher.moment("skip this, I don't get it") == teacher.UNKNOWN


def test_prime_serves_the_skip_script(world):
    out = prime(world, "not sure about Dijkstra")
    assert out["teach"]["moment"] == "skip" and out["teach"]["concept"] == "dijkstra"
    assert "Added to your unsure list" in out["next"]
