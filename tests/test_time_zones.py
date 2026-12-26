"""Date logic in the zones users live in. The suite runs in UTC (tests/conftest.py); the `zone`
fixture runs a test in UTC, IST (+5:30), the US Pacific (-8/-7) and Auckland (+12/+13)."""

import shutil
import threading
import types
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import ZONES, set_zone, use_zone

from keepfold import routines
from keepfold.events import EventLog, local_day
from keepfold.levels import fold
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"

# (UTC instant, the zone's offset in hours then, Keepfold day). A day rolls over at 04:00 local,
# so each pair brackets 04:00: a minute before it is yesterday, 04:00 itself is today. The
# `dst` rows sit around a clock change; a zone this OS cannot apply them to skips them.
ROLLOVERS = {
    "UTC": [("2026-12-26T03:59:00Z", 0, "2026-12-25"), ("2026-12-26T04:00:00Z", 0, "2026-12-26")],
    "IST": [
        ("2026-12-25T22:29:00Z", 5.5, "2026-12-25"),
        ("2026-12-25T22:30:00Z", 5.5, "2026-12-26"),
    ],
    "PST": [
        ("2026-12-26T11:59:00Z", -8, "2026-12-25"),
        ("2026-12-26T12:00:00Z", -8, "2026-12-26"),
        ("2026-07-15T10:59:00Z", -7, "2026-07-14"),  # dst
        ("2026-07-15T11:00:00Z", -7, "2026-07-15"),
        ("2026-03-08T10:59:00Z", -7, "2026-03-07"),  # the clocks went forward an hour before
        ("2026-03-08T11:00:00Z", -7, "2026-03-08"),
        ("2026-11-01T11:59:00Z", -8, "2026-10-31"),  # and back, the night before
        ("2026-11-01T12:00:00Z", -8, "2026-11-01"),
    ],
    "Auckland": [
        ("2026-12-25T14:59:00Z", 13, "2026-12-25"),
        ("2026-12-25T15:00:00Z", 13, "2026-12-26"),
        ("2026-09-25T15:59:00Z", 12, "2026-09-25"),  # the day before the clocks go forward
        ("2026-09-25T16:00:00Z", 12, "2026-09-26"),
        ("2026-09-26T14:59:00Z", 13, "2026-09-26"),  # 03:59 on the day they did
        ("2026-09-26T15:00:00Z", 13, "2026-09-27"),
        ("2026-04-04T15:59:00Z", 12, "2026-04-04"),  # and back
        ("2026-04-04T16:00:00Z", 12, "2026-04-05"),
    ],
}
ROWS = [(z, *row) for z, rows in ROLLOVERS.items() for row in rows]


def utc(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


STANDARD = {"UTC": 0, "IST": 5.5, "PST": -8, "Auckland": 12}


def row_ok(name: str, when: datetime, hours: float) -> None:
    """Skip a daylight-saving row the OS's C runtime cannot apply (Windows); any other row that
    is off means the zone itself was not set."""
    got = when.astimezone().utcoffset()
    if got != timedelta(hours=hours):
        if hours != STANDARD[name]:
            pytest.skip(f"this OS cannot apply {ZONES[name]}'s daylight-saving rule")
        raise AssertionError(f"zone {name} is not in effect: {got} at {when}")


@pytest.mark.parametrize("name,stamp,hours,day", ROWS)
def test_the_day_rolls_over_at_four_local_in_each_zone(name, stamp, hours, day):
    use_zone(name)
    try:
        row_ok(name, utc(stamp), hours)
        assert local_day(utc(stamp)) == day
    finally:
        set_zone("UTC0")


@pytest.fixture
def log(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    return EventLog(Vault(root))


def test_a_grade_is_stamped_with_the_local_day(zone, log):
    now = datetime(2026, 12, 25, 23, 0, tzinfo=UTC)  # 04:30 on the 26th in IST, 12:00 in Auckland
    e = log.append(
        session="cli",
        kind="grade",
        source="tutor",
        now=now,
        fields={"object": "concept:arrays-basics", "verdict": "correct"},
    )
    assert e["ts"] == "2026-12-25T23:00:00Z"
    assert e["day"] == ("2026-12-26" if zone in ("IST", "Auckland") else "2026-12-25")


def test_a_review_at_one_in_the_morning_counts_for_yesterday_in_every_zone(zone, log):
    """01:00 local is before the 04:00 rollover, so the day is the one before."""
    hours = {"UTC": 0, "IST": 5.5, "PST": -8, "Auckland": 13}[zone]
    local = datetime(2026, 12, 26, 1, 0)
    now = (local - timedelta(hours=hours)).replace(tzinfo=UTC)
    e = log.append(
        session="cli",
        kind="grade",
        source="tutor",
        now=now,
        fields={"object": "concept:arrays-basics", "verdict": "correct"},
    )
    assert e["day"] == "2026-12-25"


def folded(log_events, today):
    concepts, mistakes = fold(log_events, today)
    return {k: asdict(v) for k, v in concepts.items()}, {k: asdict(v) for k, v in mistakes.items()}


def test_levels_do_not_depend_on_the_zone_they_are_read_in(zone, log):
    """The same events, read on the same day, give the same levels, due dates and
    retrievability wherever the learner is."""
    set_zone("UTC0")
    for day in (1, 2, 4, 9):
        for n, verdict in enumerate(("correct", "correct", "wrong", "correct")):
            log.append(
                session="cli",
                kind="grade",
                source="tutor",
                now=datetime(2026, 11, day, 12, n, tzinfo=UTC),
                fields={"object": "concept:arrays-basics", "verdict": verdict},
            )
    events = list(log.iter_events())
    want = folded(events, "2026-11-20")
    use_zone(zone)
    assert folded(events, "2026-11-20") == want


def clock_app(vault, sent):
    return types.SimpleNamespace(
        root=vault.root,
        stop=threading.Event(),
        jobs=types.SimpleNamespace(running=lambda: False),
        read_only=lambda: "",
        echo=lambda s: sent.append(("echo", s)),
        desktop=types.SimpleNamespace(notify=sent.append),
        reviewing=threading.Lock(),
    )


def test_a_daily_rule_fires_once_a_day_in_every_zone(zone, tmp_path):
    root = tmp_path / "v"
    (root / ".keepfold").mkdir(parents=True)
    vault, sent = Vault(root), []
    app = clock_app(vault, sent)
    routines.save(vault, [{"id": "r", "trigger": "daily 18:00", "action": "notify", "on": True}])
    day = lambda d, hhmm: datetime.fromisoformat(f"2026-12-{d:02d}T{hhmm}:00")  # noqa: E731
    assert routines.tick(app, day(24, "17:00")) == []
    assert routines.tick(app, day(24, "18:05")) == ["r"]
    assert routines.tick(app, day(24, "23:59")) == []
    assert routines.tick(app, day(25, "00:30")) == []
    assert routines.tick(app, day(25, "18:00")) == ["r"]
