"""B3-020 + B4-047: path-scoped rule files per project (Cursor, VS Code Copilot, Claude Code):
the marked block only, dry run first, the owner's own lines kept, `off` as the undo."""

import pytest
from typer.testing import CliRunner

from keepfold.ai_apps import scoped
from keepfold.ai_apps.files import END, START
from keepfold.cli import app

pytestmark = pytest.mark.usefixtures("home")

BASE = {"command": "keepfold", "args": ["mcp", "--vault", "/nowhere"]}  # no vault on disk
PATHS = {
    "cursor": ".cursor/rules/keepfold.mdc",
    "vscode": ".github/instructions/keepfold.instructions.md",
    "claude-code": ".claude/rules/keepfold.md",
}


@pytest.fixture
def proj(tmp_path):
    p = tmp_path / "proj"
    p.mkdir()
    return p


def on(proj, glob="src/**/*.py", clients=None, dry_run=False):
    return scoped.change(proj, clients or list(PATHS), glob, True, BASE, dry_run=dry_run)


def read(proj, cid):
    return (proj / PATHS[cid]).read_text(encoding="utf-8")


def test_dry_run_is_the_default_and_writes_nothing(proj):
    rows = scoped.change(proj, list(PATHS), "src/**", True, BASE)
    assert {r["id"] for r in rows} == set(PATHS) and {r["change"] for r in rows} == {"add"}
    assert list(proj.iterdir()) == []


def test_each_app_gets_its_own_front_matter(proj):
    on(proj, "src/**/*.py")
    assert "globs: src/**/*.py\nalwaysApply: false" in read(proj, "cursor")
    assert 'applyTo: "src/**/*.py"' in read(proj, "vscode")
    assert 'paths:\n  - "src/**/*.py"' in read(proj, "claude-code")
    for cid in PATHS:
        text = read(proj, cid)
        assert text.count(START) == 1 and text.count(END) == 1
        assert "keepfold_prime" in text


def test_second_apply_changes_nothing(proj):
    on(proj)
    assert on(proj) == []


def test_own_lines_stay_and_off_removes_only_the_block(proj):
    path = proj / PATHS["claude-code"]
    path.parent.mkdir(parents=True)
    path.write_bytes(b"# My own rules\nAlways use type hints.\n")
    on(proj, clients=["claude-code"])
    text = read(proj, "claude-code")
    assert text.startswith("# My own rules\nAlways use type hints.\n") and START in text
    scoped.change(proj, ["claude-code"], "", False, dry_run=False)
    assert read(proj, "claude-code") == "# My own rules\nAlways use type hints.\n"


def test_off_deletes_a_file_that_holds_only_keepfold_and_backs_it_up(proj):
    on(proj, "lib/**")
    rows = scoped.change(proj, list(PATHS), "", False, dry_run=False)
    assert {r["change"] for r in rows} == {"remove"}
    for cid in PATHS:
        path = proj / PATHS[cid]
        assert not path.exists()
        assert list(path.parent.glob(path.name + ".keepfold-*.bak"))  # the undo copy


def test_off_dry_run_and_nothing_to_remove(proj):
    assert scoped.change(proj, list(PATHS), "", False) == []
    on(proj)
    rows = scoped.change(proj, ["cursor"], "", False, dry_run=True)
    assert rows and (proj / PATHS["cursor"]).exists()


def test_a_broken_marker_pair_is_refused_before_any_write(proj):
    bad = proj / PATHS["vscode"]
    bad.parent.mkdir(parents=True)
    bad.write_text(f"{START}\nno end\n", encoding="utf-8")
    with pytest.raises(ValueError, match="markers"):
        on(proj)
    assert not (proj / PATHS["cursor"]).exists()  # the other apps were not written either


@pytest.mark.parametrize(
    "glob", ['src/"x"', "a b", "a: b", "# c", "../up/*", "", "*\n*", "'q'", "&anchor", "{a}"]
)
def test_unsafe_globs_are_refused(proj, glob):
    with pytest.raises(ValueError, match="not allowed"):
        on(proj, glob)
    assert list(proj.iterdir()) == []


@pytest.mark.parametrize("glob", ["**/*.py", "src/**/*.{ts,tsx}", "docs/*.md", "a-b/c_d/**"])
def test_ordinary_globs_pass(glob):
    assert scoped.check_glob(glob) == glob


def test_bad_client_and_missing_folder(proj, tmp_path):
    with pytest.raises(ValueError, match="No scoped rule file for emacs"):
        on(proj, clients=["emacs"])
    with pytest.raises(ValueError, match="not a folder"):
        on(tmp_path / "missing")


def test_cli_dry_run_then_apply_then_off(proj, tmp_path, root):
    r = CliRunner()
    args = [
        "rules",
        "scoped",
        "on",
        "--project",
        str(proj),
        "--glob",
        "src/**",
        "--vault",
        str(root),
    ]
    out = r.invoke(app, args)
    assert out.exit_code == 0 and "Dry run" in out.output and list(proj.iterdir()) == []
    assert r.invoke(app, [*args, "--apply", "--client", "cursor"]).exit_code == 0
    assert (proj / PATHS["cursor"]).is_file() and not (proj / PATHS["vscode"]).exists()
    out = r.invoke(app, ["rules", "scoped", "off", "--project", str(proj), "--apply"])
    assert out.exit_code == 0 and not (proj / PATHS["cursor"]).exists()


def test_cli_bad_glob_exits_1(proj, root):
    out = CliRunner().invoke(
        app,
        ["rules", "scoped", "on", "--project", str(proj), "--glob", "a b", "--vault", str(root)],
    )
    assert out.exit_code == 1


def test_cli_lessons_toggle(monkeypatch, root, tmp_path):
    from keepfold import flags, taint

    saved = {}
    monkeypatch.setattr(taint, "write_config", lambda f: saved.update(f({})))
    monkeypatch.setattr(taint, "config", lambda: saved)
    r = CliRunner()
    assert r.invoke(app, ["rules", "lessons", "on", "--vault", str(root)]).exit_code == 0
    assert saved == {"rules": {"lessons": True}} and flags.rules_lessons()
    assert "on" in r.invoke(app, ["rules", "lessons", "status"]).output
    assert r.invoke(app, ["rules", "lessons", "off", "--vault", str(root)]).exit_code == 0
    assert not flags.rules_lessons()
