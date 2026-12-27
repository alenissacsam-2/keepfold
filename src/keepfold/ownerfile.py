"""Owner-only permissions for one secret file under `~/.keepfold` (the brain's key files, app.json).
POSIX: mode 0o600. Windows: a protected DACL of only you, SYSTEM and Administrators (the three
`doctor.acl.lock_down` grants), set in one `SetNamedSecurityInfoW` call, so there is never a moment
without your access and no `icacls` process. A file in a profile folder otherwise keeps the
folder's inherited ACL, which on a shared PC can name other accounts. Never raises: a file that
stays as it is still works, so a failure is one log line and `doctor` (`acl.check_secret_files`)
reports it."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

__all__ = ("secure", "secret_files")

log = logging.getLogger(__name__)
_DACL, _PROTECTED = 0x4, 0x80000000  # DACL_ and PROTECTED_DACL_SECURITY_INFORMATION
_sid: list[str] = []  # this account's SID, asked of whoami once a process (a child process a call)


def _me() -> str | None:
    from keepfold.doctor import acl

    if not _sid and (sid := acl._my_sid()):
        _sid.append(sid)
    return _sid[0] if _sid else None


def _set_dacl(path: Path, me: str) -> None:
    """Replace `path`'s DACL by exactly you, SYSTEM and Administrators, inheritance off."""
    import ctypes
    from ctypes import wintypes

    from keepfold.doctor import acl

    adv, k32 = ctypes.WinDLL("advapi32"), ctypes.WinDLL("kernel32")
    conv, get_dacl, put = (
        adv.ConvertStringSecurityDescriptorToSecurityDescriptorW,
        adv.GetSecurityDescriptorDacl,
        adv.SetNamedSecurityInfoW,
    )
    conv.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
    ]
    get_dacl.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.BOOL),
    ]
    put.argtypes = [wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, *[ctypes.c_void_p] * 4]
    put.restype = wintypes.DWORD
    k32.LocalFree.argtypes = [ctypes.c_void_p]
    sddl = "D:P" + "".join(f"(A;;FA;;;{s})" for s in (me, acl._SYSTEM, acl._ADMINS))
    sd, dacl = ctypes.c_void_p(), ctypes.c_void_p()
    present, defaulted = wintypes.BOOL(), wintypes.BOOL()
    if not conv(sddl, 1, ctypes.byref(sd), None):  # SDDL_REVISION_1
        raise ctypes.WinError()
    try:
        if not get_dacl(sd, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)):
            raise ctypes.WinError()
        # SE_FILE_OBJECT 1; the DACL points into `sd`, which stays allocated until the call ends
        if err := put(str(path), 1, _DACL | _PROTECTED, None, None, dacl, None):
            raise ctypes.WinError(err)
    finally:
        k32.LocalFree(sd)


def secure(path: Path) -> bool:
    """Make `path` (a file just written) owner-only; True when it is (already, or now). A file
    that is already owner-only is not touched. False after one warning in the log."""
    path = Path(path)
    try:
        if sys.platform != "win32":
            os.chmod(path, 0o600)
            return True
        from keepfold.doctor import acl

        if not (me := _me()):
            raise OSError("this Windows account's SID could not be read")
        if not acl._owner_only(acl._sddl(path), me):
            _set_dacl(path, me)
        return True
    except Exception as e:  # noqa: BLE001  (a start-up convenience: the file works without it)
        log.warning("could not make %s owner-only (%s: %s)", path, type(e).__name__, e)
        return False


def secret_files() -> list[Path]:
    """The secret files `secure` covers that exist now: app.json (the wake token) and every
    brain key (`brains/<key>.key`, the HMAC key). Not secret, so not covered: the brain's
    discovery .json (port, pid, vault path), its .lock (empty), the local-state pointer
    `state-ptr/<hash>.json`
    (the vault's path and mover pid) and `<hash>.move.lock` (empty)."""
    home = Path.home() / ".keepfold"
    return [p for p in (home / "app.json", *sorted((home / "brains").glob("*.key"))) if p.is_file()]
