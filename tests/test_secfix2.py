"""Review fixes (wave 9, SECFIX2): a --no-private zip leaves out the private names from
Keepfold's own files, a new backup is checked before an old one is pruned, and a forget tells the
person about files it could not read, matches NFC and NFD alike and sweeps old dashboard copies."""

import os
import shutil
import zipfile
from pathlib import Path

import pytest
from conftest import note

from keepfold import backup
from keepfold.backup import writing
from keepfold.forget import receipt, scope, sweep
from keepfold.vault import Vault, VaultError

FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
CANARY = "CANARY-9C2D"


@pytest.fixture
def root(tmp_path, home):
    assert Path.home() == home and home.is_relative_to(tmp_path)  # never the real ~/.keepfold
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    return r


def test_no_private_zip_has_no_private_name_in_keepfolds_own_files(root, tmp_path):
    note(root, "notes/diary.md", f'title: "{CANARY} diary"\nkind: note\nprivate: true\n', "# d\n")
    own = {
        "sessions/2026-11-13-cli.md": (
            f"# Session\n- studied [[{CANARY.lower()}-x]] {CANARY} diary\n- two-pointers ok\n"
        ),
        "rollups/2026-W46.md": f"# Week\n{CANARY} diary was touched\n",
        "log.md": f"# Log\n\n## [2026-11-13] note | {CANARY} diary\n## [2026-11-13] note | Pasta\n",
        "Today.md": f"# Today\n- {CANARY} diary\n- two-pointers\n",
        "inbox.md": f"- {CANARY} diary\n- buy milk\n",
        ".keepfold/recall-log.jsonl": f'{{"query":"{CANARY} diary"}}\n{{"query":"pasta"}}\n',
    }
    for rel, text in own.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8", newline="\n")
    full = backup.backup(root, tmp_path / "full")
    with zipfile.ZipFile(full) as z:
        assert CANARY.encode() in z.read("log.md")  # the full backup keeps everything
    zp = backup.backup(root, tmp_path / "np", private=False)
    with zipfile.ZipFile(zp) as z:
        names = set(z.namelist())
        blob = b"".join(z.read(n) for n in names)
        assert CANARY.encode().lower() not in blob.lower()
        assert b"two-pointers ok" in z.read("sessions/2026-11-13-cli.md")  # the rest stays
        assert b"buy milk" in z.read("inbox.md")
        assert b"pasta" in z.read(".keepfold/recall-log.jsonl")


def test_a_new_backup_is_fsynced_and_checked_before_old_ones_are_pruned(
    root, tmp_path, monkeypatch
):
    dest = tmp_path / "b"
    synced = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (synced.append(fd), real(fd))[1])
    backup.backup(root, dest, reason="update")
    assert synced  # the plain zip was flushed to disk

    real_plain = writing._write_plain

    def damaged(tmp, d, fill):
        real_plain(tmp, d, fill)
        d.write_bytes(d.read_bytes()[:-30])  # the end record is gone

    (older,) = dest.glob("keepfold-*.zip")  # named a second apart in real use
    kept = [older.rename(dest / "keepfold-20200101-000000-update.zip")]
    monkeypatch.setitem(writing.KEEP, "update", 1)  # a good new backup would prune the old one
    monkeypatch.setattr(writing, "_write_plain", damaged)
    with pytest.raises(VaultError, match="did not check out"):
        backup.backup(root, dest, reason="update")
    assert sorted(dest.glob("keepfold-*.zip")) == kept  # the new one is deleted, the old stays


def _forget_root(root) -> Vault:
    (root / ".keepfold").mkdir(exist_ok=True)
    return Vault(root)


def test_a_sweep_counts_the_files_it_could_not_read_and_the_receipt_says_so(root):
    v = _forget_root(root)
    (root / ".keepfold" / "bad.json").write_text('{"q": "Zora Quill" ', encoding="utf-8")
    (root / ".keepfold" / "bin.jsonl").write_bytes(b"\xff\xfe Zora Quill")
    (root / "Today.md").write_bytes(b"\xff Zora Quill")
    out = sweep._sweep(v, ["Zora Quill"])
    assert out["unread"] == 3
    r = receipt._receipt(out, v, scope.Forgotten(what="x", paths=[]))
    assert any("3 files" in x and "could not be read" in x for x in r["left"])
    assert "unread" not in r["removed"]


def test_a_forget_matches_nfc_and_nfd_alike(root):
    v = _forget_root(root)
    nfd = "Zoe\u0308 Gru\u0308n"  # as a Mac or a pasted chat may write it
    (root / "Today.md").write_text(f"- met {nfd} today\n", encoding="utf-8")
    sweep._sweep(v, ["Zo\u00eb Gr\u00fcn"])
    assert "Gr" not in (root / "Today.md").read_text(encoding="utf-8")


def test_a_forget_sweeps_the_old_dashboard_copies(root):
    v = _forget_root(root)
    b = root / ".keepfold" / "backups"
    b.mkdir()
    (b / "dashboard-2026-01-01.html").write_text("<p>Zora Quill</p>", encoding="utf-8")
    sweep._sweep(v, ["Zora Quill"])
    assert "Zora" not in (b / "dashboard-2026-01-01.html").read_text(encoding="utf-8")
