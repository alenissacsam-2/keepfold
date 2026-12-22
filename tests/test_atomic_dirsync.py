"""The folder is fsynced after a rename or a new file on POSIX; a failed folder fsync only logs."""

import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from keepfold import atomic
from keepfold.events import EventLog
from keepfold.vault import Vault

FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
NOON = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)
GOOD = {"object": "concept:edit-distance", "item_type": "recall", "question": "What is dp[i][j]?"}
DIR_FD = 1_000_000  # stands in for an open folder, which Windows cannot give us


@pytest.fixture
def posix(monkeypatch):
    """Pretend to be POSIX; record folder opens and every fsync. File fds pass through."""
    calls = []
    real_open, real_fsync, real_close = os.open, os.fsync, os.close

    def fake_open(path, flags, *args):
        if os.path.isdir(path):
            calls.append(("open_dir", Path(path)))
            return DIR_FD
        return real_open(path, flags, *args)

    def fake_fsync(fd):
        calls.append(("fsync_dir",) if fd == DIR_FD else ("fsync_file",))
        if fd != DIR_FD:
            real_fsync(fd)

    def fake_close(fd):
        if fd != DIR_FD:
            real_close(fd)

    monkeypatch.setattr(atomic, "POSIX", True)
    monkeypatch.setattr(os, "open", fake_open)
    monkeypatch.setattr(os, "fsync", fake_fsync)
    monkeypatch.setattr(os, "close", fake_close)
    return calls


def dir_syncs(calls):
    return [c for c in calls if c == ("fsync_dir",)]


def test_replace_with_fsync_syncs_the_parent_folder(tmp_path, posix):
    atomic.replace(tmp_path / "f.txt", "new")
    assert ("open_dir", tmp_path) in posix
    assert posix[-1] == ("fsync_dir",)  # after the file's own fsync and the rename


def test_replace_without_fsync_does_not_sync_the_folder(tmp_path, posix):
    atomic.replace(tmp_path / "f.txt", b"raw", fsync=False)
    assert dir_syncs(posix) == []


def test_event_append_creating_a_file_syncs_the_folder_once(tmp_path, posix):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    ev = EventLog(Vault(root))
    before = set(ev._dir().rglob("*.jsonl")) if ev._dir().exists() else set()
    ev.append(
        session="cli", kind="ask", source="tutor", fields=GOOD, now=datetime(2030, 1, 1, tzinfo=UTC)
    )
    (new,) = set(ev._dir().rglob("*.jsonl")) - before  # the file this append created
    assert len(dir_syncs(posix)) == 1
    assert ("open_dir", new.parent) in posix


def test_event_append_to_an_existing_file_does_not_sync_the_folder(tmp_path, posix):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    ev = EventLog(Vault(root))
    ev.append(session="cli", kind="ask", source="tutor", fields=GOOD, now=NOON)
    posix.clear()
    ev.append(session="cli", kind="ask", source="tutor", fields=GOOD, now=NOON)
    assert dir_syncs(posix) == []
    assert ("fsync_file",) in posix  # the file itself is still fsynced


def test_failed_folder_fsync_logs_and_the_write_stands(tmp_path, posix, monkeypatch, caplog):
    passthrough = os.fsync  # the posix fixture's recorder

    def fail_folder(fd):
        if fd == DIR_FD:
            raise OSError(5, "I/O error")
        passthrough(fd)

    monkeypatch.setattr(os, "fsync", fail_folder)
    path = tmp_path / "f.txt"
    assert atomic.replace(path, "new") is True
    assert path.read_text(encoding="utf-8") == "new"
    assert "could not flush the folder" in caplog.text
