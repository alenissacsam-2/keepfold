"""Study time and the streak per learning path: pure folds over hand-made events (no vault)."""

from datetime import UTC, date, datetime

import pytest

from keepfold import events, planner
from keepfold.planner.path_activity import GAP_MAX, LONE

TODAY = date(2026, 12, 21)


def ev(ts: str, concept: str, kind: str = "grade", **fields) -> dict:
    """An event as the log stamps it: `day` is the local day of `ts` (UTC zone, 04:00 rollover)."""
    when = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    return {
        "id": ts,
        "ts": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "day": events.local_day(when, UTC),
        "kind": kind,
        "object": f"concept:{concept}",
        "verdict": "correct",
        **fields,
    }


def mins(evs: list[dict], concepts: list[str], day: str) -> int:
    return planner.path_minutes(concepts, planner.study_activity(evs, {}), day)


def test_gaps_up_to_the_limit_add_up_and_the_last_event_of_a_run_adds_nothing():
    evs = [
        ev("2026-12-20 10:00:00", "a"),
        ev("2026-12-20 10:05:00", "a"),
        ev("2026-12-20 10:07:00", "b"),
    ]
    assert mins(evs, ["a", "b"], "2026-12-20") == 7
    assert mins(evs, ["a"], "2026-12-20") == 7  # 5 min, then the 2 min to the event on `b`
    assert mins(evs, ["b"], "2026-12-20") == 0  # the last event of a run adds nothing


def test_a_lone_event_is_worth_two_minutes_and_a_gap_over_the_limit_splits_the_run():
    assert LONE == 120 and GAP_MAX == 900
    assert mins([ev("2026-12-20 10:00:00", "a")], ["a"], "2026-12-20") == 2
    two = [ev("2026-12-20 10:00:00", "a"), ev("2026-12-20 10:15:01", "a")]
    assert mins(two, ["a"], "2026-12-20") == 4  # two lone events
    edge = [ev("2026-12-20 10:00:00", "a"), ev("2026-12-20 10:15:00", "a")]
    assert mins(edge, ["a"], "2026-12-20") == 15  # a gap of exactly 15 min counts


def test_an_event_naming_two_concepts_of_one_path_counts_once():
    evs = [ev("2026-12-20 10:00:00", "a", also=["b"]), ev("2026-12-20 10:04:00", "a")]
    assert mins(evs, ["a", "b"], "2026-12-20") == 4
    assert mins(evs, ["b"], "2026-12-20") == 4  # `b` alone gets the first event's four minutes


def test_the_local_day_decides_which_day_an_event_counts_on():
    evs = [ev("2026-12-21 03:55:00", "a"), ev("2026-12-21 04:05:00", "a")]  # 04:00 rolls the day
    assert [e["day"] for e in evs] == ["2026-12-20", "2026-12-21"]
    assert mins(evs, ["a"], "2026-12-20") == 2 and mins(evs, ["a"], "2026-12-21") == 2


def test_events_that_are_not_study_or_have_no_ts_add_no_time():
    touch = ev("2026-12-20 10:01:00", "a", kind="touch")
    no_ts = {**ev("2026-12-20 10:02:00", "a"), "ts": "bad"}
    evs = [ev("2026-12-20 10:00:00", "a"), touch, no_ts]
    assert mins(evs, ["a"], "2026-12-20") == 2


@pytest.mark.parametrize(
    ("days", "want"),
    [
        (["2026-12-21", "2026-12-20", "2026-12-19"], 3),
        (["2026-12-20", "2026-12-19"], 2),  # none today yet: the streak ends yesterday
        (["2026-12-19", "2026-12-18"], 0),  # yesterday missed: broken
        (["2026-12-21", "2026-12-19"], 1),
        ([], 0),
    ],
)
def test_the_streak_runs_through_yesterday_when_today_has_no_study_yet(days, want):
    evs = [ev(f"{d} 12:00:00", "a") for d in days]
    act = planner.study_activity(evs, {})
    assert planner.path_streak(["a", "other"], act, TODAY) == want
