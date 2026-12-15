"""G22 (`~/.keepfold` owner-only on POSIX, doctor row) and G07 (clock-skew doctor row, and what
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
from keepfold.events import EventLog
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


def test_home_row_on_windows_is_a_pass(home, monkeypatch):
    (home / ".keepfold").mkdir()
    monkeypatch.setattr(sys, "platform", "win32")
    assert doctor.check_home_acl()[0] == "PASS"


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
    grade(log, datetime.now(UTC) + timedelta(hours=3))  # within the day of slack
    assert doctor.check_clock(log.vault.root)[0] == "PASS"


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
