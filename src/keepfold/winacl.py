"""The Windows permission reading blocks that `ownerfile` (the secret-file helper) and
`doctor.acl` share: this account's SID, a file's SDDL and the tests on it. Stdlib and ctypes
only, so a process that writes an owner-only file does not import the doctor package (about
0.6 s). `doctor.acl` re-exports every name here."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

__all__ = (
    "_SYSTEM",
    "_ADMINS",
    "_ACE",
    "_system32",
    "_my_sid",
    "_sddl",
    "_as_me",
    "_others",
    "_owner_only",
)

_SYSTEM, _ADMINS = "S-1-5-18", "S-1-5-32-544"
_ACE = re.compile(r"\((\w*);[^;]*;[^;]*;[^;]*;[^;]*;([^;)]+)")  # SDDL: (type;flags;...;sid)


def _system32(exe: str) -> str:
    """A Windows tool by its full path, never one a folder on PATH shadows."""
    return str(Path(os.environ.get("SystemRoot") or r"C:\Windows", "System32", exe))


_SID = re.compile(r"S-1-(?:5-21|12-1)(?:-\d+)+")  # a local, Microsoft or Entra account


def _token_sid() -> str | None:
    """The SID of the account this process runs as, from its access token (no child process)."""
    import ctypes
    from ctypes import wintypes

    adv, k32 = ctypes.WinDLL("advapi32"), ctypes.WinDLL("kernel32")
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.LocalFree.argtypes = [ctypes.c_void_p]
    adv.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    adv.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    token = wintypes.HANDLE()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x8, ctypes.byref(token)):  # TOKEN_QUERY
        return None
    try:
        size = wintypes.DWORD()
        adv.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser: the size
        buf = ctypes.create_string_buffer(size.value)
        if not adv.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            return None
        sid_ptr, text = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.c_void_p()
        if not adv.ConvertSidToStringSidW(sid_ptr, ctypes.byref(text)):
            return None
        try:
            return ctypes.wstring_at(text.value)
        finally:
            k32.LocalFree(text)
    finally:
        k32.CloseHandle(token)


def _my_sid() -> str | None:
    """This Windows account's SID (a local, Microsoft or Entra account), or None: from the
    process token, else from `whoami` (a child process)."""
    try:
        if (sid := _token_sid()) and _SID.fullmatch(sid):
            return sid
    except OSError, AttributeError, ValueError:
        pass
    from keepfold._proc import NO_WINDOW

    try:
        r = subprocess.run(
            [_system32("whoami.exe"), "/user", "/fo", "csv", "/nh"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
            stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )
    except OSError, subprocess.SubprocessError:
        return None
    m = re.search(r'"(S-1-(?:5-21|12-1)(?:-\d+)+)"\s*$', r.stdout)
    return m.group(1) if m else None


def _sddl(path: Path) -> str:
    """`path`'s owner and DACL in SDDL ("O:<sid>D:<flags>(ace)..."), else ""."""
    import ctypes
    from ctypes import wintypes

    adv, k32 = ctypes.WinDLL("advapi32"), ctypes.WinDLL("kernel32")
    get, conv = adv.GetNamedSecurityInfoW, adv.ConvertSecurityDescriptorToStringSecurityDescriptorW
    get.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        *[ctypes.c_void_p] * 4,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    get.restype = wintypes.DWORD
    conv.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
    ]
    k32.LocalFree.argtypes = [ctypes.c_void_p]
    sd, text = ctypes.c_void_p(), ctypes.c_void_p()
    # SE_FILE_OBJECT 1; OWNER_ (1) | DACL_SECURITY_INFORMATION (4); SDDL_REVISION_1 1
    if get(str(path), 1, 5, None, None, None, None, ctypes.byref(sd)):
        return ""
    try:
        if not conv(sd, 1, 5, ctypes.byref(text), None):
            return ""
        return ctypes.wstring_at(text.value)
    finally:
        k32.LocalFree(sd)
        if text.value:
            k32.LocalFree(text)


def _as_me(me: str | None) -> set[str]:
    """The names this account takes in SDDL: its SID, and "LA" when it is the built-in
    Administrator (RID 500), which Windows writes by that alias (GitHub's Windows runners)."""
    return {me, "LA"} if me and me.endswith("-500") else {me} if me else set()


def _others(sddl: str, me: str | None) -> list[str]:
    """The accounts besides `me`, SYSTEM, Administrators and OWNER RIGHTS that the DACL allows."""
    aces = sddl.partition("D:")[2].partition("(")[2]
    allowed = {sid for kind, sid in _ACE.findall("(" + aces) if kind.endswith("A")}
    return sorted(allowed - _as_me(me) - {"SY", _SYSTEM, "BA", _ADMINS, "OW", "S-1-3-4"})


def _owner_only(sddl: str, me: str | None) -> bool:
    """The DACL keeps no inherited entry (P) and allows only `me`, SYSTEM, Administrators and
    OWNER RIGHTS (the owner, as Python's `os.mkdir(mode=0o700)` grants it)."""
    flags, _, aces = sddl.partition("D:")[2].partition("(")
    allowed = {sid for kind, sid in _ACE.findall("(" + aces) if kind.endswith("A")}
    return "P" in flags and bool(allowed & _as_me(me)) and not _others(sddl, me)
