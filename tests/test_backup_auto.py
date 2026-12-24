"""the weekly automatic backup: `backup.due`, the app's check, the doctor and Status rows,
and the rotation of `auto` zips. Zips are empty stand-ins aged by mtime; nothing sleeps."""

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from keepfold import backup, doctor, taint
from keepfold.app import status
from keepfold.app.routes.system import SystemRoutes
from keepfold.vault import VaultError

pytestmark = pytest.mark.usefixtures("home")
DAY = 86400


def _zip(root, name="keepfold-20260101-000000-manual.zip.age", days=0.0):
    d = backup.folder(root)
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_bytes(b"x")
    t = time.time() - days * DAY
    os.utime(p, (t, t))
    return p


def _encrypt():
    taint.write_config({"backup": {"recovery": "age1x"}})


@pytest.mark.parametrize(
    "enc,days,want",
    [
        (True, None, True),
        (True, 7.1, True),
        (True, 3, False),
        (False, None, False),
        (False, 30, False),
    ],
)
def test_due(root, enc, days, want):
    if enc:
        _encrypt()
    if days is not None:
        _zip(root, days=days)
    assert backup.due(root) is want


def test_due_counts_any_reason(root):
    _encrypt()
    _zip(root, "keepfold-20260101-000000-update.zip.age", days=1)
    assert not backup.due(root)


def _stub(root, monkeypatch):
    ran = []
    monkeypatch.setattr(backup, "backup", lambda r, **k: ran.append(k) or r / "x.zip.age")
    jobs = SimpleNamespace(start=lambda name, section, fn: fn(SimpleNamespace(say=lambda s: None)))
    return SimpleNamespace(root=root, read_only=lambda: "", jobs=jobs, echo=ran.append), ran


def test_server_check_runs_once_and_skips_plain(root, monkeypatch):
    app, ran = _stub(root, monkeypatch)
    assert SystemRoutes.auto_backup(app) is False and ran == []  # not encrypted
    _encrypt()
    assert SystemRoutes.auto_backup(app) is True
    assert ran == [{"reason": "auto"}]


@pytest.mark.parametrize("code", ["busy", "disk_full"])
def test_server_check_skips_busy_and_disk_full(root, monkeypatch, code):
    _encrypt()
    app, _ = _stub(root, monkeypatch)
    logged = []
    app.echo = logged.append

    def boom(*a, **k):
        raise VaultError(code, "no")

    monkeypatch.setattr(backup, "backup", boom)
    assert SystemRoutes.auto_backup(app) is True  # started; the job logged and skipped
    assert len(logged) == 1 and "skipped" in logged[0]


def test_doctor_rows(root, monkeypatch):
    rows = {r[1]: r for r in doctor.check_backups(root)}
    assert rows["Last backup"][0] == "WARN" and "never backed up" in rows["Last backup"][2]
    assert "backup setup" in rows["Last backup"][3]
    _encrypt()
    assert "backup setup" not in {r[1]: r for r in doctor.check_backups(root)}["Last backup"][3]
    _zip(root, days=3)
    r = {r[1]: r for r in doctor.check_backups(root)}["Last backup"]
    assert r[:3] == ("PASS", "Last backup", "3 days ago")
    for p in backup.zips(backup.folder(root)):
        os.utime(p, (time.time() - 9 * DAY,) * 2)
    r = {r[1]: r for r in doctor.check_backups(root)}["Last backup"]
    assert r[0] == "WARN" and "last backup 9 days ago" in r[2] and r[3] == "Run `keepfold backup`."


def test_doctor_free_space_row(root, monkeypatch):
    import shutil

    free = lambda n: SimpleNamespace(total=n, used=0, free=n)  # noqa: E731
    monkeypatch.setattr(shutil, "disk_usage", lambda p: free(5e8))
    r = {r[1]: r for r in doctor.check_backups(root)}["Free space"]
    assert r[0] == "WARN" and "500 MB" in r[2]
    monkeypatch.setattr(shutil, "disk_usage", lambda p: free(5e10))
    assert {r[1]: r for r in doctor.check_backups(root)}["Free space"][0] == "PASS"


def test_status_nudge_after_14_days(root):
    assert status.backup_row(root)["value"] == "never backed up"
    _zip(root, days=13)
    assert status.backup_row(root) is None
    _zip(root, days=15)
    row = status.backup_row(root)
    assert row["state"] == "warn" and row["value"] == "last backup 15 days ago"
    assert row["detail"] == "Run `keepfold backup setup` first, then `keepfold backup`."
    # the row links to the Vault page's Backups row; the command above stays as its help line
    assert row["action"] == {"go": "vault", "label": "Open Backups", "at": "backups-row"}


def test_auto_rotation_keeps_seven_daily(root):
    from keepfold import vault_format
    from keepfold.vault import Vault

    vault_format.write_stamp(Vault(root))  # the zips' folder is named by the vault id
    for i in range(
        9
    ):  # 1-9 Jan 2026: the 7 newest days are kept with the new one; 1-3 Jan share a week
        _zip(root, f"keepfold-2026010{i + 1}-000000-auto.zip", days=20 - i)
    manual = _zip(root, "keepfold-20250101-000000-manual.zip", days=400)
    new = backup.backup(root, reason="auto")
    kept = backup.zips(backup.folder(root), "auto")
    assert len(kept) == 7 and kept[-1] == new and kept[0].name.startswith("keepfold-20260104")
    assert manual.exists()  # another reason is never pruned by the auto rule


def _names(*stamps):
    return [Path(f"keepfold-{s}-auto.zip") for s in stamps]


def test_auto_keep_daily_weekly_and_gaps():
    # 10 days in a row, then one zip a week for 5 weeks (Mondays), then one a year old
    days = [f"202612{d:02d}-210000" for d in range(15, 25)]  # 15-24 Dec
    old = [
        "20261109-210000",
        "20261102-210000",
        "20261026-210000",
        "20261019-210000",
        "20261012-210000",
        "20251201-210000",
    ]
    files = _names(*days, *old)
    keep = backup.paths.auto_keep(files)
    names = {p.name for p in keep}
    assert {f"keepfold-{s}-auto.zip" for s in days[-7:]} <= names  # the 7 newest days
    # 15-17 Dec: week 51 (14-20 Dec) is covered by the 18-20 Dec dailies; 21-24 are week 52
    assert not names & {f"keepfold-{s}-auto.zip" for s in days[:3]}
    assert {f"keepfold-{s}-auto.zip" for s in old[:4]} <= names  # 4 more weeks
    assert not names & {f"keepfold-{s}-auto.zip" for s in old[4:]}  # older: gone
    assert len(keep) == 11


def test_auto_keep_two_per_day_keeps_the_newest_and_gaps_count_days_with_zips():
    files = _names("20261201-090000", "20261201-210000", "20261120-210000")
    keep = backup.paths.auto_keep(files)
    assert {p.name for p in keep} == {
        "keepfold-20261201-210000-auto.zip",
        "keepfold-20261120-210000-auto.zip",
    }
    assert backup.paths.auto_keep([]) == set()


def test_unsaved_only_when_old_and_no_zip(root):
    stamp = root / ".keepfold" / "format.json"
    stamp.parent.mkdir(exist_ok=True)
    stamp.write_text("{}")
    assert backup.unsaved(root) is False  # made just now
    old = time.time() - 4 * DAY
    os.utime(stamp, (old, old))
    assert backup.unsaved(root) is True  # 4 days, nothing saved
    _zip(root, days=30)
    assert backup.unsaved(root) is False  # any backup ends the line
