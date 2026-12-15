"""G13: `keepfold backup verify` restores the newest backup into a temp folder and compares it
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


def _page(root):
    p = next(root.glob("concepts/*.md"))
    return p


def test_match(made):
    root, _, t = made
    r = _verify(root)
    assert r.exit_code == 0, r.output
    assert "restores:" in r.output and "match" in r.output
    assert not list(t.iterdir())  # temp folder gone
    assert taint.config()["backup"]["verified"] == {"at": date.today().isoformat(), "ok": True}


def test_altered_page_is_a_difference(made):
    root, zp, _ = made
    p = _page(root)
    rel = p.relative_to(root).as_posix()
    p.write_text(p.read_text(encoding="utf-8") + "\nmore\n", encoding="utf-8")
    os.utime(p, (1, 1))  # not an edit after the backup: the page differs for no known reason
    r = _verify(root)
    assert r.exit_code == 1 and f"changed: {rel}" in r.output
    assert taint.config()["backup"]["verified"]["ok"] is False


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
