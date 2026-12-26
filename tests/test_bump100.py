"""scripts/bump100.py rewrites every file that carries the current version, and only those."""

import importlib.util
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("bump100", ROOT / "scripts" / "bump100.py")
bump100 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bump100)

# history or prose the lead writes by hand: the script must not touch these
BY_HAND = {"CHANGELOG.md", "src/keepfold/assets/whats_new.json"}
# the version number here is another tool's, a test value or the release target
NOT_OURS = {
    "filemap.md",
    "memlife/Dockerfile",
    "memlife/README.md",
    "memlife/adapters/basic_memory.py",
    "memlife/adapters/rivals/SUPPLY.md",
    "memlife/adapters/rivals/basic_memory_driver.py",
    "memlife/results.md",
    "memlife/tests/test_rivals.py",
    "scripts/bump100.py",
    "scripts/release_gate.py",
    "src/keepfold/update.py",
    "tests/fixtures/toolkit_home/dot-claude/plugins/installed_plugins.json",
    "tests/test_first_run.py",
    "tests/test_hermes_import.py",
    "tests/test_release_gate.py",
    "web/package-lock.json",
}


def current():
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]


def tracked_with_version():
    pat = re.compile(rf"(?<![\d.]){re.escape(current())}(?![\d])")
    files = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    hits = set()
    for rel in files:
        try:
            if pat.search((ROOT / rel).read_text(encoding="utf-8")):
                hits.add(rel)
        except UnicodeDecodeError, OSError:
            continue
    return hits


def test_every_file_with_the_version_is_covered():
    covered = {rel for rel, _, _ in bump100.SITES}
    # docs/benchmarks and docs/design are dated records, not the shipping version
    stray = {
        h
        for h in tracked_with_version() - covered - BY_HAND - NOT_OURS
        if not h.startswith("docs/")
    }
    assert not stray, f"bump100.py misses {sorted(stray)}"
    assert covered <= tracked_with_version(), "a SITES file no longer carries the version"


def test_bump_on_a_copy_is_complete_and_idempotent(tmp_path):
    for rel in {r for r, _, _ in bump100.SITES}:
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, dest)
    old = current()
    changed = bump100.bump(tmp_path, "9.8.7")
    assert set(changed) == {r for r, _, _ in bump100.SITES}
    for rel in changed:
        if rel == "README.md":  # its "New in" block is prose, by hand; only the film link moves
            continue
        text = (tmp_path / rel).read_text(encoding="utf-8")
        assert "9.8.7" in text
        assert not re.search(rf"(?<![\d.]){re.escape(old)}(?![\d])", text), rel
    assert bump100.bump(tmp_path, "9.8.7") == []
    assert bump100.main(["9.8.7", "--root", str(tmp_path), "--check"]) == 0
    assert bump100.main(["9.8.8", "--root", str(tmp_path), "--check"]) == 1
