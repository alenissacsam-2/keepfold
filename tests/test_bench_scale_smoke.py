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
    r = subprocess.run([sys.executable, str(SCRIPT), mode, "--pages", "200", "--tmp",
                        str(tmp_path)], capture_output=True, text=True, timeout=600,
                       env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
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
