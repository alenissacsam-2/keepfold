"""Is the disk under a folder encrypted (full-disk encryption: BitLocker, FileVault, LUKS/dm-crypt,
ZFS native)? `status(path)` asks the OS with a read-only command and parses its output; `doctor`
shows it for the vault and the backup folder, and the Business edition's server refuses to start
without it. No admin rights are needed for the answer; the method name comes when the OS tells it.

`unknown` (a missing tool, a refused command, output nobody expected) counts as off: fail closed.
The command runner is injectable (`runner(args) -> (returncode, stdout)`) so tests fake each OS."""

from __future__ import annotations

import os
import platform
import plistlib
import re
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from keepfold._proc import NO_WINDOW
from keepfold.i18n import t

Runner = Callable[[list[str]], tuple[int, str]]


class Status(NamedTuple):
    state: str  # "on" | "off" | "unknown"
    method: str  # e.g. "BitLocker XTS-AES 256", "FileVault", "LUKS/dm-crypt"; "" when not on
    detail: str  # the volume asked about, in plain words

    @property
    def on(self) -> bool:
        return self.state == "on"  # unknown counts as off


def run(args: list[str], timeout: float = 20) -> tuple[int, str]:
    """(exit code, stdout); (127, "") when the command is missing, hangs or cannot start."""
    try:
        p = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=NO_WINDOW,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except OSError, subprocess.SubprocessError:
        return 127, ""
    return p.returncode, p.stdout or ""


def _existing(path: Path) -> Path:
    """`path`, or its nearest folder that exists (a backup folder not yet made)."""
    p = Path(path).expanduser().absolute()
    while not p.exists() and p.parent != p:
        p = p.parent
    return p


def status(path: Path, *, runner: Runner = run, system: str | None = None) -> Status:
    """The encryption state of the volume holding `path`, for the OS named by `system` (default:
    this one)."""
    sysname = system or platform.system()
    probe = {"Windows": _windows, "Darwin": _macos, "Linux": _linux}.get(sysname)
    if probe is None:
        return Status("unknown", "", f"no probe for {sysname}")
    try:
        return probe(_existing(path), runner)
    except OSError, ValueError, KeyError, plistlib.InvalidFileException:
        return Status("unknown", "", "the OS gave an answer that could not be read")


# ---- Windows: the Shell BitLocker property needs no admin rights; manage-bde names the method ----

_PS_PROP = (
    "(New-Object -ComObject Shell.Application).NameSpace('{drive}').Self"
    ".ExtendedProperty('System.Volume.BitLockerProtection')"
)
_METHOD = re.compile(r"Encryption Method:\s*(.+)")


def _windows(path: Path, runner: Runner) -> Status:
    drive = os.path.splitdrive(str(path))[0]
    if len(drive) != 2 or drive[1] != ":":  # a network share has no BitLocker of its own
        return Status("unknown", "", f"{path} is not on a local drive")
    rc, out = runner(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _PS_PROP.format(drive=drive + "\\"),
        ]
    )
    value = out.strip()
    if rc != 0 or value not in {"0", "1", "2", "3", "4", "5", "6"}:
        return Status("unknown", "", f"drive {drive}: BitLocker state could not be read")
    if value == "0":
        return Status("off", "", f"drive {drive} is not encrypted by BitLocker")
    if value != "1":  # suspended or in progress: not protected now
        return Status("unknown", "", f"drive {drive}: BitLocker is not fully on (state {value})")
    method = "BitLocker"
    rc, out = runner(["manage-bde", "-status", drive])  # only works when elevated
    if rc == 0 and (m := _METHOD.search(out)) and m[1].strip().lower() != "none":
        method = f"BitLocker {m[1].strip()}"
    return Status("on", method, f"drive {drive} is protected by BitLocker")


# ---- macOS: diskutil's plist for the volume's mount point ----------------------------------------


def _mount_point(path: Path) -> Path:
    p = path.resolve()
    while not os.path.ismount(p) and p.parent != p:
        p = p.parent
    return p


def _macos(path: Path, runner: Runner) -> Status:
    mount = _mount_point(path)
    rc, out = runner(["diskutil", "info", "-plist", str(mount)])
    if rc != 0:
        return Status("unknown", "", f"{mount}: diskutil could not describe the volume")
    info = plistlib.loads(out.encode("utf-8"))
    if info.get("FileVault") is True or info.get("Encryption") is True:
        return Status("on", "FileVault", f"{mount} is protected by FileVault")
    if info.get("FileVault") is False or info.get("Encryption") is False:
        return Status("off", "", f"{mount} is not encrypted by FileVault")
    return Status("unknown", "", f"{mount}: diskutil did not say")


# ---- Linux: findmnt for the source, lsblk for a crypt layer, zfs for native encryption -----------


def _linux(path: Path, runner: Runner) -> Status:
    rc, out = runner(["findmnt", "-no", "SOURCE,FSTYPE", "--target", str(path)])
    parts = out.split()
    if rc != 0 or not parts:
        return Status("unknown", "", f"{path}: findmnt could not name the volume")
    source = re.sub(r"\[.*\]$", "", parts[0])  # btrfs: /dev/mapper/x[/@home]
    if len(parts) > 1 and parts[1] == "zfs":
        rc, out = runner(["zfs", "get", "-H", "-o", "value", "encryption", source])
        value = out.strip()
        if rc != 0 or not value:
            return Status("unknown", "", f"{source}: zfs did not say")
        if value == "off":
            return Status("off", "", f"{source} is not encrypted by ZFS")
        return Status("on", f"ZFS {value}", f"{source} is encrypted by ZFS")
    if not source.startswith("/dev/"):
        return Status("unknown", "", f"{source} is not a local block device")
    rc, out = runner(["lsblk", "-s", "-no", "TYPE", source])  # the device and every layer under it
    if rc != 0:
        return Status("unknown", "", f"{source}: lsblk could not read the layers")
    if "crypt" in out.split():
        return Status("on", "LUKS/dm-crypt", f"{source} sits on an encrypted (dm-crypt) layer")
    return Status("off", "", f"{source} has no encrypted layer")


_HOW_TO = {
    "Windows": "Turn on BitLocker for that drive (Settings > Privacy & security > Device "
    "encryption, or Control Panel > BitLocker Drive Encryption).",
    "Darwin": "Turn on FileVault (System Settings > Privacy & Security > FileVault).",
    "Linux": "Put the volume on LUKS (cryptsetup), or enable native ZFS encryption.",
    "other": "Encrypt the volume with your operating system's tool.",
}


def how_to(system: str | None = None) -> str:
    """One sentence on turning encryption on, for the OS."""
    key = system or platform.system()
    return t(_HOW_TO[key if key in _HOW_TO else "other"])


def warning(system: str | None = None) -> str:
    """Why an unencrypted disk matters, and how to fix it (Status, Setup and `keepfold setup`)."""
    why = t("If this computer is lost or stolen, anyone can read your notes from its disk.")
    return f"{why} {how_to(system)}"


# ---- one answer per process: the probe is an OS command (BitLocker's PowerShell: ~5.5 s cold) ----

KEEP_S = 600.0  # the disk's state changes rarely; a person who turns it on waits at most this long
_seen: dict[str, tuple[float, Status]] = {}
_seen_lock = threading.Lock()


def cached(path: Path, *, runner: Runner = run, system: str | None = None) -> Status:
    """`status(path)`, asked once per KEEP_S seconds per volume folder, for callers that run more
    than once (the app's Status and Setup pages). `doctor` and the server's start ask fresh."""
    key = f"{system or platform.system()}|{_existing(path)}"
    with _seen_lock:
        hit = _seen.get(key)
    if hit is not None and time.monotonic() - hit[0] < KEEP_S:
        return hit[1]
    answer = status(path, runner=runner, system=system)
    with _seen_lock:
        _seen[key] = (time.monotonic(), answer)
    return answer


def forget() -> None:
    """Drop every kept answer (tests; a Check again button would too)."""
    with _seen_lock:
        _seen.clear()
