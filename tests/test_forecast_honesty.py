"""P1-04: the learner model checked against reality. A test's forecast (checked Solid only) is
stored once as a server-written event and compared with the result logged later; a grader's
`predicted_p` is reported per model; the offloading mirror counts solutions given; levels never
read any of it. Made-up vaults only (tests/fixtures/vault_mini)."""

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import events as vault_events
from conftest import note, run

from keepfold import events, learning_eval, planner
from keepfold.catalog import Catalog
from keepfold.events import EventLog, local_day
from keepfold.levels import fold
from keepfold.tools.engine import Engine
from keepfold.tools.read.recall import RecallTools
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"
MODEL = {"client": "claude-desktop", "model": "some-model"}


@pytest.fixture
def log(tmp_path, monkeypatch):
    monkeypatch.setattr(events, "local_day", lambda ts, tz=None: local_day(ts, UTC))
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    (root / ".keepfold").mkdir(exist_ok=True)
    return EventLog(Vault(root))


def at(day: int) -> datetime:
    return datetime(2026, 11, day, 12, tzinfo=UTC)


def put(log, day, kind="grade", source="tutor", grader=MODEL, predicted_p=None, **fields):
    return log.append(
        session="cli",
        kind=kind,
        source=source,
        grader=grader,
        predicted_p=predicted_p,
        now=at(day),
        fields=fields,
    )


def grade(log, concept, day, **extra):
    fields = {"object": f"concept:{concept}", "verdict": "correct", "question": "q", **extra}
    return put(log, day, **{"item_type": "application", "confidence": 4, **fields})


def spaced(log, concept, **extra):
    """Pass days 1 and 8: Solid. A `source` of external makes it checked, else it is AI-graded."""
    return [grade(log, concept, d, **extra) for d in (1, 8)]


# ---- the forecast -----------------------------------------------------------------------------


def test_the_forecast_counts_checked_solid_only(log):
    spaced(log, "two-pointers")  # AI-graded Solid: Practiced
    spaced(log, "arrays-basics", source="external")  # checked Solid
    states = fold(log.iter_events(), "2026-11-09")[0]
    test = {"id": "t1", "tests": {"two-pointers": 1, "arrays-basics": 1}}
    got = planner.forecast_payload(log.vault, Catalog.load(log.vault), states, test)
    assert got == {
        "kind": "forecast",
        "assessment": "t1",
        "predicted": 0.5,
        "concepts": ["arrays-basics"],
        "tested": 2,
    }
    assert planner.forecast_payload(log.vault, Catalog.load(log.vault), states, {"id": "x"}) is None


def forecast(day, assessment, predicted):
    pl = {"kind": "forecast", "assessment": assessment, "predicted": predicted}
    return {"id": f"f{day}{assessment}", "kind": "log", "day": day, "payload": pl}


def result(day, assessment, outcome):
    pl = {"kind": "assessment_result", "assessment": assessment, "outcome": outcome}
    return {"id": f"r{day}{assessment}", "kind": "log", "day": day, "payload": pl}


def test_a_result_is_compared_with_the_forecast_made_before_it():
    evs = [
        forecast("1", "a", 0.8),
        forecast("2", "a", 0.1),  # a test keeps its first forecast
        forecast("1", "b", 0.4),
        result("5", "a", "pass"),
        result("5", "b", "fail"),
        result("5", "c", "pass"),  # no forecast was made for it
        forecast("6", "d", 0.9),  # forecast with no result yet
    ]
    check = planner.forecast_check(evs)
    assert check == {"n": 2, "passed": 1, "mean": 0.6}
    assert planner.forecast_line(check) == "Test forecasts said 60% on average; you passed 1 of 2."
    assert planner.forecast_check([forecast("1", "a", 0.5)]) is None
    assert planner.forecast_line(None) is None


def test_a_result_before_the_forecast_and_a_pending_outcome_do_not_count():
    assert planner.forecast_check([result("1", "a", "pass"), forecast("2", "a", 0.5)]) is None
    assert planner.forecast_check([forecast("1", "a", 0.5), result("2", "a", "taken")]) is None


def test_a_voided_forecast_is_ignored():
    evs = [forecast("1", "a", 0.8), result("5", "a", "pass")]
    evs.append({"id": "v", "kind": "void", "ref": evs[0]["id"]})
    assert planner.forecast_check(evs) is None


def test_home_stores_one_forecast_per_test_and_the_week_compares_it(root, home):
    soon = local_day(datetime.now(UTC) + timedelta(days=6))
    note(
        root,
        "assessments/g-oa.md",
        f'id: "g-oa"\ncompany: "Google"\nkind: "oa"\ndate: "{soon}"\noutcome: "pending"\n'
        'tests: {"concept:two-pointers": 1}\n',
        "# Google OA",
    )

    def forecasts():
        return [
            e["payload"]
            for e in vault_events(root)
            if e["kind"] == "log" and e["payload"].get("kind") == "forecast"
        ]

    async def home_twice(call):
        await call("keepfold_start")
        await call("keepfold_start")

    run(root, home_twice)
    assert [(f["assessment"], f["predicted"], f["concepts"]) for f in forecasts()] == [
        ("g-oa", 0.0, [])
    ]

    out = {}

    async def finish(call):
        await call(
            "keepfold_log",
            {"kind": "assessment_result", "payload": {"assessment": "g-oa", "outcome": "pass"}},
        )
        out.update(await call("keepfold_start", {"mode": "week"}))

    run(root, finish)
    assert out["week"]["forecast_check"] == {"n": 1, "passed": 1, "mean": 0.0}
    assert "Test forecasts said 0% on average; you passed 1 of 1." in out["display"]
    assert len(forecasts()) == 1


def test_a_forecast_event_changes_no_level(log):
    spaced(log, "two-pointers", source="external")
    before = fold(log.iter_events(), "2026-11-09")[0]
    put(log, 9, kind="log", object="assessment:t1", payload=forecast("9", "t1", 0.5)["payload"])
    after = fold(log.iter_events(), "2026-11-09")[0]
    assert before == after


# ---- the grader report and the offloading mirror ----------------------------------------------


def test_the_report_splits_forecast_and_pass_rate_by_grader_model(log):
    for day, model, verdict in (
        (1, "lenient", "correct"),
        (2, "lenient", "correct"),
        (3, "strict", "wrong"),
    ):
        put(
            log,
            day,
            grader={"client": "c", "model": model},
            predicted_p=0.5,
            object="concept:two-pointers",
            verdict=verdict,
            question="q",
            hints=0,
        )
    rows = learning_eval.report(log.iter_events())["splits"]["grader_model"]
    assert rows["lenient"]["n"] == 2 and rows["lenient"]["base_rate"] == 1.0
    assert rows["lenient"]["mean_p"] == 0.5  # passes above its forecasts: a lenient grader shows
    assert rows["strict"]["base_rate"] == 0.0


def test_the_offloading_mirror_counts_solutions_given_and_own_answers(log):
    for day, hints, verdict in (
        (1, 3, "correct"),
        (2, 0, "correct"),
        (3, 0, "wrong"),
        (4, 1, "correct"),
    ):
        put(log, day, object="concept:two-pointers", verdict=verdict, question="q", hints=hints)
    m = learning_eval.offload_mirror(log.iter_events())
    assert m == {"total": 4, "given": 1, "own": 2, "own_right": 1}
    assert learning_eval.offload_line(m) == "Solution given in 1 of 4; 50 percent right on your own"
    assert learning_eval.offload_line({**m, "given": 0}) is None  # nothing was given
    assert learning_eval.offload_line({**m, "own": 0}) is None  # nothing to compare with
    assert learning_eval.offload_mirror(log.iter_events(), hide={"two-pointers"})["total"] == 0


# ---- honest double (recall check=true) ---------------------------------------------------------


def verdict_of(log, source):
    """The check verdict for a concept graded Solid on two days by `source`."""
    spaced(log, "two-pointers", source=source)
    states = fold(log.iter_events(), "2026-11-09")[0]
    fake = SimpleNamespace(index=SimpleNamespace(states=states), _state=Engine._state)
    hit = {"id": "two-pointers", "title": "Two pointers"}
    return RecallTools._check_row(fake, "I know two pointers", hit, set())


def test_a_concept_only_the_chat_model_graded_hedges_and_a_checked_one_is_ok(log):
    row = verdict_of(log, "tutor")
    assert (row["verdict"], row["graded"]) == ("hedge", "AI only")


def test_one_independent_piece_makes_it_ok(log):
    assert verdict_of(log, "external")["verdict"] == "ok"
