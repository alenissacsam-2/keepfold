"""The unsure list (`planner.unsure`): a pure fold over `unsure` log events. A mark is added, taken
off by an Undo (`action: remove`), and cleared by a CHECKED pass on the concept after it (a click,
an answer that matched its key); a pass only the model graded, a miss and a pass before the mark
do not clear it. It sits beside progress: no level, mistake or state moves. Made-up events only."""

from datetime import UTC, datetime, timedelta

import pytest

from keepfold import levels, planner
from keepfold.events import EventLog
from keepfold.levels import APP_CLIENT
from keepfold.planner import unsure
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

MODEL = {"client": "claude-desktop", "model": "some-model"}
APP = {"client": APP_CLIENT, "model": "self"}
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
def log(root):
    return EventLog(Vault(root))


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def mark(log, minutes, concept="heap", action="add", reason="unsure", **extra):
    payload = {"kind": "unsure", "action": action, **extra}
    if action == "add":
        payload["reason"] = reason
    return log.append(
        session="cli",
        kind="log",
        source="tutor",
        grader=MODEL,
        now=at(minutes),
        fields={"object": f"concept:{concept}", "payload": payload},
    )


def grade(log, minutes, concept="heap", verdict="correct", grader=MODEL, **extra):
    return log.append(
        session="cli",
        kind="grade",
        source="tutor",
        grader=grader,
        now=at(minutes),
        fields={"object": f"concept:{concept}", "verdict": verdict, "question": "q", **extra},
    )


def ask(log, minutes, concept="heap", key="a heap"):
    return log.append(
        session="cli",
        kind="ask",
        source="tutor",
        grader=MODEL,
        now=at(minutes),
        fields={"object": f"concept:{concept}", "question": "q", "answer_key": key},
    )


def concepts(log) -> list[str]:
    return [m.concept for m in unsure.open_marks(log.iter_events())]


def test_a_mark_is_listed_with_its_reason_plan_and_day(log):
    mark(log, 0, reason="skipped", track="dsa-plan")
    (m,) = unsure.open_marks(log.iter_events())
    assert (m.concept, m.reason, m.track, m.day) == ("heap", "skipped", "dsa-plan", "2026-12-01")


def test_newest_mark_first_and_a_new_mark_on_a_listed_concept_replaces_it(log):
    mark(log, 0, "heap")
    mark(log, 1, "graphs")
    mark(log, 2, "heap", reason="skipped")
    marks = unsure.open_marks(log.iter_events())
    assert [(m.concept, m.reason) for m in marks] == [("heap", "skipped"), ("graphs", "unsure")]


def test_a_remove_event_is_the_undo(log):
    mark(log, 0)
    mark(log, 1, action="remove")
    assert concepts(log) == []
    mark(log, 2)  # marked again after the undo
    assert concepts(log) == ["heap"]


def test_a_voided_mark_is_not_listed(log):
    ev = mark(log, 0)
    log.append(session="cli", kind="void", source="tutor", now=at(1), fields={"ref": ev["id"]})
    assert concepts(log) == []


def test_a_checked_pass_after_the_mark_clears_it(log):
    mark(log, 0)
    grade(log, 5, grader=APP)  # the owner's click in the app
    assert concepts(log) == []


def test_an_answer_that_matched_its_key_clears_it(log):
    mark(log, 0)
    k = ask(log, 4)
    grade(log, 5, ref=k["id"], learner_answer="A Heap")
    assert concepts(log) == []


@pytest.mark.parametrize("verdict", ["wrong", "partial"])
def test_a_miss_does_not_clear_it(log, verdict):
    mark(log, 0)
    grade(log, 5, verdict=verdict, grader=APP)
    assert concepts(log) == ["heap"]


def test_a_pass_only_the_model_graded_does_not_clear_it(log):
    mark(log, 0)
    grade(log, 5)  # the model's own verdict, no key, no click
    log.append(
        session="cli",
        kind="log",
        source="self",
        grader=MODEL,
        now=at(6),
        fields={
            "object": "concept:heap",
            "payload": {"kind": "self_report", "concept": "heap", "verdict": "correct"},
        },
    )
    assert concepts(log) == ["heap"]


def test_a_key_the_answer_missed_does_not_clear_it(log):
    mark(log, 0)
    k = ask(log, 4)
    grade(log, 5, ref=k["id"], learner_answer="a stack")  # the model passed it against its key
    assert concepts(log) == ["heap"]


def test_a_checked_pass_before_the_mark_does_not_clear_it(log):
    grade(log, 0, grader=APP)
    mark(log, 5)
    assert concepts(log) == ["heap"]


def test_a_checked_pass_on_another_concept_does_not_clear_it(log):
    mark(log, 0)
    grade(log, 5, concept="graphs", grader=APP)
    assert concepts(log) == ["heap"]


def test_a_marked_again_concept_needs_a_pass_after_the_new_mark(log):
    mark(log, 0)
    grade(log, 5, grader=APP)
    mark(log, 10)
    assert concepts(log) == ["heap"]


def test_marks_move_no_level_mistake_or_progress(log):
    grade(log, 0, grader=APP)
    grade(log, 1, concept="graphs", verdict="wrong")
    before = levels.fold(list(log.iter_events()), "2026-12-02")
    mark(log, 5, reason="skipped")
    mark(log, 6, "graphs")
    mark(log, 7, "never-seen")  # a concept with no evidence at all
    mark(log, 8, "graphs", action="remove")
    after = levels.fold(list(log.iter_events()), "2026-12-02")
    assert after == before
    assert "never-seen" not in after[0]  # it gains no state either


def test_the_planner_sees_nothing_in_a_mark(root, log):
    v = Vault(root)
    before = planner.current_states(v, "2026-12-02", events=list(log.iter_events()))
    mark(log, 0, "recursion", reason="skipped")
    assert planner.current_states(v, "2026-12-02", events=list(log.iter_events())) == before
