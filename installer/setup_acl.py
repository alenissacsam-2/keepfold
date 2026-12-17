"""The permissions of a new install folder: owner-only through icacls, and the plain reason
when they are left as they are (a network drive, another drive, no NTFS). Twin of
src/keepfold/doctor/acl.py's lock_down: a fix to the skip rules belongs in both.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from setup_locations import local_appdata
from setup_names import NO_WINDOW


def _no_lock_reason(d: Path) -> str | None:
    """Why the permissions of `d` are left as they are (a network drive, another drive than
    LOCALAPPDATA's, no NTFS permissions), or None when they can be locked down."""
    import ctypes

    drive = os.path.splitdrive(str(d))[0]
    if drive.startswith("\\\\"):
        return "it is on a network drive"
    if drive.casefold() != os.path.splitdrive(os.path.realpath(local_appdata()))[0].casefold():
        return "it is on another drive than your user folder"
    fs = ctypes.create_unicode_buffer(64)
    has_volume = ctypes.windll.kernel32.GetVolumeInformationW(
        drive + "\\", None, 0, None, None, None, fs, 64
    )
    if not has_volume or fs.value != "NTFS":
        return "its drive has no NTFS permissions"
    return None


def _account_sid(sysdir: Path) -> str | None:
    """This account's SID from whoami, or None when it names no user or domain account."""
    me = None
    try:
        out = subprocess.run(
            [str(sysdir / "whoami.exe"), "/user", "/fo", "csv", "/nh"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
            stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        ).stdout
        me = out.strip().rpartition(",")[2].strip('"')
    except OSError, subprocess.SubprocessError:
        pass
    if not me or not me.startswith(("S-1-5-21-", "S-1-12-1-")):
        return None
    return me


# twin: src/keepfold/doctor/acl.py lock_down; its skip rules belong in both
def lock_down(d: Path) -> str:
    """Owner-only permissions for a new install folder `d`: only this account, SYSTEM and
    Administrators can change it, so no other account on the PC swaps a program Keepfold runs.
    Left as it is (and the line says why) on a network drive, a drive other than
    LOCALAPPDATA's (a reinstalled Windows makes a new account), a drive without NTFS
    permissions, or when whoami names no account. Returns a line for the log."""
    sysdir = Path(os.environ.get("SystemRoot") or r"C:\Windows", "System32")
    d = Path(os.path.realpath(d))
    why = _no_lock_reason(d)
    me = None if why else _account_sid(sysdir)
    if not why and me is None:
        why = "whoami named no account"
    if why:
        return f"warning: the permissions of {d} were left as they are: {why}"
    # this account's entry first, inheritance off second: never a moment without access
    for args in (
        ["/grant:r", *(f"*{s}:(OI)(CI)F" for s in (me, "S-1-5-18", "S-1-5-32-544"))],
        ["/inheritance:r"],
    ):
        try:
            r = subprocess.run(
                [str(sysdir / "icacls.exe"), str(d), *args, "/Q"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=120,
                stdin=subprocess.DEVNULL,
                creationflags=NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError) as e:
            return f"warning: could not change the permissions of {d}: {e}"
        if r.returncode:
            return (
                f"warning: could not change the permissions of {d}: {(r.stdout + r.stderr).strip()}"
            )
    return f"only you, SYSTEM and Administrators can change {d}"
