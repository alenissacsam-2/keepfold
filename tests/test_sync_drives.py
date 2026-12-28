"""P4 of the sync transports: `keepfold.sync.drives`, finding a USB relay and naming the kind of
shared folder. Drive lists are fed in by the test (temp folders as fake drives); no real drive,
no real ~/.keepfold, no network."""

import json
import os
import shutil

import pytest

from keepfold.sync import drives, mirror
from keepfold.sync.drives import FOLDER, MARKER

FAM = "a" * 16
OTHER = "b" * 16


def marker(root, doc, raw=None):
    (root / FOLDER).mkdir(parents=True, exist_ok=True)
    (root / FOLDER / MARKER).write_bytes(raw if raw is not None else json.dumps(doc).encode())


def test_setup_then_find(tmp_path):
    usb = tmp_path / "usb"
    usb.mkdir()
    folder = drives.setup_drive(usb, FAM)
    assert folder == usb / FOLDER
    assert json.loads((folder / MARKER).read_text()) == {"v": 1, "family": FAM}
    assert not [p for p in folder.iterdir() if p.name != MARKER]  # no temp file left
    (d,) = drives.find_relay_drives(FAM, [usb, tmp_path / "absent"])
    assert (d.root, d.folder, d.foreign) == (usb, folder, False)
    mirror.FolderSource(d.folder)  # what callers do next


def test_setup_accepts_the_sync_folder_and_is_idempotent(tmp_path):
    folder = tmp_path / "usb" / FOLDER
    folder.mkdir(parents=True)
    assert drives.setup_drive(folder, FAM) == folder
    assert drives.setup_drive(tmp_path / "usb", FAM) == folder


def test_setup_refuses_other_family_and_bad_input(tmp_path):
    marker(tmp_path, {"v": 1, "family": OTHER})
    with pytest.raises(ValueError):
        drives.setup_drive(tmp_path, FAM)
    with pytest.raises(ValueError):
        drives.setup_drive(tmp_path, "../x")
    with pytest.raises(ValueError):
        drives.setup_drive(tmp_path / "nope", FAM)


def test_other_family_is_foreign_and_sorted_last(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    marker(a, {"v": 1, "family": OTHER})
    marker(b, {"v": 1, "family": FAM})
    found = drives.find_relay_drives(FAM, [a, b])
    assert [(d.root, d.foreign) for d in found] == [(b, False), (a, True)]


@pytest.mark.parametrize(
    "doc,raw",
    [
        (None, b"not json"),
        (None, b"[]"),
        (None, b"\xff\xfe"),
        (None, b"[" * 5000),
        ({"v": 2, "family": FAM}, None),
        ({"v": True, "family": FAM}, None),
        ({"v": 1.0, "family": FAM}, None),
        ({"v": 1, "family": "../../etc"}, None),
        ({"v": 1, "family": 7}, None),
        ({"v": 1}, None),
        ({"v": 1, "family": FAM, "extra": 1}, None),
        (None, b'{"v":1,"family":"' + FAM.encode() + b'","pad":"' + b"x" * 5000 + b'"}'),
    ],
)
def test_junk_marker_ignored(tmp_path, doc, raw):
    marker(tmp_path, doc, raw)
    assert drives.find_relay_drives(FAM, [tmp_path]) == []


def test_marker_directory_and_missing_are_ignored(tmp_path):
    (tmp_path / FOLDER / MARKER).mkdir(parents=True)
    assert drives.find_relay_drives(FAM, [tmp_path, tmp_path / "gone"]) == []


def test_linked_marker_is_not_followed(tmp_path):
    real = tmp_path / "real"
    marker(real, {"v": 1, "family": FAM})
    link = tmp_path / "usb"
    (link / FOLDER).mkdir(parents=True)
    try:
        os.symlink(real / FOLDER / MARKER, link / FOLDER / MARKER)
    except OSError, NotImplementedError:
        pytest.skip("no symlinks")
    assert drives.find_relay_drives(FAM, [link]) == []


def test_a_failing_drive_does_not_stop_the_list(tmp_path, monkeypatch):
    good, bad = tmp_path / "good", tmp_path / "bad"
    marker(good, {"v": 1, "family": FAM})
    real = drives.read_marker

    def flaky(root):
        if root == bad:
            raise RuntimeError("dead mount")
        return real(root)

    monkeypatch.setattr(drives, "read_marker", flaky)
    assert [d.root for d in drives.find_relay_drives(FAM, [bad, good])] == [good]


def test_default_roots_come_from_candidate_roots(tmp_path, monkeypatch):
    marker(tmp_path, {"v": 1, "family": FAM})
    monkeypatch.setattr(drives, "candidate_roots", lambda: [tmp_path])
    assert len(drives.find_relay_drives(FAM)) == 1


def test_candidate_roots_never_raises():
    assert isinstance(drives.candidate_roots({}), list)


@pytest.mark.parametrize("kind", ["fat32", "vfat"])
def test_fat32_refuses_big_snapshot(tmp_path, monkeypatch, kind):
    monkeypatch.setattr(drives, "fs_kind", lambda p: kind)
    msg = drives.check_room(tmp_path, 5 << 30, 5 << 30)
    assert msg and "exFAT" in msg and "NTFS" in msg
    assert drives.check_room(tmp_path, 1 << 20) is None  # small files are fine on FAT32


def test_exfat_big_snapshot_checks_free_space_only(tmp_path, monkeypatch):
    monkeypatch.setattr(drives, "fs_kind", lambda p: "exfat")
    monkeypatch.setattr(
        drives.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(0, 0, 6 << 30)
    )
    assert drives.check_room(tmp_path, 5 << 30) is None
    assert "MiB" in (drives.check_room(tmp_path, 7 << 30) or "")


def test_check_room_unreadable_drive(tmp_path, monkeypatch):
    def boom(p):
        raise OSError

    monkeypatch.setattr(drives, "fs_kind", lambda p: "")
    monkeypatch.setattr(drives.shutil, "disk_usage", boom)
    assert drives.check_room(tmp_path, 1)


def test_fs_kind_of_missing_path_is_empty_string(tmp_path):
    assert isinstance(drives.fs_kind(tmp_path / "missing"), str)


CONFIG = """<configuration version="37">
  <folder id="kf" label="Keepfold" path="{path}" type="{type}">
    <device id="AAAA-1"></device>{others}
  </folder>
  <device id="AAAA-1" name="this"></device>
</configuration>"""


def syncthing_home(tmp_path, folder, type_="sendreceive", others='<device id="BBBB-2"></device>'):
    home = tmp_path / "home"
    cfg = home / ".local" / "state" / "syncthing"
    cfg.mkdir(parents=True)
    (cfg / "config.xml").write_text(CONFIG.format(path=folder, type=type_, others=others))
    return home


def test_syncthing_marker_without_config(tmp_path):
    shared = tmp_path / "Sync"
    (shared / ".stfolder").mkdir(parents=True)
    k = drives.folder_kind(shared / FOLDER, home=tmp_path / "nohome", env={})
    assert (k.kind, k.shared_with_others, k.receive_only) == ("syncthing", None, None)
    assert any("own devices" in a for a in k.advice)


def test_syncthing_config_shared(tmp_path):
    shared = tmp_path / "Sync"
    (shared / ".stfolder").mkdir(parents=True)
    home = syncthing_home(tmp_path, shared)
    k = drives.folder_kind(shared / FOLDER, home=home, env={})
    assert (k.shared_with_others, k.receive_only) == (True, False)


def test_syncthing_config_alone_and_receive_only(tmp_path):
    shared = tmp_path / "Sync"
    (shared / ".stfolder").mkdir(parents=True)
    home = syncthing_home(tmp_path, shared, "receiveonly", others="")
    k = drives.folder_kind(shared, home=home, env={})
    assert (k.shared_with_others, k.receive_only) == (False, True)
    assert len(k.advice) == 4


def test_syncthing_config_with_entities_is_ignored(tmp_path):
    shared = tmp_path / "Sync"
    (shared / ".stfolder").mkdir(parents=True)
    home = syncthing_home(tmp_path, shared)
    cfg = home / ".local" / "state" / "syncthing" / "config.xml"
    cfg.write_text('<!DOCTYPE x [<!ENTITY a "b">]>' + cfg.read_text())
    assert drives.folder_kind(shared, home=home, env={}).shared_with_others is None


def test_syncthing_config_garbage_is_ignored(tmp_path):
    shared = tmp_path / "Sync"
    (shared / ".stfolder").mkdir(parents=True)
    home = syncthing_home(tmp_path, shared)
    (home / ".local" / "state" / "syncthing" / "config.xml").write_bytes(b"<a><b")
    assert drives.folder_kind(shared, home=home, env={}).kind == "syncthing"


def test_cloud_kinds(tmp_path):
    kinds = {
        "OneDrive - School": "onedrive",
        "Dropbox": "dropbox",
        "My Drive": "googledrive",
        "iCloudDrive": "icloud",
    }
    for name, kind in kinds.items():
        p = tmp_path / name / FOLDER
        p.mkdir(parents=True)
        k = drives.folder_kind(p, home=tmp_path / "h", env={})
        assert k.kind == kind and len(k.advice) == 2, name


def test_onedrive_by_env_and_dropbox_by_info_json(tmp_path):
    od = tmp_path / "cloud1"
    od.mkdir()
    assert drives.folder_kind(od, home=tmp_path, env={"OneDrive": str(od)}).kind == "onedrive"
    box = tmp_path / "stuff"
    box.mkdir()
    info = tmp_path / ".dropbox"
    info.mkdir()
    (info / "info.json").write_text(json.dumps({"personal": {"path": str(box)}}))
    assert drives.folder_kind(box, home=tmp_path, env={}).kind == "dropbox"


def test_plain_folder(tmp_path):
    assert drives.folder_kind(tmp_path, home=tmp_path / "h", env={}).kind == "plain"
