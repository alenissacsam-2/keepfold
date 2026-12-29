"""The terminal engine stays cheap to import: the first frame must not wait for libraries."""

import json
import statistics
import subprocess
import sys

import pytest

PROBE = """
import json, sys, time
before = set(sys.modules)
t0 = time.perf_counter()
import keepfold.tui.canvas, keepfold.tui.cells, keepfold.tui.keys, keepfold.tui.term
took = (time.perf_counter() - t0) * 1000
print(json.dumps({"ms": took, "loaded": sorted(set(sys.modules) - before)}))
"""
# what the engine itself must not load (each costs milliseconds to seconds)
HEAVY = {"typer", "rich", "numpy", "mcp", "ruamel", "typing", "dataclasses", "inspect"}
LIMIT_MS = 60  # median of three fresh interpreters


def probe() -> dict:
    out = subprocess.run(
        [sys.executable, "-I", "-c", PROBE], capture_output=True, text=True, check=True, timeout=60
    )
    return json.loads(out.stdout)


def test_the_engine_imports_no_heavy_module_and_no_other_keepfold_module():
    modules = set(probe()["loaded"])
    assert not {m for m in modules if m.split(".")[0] in HEAVY}
    ours = {m for m in modules if m.startswith("keepfold")}
    assert ours <= {
        "keepfold",
        "keepfold.tui",
        "keepfold.tui.cells",
        "keepfold.tui.canvas",
        "keepfold.tui.keys",
        "keepfold.tui.term",
    }


@pytest.mark.perf  # a timing bound: it fails when other work loads every core
def test_the_engine_imports_in_under_sixty_milliseconds():
    median = statistics.median(probe()["ms"] for _ in range(3))
    assert median < LIMIT_MS, f"{median:.1f} ms"
