"""Is the vault on a place where SQLite's WAL cannot be trusted (a network or synced folder)?"""

from __future__ import annotations

import logging
import os
import re
import sys
from pathlib import Path
from typing import Literal

log = logging.getLogger(__name__)

# ---- where the file may live -------------------------------------------------------------

_LOCAL_FUSE = frozenset(
    {"fuseblk", "fuse.portal", "fuse.gvfsd-fuse", "fuse.snapfuse", "fuse.lxcfs", "fusectl"}
)  # fuse mounts of local things
_REMOTE_FS = frozenset(
    {
        "nfs",
        "nfs4",
        "cifs",
        "smb",
        "smb2",
        "smb3",
        "smbfs",
        "afpfs",
        "afs",
        "9p",
        "ncpfs",
        "davfs",
        "webdav",
        "sshfs",
    }
)


def _mount_entry(line: str, fmt: Literal["proc", "mount"]) -> tuple[str, str]:
    """(mount point, file-system type) of one line of mount text; ("", "") for a line with none."""
    if fmt == "proc":
        f = line.split()
        return (f[1].replace("\\040", " "), f[2]) if len(f) > 2 else ("", "")
    m = re.match(
        r".* on (.+) \(([^,)]+)", line
    )  # macOS: "//host/share on /Volumes/share (smbfs, ..."
    return (m[1], m[2]) if m else ("", "")


def remote_fs(mounts: str, path: str, fmt: Literal["proc", "mount"] = "proc") -> str | None:
    """The file-system type of the longest mount point holding `path` when it is a network or
    synced one, else None. `mounts`: /proc/mounts text ("proc") or `mount` output ("mount")."""
    best, kind = "", ""
    for line in mounts.splitlines():
        point, fs = _mount_entry(line, fmt)
        if (
            point
            and (path == point or path.startswith(point.rstrip("/") + "/"))
            and len(point) >= len(best)
        ):
            best, kind = point, fs
    remote = kind in _REMOTE_FS or (kind.startswith("fuse") and kind not in _LOCAL_FUSE)
    return kind if remote else None


def network_reason(root: Path) -> str | None:
    """Why `root` is a place WAL cannot be trusted (shared memory over a network file system, or
    a synced folder), or None. shortcut: macOS reads `mount` output once and Windows trusts
    GetDriveTypeW and the OneDrive markers; a cloud folder with another name is not seen, so
    `KEEPFOLD_INDEX=memory` stays the override. Upgrade with statfs through ctypes when it bites."""
    p = os.path.realpath(root)
    try:
        if sys.platform == "win32":
            import ctypes

            if p.startswith("\\\\") and not p.startswith("\\\\?\\"):
                return "a network share"
            drive = os.path.splitdrive(p)[0]
            if drive and ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 4:  # DRIVE_REMOTE
                return "a network drive"
            if any(x.lower().startswith("onedrive") for x in Path(p).parts) or (
                getattr(os.stat(p), "st_file_attributes", 0) & 0x00400000
            ):  # RECALL_ON_DATA
                return "a OneDrive folder"
        elif sys.platform == "darwin":
            import subprocess

            from keepfold._proc import NO_WINDOW

            out = subprocess.run(
                ["mount"],
                capture_output=True,
                text=True,
                timeout=3,
                creationflags=NO_WINDOW,
                stdin=subprocess.DEVNULL,
            ).stdout
            if fs := remote_fs(out, p, "mount"):
                return f"a {fs} volume"
        elif fs := remote_fs(Path("/proc/mounts").read_text("utf-8", "replace"), p):
            return f"a {fs} mount"
    except Exception as e:  # noqa: BLE001  (a failed probe must not stop search)
        log.info("index store: network check failed (%s)", type(e).__name__)
    return None


__all__ = (
    "_LOCAL_FUSE",
    "_REMOTE_FS",
    "remote_fs",
    "network_reason",
)
