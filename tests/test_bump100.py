"""scripts/bump100.py rewrites every file that carries the current version, and only those."""

import importlib.util
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("bump100", ROOT / "scripts" / "bump100.py")
bump100 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bump100)

# history or prose the lead writes by hand: the script must not touch these
BY_HAND = {"CHANGELOG.md", "src/keepfold/assets/whats_new.json"}


def current():
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]


def tracked_with_version():
    """Tracked files holding the version in a shape bump100 writes, not as a bare string.

    After the bump a bare "1.0.0" turns up by chance in lock files and data, so the search
    uses the text around the version in SITES, over every tracked file.
    """
    shapes = [bump100.site_regex(b, a, current()) for _, b, a in bump100.SITES]
    files = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    hits = set()
    for rel in files:
        try:
            text = (ROOT / rel).read_text(encoding="utf-8")
        except UnicodeDecodeError, OSError:
            continue
        if any(shape.search(text) for shape in shapes):
            hits.add(rel)
    return hits


def test_every_file_with_the_version_is_covered():
    covered = {rel for rel, _, _ in bump100.SITES}
    # docs/ holds dated records and tests/fixtures sample data, not the shipping version;
    # web/package-lock.json lists npm packages' own versions (get-nonce is "1.0.1"), never ours
    stray = {
        h
        for h in tracked_with_version() - covered - BY_HAND
        if not h.startswith(("docs/", "tests/fixtures/")) and h != "web/package-lock.json"
    }
    assert not stray, f"bump100.py misses {sorted(stray)}"
    assert covered <= tracked_with_version(), "a SITES file no longer carries the version"


def test_bump_on_a_copy_is_complete_and_idempotent(tmp_path):
    copy_files(tmp_path)
    old = current()
    changed = bump100.bump(tmp_path, "9.8.7")
    assert set(changed) == {r for r, _, _ in bump100.SITES}
    for rel in changed:
        text = (tmp_path / rel).read_text(encoding="utf-8")
        assert "9.8.7" in text
        assert not re.search(rf"(?<![\d.]){re.escape(old)}(?![\d])", text), rel
    assert bump100.bump(tmp_path, "9.8.7") == []
    assert bump100.main(["9.8.7", "--root", str(tmp_path), "--check"]) == 0
    assert bump100.main(["9.8.8", "--root", str(tmp_path), "--check"]) == 1


def copy_files(tmp_path):
    """The SITES files and the files whose beta wording flips at 1.0, as in the checkout."""
    for rel in {r for r, _, _ in bump100.SITES} | {r for r, _, _ in bump100.STABLE_FLIPS}:
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, dest)


def copy_sites(tmp_path):
    copy_files(tmp_path)
    # the checkout may already be bumped to 1.0: put the beta wording back in the copy
    for rel, beta, stable in bump100.STABLE_FLIPS:
        text = (tmp_path / rel).read_text(encoding="utf-8")
        (tmp_path / rel).write_text(text.replace(stable, beta), encoding="utf-8", newline="")


def test_one_point_zero_flips_the_classifier_and_the_readme_opening(tmp_path):
    copy_sites(tmp_path)
    bump100.bump(tmp_path, "1.0.0")
    assert bump100.STABLE_CLASSIFIER in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    readme = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "in beta" not in readme
    assert (
        "Keepfold's maker uses it every day. Please [open an issue]"
        "(https://github.com/alenissacsam-2/keepfold/issues) when something breaks. "
        "Questions, ideas and your setup go in [Discussions]"
    ) in readme
    assert bump100.bump(tmp_path, "1.0.0") == []  # idempotent


def test_a_zero_x_bump_keeps_the_beta_labels(tmp_path):
    copy_sites(tmp_path)
    bump100.bump(tmp_path, "0.99.0")
    assert "4 - Beta" in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    assert bump100.BETA_OPENING in (tmp_path / "README.md").read_text(encoding="utf-8")


def test_a_missing_readme_opening_stops_the_bump(tmp_path):
    copy_sites(tmp_path)
    readme = tmp_path / "README.md"
    text = readme.read_text(encoding="utf-8")
    readme.write_text(text.replace(bump100.BETA_OPENING, "Keepfold is new. "), encoding="utf-8")
    with pytest.raises(SystemExit, match="README.md"):
        bump100.bump(tmp_path, "1.0.0")
