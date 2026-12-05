"""fde.status parses what each OS says about full-disk encryption (BitLocker, FileVault, LUKS,
ZFS) with a faked command runner; unknown counts as off; doctor's rows follow."""

import plistlib
import sys

import pytest

from keepfold import doctor, fde


def fake(table):
    """A runner answering by the command name: {name: (code, stdout)}; anything else is missing."""
    calls = []

    def run(args):
        calls.append(args)
        return table.get(args[0], (127, ""))

    run.calls = calls
    return run


MANAGE_BDE = "Conversion Status:    Fully Encrypted\n  Encryption Method:    XTS-AES 256\n"


WINDOWS = pytest.mark.skipif(sys.platform != "win32",
                             reason="the Windows probe needs a real Windows path")


@WINDOWS
def test_windows_bitlocker(tmp_path):
    on = fde.status(tmp_path, runner=fake({"powershell": (0, "1\r\n"),
                                           "manage-bde": (0, MANAGE_BDE)}), system="Windows")
    assert on.state == "on" and on.on and on.method == "BitLocker XTS-AES 256"
    # not elevated: manage-bde fails, the shell property alone still says on
    plain = fde.status(tmp_path, runner=fake({"powershell": (0, "1\n")}), system="Windows")
    assert plain.on and plain.method == "BitLocker"
    off = fde.status(tmp_path, runner=fake({"powershell": (0, "0\n")}), system="Windows")
    assert off.state == "off" and not off.on
    for out in ((0, "2\n"), (0, "banana"), (1, ""), (127, "")):  # suspended, odd, failed, missing
        s = fde.status(tmp_path, runner=fake({"powershell": out}), system="Windows")
        assert s.state == "unknown" and not s.on


@WINDOWS
def test_windows_asks_about_the_drive_of_the_path(tmp_path):
    run = fake({"powershell": (0, "1\n")})
    fde.status(tmp_path, runner=run, system="Windows")
    drive = str(tmp_path.absolute())[:2]
    assert f"NameSpace('{drive}\\')" in run.calls[0][-1]


def test_macos_filevault(tmp_path):
    def plist(**kw):
        return fake({"diskutil": (0, plistlib.dumps(kw).decode())})

    assert fde.status(tmp_path, runner=plist(FileVault=True), system="Darwin").method == "FileVault"
    assert fde.status(tmp_path, runner=plist(FileVault=False), system="Darwin").state == "off"
    assert fde.status(tmp_path, runner=plist(Encryption=True), system="Darwin").on
    assert fde.status(tmp_path, runner=plist(Other=1), system="Darwin").state == "unknown"
    assert fde.status(tmp_path, runner=fake({"diskutil": (0, "not a plist")}),
                      system="Darwin").state == "unknown"
    assert fde.status(tmp_path, runner=fake({}), system="Darwin").state == "unknown"


def test_linux_luks_and_zfs(tmp_path):
    crypt = fake({"findmnt": (0, "/dev/mapper/cryptroot ext4\n"),
                  "lsblk": (0, "crypt\npart\ndisk\n")})
    s = fde.status(tmp_path, runner=crypt, system="Linux")
    assert s.on and s.method == "LUKS/dm-crypt"
    plain = fake({"findmnt": (0, "/dev/sda2 ext4\n"), "lsblk": (0, "part\ndisk\n")})
    assert fde.status(tmp_path, runner=plain, system="Linux").state == "off"
    btrfs = fake({"findmnt": (0, "/dev/mapper/x[/@home] btrfs\n"), "lsblk": (0, "crypt\ndisk\n")})
    assert fde.status(tmp_path, runner=btrfs, system="Linux").on
    zon = fake({"findmnt": (0, "tank/data zfs\n"), "zfs": (0, "aes-256-gcm\n")})
    assert fde.status(tmp_path, runner=zon, system="Linux").method == "ZFS aes-256-gcm"
    zoff = fake({"findmnt": (0, "tank/data zfs\n"), "zfs": (0, "off\n")})
    assert fde.status(tmp_path, runner=zoff, system="Linux").state == "off"
    for table in ({}, {"findmnt": (0, "tmpfs tmpfs\n")}, {"findmnt": (0, "/dev/sda1 ext4\n")}):
        assert fde.status(tmp_path, runner=fake(table), system="Linux").state == "unknown"


def test_an_unmade_folder_asks_about_its_nearest_parent(tmp_path):
    run = fake({"findmnt": (0, "/dev/mapper/c ext4\n"), "lsblk": (0, "crypt\n")})
    assert fde.status(tmp_path / "no" / "such", runner=run, system="Linux").on
    assert run.calls[0][-1] == str(tmp_path.absolute())


def test_unknown_system_is_unknown(tmp_path):
    assert fde.status(tmp_path, system="Plan9").state == "unknown"


def test_runner_survives_a_missing_command():
    assert fde.run(["keepfold-no-such-command-x"]) == (127, "")


@WINDOWS
def test_doctor_rows(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    vault = tmp_path / "v"
    vault.mkdir()
    on, off = fake({"powershell": (0, "1\n")}), fake({"powershell": (0, "0\n")})
    rows = doctor.check_business(vault, runner=on, system="Windows")  # a personal vault: one row
    assert [(r[0], r[1]) for r in rows] == [("PASS", "Disk encryption (vault)")]
    rows = doctor.check_business(vault, runner=off, system="Windows")
    assert [r[0] for r in rows] == ["WARN"] and "BitLocker" in rows[0][3]
    # a probe that cannot tell adds no row to a personal vault's doctor (no noise)
    unknown = fake({"powershell": (1, "")})
    assert doctor.check_business(vault, runner=unknown, system="Windows") == []


def test_a_business_vault_with_no_business_package(tmp_path, monkeypatch):
    vault = tmp_path / "v"
    (vault / ".keepfold").mkdir(parents=True)
    (vault / ".keepfold" / "business.json").write_text('{"team": "t-x", "kind": "space"}')
    assert doctor.is_business(vault)
    monkeypatch.setattr("importlib.metadata.entry_points", lambda **kw: [])
    rows = doctor.check_business(vault, runner=fake({"powershell": (0, "0\n")}), system="Windows")
    assert rows[0][0] == "FAIL"  # strict: a business vault on an unencrypted disk
    name, status, detail, fix = rows[-1][1], rows[-1][0], rows[-1][2], rows[-1][3]
    assert (status, name) == ("FAIL", "Business package")
    assert "no business package" in detail and "release" in fix and "install" in fix.lower()

    class Good:
        def load(self):
            return object

    monkeypatch.setattr("importlib.metadata.entry_points", lambda **kw: [Good()])
    assert doctor.check_business(vault, runner=fake({}), system="Windows")[-1][0] == "PASS"

    class Broken:
        def load(self):
            raise ImportError("x")

    monkeypatch.setattr("importlib.metadata.entry_points", lambda **kw: [Broken()])
    assert doctor.check_business(vault, runner=fake({}), system="Windows")[-1][0] == "FAIL"


def test_a_plain_vault_gets_no_package_row(tmp_path):
    vault = tmp_path / "v"
    vault.mkdir()
    rows = doctor.check_business(vault, runner=fake({}), system="Windows")
    assert all(r[1] != "Business package" for r in rows)
