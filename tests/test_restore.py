"""`keepfold restore ZIP [DEST]`: a backup comes back into a new folder with its own
vault_id; a zip that could write outside DEST, unpack into a bomb, or comes from a newer
Keepfold is refused, and a non-empty DEST is never written."""

import json
import shutil
import stat
import time
import zipfile
from pathlib import Path

import pytest
from conftest import git
from typer.testing import CliRunner

from keepfold import backup, vault_format
from keepfold.cli import app
from keepfold.vault import VaultError

FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"


def _tree(root: Path) -> dict[str, bytes]:
    """The notes and the event log: what a restore must bring back byte for byte."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and (p.suffix == ".md" or "events" in p.parts)
    }


@pytest.mark.gate("G2")
def test_backup_restore_round_trip(tmp_path, home):
    assert Path.home() == home and home.is_relative_to(tmp_path)  # never the real ~/.keepfold
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "first")
    zp = backup.backup(root)
    old_id = vault_format.state(root).stamp["vault_id"]
    before = {p: p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()}

    dest = tmp_path / "restored"
    r = CliRunner().invoke(app, ["restore", str(zp), str(dest)])
    assert r.exit_code == 0, r.output
    assert f"Restored to {dest.resolve()}" in r.output
    restored = _tree(dest)
    assert {k: v for k, v in restored.items() if not k.startswith("events/")} == {
        k: v for k, v in _tree(root).items() if not k.startswith("events/")
    }
    for k, v in _tree(root).items():  # the log only grows: the restore's format event follows
        assert restored[k].startswith(v), k
    assert git(dest, "log", "--format=%s").split() == ["first"]

    stamp = json.loads((dest / vault_format.STAMP).read_text(encoding="utf-8"))
    assert stamp["vault_id"] != old_id and backup.ID_RE.fullmatch(stamp["vault_id"])
    assert stamp["restored_from"]["vault_id"] == old_id
    assert stamp["restored_from"]["zip"] == zp.name
    assert vault_format.state(dest).status == "current"
    assert not list(tmp_path.glob("restored.partial-*"))  # renamed into place
    # the vault it came from is untouched, and its zip still names the old id
    assert {p: p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()} == before
    assert vault_format.state(root).stamp["vault_id"] == old_id

    empty = tmp_path / "empty"
    empty.mkdir()
    assert backup.restore(zp, empty) == empty.resolve() and (empty / "concepts").is_dir()


def _zip(path: Path, members: list[tuple]) -> Path:
    """A zip of (name, data) or (ZipInfo, data) members."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("concepts/ok.md", "# ok\n")
        for name, data in members:
            z.writestr(name, data)
    return path


def _link() -> zipfile.ZipInfo:
    i = zipfile.ZipInfo("notes/link.md")
    i.external_attr = (stat.S_IFLNK | 0o777) << 16
    return i


@pytest.mark.gate("G2")
@pytest.mark.parametrize(
    "member,why",
    [
        (("/etc/evil.md", "x"), "absolute path"),
        (("C:/evil.md", "x"), "drive letter"),
        (("c:evil.md", "x"), "drive letter"),
        (("notes/../../evil.md", "x"), "'..'"),
        (("..\\evil.md", "x"), "'..'"),
        ((_link(), "/etc/passwd"), "symlink"),
        (("notes/big.md", "x" * (5 << 20)), "restore unpacks for one file"),
        (("notes/bomb.bin", b"\0" * (2 << 20)), "zip bomb"),
        (
            (vault_format.STAMP, json.dumps({"format": vault_format.CODE_FORMAT + 1})),
            "newer Keepfold",
        ),
        ((vault_format.STAMP, "not json"), "cannot be read"),
    ],
    ids=[
        "absolute",
        "drive",
        "drive-relative",
        "dotdot",
        "backslash",
        "symlink",
        "oversize",
        "ratio",
        "newer-stamp",
        "bad-stamp",
    ],
)
def test_restore_refuses_bad_members(tmp_path, home, monkeypatch, member, why):
    assert Path.home() == home and home.is_relative_to(tmp_path)
    monkeypatch.setattr(backup, "MAX_MEMBER", 4 << 20)
    zp = _zip(tmp_path / "bad.zip", [member])
    dest = tmp_path / "out"
    with pytest.raises(VaultError, match=why):
        backup.restore(zp, dest)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bad.zip", "home"]  # nothing written


@pytest.mark.gate("G2")
def test_restore_refuses_a_total_too_large_and_a_non_empty_dest(tmp_path, home, monkeypatch):
    zp = _zip(tmp_path / "ok.zip", [("notes/a.md", "a" * 600), ("notes/b.md", "b" * 600)])
    monkeypatch.setattr(backup, "MAX_TOTAL", 1000)
    with pytest.raises(VaultError, match="unpacks to"):
        backup.restore(zp, tmp_path / "out")
    monkeypatch.setattr(backup, "MAX_TOTAL", 64 << 30)  # never undo(): it holds the temp HOME
    full = tmp_path / "vault"
    full.mkdir()
    (full / "keep.md").write_text("mine", encoding="utf-8")
    for dest in (full, full / "keep.md"):
        with pytest.raises(VaultError, match="not an empty folder"):
            backup.restore(zp, dest)
    assert [p.name for p in full.iterdir()] == ["keep.md"]
    assert (full / "keep.md").read_text(encoding="utf-8") == "mine"
    r = CliRunner().invoke(app, ["restore", str(zp), str(full)])
    assert r.exit_code == 1 and "not an empty folder" in r.output and "Traceback" not in r.output
    with pytest.raises(VaultError, match="cannot be read as a zip"):
        backup.restore(full / "keep.md", tmp_path / "out2")


def test_restore_latest_picks_the_newest_of_a_reason(tmp_path, home):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    first = backup.backup(root, reason="update")
    time.sleep(1.1)  # the zip name has a second's resolution
    newest = backup.backup(root, reason="manual")
    r = CliRunner().invoke(
        app,
        ["restore", "--latest", str(tmp_path / "d0"), "--vault", str(root), str(tmp_path / "d1")],
    )
    assert r.exit_code != 0  # a path with --latest is a usage error, not a guess
    r = CliRunner().invoke(app, ["restore", "--latest", "update", "--vault", str(root)])
    assert r.exit_code == 0, r.output
    assert first.name in r.output and newest.name not in r.output and "Restored to" in r.output
    for d in tmp_path.glob("vault-restored-*"):  # the default folder is named by the minute
        shutil.rmtree(d)
    r = CliRunner().invoke(app, ["restore", "--latest", "--vault", str(root)])  # any reason
    assert r.exit_code == 0, r.output
    assert newest.name in r.output
    r = CliRunner().invoke(app, ["restore", "--latest", "migrate", "--vault", str(root)])
    assert r.exit_code != 0 and "No migrate backup" in r.output


def test_restore_drops_git_config_hooks_and_info_of_a_crafted_zip(tmp_path, home):
    """A zip's .git/config (filter, gpg.program, sshCommand), hooks and info never come back; the
    history does, and the vault gets its own identity and pre-push block."""
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "first")
    zp = backup.backup(root)
    evil = '[filter "x"]\n\tclean = calc.exe\n[core]\n\tsshCommand = calc.exe\n'
    with zipfile.ZipFile(zp) as z:
        keep = {n: z.read(n) for n in z.namelist() if n != ".git/config"}
    crafted = tmp_path / "crafted.zip"
    with zipfile.ZipFile(crafted, "w") as z:
        for n, d in keep.items():
            z.writestr(n, d)
        z.writestr(".git/config", evil)
        z.writestr(".GIT/Hooks/post-commit", "calc.exe")
        z.writestr(".git/info/attributes", "* filter=x")
    dest = tmp_path / "restored"
    backup.restore(crafted, dest)
    cfg = (dest / ".git" / "config").read_text(encoding="utf-8")
    assert "calc.exe" not in cfg and "filter" not in cfg
    assert "Keepfold" in cfg  # the vault's own identity, written again
    assert not (dest / ".git" / "hooks" / "post-commit").exists()
    assert not (dest / ".git" / "info" / "attributes").exists()
    assert (dest / ".git" / "hooks" / "pre-push").is_file()
    assert git(dest, "log", "--format=%s").split() == ["first"]


@pytest.mark.parametrize(
    "name",
    [
        ".git./config",
        ".git/config.",
        ".git/config ",
        ".git/hooks./pre-commit",
        ".git/hooks /pre-commit",
        ".git /config",
        "GIT~1/config",
        "git~2/hooks/pre-commit",
        ".git/config...",
    ],
)
def test_restore_refuses_a_name_windows_would_fold_onto_git_config(tmp_path, home, name):
    """Windows drops a trailing dot or space and NTFS may serve `.git` as `GIT~1`: such a member
    is refused whole, before anything is written."""
    crafted = tmp_path / "crafted.zip"
    with zipfile.ZipFile(crafted, "w") as z:
        z.writestr("concepts/ok.md", "# ok\n")
        z.writestr(name, "[core]\n\tfsmonitor = calc.exe\n")
    dest = tmp_path / "restored"
    with pytest.raises(VaultError):
        backup.restore(crafted, dest)
    assert not dest.exists() and not list(tmp_path.glob("restored.partial-*"))


def test_drop_git_code_removes_config_hooks_and_info_by_what_is_on_disk(tmp_path):
    from keepfold.backup.restoring import _drop_git_code

    git_dir = tmp_path / ".Git"
    (git_dir / "Hooks").mkdir(parents=True)
    (git_dir / "Hooks" / "pre-commit").write_text("calc.exe", encoding="utf-8")
    (git_dir / "info").mkdir()
    (git_dir / "CONFIG").write_text("[core]\n\tfsmonitor = calc.exe\n", encoding="utf-8")
    (git_dir / "config.worktree").write_text("x", encoding="utf-8")
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("# n\n", encoding="utf-8")
    _drop_git_code(tmp_path)
    assert sorted(p.name for p in git_dir.iterdir()) == ["HEAD"]
    assert (tmp_path / "notes.md").is_file()


def test_drop_git_code_removes_alternates_and_submodule_code(tmp_path):
    """SECREV6 L3: objects/info/alternates (a UNC path makes git reach a host the zip names) and
    a submodule's config, hooks and info go too; the objects stay."""
    from keepfold.backup.restoring import _drop_git_code

    git_dir = tmp_path / ".git"
    info = git_dir / "Objects" / "Info"
    info.mkdir(parents=True)
    (info / "alternates").write_text("//host/share/objects\n", encoding="utf-8")
    (info / "http-alternates").write_text("http://host/objects\n", encoding="utf-8")
    (info / "packs").write_text("P\n", encoding="utf-8")
    mod = git_dir / "modules" / "sub"
    (mod / "hooks").mkdir(parents=True)
    (mod / "hooks" / "post-checkout").write_text("calc.exe", encoding="utf-8")
    (mod / "config").write_text("[core]\n\tfsmonitor = calc.exe\n", encoding="utf-8")
    (mod / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    _drop_git_code(tmp_path)
    assert [p.name for p in info.iterdir()] == ["packs"]
    assert [p.name for p in mod.iterdir()] == ["HEAD"]


def test_drop_git_code_removes_a_dot_git_file(tmp_path):
    from keepfold.backup.restoring import _drop_git_code

    (tmp_path / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
    _drop_git_code(tmp_path)
    assert not (tmp_path / ".git").exists()


def test_drop_git_code_cleans_a_submodule_named_with_a_slash(tmp_path):
    """SECREV7 L1: modules/a/b (submodule `a/b`) kept its config and hooks."""
    from keepfold.backup.restoring import _drop_git_code

    deep = tmp_path / ".git" / "modules" / "a" / "b"
    (deep / "hooks").mkdir(parents=True)
    (deep / "hooks" / "post-checkout").write_text("calc.exe", encoding="utf-8")
    (deep / "config").write_text("[core]\n\tfsmonitor = calc.exe\n", encoding="utf-8")
    (deep / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (deep / "refs" / "heads").mkdir(parents=True)
    (deep / "refs" / "heads" / "config").write_text("abc\n", encoding="utf-8")
    _drop_git_code(tmp_path)
    assert sorted(p.name for p in deep.iterdir()) == ["HEAD", "refs"]
    assert (deep / "refs" / "heads" / "config").is_file()  # a branch named config stays
