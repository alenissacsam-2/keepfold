"""S9: a concept graded only by imports is first due spread over 14 days from the first live
event, behind FOLD_VERSION 2; fold version 1 and every concept with a live grade stay as before."""

import json
import shutil
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from keepfold import events
from keepfold.events import EventLog
from keepfold.levels import FOLD_VERSION, fold, replay
from keepfold.levels.accumulator import _Acc
from keepfold.levels.rating import _import_offset
from keepfold.levels.states import IMPORT_SPREAD_DAYS
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"
_local_day = events.local_day
IMPORTED = [f"imp-{i:02d}" for i in range(24)]
FIRST_LIVE = date(2026, 11, 10)


@pytest.fixture
def log(tmp_path, monkeypatch):
    monkeypatch.setattr(events, "local_day", lambda ts, tz=None: _local_day(ts, UTC))
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    return EventLog(Vault(root))


def grade(log, concept, day, source, verdict="correct", month=11):
    log.append(
        session="cli",
        kind="grade",
        source=source,
        now=datetime(2026, month, day, 12, tzinfo=UTC),
        fields={"object": f"concept:{concept}", "verdict": verdict, "question": "q"},
    )


def import_all(log):
    for c in IMPORTED:
        grade(log, c, 1, "imported", month=10)  # the import: all on one day
        grade(log, c, 2, "imported", month=10)


def mixed_log(log):
    import_all(log)
    grade(log, "live-only", 10, "tutor")  # the first live event
    grade(log, IMPORTED[0], 12, "tutor")  # one imported concept gets a live grade
    grade(log, "arrays-basics", 11, "imported")


def differing(old, new):
    """The concept ids whose state differs between two folds, with the fields that differ."""
    return {
        c: {k for k, v in asdict(new[c]).items() if v != asdict(old[c])[k]}
        for c in new
        if asdict(new[c]) != asdict(old[c])
    }


def test_import_only_concepts_spread_over_14_days_from_the_first_live_event(log):
    mixed_log(log)
    old, _ = fold(log.iter_events(), "2026-12-20", version=1)
    new, _ = fold(log.iter_events(), "2026-12-20")
    gated = set(IMPORTED[1:]) | {"arrays-basics"}
    assert set(differing(old, new)) <= gated
    assert max(old[c].next_due for c in IMPORTED[1:]) < "2026-11-01"  # all long overdue before
    dues = {c: date.fromisoformat(new[c].next_due) for c in IMPORTED[1:]}
    for c, due in dues.items():
        assert due == FIRST_LIVE + timedelta(days=_import_offset(c)), c
        assert FIRST_LIVE <= due < FIRST_LIVE + timedelta(days=IMPORT_SPREAD_DAYS)
        assert new[c].interval_days == (due - date(2026, 10, 2)).days
    assert len(set(dues.values())) > 5  # spread, not one day
    for c in IMPORTED[1:]:  # only the due date moves
        a, b = asdict(old[c]), asdict(new[c])
        assert {k for k in a if a[k] != b[k]} == {"next_due", "interval_days"}, c


def test_a_concept_with_a_live_grade_is_unchanged(log):
    mixed_log(log)
    old, _ = fold(log.iter_events(), "2026-12-20", version=1)
    new, _ = fold(log.iter_events(), "2026-12-20")
    for c in (IMPORTED[0], "live-only"):
        assert asdict(new[c]) == asdict(old[c]), c


def test_a_live_correct_credits_its_also_concepts(log):
    import_all(log)
    log.append(
        session="cli",
        kind="grade",
        source="tutor",
        now=datetime(2026, 11, 10, 12, tzinfo=UTC),
        fields={
            "object": "concept:live-only",
            "verdict": "correct",
            "question": "q",
            "also": [f"concept:{IMPORTED[1]}"],
        },
    )
    old, _ = fold(log.iter_events(), "2026-12-20", version=1)
    new, _ = fold(log.iter_events(), "2026-12-20")
    assert asdict(new[IMPORTED[1]]) == asdict(old[IMPORTED[1]])
    assert asdict(new[IMPORTED[2]]) != asdict(old[IMPORTED[2]])


def test_no_live_event_means_no_spread(log):
    import_all(log)
    old, _ = fold(log.iter_events(), "2026-12-20", version=1)
    new, _ = fold(log.iter_events(), "2026-12-20")
    assert {c: asdict(s) for c, s in new.items()} == {c: asdict(s) for c, s in old.items()}


def test_an_import_never_makes_a_concept_due_earlier(log):
    grade(log, "live-only", 1, "tutor")
    import_all(log)  # imported on 10-01/02, the first live event is later (11-01)
    grade(log, "late", 1, "imported", month=12)  # natural due after the whole spread window
    grade(log, "late", 2, "imported", month=12)
    old, _ = fold(log.iter_events(), "2026-12-20", version=1)
    new, _ = fold(log.iter_events(), "2026-12-20")
    assert new["late"].next_due >= old["late"].next_due


def test_the_offset_is_a_stable_hash_of_the_id():
    assert [_import_offset(c) for c in ("a", "b", "two-pointers")] == [
        _import_offset(c) for c in ("a", "b", "two-pointers")
    ]
    seen = {_import_offset(f"concept-{i}") for i in range(200)}
    assert seen == set(range(IMPORT_SPREAD_DAYS))
    assert FOLD_VERSION == 2


def test_the_cached_replay_and_a_resumed_state_match_the_fold(log):
    mixed_log(log)
    today = "2026-12-20"
    ref = {c: asdict(s) for c, s in fold(log.iter_events(), today)[0].items()}
    assert {c: asdict(s) for c, s in replay(log.vault, today)[0].items()} == ref
    grade(log, "live-only", 13, "tutor")  # a tail on the warm state
    ref = {c: asdict(s) for c, s in fold(log.iter_events(), today)[0].items()}
    assert {c: asdict(s) for c, s in replay(log.vault, today)[0].items()} == ref


def test_dump_and_load_keep_the_live_facts(log):
    mixed_log(log)
    acc = _Acc()
    for ev in log.iter_events():
        acc.feed(ev)
    back = _Acc.load(json.loads(json.dumps(acc.dump())))
    assert (back.first_live, back.live) == (acc.first_live, acc.live)
    assert back.first_live == FIRST_LIVE.isoformat() and IMPORTED[0] in back.live
    assert back.result("2026-12-20")[0][IMPORTED[1]].next_due == (
        acc.result("2026-12-20")[0][IMPORTED[1]].next_due
    )


@pytest.mark.parametrize("name", sorted(p.stem for p in (FIXTURES / "events").glob("*.jsonl")))
def test_fixture_scenarios_fold_the_same_in_both_versions(log, name):
    """No fixture scenario holds an import, so nothing is gated: version 1 and 2 agree."""
    rows = [
        json.loads(line)
        for line in (FIXTURES / "events" / f"{name}.jsonl").read_text("utf-8").splitlines()
        if line.strip()
    ]
    assert all(r.get("source") != "imported" for r in rows)
    appended = []
    for spec in rows:
        fields = {
            k: appended[int(v[1:])]["id"] if isinstance(v, str) and v.startswith("@") else v
            for k, v in spec["fields"].items()
        }
        appended.append(
            log.append(
                session="cli",
                kind=spec["kind"],
                source=spec.get("source", "tutor"),
                fields=fields,
                mode=spec.get("mode"),
                now=datetime.fromisoformat(spec["at"]),
            )
        )
    expected = json.loads((FIXTURES / "events" / f"{name}.expected.json").read_text("utf-8"))
    today = expected["checkpoints"][-1]["today"]
    old = fold(appended, today, expected.get("problem_concepts"), version=1)
    assert fold(appended, today, expected.get("problem_concepts")) == old
