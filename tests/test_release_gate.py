"""scripts/release_gate.py on a fake repo tree; uv, npm and gh are faked (no network)."""

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("release_gate", ROOT / "scripts" / "release_gate.py")
rg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rg)


def put(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8", newline="\n")


def tree(root, version="1.0.0"):
    toml = f'[project]\nname = "x"\nversion = "{version}"\nclassifiers = ["{rg.STABLE}"]\n'
    for rel in ("pyproject.toml", "sdk/python/pyproject.toml"):
        put(root, rel, toml)
    for rel in rg.USER_DOCS:
        put(root, rel, "Keepfold 1.0.0 is ready.\n")
    put(root, "server.json", json.dumps({"version": version, "packages": [{"version": version}]}))
    put(root, ".claude-plugin/marketplace.json", json.dumps({"plugins": [{"version": version}]}))
    put(root, "plugin/.claude-plugin/plugin.json", json.dumps({"version": version}))
    put(root, "sdk/typescript/package.json", json.dumps({"version": version}))
    put(root, "CHANGELOG.md", f"# Changelog\n\n## {version}\n\nFirst release.\n")
    put(root, "CODE_SIGNING.md", "**The installer is not signed yet.**\n")
    put(root, "web/node_modules/.keep", "")
    # a real skill source, built by the repo's own builder (copied so the check can import it)
    put(
        root,
        "scripts/build_skills.py",
        (ROOT / "scripts" / "build_skills.py").read_text(encoding="utf-8"),
    )
    put(
        root,
        "skills/keepfold/SKILL.md",
        "---\nname: keepfold\ndescription: d\nlicense: MIT\n---\nbody\n",
    )
    put(root, "skills/keepfold/modes/a.md", "mode a\n")
    mod = rg.importlib.util.module_from_spec(
        s := rg.importlib.util.spec_from_file_location("bs", root / "scripts" / "build_skills.py")
    )
    s.loader.exec_module(mod)
    mod.build(root / "skills" / "keepfold" / "SKILL.md", root)
    (root / "dist").mkdir(exist_ok=True)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    tree(tmp_path)
    monkeypatch.setattr(rg.shutil, "which", lambda n: n)

    def run(cmd, cwd):
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(rg, "run", run)
    return tmp_path


def by_name(results):
    return {n: s for s, n, _ in results}


def test_all_good_exits_zero(fake, capsys):
    assert rg.main([], root=fake) == 0
    out = capsys.readouterr().out
    assert "FAIL" not in out and "Still needs a person" in out and "not signed yet" in out


def test_mismatched_version_fails_naming_both_files(fake):
    put(fake, "sdk/typescript/package.json", json.dumps({"version": "0.9.0"}))
    s, _, msg, _ = rg.check_version(fake)
    assert (
        s == rg.FAIL
        and "pyproject.toml says 1.0.0" in msg
        and "sdk/typescript/package.json says 0.9.0" in msg
    )
    assert rg.main([], root=fake) == 1


def test_not_1_0_is_wait_not_fail(fake):
    tree(fake, "0.9.0")
    assert rg.check_version(fake)[0] == rg.WAIT
    assert rg.main([], root=fake) == 0


def test_missing_changelog_section_fails(fake):
    put(fake, "CHANGELOG.md", "# Changelog\n\n## 0.9.0\n")
    assert by_name(rg.gate(fake))["changelog"] == rg.FAIL
    assert rg.main([], root=fake) == 1


def test_an_rc_heading_is_not_the_1_0_0_section(fake):
    # 1.0.0-rc.1 is another release: its heading must not satisfy the 1.0.0 check
    put(fake, "CHANGELOG.md", "# Changelog\n\n## [1.0.0-rc.1]\n\nRC.\n")
    assert rg.check_changelog(fake, "1.0.0")[0] == rg.FAIL
    assert rg.check_changelog(fake, "1.0.0-rc.1")[0] == rg.PASS


def test_changelog_without_1_0_section_waits_before_the_bump(fake):
    # the gate must check the 1.0.0 section, not the current version's (which a real changelog has)
    tree(fake, "0.9.0")
    assert by_name(rg.gate(fake))["changelog"] == rg.WAIT
    assert rg.main([], root=fake) == 0


def test_stale_lock_and_web_fail(fake, monkeypatch):
    monkeypatch.setattr(rg, "run", lambda cmd, cwd: subprocess.CompletedProcess(cmd, 1, "", ""))
    got = by_name(rg.gate(fake))
    assert got["lockfile"] == got["web build"] == rg.FAIL


def test_no_node_waits(fake, monkeypatch):
    monkeypatch.setattr(rg.shutil, "which", lambda n: None)
    assert rg.check_web(fake)[0] == rg.WAIT


def test_skill_copy_drift_fails(fake):
    (fake / "plugin/skills/keepfold/modes/a.md").write_text("old\n", encoding="utf-8")
    assert rg.check_skills(fake)[0] == rg.FAIL


def test_ci_waits_without_green_run_and_passes_with_one(fake, monkeypatch):
    def run(cmd, cwd, runs=()):
        out = "abc123\n" if cmd[0] == "git" else json.dumps(list(runs))
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr(rg, "run", run)
    assert rg.check_ci(fake)[0] == rg.WAIT
    green = [{"headSha": "abc123", "conclusion": "success", "url": "http://r"}]
    monkeypatch.setattr(rg, "run", lambda cmd, cwd: run(cmd, cwd, green))
    assert rg.check_ci(fake)[0] == rg.PASS
    red = [{"headSha": "abc123", "conclusion": "failure", "url": "http://r"}]
    monkeypatch.setattr(rg, "run", lambda cmd, cwd: run(cmd, cwd, red))
    assert rg.check_ci(fake)[0] == rg.WAIT


def test_classifier_waits_before_the_bump_and_fails_after_if_still_beta(fake):
    tree(fake, "0.9.0")
    put(
        fake,
        "pyproject.toml",
        '[project]\nversion = "0.9.0"\nclassifiers = ["Development Status :: 4 - Beta"]\n',
    )
    assert rg.check_classifier(fake, "0.9.0")[0] == rg.WAIT
    tree(fake)
    put(
        fake,
        "pyproject.toml",
        '[project]\nversion = "1.0.0"\nclassifiers = ["Development Status :: 4 - Beta"]\n',
    )
    assert rg.check_classifier(fake, "1.0.0")[0] == rg.FAIL
    assert rg.main([], root=fake) == 1


def test_classifier_passes_when_stable_after_the_bump(fake):
    assert rg.check_classifier(fake, "1.0.0")[0] == rg.PASS


def test_docs_wait_before_the_bump(fake):
    tree(fake, "0.9.0")
    put(fake, "README.md", "Keepfold is in beta until 1.0.\n")
    assert rg.check_docs(fake, "0.9.0")[0] == rg.WAIT


def test_stale_beta_wording_in_user_docs_fails_after_the_bump(fake):
    put(fake, "docs/GUIDE.md", "This is a Beta build.\n")
    status, _, msg = rg.check_docs(fake, "1.0.0")
    assert status == rg.FAIL and "docs/GUIDE.md" in msg
    assert rg.main([], root=fake) == 1


def test_missing_user_doc_fails_after_the_bump(fake):
    (fake / "docs/INSTALL.md").unlink()
    assert rg.check_docs(fake, "1.0.0")[0] == rg.FAIL


def test_json_shape(fake, capsys):
    assert rg.main(["--json"], root=fake) == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data) == {"ok", "checks", "needs_a_person"} and data["ok"] is True
    assert {c["name"] for c in data["checks"]} == {
        "version",
        "changelog",
        "classifier",
        "docs",
        "lockfile",
        "web build",
        "skills",
    }
    assert all(set(c) == {"status", "name", "message"} for c in data["checks"])


def test_help_exits_zero_without_running_checks(fake, monkeypatch, capsys):
    def boom(*_a, **_k):
        raise AssertionError("checks ran")

    monkeypatch.setattr(rg, "gate", boom)
    with pytest.raises(SystemExit) as e:
        rg.main(["--help"], root=fake)
    assert e.value.code == 0
    assert "--ci" in capsys.readouterr().out
