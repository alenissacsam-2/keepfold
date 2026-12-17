"""scripts/bench_scale.py's R71 modes: each runs at 200 pages and prints its `<mode>:` line, a
number or "not available" (until the feature it measures exists); the 1M generator streams."""

import importlib.util
import os
import subprocess
import sys
import tracemalloc
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "bench_scale.py"
MODES = ("reopen", "incremental", "scan", "brain", "clients", "forget", "prefetch")


def _bench():
    spec = importlib.util.spec_from_file_location("bench_scale", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.slow
@pytest.mark.parametrize("mode", MODES)
def test_mode_prints_a_number_or_not_available(mode, tmp_path):
    r = subprocess.run(
        [sys.executable, str(SCRIPT), mode, "--pages", "200", "--tmp", str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=600,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
    )
    assert r.returncode == 0, r.stderr
    line = next((x for x in r.stdout.splitlines() if x.startswith(f"{mode}: ")), "")
    assert line, r.stdout
    assert "not available" in line or "=" in line and any(c.isdigit() for c in line)


def test_generator_streams_pages(tmp_path):
    bench = _bench()
    (tmp_path / "v").mkdir()
    tracemalloc.start()
    bench.scale_vault(tmp_path / "v", 3000)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert len(list((tmp_path / "v").rglob("*.md"))) == 3000
    assert peak < 5_000_000  # ~1.5 KB a page held at once, not 3000 of them


def test_a_big_vault_needs_a_tmp_on_d():
    bench = _bench()
    bench._check_big(99_999, None)
    with pytest.raises(SystemExit):
        bench._check_big(1_000_000, None)
    if sys.platform == "win32":
        bench._check_big(1_000_000, "D:\\tmp\\bench")
        with pytest.raises(SystemExit):
            bench._check_big(1_000_000, "C:\\tmp\\bench")


def _own_vault(bench, tmp_path, pages=200):
    root = tmp_path / "mine"
    (root / ".keepfold").mkdir(parents=True)
    bench.scale_vault(root, pages)
    return root


def _run(mode, root, tmp_path, *extra):
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            mode,
            "--pages",
            "200",
            "--vault",
            str(root),
            "--tmp",
            str(tmp_path / "t"),
            *extra,
        ],
        capture_output=True,
        text=True,
        timeout=600,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
    )


@pytest.mark.slow
def test_incremental_on_an_existing_vault_restores_its_fields(tmp_path):
    root = _own_vault(_bench(), tmp_path)
    before = {p: p.read_bytes() for p in root.rglob("*.md")}
    r = _run("incremental", root, tmp_path, "--check-delay", "0.5")
    assert r.returncode == 0, r.stderr
    assert "using the existing vault" in r.stdout
    line = next(x for x in r.stdout.splitlines() if x.startswith("incremental: "))
    assert "not available" not in line
    assert "refresh_ms_median=" in line and "in_check_refresh_ms_median=" in line
    summaries = [x for x in root.rglob("*.md") if "summary: edit" in x.read_text("utf-8")]
    assert summaries == []  # every edited field is back to its old value
    assert {p: p.read_bytes() for p in root.rglob("*.md")} == before  # byte-exact


@pytest.mark.slow
def test_brain_on_an_existing_vault_prints_a_number(tmp_path):
    root = _own_vault(_bench(), tmp_path)
    r = _run("brain", root, tmp_path)
    assert r.returncode == 0, r.stderr
    line = next(x for x in r.stdout.splitlines() if x.startswith("brain: "))
    assert "not available" in line or "cold_s=" in line
    assert "using the existing vault" in r.stdout or "not available" in line


def test_a_vault_under_the_real_keepfold_is_refused(tmp_path, monkeypatch):
    _bench()  # puts scripts/ on sys.path
    import bench_scale_modes as modes

    home = tmp_path / "fakehome"
    (home / ".keepfold" / "vault").mkdir(parents=True)
    other = tmp_path / "learner"
    other.mkdir()
    (home / ".keepfold" / "config.yaml").write_text(f"vault: {other.as_posix()}\n", "utf-8")
    monkeypatch.setattr(modes, "REAL_HOME", home)  # the script's own lookup of the real home
    for bad in (home / ".keepfold" / "vault", home / ".keepfold", other, other / "x"):
        with pytest.raises(SystemExit):
            modes._existing(bad)
    fine = tmp_path / "ok"
    fine.mkdir()
    assert modes._existing(fine) == fine.resolve()
