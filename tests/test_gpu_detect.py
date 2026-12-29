"""T1: GPU detection and doctor's GPU row. A fake runner only: no GPU, no download."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from keepfold import doctor
from keepfold.gpu import detect

NAME = "NVIDIA GeForce RTX 4050 Laptop GPU"


@pytest.fixture(autouse=True)
def _smi(monkeypatch):
    monkeypatch.setattr(detect, "_exe", lambda: "nvidia-smi")


def runner(out="", code=0, exc=None):
    def run(*a, **k):
        if exc:
            raise exc
        return SimpleNamespace(returncode=code, stdout=out, stderr="")

    return run


def one(driver="610.62"):
    return runner(f"{NAME}, {driver}, 6141, 5800\n")


def pack(home: Path, complete=True) -> Path:
    d = home / ".keepfold" / "gpu" / "ort-1.2"
    d.mkdir(parents=True)
    if complete:
        (d / ".complete").write_text("")
    return d


def last(home: Path, why="CrashError"):
    (home / ".keepfold" / "gpu" / "last.json").parent.mkdir(parents=True, exist_ok=True)
    (home / ".keepfold" / "gpu" / "last.json").write_text(json.dumps({"ts": "t", "why": why}))


def test_one_gpu():
    s = detect.state(one())
    assert (s["name"], s["driver"], s["vram_mb"], s["free_mb"]) == (NAME, "610.62", 6141, 5800)
    assert s["usable"] is True and s["pack"] is None


def test_two_gpus_first_wins():
    s = detect.state(runner(f"{NAME}, 610.62, 6141, 5800\nOther, 580.1, 24000, 100\n"))
    assert s["name"] == NAME and s["vram_mb"] == 6141


@pytest.mark.parametrize(
    "r",
    [
        runner(exc=subprocess.TimeoutExpired("nvidia-smi", 3)),
        runner(exc=FileNotFoundError()),
        runner("garbage"),
        runner("a, b, c, d"),
        runner(""),
        runner("x", code=9),
    ],
)
def test_no_gpu_never_raises(r):
    s = detect.state(r)
    assert s["name"] is None and s["usable"] is False and s["why"] == "no NVIDIA GPU found"


def test_no_exe(monkeypatch):
    monkeypatch.setattr(detect, "_exe", lambda: None)
    assert detect.state(one())["why"] == "no NVIDIA GPU found"


def test_driver_floor():
    assert detect.state(one("579.99"))["usable"] is False
    assert "580" in detect.state(one("579.99"))["why"]
    assert detect.state(one("580.00"))["usable"] is True


def test_pack_needs_marker(home):
    pack(home, complete=False)
    assert detect.state(one())["pack"] is None
    (home / ".keepfold" / "gpu" / "ort-1.2" / ".complete").write_text("")
    assert detect.state(one())["pack"] == home / ".keepfold" / "gpu" / "ort-1.2"


def test_import_starts_no_process():
    code = (
        "import subprocess\n"
        "def boom(*a, **k): raise SystemExit('process started')\n"
        "subprocess.run = subprocess.Popen = boom\n"
        "import keepfold.gpu.detect"
    )
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


_REAL_STATE = detect.state


def row(monkeypatch, r):
    monkeypatch.setattr(detect, "state", lambda: _REAL_STATE(r))
    return doctor.check_gpu()


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


def test_doctor_gpu_no_pack(home, monkeypatch):
    status, name, detail, _ = row(monkeypatch, one())
    assert (status, name) == ("PASS", "GPU")
    assert detail == (
        "RTX 4050 Laptop GPU, driver 610.62, 6 GB (6 GB free); "
        "Keepfold embeds on the CPU; `keepfold model download --gpu` adds "
        "the optional GPU speed-up"
    )


def test_doctor_no_gpu(home, monkeypatch):
    status, _, detail, _ = row(monkeypatch, runner(exc=FileNotFoundError()))
    assert (status, detail) == ("PASS", "none found (not needed; Keepfold runs on the CPU)")


def test_doctor_pack_ok(home, monkeypatch):
    pack(home)
    status, _, detail, _ = row(monkeypatch, one())
    assert status == "PASS" and "GPU pack installed" in detail


def test_doctor_pack_old_driver_warns(home, monkeypatch):
    pack(home)
    status, _, detail, fix = row(monkeypatch, one("579.0"))
    assert status == "WARN" and "580" in detail and fix
    assert detail.endswith("is below 580, so Keepfold embeds on the CPU")


def test_doctor_pack_no_smi_warns(home, monkeypatch):
    pack(home)
    assert row(monkeypatch, runner(exc=FileNotFoundError()))[0] == "WARN"


def test_doctor_last_failure_warns(home, monkeypatch):
    pack(home)
    last(home)
    status, _, detail, _ = row(monkeypatch, one())
    assert status == "WARN" and "CrashError" in detail


def test_doctor_last_failure_without_pack_is_state(home, monkeypatch):
    last(home)
    assert row(monkeypatch, one())[0] == "PASS"


def test_cpu_only_machine_doctor_is_informational_and_embedding_unaffected(home, monkeypatch):
    status, _, detail, fix = row(monkeypatch, runner(exc=FileNotFoundError()))
    assert status not in ("WARN", "FAIL") and "--gpu" not in detail + fix
    # no CPU-only, pack-installed or old-driver path names `model download --gpu`
    pack(home)
    last(home)
    for r in (
        runner(exc=FileNotFoundError()),
        runner(exc=subprocess.TimeoutExpired("x", 3)),
        runner("garbage"),
        runner(code=1),
        one(),
        one("579.0"),
    ):
        _, _, detail, fix = row(monkeypatch, r)
        assert "--gpu" not in detail + fix
    for d in ("ort-1.2/.complete", "last.json"):
        (home / ".keepfold" / "gpu" / d).unlink()
    for r in (runner(exc=FileNotFoundError()), runner("garbage"), one("579.0")):
        _, _, detail, fix = row(monkeypatch, r)
        assert "--gpu" not in detail + fix
    assert "needs driver 580 or newer" in row(monkeypatch, one("579.0"))[2]
    # a card the pack accepts, and no pack yet: the row names the one command that adds it
    assert "`keepfold model download --gpu`" in row(monkeypatch, one())[2]


_REAL_EXE = detect._exe


def _forbidden(*a, **k):
    raise AssertionError("a GPU command was run on a CPU-only machine")


@pytest.fixture
def no_gpu_machine(monkeypatch, tmp_path):
    """No nvidia-smi on PATH and none under System32, and any process start fails the test."""
    monkeypatch.setattr(detect, "_exe", _REAL_EXE)
    monkeypatch.setattr(detect.shutil, "which", lambda *a, **k: None)
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.setattr(subprocess, "run", _forbidden)
    monkeypatch.setattr(subprocess, "Popen", _forbidden)


def test_cpu_only_state_reports_cpu_and_never_raises(home, no_gpu_machine):
    s = detect.state(_forbidden)
    assert (s["name"], s["driver"], s["vram_mb"], s["free_mb"]) == (None, None, 0, 0)
    assert s["usable"] is False and s["pack"] is None and s["why"] == detect.NONE


def test_cpu_only_doctor_row_says_cpu_and_passes(home, no_gpu_machine):
    status, name, detail, fix = doctor.check_gpu()
    assert (status, name, fix) == ("PASS", "GPU", "")
    assert detail == "none found (not needed; Keepfold runs on the CPU)"
