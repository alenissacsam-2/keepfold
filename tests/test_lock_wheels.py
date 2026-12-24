"""P1-09: every locked dependency from a registry ships a wheel, so a student's install never
compiles C code (no compiler on their laptop). `uv.lock` lists each package's `wheels`."""

import tomllib
from pathlib import Path

# pure Python, no C code: its sdist builds without a compiler (pywebview needs it)
PURE_SDIST = {"proxy-tools"}
LOCK = Path(__file__).resolve().parent.parent / "uv.lock"


def test_no_locked_dependency_is_sdist_only():
    packages = tomllib.loads(LOCK.read_text(encoding="utf-8"))["package"]
    sdist_only = [
        p["name"]
        for p in packages
        if "registry" in p.get("source", {}) and not p.get("wheels") and p["name"] not in PURE_SDIST
    ]
    assert not sdist_only, f"sdist-only packages in uv.lock: {sdist_only}"
