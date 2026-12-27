"""S11: every secret file Keepfold writes under ~/.keepfold (app.json, the brain's key file) is
made owner-only when written: mode 0o600 on POSIX, a protected DACL of you, SYSTEM and
Administrators on Windows (`ownerfile.secure`). Doctor reads them (`check_secret_files`)."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from keepfold import brain_host, doctor, ownerfile, winacl
from keepfold.app.server import lifecycle
from keepfold.doctor import acl

WINDOWS = sys.platform == "win32"
ME = "S-1-5-21-1-2-3-1001"
OTHER = "S-1-5-21-1-2-3-1002"
ONLY_ME = f"O:{ME}D:P(A;;FA;;;{ME})(A;;FA;;;SY)(A;;FA;;;BA)"
SHARED = f"O:{ME}D:(A;;FA;;;{ME})(A;;FA;;;SY)(A;;FA;;;{OTHER})"


@pytest.fixture
def win(home, monkeypatch):
    """Windows as a fake: this account is ME, `acl` reads the SDDL kept in `sddl[path]` and the
    DACL a write sets is recorded in `applied` (and becomes the file's SDDL)."""
    sddl: dict[Path, str] = {}
    applied: list[Path] = []
    monkeypatch.setattr(sys, "platform", "win32")
    for mod in (acl, winacl):  # the doctor row and the helper each hold their own name
        monkeypatch.setattr(mod, "_my_sid", lambda: ME)
        monkeypatch.setattr(mod, "_sddl", lambda p: sddl.get(Path(p), SHARED))

    def set_dacl(p, me):
        applied.append(p)
        sddl[p] = ONLY_ME

    monkeypatch.setattr(ownerfile, "_set_dacl", set_dacl)
    return SimpleNamespace(sddl=sddl, applied=applied)


def _secret(home, name="app.json") -> Path:
    p = home / ".keepfold" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{}")
    return p


# ---- the helper ----------------------------------------------------------------------------


def test_owner_only_file_is_left_alone(home, win):
    p = _secret(home)
    win.sddl[p] = ONLY_ME
    assert ownerfile.secure(p) is True
    assert win.applied == []


def test_an_extra_entry_gets_the_dacl_and_doctor_goes_from_warn_to_pass(home, win):
    p = _secret(home)
    before = doctor.check_secret_files()
    assert before[0] == "WARN" and "app.json" in before[2]
    # the fix hint names SIDs, grants first and turns inheritance off second, like fx12's
    assert f'/grant:r "*{ME}:F"' in before[3] and before[3].index("/grant:r") < before[3].index(
        "/inheritance:r"
    )
    assert ownerfile.secure(p) is True
    assert win.applied == [p]
    assert doctor.check_secret_files()[0] == "PASS"


def test_a_failure_is_one_log_line_and_never_raises(home, win, monkeypatch, caplog):
    p = _secret(home)

    def boom(p, me):
        raise OSError("access denied")

    monkeypatch.setattr(ownerfile, "_set_dacl", boom)
    assert ownerfile.secure(p) is False
    assert len(caplog.records) == 1 and "app.json" in caplog.text and "access denied" in caplog.text
    assert doctor.check_secret_files()[0] == "WARN"  # and doctor still says so


def test_no_sid_is_a_failure_not_a_crash(home, win, monkeypatch):
    for mod in (acl, winacl):
        monkeypatch.setattr(mod, "_my_sid", lambda: None)
    assert ownerfile.secure(_secret(home)) is False
    assert doctor.check_secret_files()[0] == "WARN"


@pytest.mark.skipif(WINDOWS, reason="POSIX modes")
def test_posix_is_chmod_0600(home):
    p = _secret(home)
    os.chmod(p, 0o644)
    assert doctor.check_secret_files()[0] == "WARN"
    assert ownerfile.secure(p) is True
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert doctor.check_secret_files()[0] == "PASS"


def test_doctor_with_no_files_passes(home):
    assert doctor.check_secret_files()[0] == "PASS"


def test_secret_files_are_app_json_and_the_brain_keys_only(home):
    brains = home / ".keepfold" / "brains"
    brains.mkdir(parents=True)
    for n in ("a.key", "a.json", "a.lock"):
        (brains / n).write_text("x")
    _secret(home)
    (home / ".keepfold" / "state-ptr").mkdir()
    (home / ".keepfold" / "state-ptr" / "h.json").write_text("{}")
    assert ownerfile.secret_files() == [home / ".keepfold" / "app.json", brains / "a.key"]


# ---- the write paths -----------------------------------------------------------------------


@pytest.fixture
def spy(monkeypatch):
    seen: list[Path] = []
    monkeypatch.setattr(ownerfile, "secure", lambda p: seen.append(Path(p)) or True)
    return seen


def _app():
    return SimpleNamespace(port=4321, wake_token="w" * 20)


def test_save_state_secures_app_json(home, spy):
    lifecycle._save_state(_app())
    assert spy[-1] == lifecycle.state_file()
    assert json.loads(lifecycle.state_file().read_text())["port"] == 4321


def test_app_json_is_secured_before_the_key_lands(home, monkeypatch):
    """The temp file is made owner-only while it is still empty."""
    seen = []
    monkeypatch.setattr(
        ownerfile, "secure", lambda p: seen.append((Path(p).name, Path(p).stat().st_size)) or True
    )
    lifecycle._save_state(_app())
    name, size = seen[0]
    assert name.startswith(".app.json.") and name.endswith(".tmp") and size == 0


def test_save_state_survives_a_failing_helper(home, win, monkeypatch):
    def boom(p, me):
        raise OSError("denied")

    monkeypatch.setattr(ownerfile, "_set_dacl", boom)
    lifecycle._save_state(_app())  # no raise
    assert json.loads(lifecycle.state_file().read_text())["wake_token"] == "w" * 20


def test_the_brain_key_is_secured(home, spy, tmp_path):
    el = brain_host.Election.acquire(tmp_path)
    try:
        assert spy == [el.paths.key] and el.paths.key.read_bytes() == el.key
    finally:
        el.release()


def test_the_brain_starts_when_the_helper_fails(home, win, monkeypatch, tmp_path):
    def boom(p, me):
        raise OSError("denied")

    monkeypatch.setattr(ownerfile, "_set_dacl", boom)
    el = brain_host.Election.acquire(tmp_path)
    try:
        assert el is not None and el.paths.key.read_bytes() == el.key
    finally:
        el.release()


# ---- real Windows --------------------------------------------------------------------------


@pytest.mark.skipif(not WINDOWS, reason="Windows security descriptors")
def test_real_dacl_is_only_you_system_and_administrators_with_inheritance_off(home):
    p = _secret(home, "brains/real.key")
    me = acl._my_sid()
    assert me and ownerfile.secure(p) is True
    sddl = acl._sddl(p)
    flags, _, aces = sddl.partition("D:")[2].partition("(")
    assert "P" in flags  # protected: the folder's entries are not inherited
    sids = {s for _, s in acl._ACE.findall("(" + aces)}
    assert sids <= {*acl._as_me(me), "SY", acl._SYSTEM, "BA", acl._ADMINS}
    assert sids & acl._as_me(me) and sids & {"SY", acl._SYSTEM} and sids & {"BA", acl._ADMINS}
    assert acl._owner_only(sddl, me) and doctor.check_secret_files()[0] == "PASS"
    assert p.read_text() == "{}"  # still readable by us


@pytest.mark.skipif(not WINDOWS, reason="Windows security descriptors")
def test_real_a_widened_file_is_narrowed_and_doctor_warns_before(home):
    import subprocess

    p = _secret(home, "brains/wide.key")
    me = acl._my_sid()
    # Authenticated Users (S-1-5-11) may read it: the extra entry another account would use
    subprocess.run(
        [acl._system32("icacls.exe"), str(p), "/grant", "*S-1-5-11:R", "/Q"],
        check=True,
        capture_output=True,
    )
    assert "S-1-5-11" in acl._sddl(p) or "AU" in acl._sddl(p)
    assert doctor.check_secret_files()[0] == "WARN"
    assert ownerfile.secure(p) is True
    assert "AU" not in acl._sddl(p) and "S-1-5-11" not in acl._sddl(p)
    assert acl._owner_only(acl._sddl(p), me) and doctor.check_secret_files()[0] == "PASS"


# ---- the light import and the SID ----------------------------------------------------------


def test_importing_ownerfile_does_not_import_the_doctor_package():
    """The brain host and the app import it at start: the doctor package costs about 0.6 s."""
    import subprocess

    code = (
        "import sys, keepfold.ownerfile; "
        "print(any(m.startswith('keepfold.doctor') for m in sys.modules))"
    )
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "False", r.stderr


def test_the_doctor_names_are_the_light_module_names():
    for name in (
        "_my_sid",
        "_sddl",
        "_owner_only",
        "_others",
        "_as_me",
        "_SYSTEM",
        "_ADMINS",
        "_ACE",
    ):
        assert getattr(acl, name) is getattr(winacl, name)


@pytest.mark.skipif(not WINDOWS, reason="Windows access tokens")
def test_real_sid_comes_from_the_token_and_matches_whoami(monkeypatch):
    sid = winacl._token_sid()
    assert sid and winacl._SID.fullmatch(sid)
    monkeypatch.setattr(winacl, "_token_sid", lambda: None)  # the fallback: whoami
    assert winacl._my_sid() == sid


def test_the_sid_falls_back_to_whoami_when_the_token_fails(monkeypatch):
    def boom():
        raise OSError("no token")

    monkeypatch.setattr(winacl, "_token_sid", boom)
    monkeypatch.setattr(winacl, "_system32", lambda exe: exe)
    ran = []

    def run(cmd, **kw):
        ran.append(cmd)
        return SimpleNamespace(stdout=f'"pc\\\\me","{ME}"\n')

    monkeypatch.setattr(winacl.subprocess, "run", run)
    assert winacl._my_sid() == ME and len(ran) == 1
