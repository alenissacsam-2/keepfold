"""Date logic in the zones users live in. The suite runs in UTC (tests/conftest.py); the `zone`
fixture runs a test in UTC, IST (+5:30), the US Pacific (-8/-7) and Auckland (+12/+13)."""

import shutil
import threading
import types
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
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


def one_am(zone: str) -> datetime:
    """01:00 on 2026-12-26 in `zone`, as an instant: the Keepfold day is still the 25th."""
    hours = {"UTC": 0, "IST": 5.5, "PST": -8, "Auckland": 13}[zone]
    return (datetime(2026, 12, 26, 1, 0) - timedelta(hours=hours)).replace(tzinfo=UTC)


def freeze(monkeypatch, module, instant: datetime) -> None:
    """`module.datetime.now()` returns `instant`, in the process zone when `tz` is None."""

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            got = instant.astimezone(tz)
            return got if tz else got.replace(tzinfo=None)

    monkeypatch.setattr(module, "datetime", Frozen)


def test_the_night_gap_counts_from_the_learners_day(zone, monkeypatch, tmp_path):
    from keepfold.night import health, passes

    (tmp_path / ".keepfold").mkdir()
    ran = types.SimpleNamespace(
        runs=lambda: [{"pass": "file", "day": "2026-12-22", "counts": {}}], close=lambda: None
    )
    monkeypatch.setattr(health, "_ledger", lambda root, create: ran)
    monkeypatch.setattr(passes, "_passes", {"file": None})
    monkeypatch.setattr("keepfold.flags.night", lambda: True)
    monkeypatch.setattr(health, "_unfiled_chats", lambda root: 10**6)
    freeze(monkeypatch, health, one_am(zone))
    # the 25th by the learner's clock: three days since the 22nd is no gap yet
    assert health.gap(tmp_path) is None


def test_a_page_born_at_one_am_is_born_the_day_before(zone, monkeypatch, log):
    from keepfold.brainmap import store

    freeze(monkeypatch, store, one_am(zone))
    got = store._stamp_born(log.vault, [{"id": "no-date"}], {})
    assert got == {"no-date": date(2026, 12, 25).toordinal() - store.BORN0}


def test_a_relative_date_rule_reads_today_as_the_learners_day(zone, monkeypatch):
    from keepfold.night import nli

    seen = []
    monkeypatch.setattr(nli, "_date_clash", lambda a, b, da, db, today: seen.append(today))
    freeze(monkeypatch, nli, one_am(zone))
    nli.clash("it is on 2026-03-01", "it is on 2026-03-02")
    assert seen == [date(2026, 12, 25)]


def test_a_playbook_is_stale_by_the_learners_day(zone, tmp_path):
    from keepfold import lint

    page = tmp_path / "p.md"
    page.write_text("x", encoding="utf-8")
    n = types.SimpleNamespace(
        id="pb", path=page, body="## Evidence\n- [[gone-page]]\n", private=False
    )
    used = {"pb": types.SimpleNamespace(last_day="2026-09-26")}  # 90 days before the 25th
    now = one_am(zone).astimezone().replace(tzinfo=None)  # lint's `now` is naive local time
    assert lint.stale_lesson(n, {}, used, now) == ""  # day 90 is not past STALE_LESSON_DAYS
    used["pb"].last_day = "2026-09-25"
    assert "no longer exists" in lint.stale_lesson(n, {}, used, now)


def test_the_receipts_day_start_is_read_in_that_days_offset(monkeypatch, tmp_path):
    """03:30 PDT on 2026-03-08, half an hour after the clocks went forward: the day began at
    04:00 PST on the 7th (12:00 UTC), not at 04:00 in the offset of 'now' (11:00 UTC)."""
    from keepfold.app.routes import receipts as route

    use_zone("PST")
    try:
        now = datetime(2026, 3, 8, 10, 30, tzinfo=UTC)
        row_ok("PST", now, -7)
        freeze(monkeypatch, route, now)
        seen = []
        monkeypatch.setattr("keepfold.receipts.fold", lambda v, since: seen.append(since) or [])
        (tmp_path / ".keepfold").mkdir()
        app = types.SimpleNamespace(_vault=lambda: Vault(tmp_path))
        route.ReceiptsRoutes.receipts(app)
        assert seen == [utc("2026-03-07T12:00:00Z")]
    finally:
        set_zone("UTC0")
