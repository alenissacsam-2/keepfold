"""atomic.replace: temp + fsync + os.replace with retry, and no temp left behind."""

import os
from pathlib import Path

import pytest

from keepfold import atomic


def test_replace_fsyncs_and_retries(tmp_path, monkeypatch):
    path = tmp_path / "f.txt"
    path.write_text("old", encoding="utf-8")
    real, calls, synced, sleeps = os.replace, [], [], []

    def flaky(src, dst):
        calls.append(dst)
        if len(calls) <= 2:
            raise PermissionError(13, "in use")
        real(src, dst)

    monkeypatch.setattr(atomic.os, "replace", flaky)
    monkeypatch.setattr(atomic.os, "fsync", lambda fd: synced.append(fd))
    monkeypatch.setattr(atomic, "sync_dir", lambda p: None)  # counted in test_atomic_dirsync
    monkeypatch.setattr(atomic.time, "sleep", sleeps.append)
    assert atomic.replace(path, "new\n") is True
    assert path.read_bytes() == b"new\n" and len(calls) == 3 and len(synced) == 1
    assert sleeps == [0.05, 0.1] and not list(tmp_path.glob(".*.tmp"))
    atomic.replace(path, b"raw", fsync=False)
    assert path.read_bytes() == b"raw" and len(synced) == 1


def test_failed_write_leaves_the_old_file_and_no_temp(tmp_path, monkeypatch):
    path = tmp_path / "f.txt"
    path.write_text("old", encoding="utf-8")
    monkeypatch.setattr(
        atomic.os, "replace", lambda s, d: (_ for _ in ()).throw(PermissionError(13, "in use"))
    )
    monkeypatch.setattr(atomic.time, "sleep", lambda s: None)
    with pytest.raises(PermissionError):
        atomic.replace(path, "new")
    assert path.read_text(encoding="utf-8") == "old" and not list(tmp_path.glob(".*.tmp"))


def test_guard_false_leaves_the_file_and_no_temp(tmp_path):
    path = tmp_path / "f.txt"
    path.write_text("old", encoding="utf-8")
    assert atomic.replace(path, "new", guard=lambda: False) is False
    assert path.read_text(encoding="utf-8") == "old" and not list(tmp_path.glob(".*.tmp"))


def test_newline_follows_the_open_meaning(tmp_path):
    path = tmp_path / "f.txt"
    atomic.replace(path, "a\nb\n")
    assert path.read_bytes() == b"a\nb\n"
    atomic.replace(path, "a\nb\n", newline=None)
    assert path.read_bytes() == b"a" + os.linesep.encode() + b"b" + os.linesep.encode()


def test_read_text_retries_a_sharing_violation(tmp_path, monkeypatch):
    path, real, calls, sleeps = tmp_path / "ring.jsonl", Path.read_text, [], []
    path.write_text('{"a": 1}\n', encoding="utf-8")
    fails = 2

    def flaky(self, *a, **k):  # Windows: another process is os.replace()ing the file
        calls.append(self)
        if len(calls) <= fails:
            raise PermissionError(13, "in use")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", flaky)
    monkeypatch.setattr(atomic.time, "sleep", sleeps.append)
    assert atomic.read_text(path) == '{"a": 1}\n' and len(calls) == 3 and sleeps == [0.05, 0.1]
    assert atomic.read_text(tmp_path / "gone.jsonl") == ""
    calls.clear()
    fails = atomic.REPLACE_TRIES
    assert atomic.read_text(path) == ""  # held past every try: the ring's reader sees no rows
    assert len(calls) == atomic.REPLACE_TRIES


def test_locked_file_error_names_the_file_and_the_usual_holders(tmp_path, monkeypatch):
    path = tmp_path / "notes.md"
    monkeypatch.setattr(
        atomic.os, "replace", lambda s, d: (_ for _ in ()).throw(PermissionError(13, "in use"))
    )
    monkeypatch.setattr(atomic.time, "sleep", lambda s: None)
    with pytest.raises(PermissionError) as e:  # still the type callers catch
        atomic.replace(path, "new")
    text = str(e.value)
    assert "notes.md" in text and "antivirus" in text and "OneDrive" in text
    assert "another Keepfold window" in text and "try again" in text
