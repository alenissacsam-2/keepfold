"""SEC4 (D6 fix 4): a new vault folder opens for its owner only, an existing one changes only
through `keepfold doctor --fix-permissions`, a folder that could lock the owner out is left as
it is, and vault git runs no planted hook or fsmonitor. icacls and chmod run only on folders
under tmp_path."""

import os
import shutil
import stat
import subprocess
import sys

import pytest
from conftest import FIXTURES, git
from typer.testing import CliRunner

from keepfold import cli, doctor, more_sources, session, sync_copies
from keepfold.browse import forget as browse_forget

WIN = sys.platform == "win32"
win_only = pytest.mark.skipif(not WIN, reason="Windows DACLs")
posix_only = pytest.mark.skipif(WIN, reason="POSIX modes")


def icacls(path) -> list[str]:
    """The ACEs `icacls` prints for `path` (account names are localized; flags are not)."""
    out = subprocess.run(
        [doctor._system32("icacls.exe"), str(path)],
        capture_output=True,
        text=True,
        errors="replace",
        check=True,
    ).stdout
    lines = out.split("\n\n")[0].splitlines()
    return [lines[0][len(str(path)) :].strip(), *(ln.strip() for ln in lines[1:])]


def owner_only(path) -> bool:
    if WIN:
        return doctor._owner_only(doctor._sddl(path), doctor._my_sid())
    return not path.stat().st_mode & 0o077


def test_vault_acl_new_vault_is_owner_only(tmp_path):
    root = tmp_path / "v"
    _, _, warned = cli._init(root)
    assert not any("permissions" in w for w in warned), warned
    assert owner_only(root)
    note = root / "me" / "x.md"
    note.write_text("still mine")  # the owner is never locked out
    assert note.read_text() == "still mine"
    if WIN:
        # pytest's own temp folder adds OWNER RIGHTS (its os.mkdir(mode=0o700)); a folder in
        # the profile has only the three
        sids = {s for _, s in doctor._ACE.findall(doctor._sddl(root))}
        mine = doctor._as_me(doctor._my_sid())
        assert sids & mine and {"SY", "BA"} <= sids <= mine | {"SY", "BA", "OW"}
        aces = icacls(root)
        assert len(aces) == len(sids) and all("(I)" not in a for a in aces), aces  # no inherit
        assert all(a.endswith("(OI)(CI)(F)") for a in aces), aces
        child = icacls(note)  # a page inherits only those
        assert len(child) == len(sids) and all("(I)" in a for a in child), child
    else:
        assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert doctor.check_vault_acl(root)[0] == "PASS"


def _existing(tmp_path):
    root = tmp_path / "old"
    shutil.copytree(FIXTURES / "vault_mini", root)
    if not WIN:
        os.chmod(root, 0o755)
    return root


def test_existing_vault_changes_only_on_the_doctor_fix(tmp_path):
    root = _existing(tmp_path)
    cli._init(root)  # an adopted folder, like an upgrade: its permissions stay
    assert not owner_only(root)
    status, name, _, fix = doctor.check_vault_acl(root)
    assert (status, name) == ("WARN", doctor.ACL_NAME) and fix.startswith(doctor.ACL_FIX)
    run = CliRunner().invoke(cli.app, ["doctor", "--vault", str(root)])
    assert "WARN  Vault folder permissions" in run.output
    assert not owner_only(root)  # the doctor only reports
    r = CliRunner().invoke(cli.app, ["doctor", "--vault", str(root), "--fix-permissions"])
    assert r.exit_code == 0 and r.output.startswith("PASS"), r.output
    assert owner_only(root) and doctor.check_vault_acl(root)[0] == "PASS"
    page = next((root / "me").glob("*.md"))
    page.write_text(page.read_text() + "\nmine")  # a page from before still opens for its owner


def test_synced_vault_is_left_as_it_is(tmp_path, monkeypatch):
    monkeypatch.setattr(sync_copies, "sync_service", lambda root: "OneDrive")
    root = tmp_path / "v"
    _, _, warned = cli._init(root)
    assert any("inside OneDrive" in w for w in warned), warned
    assert not owner_only(root)
    status, _, detail, fix = doctor.check_vault_acl(root)
    assert status == "WARN" and "inside OneDrive" in detail and not fix
    assert doctor.lock_down(root).startswith("Left the permissions")


@win_only
@pytest.mark.parametrize(
    ("volume", "sid", "why"),
    [
        (lambda p, home: ("\\\\server\\share\\", 4, "NTFS"), "me", "network drive"),
        (lambda p, home: ("E:\\" if p != home else "C:\\", 3, "NTFS"), "me", "another drive"),
        (lambda p, home: (os.path.splitdrive(str(p))[0] + "\\", 3, "exFAT"), "me", "exFAT"),
        (None, None, "does not own it"),  # whoami gave no account: no SID to grant
    ],
)
def test_skip_rules_never_lock_the_owner_out(tmp_path, monkeypatch, volume, sid, why):
    from pathlib import Path

    if volume:
        monkeypatch.setattr(doctor, "_volume", lambda p: volume(p, Path.home()))
    if sid is None:
        monkeypatch.setattr(doctor, "_my_sid", lambda: None)
    real_run = subprocess.run

    def run(args, *a, **k):
        assert "icacls" not in str(args[0]), "icacls ran"
        return real_run(args, *a, **k)

    monkeypatch.setattr(subprocess, "run", run)
    root = tmp_path / "v"
    root.mkdir()
    assert why in doctor.lock_down(root)
    assert "P" not in doctor._sddl(root).partition("D:")[2].partition("(")[0]  # unchanged


@win_only
def test_another_owner_is_left_as_it_is(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor, "_sddl", lambda p: "O:S-1-5-21-9-9-9-1001D:AI")  # an orphan
    root = tmp_path / "v"
    root.mkdir()
    assert "does not own it" in doctor.lock_down(root)


@posix_only
def test_posix_another_owner_is_left_as_it_is(tmp_path, monkeypatch):
    uid = os.getuid()  # doctor.os is os: the patch must not call itself
    monkeypatch.setattr(doctor.os, "getuid", lambda: uid + 1)
    root = tmp_path / "v"
    root.mkdir(mode=0o755)
    os.chmod(root, 0o755)
    assert "another account owns it" in doctor.lock_down(root)
    assert stat.S_IMODE(root.stat().st_mode) == 0o755


def test_owner_only_reads_the_dacl():
    me = "S-1-5-21-1-2-3-1001"
    ok = f"O:{me}D:PAI(A;OICI;FA;;;{me})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
    assert doctor._owner_only(ok, me)
    assert not doctor._owner_only(ok.replace("D:PAI", "D:AI"), me)  # inheritance on
    assert not doctor._owner_only(ok + "(A;OICIID;0x1301bf;;;AU)", me)  # Authenticated Users
    assert doctor._owner_only(ok + "(D;OICI;FA;;;WD)", me)  # a deny entry takes nothing away
    assert doctor._owner_only(ok + "(A;OICI;FA;;;OW)", me)  # OWNER RIGHTS: the owner
    assert not doctor._owner_only(f"O:{me}D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)", me)  # not you
    assert not doctor._owner_only("", me)
    # the built-in Administrator (RID 500) is written "LA", as on GitHub's Windows runners
    admin, la = "S-1-5-21-1-2-3-500", "O:BAD:PAI(A;OICI;FA;;;LA)(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
    assert doctor._owner_only(la, admin) and not doctor._owner_only(la, me)
    assert doctor._others(la, me) == ["LA"] and doctor._others(la, admin) == []


@win_only
def test_installer_locks_a_new_install_folder_only(tmp_path, monkeypatch):
    """KeepfoldSetup.exe's twin; LOCALAPPDATA is the test home's (conftest)."""
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    monkeypatch.syspath_prepend(str(root / "installer"))
    spec = importlib.util.spec_from_file_location("setup_app", root / "installer" / "setup_app.py")
    setup_app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(setup_app)
    d = tmp_path / "Programs" / "Keepfold"
    d.mkdir(parents=True)
    assert setup_app.lock_down(d).startswith("only you")
    assert owner_only(d)
    monkeypatch.setattr(setup_app, "_local", lambda: Path("Q:\\AppData\\Local"))
    other = tmp_path / "other"
    other.mkdir()
    assert "another drive" in setup_app.lock_down(other) and not owner_only(other)


# ---- vault git runs no hooks -----------------------------------------------------------------


def _plant(repo, marker):
    """A pre-commit hook and an fsmonitor that each leave a line in `marker` when they run."""
    script = f'#!/bin/sh\necho ran >> "{marker.as_posix()}"\n'
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text(script, newline="\n")
    fsm = repo / "fsmonitor.sh"
    fsm.write_text(script + "exit 1\n", newline="\n")
    for p in (hook, fsm):
        p.chmod(0o755)
    git(repo, "config", "core.fsmonitor", fsm.as_posix())


def _repo(tmp_path, name="vault"):
    r = tmp_path / name
    r.mkdir()
    git(r, "init", "-q")
    git(r, "config", "user.email", "t@example.invalid")
    git(r, "config", "user.name", "T")
    return r


def test_vault_git_runs_no_hooks(tmp_path):
    root, marker = _repo(tmp_path), tmp_path / "marker"
    _plant(root, marker)
    session._git(root, "status")
    session._git(root, "commit", "-q", "--allow-empty", "-m", "a")
    session._gitz(root, "commit", "-q", "--allow-empty", "-m", "b")
    browse_forget._git_env(str(root), "commit", "-q", "--allow-empty", "-m", "c")
    assert not marker.exists()
    assert session._git(root, "rev-list", "--count", "HEAD").stdout.strip() == "3"
    # the planted ones would run without the options: the test plants real hooks
    subprocess.run(
        ["git", "-C", str(root), "commit", "-q", "--allow-empty", "-m", "d"], capture_output=True
    )
    assert marker.exists()


def test_vault_git_options_name_no_planted_folder():
    """An empty core.hooksPath means the drive's root folder; Keepfold names one in
    ~/.keepfold that it never makes."""
    opts = session.no_hooks()
    hooks = opts[opts.index("-c") + 1].partition("=")[2]
    assert hooks and hooks.startswith(str(session.Path.home())) and "core.fsmonitor=false" in opts


def test_git_project_import_disables_repo_hooks(tmp_path):
    repo, marker = _repo(tmp_path, "project"), tmp_path / "marker"
    (repo / "a.py").write_text("x = 1\n")
    git(repo, "add", "a.py")
    git(repo, "commit", "-q", "-m", "a")
    _plant(repo, marker)
    more_sources._git(repo, "status")
    more_sources._git(repo, "commit", "-q", "--allow-empty", "-m", "b")
    assert not marker.exists()
    subprocess.run(["git", "-C", str(repo), "status"], capture_output=True)
    assert marker.exists()  # the planted fsmonitor is real
