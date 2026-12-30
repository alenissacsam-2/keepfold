"""`keepfold backup verify` restores the newest backup into a temp folder and compares it
with the vault; the doctor row "Last restore test"."""

import os
import tempfile
import zipfile
from datetime import date, timedelta

import pytest
from typer.testing import CliRunner

from keepfold import backup, doctor, taint
from keepfold.cli import app

PAGE = "concepts/python-lists.md"


@pytest.fixture
def made(root, home, tmp_path, monkeypatch):
    """A vault with one backup, and TMP pointed at a folder the tests can inspect."""
    t = tmp_path / "tmp"
    t.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(t))
    zp = backup.backup(root)
    os.utime(zp, (zp.stat().st_atime, zp.stat().st_mtime + 5))  # the backup is newer than the files
    return root, zp, t


def _verify(root, *args):
    return CliRunner().invoke(app, ["backup", "verify", "--vault", str(root), *args])


def _stamp(root):
    """The restore-test stamp `doctor` shows for the vault at `root`."""
    return backup.stamp_for(taint.config().get("backup"), root)


def _page(root):
    return next(root.glob("concepts/*.md"))


def test_match(made):
    root, _, t = made
    r = _verify(root)
    assert r.exit_code == 0, r.output
    assert "restores:" in r.output and "match" in r.output
    assert not list(t.iterdir())  # temp folder gone
    assert _stamp(root) == {"at": date.today().isoformat(), "ok": True}


def test_altered_page_is_a_difference(made):
    root, zp, _ = made
    p = _page(root)
    rel = p.relative_to(root).as_posix()
    p.write_text(p.read_text(encoding="utf-8") + "\nmore\n", encoding="utf-8")
    os.utime(p, (1, 1))  # not an edit after the backup: the page differs for no known reason
    r = _verify(root)
    assert r.exit_code == 1 and f"changed: {rel}" in r.output
    assert _stamp(root)["ok"] is False


def test_page_missing_from_backup(made):
    root, zp, _ = made
    p = _page(root)
    rel = p.relative_to(root).as_posix()
    os.utime(p, (1, 1))
    gone = zp.with_name("keepfold-20200101-000000.zip")
    with zipfile.ZipFile(zp) as a, zipfile.ZipFile(gone, "w") as b:
        for i in a.infolist():
            if i.filename != rel:
                b.writestr(i, a.read(i))
    os.utime(gone, (zp.stat().st_mtime + 99, zp.stat().st_mtime + 99))
    zp.unlink()
    r = _verify(root)
    assert r.exit_code == 1 and f"missing: {rel}" in r.output


def test_edit_after_backup_is_not_a_failure(made):
    root, _, _ = made
    p = _page(root)
    rel = p.relative_to(root).as_posix()
    p.write_text(p.read_text(encoding="utf-8") + "\nnew\n", encoding="utf-8")
    os.utime(p, (p.stat().st_atime, p.stat().st_mtime + 100))
    r = _verify(root)
    assert r.exit_code == 0, r.output
    assert "changed since the backup" in r.output and rel in r.output


def test_no_backup(root, home):
    r = _verify(root)
    assert r.exit_code == 2 and "No backup" in r.output


def test_unreadable_backup_exits_2_and_cleans(made):
    root, zp, t = made
    zp.write_bytes(b"not a zip")
    r = _verify(root)
    assert r.exit_code == 2
    assert not list(t.iterdir())


def test_temp_folder_gone_after_exception(made, monkeypatch):
    root, zp, t = made
    monkeypatch.setattr(backup, "_kept", lambda p: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError):
        backup.verify(root, zp)
    assert not list(t.iterdir())


def test_doctor_restore_row(root, home):
    cfg = {"recovery": "x"}
    taint.write_config({"backup": cfg})
    row = lambda: doctor.check_backups(root)[-1]  # noqa: E731
    assert row()[:2] == ("WARN", "Last restore test") and "never" in row()[2]
    assert "backup verify" in row()[3]
    day = lambda n: (date.today() - timedelta(days=n)).isoformat()  # noqa: E731
    taint.write_config({"backup": {**cfg, "verified": {"at": day(2), "ok": True}}})
    assert row()[0] == "PASS" and "2 days ago" in row()[2]
    taint.write_config({"backup": {**cfg, "verified": {"at": day(31), "ok": True}}})
    assert row()[0] == "WARN" and "31 days ago" in row()[2]
    taint.write_config({"backup": {**cfg, "verified": {"at": day(1), "ok": False}}})
    assert row()[0] == "WARN" and "did not match" in row()[2]


def test_page_deleted_after_backup_is_not_a_failure(made):
    root, _, _ = made
    p = _page(root)
    rel = p.relative_to(root).as_posix()
    p.unlink()
    r = _verify(root)
    assert r.exit_code == 0, r.output
    assert "deleted from the vault since the backup" in r.output and rel in r.output


def test_verify_leaves_no_ledger_record_for_the_temp_copy(made, home, monkeypatch):
    from keepfold import tombstone

    root, _, _ = made

    def record(v):  # a vault with forgets: restore records its ledger under the new vault id
        f = tombstone.mirror_file(tombstone._vault_id(v))
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("{}\n", encoding="utf-8")

    monkeypatch.setattr(backup, "_mirror", record)
    d = home / ".keepfold" / tombstone.MIRROR
    before = set(d.glob("*.jsonl")) if d.is_dir() else set()
    assert _verify(root).exit_code == 0
    after = set(d.glob("*.jsonl")) if d.is_dir() else set()
    assert after == before


@pytest.fixture
def two(made, tmp_path, home):
    """The `made` vault (the configured one) and a second vault with a backup of its own."""
    from conftest import _vault

    main, _, _ = made
    taint.write_config({"vault": str(main)})
    other = _vault(tmp_path / "other", commit=True, contract=True)
    backup.backup(other)
    return main, other


def test_verifying_another_vault_leaves_the_configured_vaults_stamp_alone(two):
    main, other = two
    assert _verify(other).exit_code == 0
    assert _stamp(other) == {"at": date.today().isoformat(), "ok": True}
    assert _stamp(main) is None
    assert doctor.restore_test(taint.config().get("backup"), main)[0] == "WARN"
    assert doctor.restore_test(taint.config().get("backup"), other)[0] == "PASS"


def test_a_failed_test_of_one_vault_does_not_fail_the_other(two):
    main, other = two
    assert _verify(main).exit_code == 0
    p = _page(other)
    p.write_text(p.read_text(encoding="utf-8") + "\nmore\n", encoding="utf-8")
    os.utime(p, (1, 1))
    assert _verify(other).exit_code == 1
    assert _stamp(main)["ok"] is True and _stamp(other)["ok"] is False


def test_an_old_global_stamp_belongs_to_the_configured_vault(two):
    main, other = two
    old = {"at": date.today().isoformat(), "ok": True}
    taint.write_config({"backup": {"verified": old}})
    assert _stamp(main) == old and _stamp(other) is None
    assert doctor.check_backups(main)[-1][0] == "PASS"
    assert _verify(other).exit_code == 0  # moves the old stamp to the main vault's own key
    got = taint.config()["backup"]
    assert "verified" not in got and len(got["verified_vaults"]) == 2
    assert _stamp(main) == old and _stamp(other)["ok"] is True


def test_the_status_page_reads_the_stamp_of_its_own_vault(two):
    from keepfold.app.status import facts

    main, other = two
    assert _verify(other).exit_code == 0
    assert facts.vault(main)["restore_test"][0] == "WARN"
    assert facts.vault(other)["restore_test"][0] == "PASS"
