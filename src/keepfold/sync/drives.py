"""Find the drives and folders a sync can travel by: a USB drive that carries a Keepfold relay
(`<drive>/Keepfold Sync/keepfold-relay.json`), and what kind of shared folder a path is (Syncthing,
OneDrive, Dropbox, Google Drive, iCloud) so the guide can give the right two lines of advice.

Nothing here polls or calls out. A drive is looked at only through its marker path (one `lstat`
and one small read), so a floppy-style drive or a dead mount cannot make a list of every file hang.
The marker is untrusted: a size cap, a strict schema, and anything else is ignored. The set of
places to look is a parameter, so tests never touch a real drive."""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import stat
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

from . import relay

FOLDER = "Keepfold Sync"
MARKER = "keepfold-relay.json"
MARKER_MAX = 1024  # `{"v":1,"family":"<16 hex>"}` is about 40 bytes
FAT_FILE_MAX = (4 << 30) - 1  # the largest single file FAT32 can hold
SYNCTHING_CONFIG_MAX = 2 << 20
_DRIVE_REMOVABLE, _DRIVE_FIXED = 2, 3  # GetDriveTypeW; network, CD and RAM drives are skipped


@dataclass(frozen=True)
class Drive:
    """A drive with a Keepfold marker. `foreign` is True when it belongs to another vault's
    family: reported to the user, never used."""

    root: Path
    folder: Path  # `<root>/Keepfold Sync`, what `mirror.FolderSource` takes
    family: str
    foreign: bool


# -- finding drives ----------------------------------------------------------------------------


def candidate_roots(env: Mapping[str, str] | None = None) -> list[Path]:
    """Mounted drives that could hold a relay, the system drive left out."""
    env = os.environ if env is None else env
    if sys.platform == "win32":
        return _windows_roots(env.get("SystemDrive", "C:").upper())
    if sys.platform == "darwin":
        return _children(Path("/Volumes"))
    user = env.get("USER") or env.get("LOGNAME") or ""
    roots = [Path("/mnt")]
    if user and re.fullmatch(r"[\w.-]+", user):
        roots += [Path("/media") / user, Path("/run/media") / user]
    return [d for r in roots for d in _children(r)]


def _children(parent: Path) -> list[Path]:
    try:
        return sorted(p for p in parent.iterdir() if p.is_dir())
    except OSError:
        return []


def _windows_roots(system: str) -> list[Path]:
    if sys.platform != "win32":
        return []
    try:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        out = []
        for i in range(26):
            root = f"{chr(65 + i)}:\\"
            if not mask >> i & 1 or root[:2] == system[:2]:
                continue
            # External SSDs report as fixed, so both kinds count.
            if ctypes.windll.kernel32.GetDriveTypeW(root) in (_DRIVE_REMOVABLE, _DRIVE_FIXED):
                out.append(Path(root))
        return out
    except OSError, AttributeError:
        return []


def read_marker(root: Path) -> str | None:
    """The family kid in `root`'s marker, or None if it is missing, linked, oversized or bad."""
    path = root / FOLDER / MARKER
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode) or (root / FOLDER).is_symlink():
            return None
        data = relay.read_head(path, MARKER_MAX + 1)
        if data is None or len(data) > MARKER_MAX:
            return None
        doc = json.loads(data)
    except OSError, ValueError, RecursionError:
        return None
    if not isinstance(doc, dict) or doc.keys() != {"v", "family"}:
        return None
    v, family = doc["v"], doc["family"]
    if (
        type(v) is not int
        or v != 1
        or not isinstance(family, str)
        or not relay.KID.fullmatch(family)
    ):
        return None
    return family


def find_relay_drives(family_kid: str, roots: Iterable[Path] | None = None) -> list[Drive]:
    """Every drive with a marker, ours first. Check `foreign` before using one."""
    found = []
    for root in candidate_roots() if roots is None else roots:
        try:
            family = read_marker(Path(root))
        except Exception:  # noqa: BLE001 - a bad drive never stops the round
            continue
        if family is not None:
            found.append(Drive(Path(root), Path(root) / FOLDER, family, family != family_kid))
    return sorted(found, key=lambda d: d.foreign)


def setup_drive(path: Path, family_kid: str) -> Path:
    """Make `<path>/Keepfold Sync/` with the marker; returns that folder. Refuses a drive that
    already belongs to another family."""
    if not relay.KID.fullmatch(family_kid):
        raise ValueError("not a family id")
    path = Path(path)
    if not path.is_dir():
        raise ValueError(f"{path} is not a folder or a drive that is plugged in")
    folder = path if path.name == FOLDER else path / FOLDER
    existing = read_marker(folder.parent)
    if existing is not None and existing != family_kid:
        raise ValueError("this drive already carries another vault's Keepfold Sync folder")
    body = json.dumps({"v": 1, "family": family_kid}).encode()
    relay.write_bytes(folder / MARKER, body)  # temp file + os.replace; not a vault file
    return folder


# -- file system and room ----------------------------------------------------------------------


def fs_kind(path: Path) -> str:
    """Lower-case file system name ("fat32", "exfat", "ntfs", ...), or "" when it cannot be told."""
    path = Path(path)
    try:
        if sys.platform == "win32":
            return _windows_fs(path)
        return _linux_fs(path)
    except OSError, AttributeError, ValueError:
        return ""


def _windows_fs(path: Path) -> str:
    if sys.platform != "win32":
        return ""
    root = os.path.splitdrive(os.path.abspath(path))[0] + "\\"
    name = ctypes.create_unicode_buffer(64)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(
        root, None, 0, None, None, None, name, len(name)
    )
    return name.value.lower() if ok else ""


def _linux_fs(path: Path) -> str:
    # shortcut: /proc/mounts exists on Linux only; macOS and others report "" (no refusal).
    real = os.path.realpath(path)
    best, kind = "", ""
    with open("/proc/mounts", encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.split()
            if len(parts) < 3:
                continue
            mount = parts[1].replace("\\040", " ")
            if (real == mount or real.startswith(mount.rstrip("/") + "/")) and len(mount) >= len(
                best
            ):
                best, kind = mount, parts[2]
    return {"vfat": "fat32", "msdos": "fat32"}.get(kind, kind.lower())


def check_room(path: Path, need_bytes: int, largest_file: int | None = None) -> str | None:
    """None when `need_bytes` fits at `path`, else a plain refusal. `largest_file` (default
    `need_bytes`) is the biggest single file to write, the snapshot."""
    biggest = need_bytes if largest_file is None else largest_file
    if biggest > FAT_FILE_MAX and fs_kind(path) in ("fat32", "fat", "vfat", "msdos"):
        return (
            "This drive is formatted FAT32, which cannot hold a file over 4 GiB, and the snapshot "
            "is bigger. Use a drive formatted exFAT or NTFS."
        )
    try:
        free = shutil.disk_usage(path).free
    except OSError:
        return "Cannot read how much room the drive has."
    if free < need_bytes:
        have, want = free // (1 << 20), -(-need_bytes // (1 << 20))
        return f"The drive has {have} MiB free and {want} MiB are needed."
    return None


# -- what kind of folder is this ---------------------------------------------------------------


@dataclass(frozen=True)
class FolderKind:
    kind: str  # syncthing | onedrive | dropbox | googledrive | icloud | plain
    advice: tuple[str, ...] = ()
    shared_with_others: bool | None = None  # Syncthing only; None = config not readable
    receive_only: bool | None = None  # Syncthing only


_CLOUD_ADVICE = (
    'Keep "always keep on this device" on for the Keepfold Sync folder: placeholders slow rounds.',
    "The cloud company can see the encrypted files' names, sizes and times, not their contents.",
)
_SYNCTHING_ADVICE = (
    "Share the Keepfold Sync folder only with your own devices.",
    "Leave versioning off (it keeps old ciphertext). Conflict copies are ignored by Keepfold.",
)


def folder_kind(
    path: Path, home: Path | None = None, env: Mapping[str, str] | None = None
) -> FolderKind:
    """Say which sync tool, if any, shares `path`. Local file reads only; no tool is contacted."""
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    path = Path(path)
    try:
        real = Path(os.path.realpath(path))
    except OSError, ValueError:
        real = path
    if any((p / ".stfolder").is_dir() for p in [real, *real.parents][:12]):
        return _syncthing(real, home, env)
    for kind in ("onedrive", "dropbox", "googledrive", "icloud"):
        if _is_cloud(kind, real, home, env):
            return FolderKind(kind, _CLOUD_ADVICE)
    return FolderKind("plain")


def _under(path: Path, root: str | Path) -> bool:
    try:
        return path.is_relative_to(Path(os.path.realpath(root)))
    except OSError, ValueError:
        return False


def _is_cloud(kind: str, path: Path, home: Path, env: Mapping[str, str]) -> bool:
    parts = [p.lower() for p in path.parts]
    if kind == "onedrive":
        roots = [
            env[k] for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial") if env.get(k)
        ]
        return any(p.startswith("onedrive") for p in parts) or any(_under(path, r) for r in roots)
    if kind == "dropbox":
        return "dropbox" in parts or any(_under(path, r) for r in _dropbox_roots(home, env))
    if kind == "googledrive":
        return "my drive" in parts or "google drive" in parts or "googledrive" in parts
    return "iclouddrive" in parts or "icloud drive" in parts or "com~apple~clouddocs" in parts


def _dropbox_roots(home: Path, env: Mapping[str, str]) -> list[str]:
    bases = [env.get("APPDATA"), env.get("LOCALAPPDATA")]
    files = [Path(b) / "Dropbox" / "info.json" for b in bases if b]
    files.append(home / ".dropbox" / "info.json")
    out = []
    for f in files:
        try:
            doc = json.loads(relay.read_head(f, 64 * 1024) or "{}") if f.is_file() else {}
        except OSError, ValueError:
            continue
        accounts = doc.values() if isinstance(doc, dict) else ()
        paths = [a.get("path") for a in accounts if isinstance(a, dict)]
        out += [p for p in paths if isinstance(p, str) and p]
    return out


def _syncthing_configs(home: Path, env: Mapping[str, str]) -> list[Path]:
    local = env.get("LOCALAPPDATA")
    found = [Path(local) / "Syncthing" / "config.xml"] if local else []
    return found + [
        home / ".local" / "state" / "syncthing" / "config.xml",
        home / ".config" / "syncthing" / "config.xml",
        home / "Library" / "Application Support" / "Syncthing" / "config.xml",
    ]


def _read_config(cfg: Path) -> ElementTree.Element | None:
    """Parse a Syncthing config, or None. No DOCTYPE or ENTITY is accepted."""
    try:
        data = relay.read_head(cfg, SYNCTHING_CONFIG_MAX + 1) if cfg.is_file() else None
        if data is None or len(data) > SYNCTHING_CONFIG_MAX or b"<!" in data.replace(b"<!--", b""):
            return None
        return ElementTree.fromstring(data)
    except OSError, ElementTree.ParseError:
        return None


def _config_folder(root: ElementTree.Element, path: Path, home: Path) -> tuple[bool, bool] | None:
    """(shared with another device, receive only) for the folder holding `path`."""
    for folder in root.iter("folder"):
        fpath = folder.get("path")
        if fpath and _under(path, os.path.expanduser(fpath.replace("~", str(home), 1))):
            ids = {d.get("id") for d in folder.findall("device")}
            return len(ids) >= 2, folder.get("type") in ("receiveonly", "receiveencrypted")
    return None


def _syncthing(path: Path, home: Path, env: Mapping[str, str]) -> FolderKind:
    found = None
    for cfg in _syncthing_configs(home, env):
        root = _read_config(cfg)
        found = _config_folder(root, path, home) if root is not None else None
        if found:
            break
    shared, receive_only = found if found else (None, None)
    advice = list(_SYNCTHING_ADVICE)
    if shared is False:
        advice.append("This folder is not shared with another device in Syncthing yet.")
    if receive_only:
        advice.append(
            'This folder is "Receive Only" in Syncthing: this device cannot send changes.'
        )
    return FolderKind("syncthing", tuple(advice), shared, receive_only)
