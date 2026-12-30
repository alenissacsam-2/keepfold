"""KEEPFOLD_HOME: where Keepfold keeps its own files instead of ~/.keepfold (a sandbox)."""

import subprocess
import sys
from pathlib import Path

import pytest
from test_cli import run

from keepfold import kfhome, taint
from keepfold import migrate as migrate_mod


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Path.home() is a sentinel folder that must stay empty; KEEPFOLD_HOME is another."""
    sentinel = tmp_path / "sentinel"
    sentinel.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: sentinel))
    kf = tmp_path / "sandbox-home"
    monkeypatch.setenv(kfhome.ENV, str(kf))
    return sentinel, kf


def test_home_is_dot_keepfold_unless_the_variable_is_set(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert kfhome.home() == tmp_path / ".keepfold" and not kfhome.overridden()
    monkeypatch.setenv(kfhome.ENV, "   ")  # blank counts as unset
    assert kfhome.home() == tmp_path / ".keepfold" and not kfhome.overridden()
    monkeypatch.setenv(kfhome.ENV, str(tmp_path / "x"))
    assert kfhome.home() == tmp_path / "x" and kfhome.overridden()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(kfhome.ENV, "rel")
    assert kfhome.home() == tmp_path / "rel"  # a child in another folder must find the same one


def test_the_config_writer_stays_in_the_sandbox(sandbox):
    sentinel, kf = sandbox
    taint.write_config({"vault": "somewhere"})
    assert (kf / "config.yaml").is_file() and taint.config()["vault"] == "somewhere"
    assert not any(sentinel.iterdir())


def test_setup_and_backup_write_only_under_the_sandbox(sandbox, tmp_path):
    sentinel, kf = sandbox
    root = tmp_path / "vault"
    run("setup", "--vault", root, "--yes", "--no-model", "--no-desktop", "--no-code")
    assert (kf / "config.yaml").is_file()
    run("backup", "--vault", root)
    assert list((kf / "backups").rglob("keepfold-*.zip"))
    assert not any(sentinel.iterdir()), list(sentinel.rglob("*"))


def test_a_sandbox_never_takes_the_real_old_cortex_folder(sandbox):
    sentinel, kf = sandbox
    (sentinel / ".cortex").mkdir()
    (sentinel / ".cortex" / "config.yaml").write_text("vault: x\n", encoding="utf-8")
    assert migrate_mod.home()["state"] == "nothing"
    assert migrate_mod.at_start(["keepfold", "doctor"]) is None
    assert (sentinel / ".cortex" / "config.yaml").is_file() and not kf.exists()
    assert migrate_mod.status(None)[1] == "nothing to move"


def test_a_child_process_finds_the_same_home(sandbox):
    _, kf = sandbox
    got = subprocess.run(
        [sys.executable, "-c", "from keepfold import kfhome; print(kfhome.home())"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert Path(got.stdout.strip()) == kf


def test_the_sandbox_is_named_in_help():
    out = run("--help").output
    assert "KEEPFOLD_HOME" in out
