"""(`~/.keepfold` owner-only on POSIX, doctor row) and (clock-skew doctor row, and what
the level fold does with a far-future event)."""

from __future__ import annotations

import os
import shutil
import stat
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from keepfold import doctor, taint
from keepfold.events import EventLog, local_day, void_event
from keepfold.forget import entry
from keepfold.levels import fold
from keepfold.vault import Vault

POSIX = pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
FIXTURES = Path(__file__).parent / "fixtures"


@POSIX
def test_a_new_home_folder_is_owner_only(home):
    taint.write_config({"x": 1})
    assert stat.S_IMODE((home / ".keepfold").stat().st_mode) == 0o700


@POSIX
def test_an_existing_home_folder_is_left_alone(home):
    (home / ".keepfold").mkdir(mode=0o755)
    os.chmod(home / ".keepfold", 0o755)
    taint.write_config({"x": 1})
    assert stat.S_IMODE((home / ".keepfold").stat().st_mode) == 0o755


@POSIX
@pytest.mark.parametrize("mode,status", [(0o755, "WARN"), (0o700, "PASS")])
def test_home_row_by_mode(home, mode, status):
    (home / ".keepfold").mkdir()
    os.chmod(home / ".keepfold", mode)
    got = doctor.check_home_acl()
    assert got[0] == status
    assert (status == "WARN") == ("chmod 700 ~/.keepfold" in got[3])


@pytest.fixture
def log(tmp_path, home):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    return EventLog(Vault(root))


def grade(log, when, verdict="correct"):
    return log.append(
        session="cli",
        kind="grade",
        source="tutor",
        now=when,
        fields={"object": "concept:two-pointers", "verdict": verdict},
    )


def test_clock_row_ok_without_events_and_with_recent_ones(log):
    assert doctor.check_clock(log.vault.root)[0] == "PASS"
    grade(log, datetime.now(UTC) - timedelta(days=2))
    grade(log, datetime.now(UTC) + timedelta(minutes=2))  # inside the 5 minutes of slack
    assert doctor.check_clock(log.vault.root)[0] == "PASS"


def test_clock_row_warns_a_little_ahead_and_fails_over_an_hour(log):
    grade(log, datetime.now(UTC))
    e = grade(log, datetime.now(UTC) + timedelta(minutes=30))
    status, _, detail, fix = doctor.check_clock(log.vault.root)
    assert status == "WARN" and e["id"] in detail and "keepfold void" in fix
    grade(log, datetime.now(UTC) + timedelta(hours=2))
    assert doctor.check_clock(log.vault.root)[0] == "FAIL"


def test_clock_row_fails_on_a_future_event_naming_it(log):
    grade(log, datetime.now(UTC))
    e = grade(log, datetime.now(UTC) + timedelta(days=400))
    status, _, detail, fix = doctor.check_clock(log.vault.root)
    assert status == "FAIL" and e["id"] in detail and e["ts"] in detail
    assert "clock" in fix and "keepfold void" in fix


def test_a_far_future_event_folds_without_a_crash(log):
    now = datetime(2026, 11, 10, 12, tzinfo=UTC)
    grade(log, now)
    grade(log, now + timedelta(days=400))
    concepts, _ = fold(log.iter_events(), "2026-11-11")
    c = concepts["two-pointers"]  # today's behaviour: the future day counts as a pass day
    assert (c.last_pass_day, c.pass_days, c.retrievability) == ("2027-12-15", 2, 1.0)


def concept_of(log):
    c = fold(log.iter_events(), local_day(datetime.now(UTC)))[0].get("two-pointers")
    return c and (c.last_pass_day, c.pass_days, c.retrievability)


def test_a_new_event_that_sorts_before_a_held_peer_event_still_voids_and_refs_it(log):
    """23 hours ahead is no longer adopted, so a void or a grade of that event is stamped now and
    sorts before it by (ts, id); both are read by id, so the folds equal the tidy order's."""
    now = datetime.now(UTC)
    peer = grade(log, now + timedelta(hours=23))
    void, _ = void_event(
        log, session="cli", event_id=peer["id"], reason="peer clock", source="self"
    )
    assert void["ts"] < peer["ts"]  # the void sorts first
    clean = EventLog(Vault(shutil.copytree(FIXTURES / "vault_mini", log.vault.root.parent / "c")))
    assert concept_of(log) == concept_of(clean)  # the voided grade counts for nothing

    ask = log.append(
        session="cli",
        kind="ask",
        source="tutor",
        now=now + timedelta(hours=23),
        fields={"object": "concept:two-pointers", "question": "q"},
    )
    log.append(
        session="cli",
        kind="grade",
        source="tutor",
        fields={"ref": ask["id"], "verdict": "correct"},
    )
    tidy = EventLog(Vault(shutil.copytree(FIXTURES / "vault_mini", log.vault.root.parent / "t")))
    a2 = tidy.append(
        session="cli",
        kind="ask",
        source="tutor",
        now=now - timedelta(minutes=1),
        fields={"object": "concept:two-pointers", "question": "q"},
    )
    tidy.append(
        session="cli", kind="grade", source="tutor", fields={"ref": a2["id"], "verdict": "correct"}
    )
    assert concept_of(log) == concept_of(tidy) and concept_of(log) != concept_of(clean)


def test_a_forget_made_after_a_far_ahead_event_is_due_a_day_later(log):
    now = datetime.now(UTC)
    grade(log, now + timedelta(hours=23))  # was adopted as the clock before the 1 hour limit
    log.append(
        session="cli",
        kind="log",
        source="self",
        fields={"payload": {"kind": "forget_due", "page": "me/goals", "claim": "c", "text": "t"}},
    )
    events = list(log.iter_events())
    assert entry.due(events, now + timedelta(hours=24, minutes=1))
    assert not entry.due(events, now + timedelta(hours=23))


@pytest.mark.parametrize(
    "sddl,me,status,word",
    [
        (
            "O:{me}D:PAI(A;OICI;FA;;;{me})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)",
            "S-1-5-21-1-2-3-1001",
            "PASS",
            "only you",
        ),
        (
            "O:{me}D:PAI(A;OICI;FA;;;{me})(A;OICI;FA;;;SY)(A;OICI;FA;;;AU)",
            "S-1-5-21-1-2-3-1001",
            "WARN",
            "other accounts",
        ),
        ("", None, "WARN", "could not read"),
    ],
)
def test_home_row_on_windows_reads_the_acl(home, monkeypatch, sddl, me, status, word):
    from keepfold.doctor import acl

    (home / ".keepfold").mkdir()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(acl, "_my_sid", lambda: me)
    monkeypatch.setattr(acl, "_sddl", lambda p: sddl.format(me=me))
    got = doctor.check_home_acl()
    assert got[0] == status and word in got[2]
    assert (status == "WARN" and word == "other accounts") == ("icacls" in got[3])
