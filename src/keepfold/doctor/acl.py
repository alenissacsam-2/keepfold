"""Who can open the vault folder and `~/.keepfold`: the Windows security-descriptor reading,
the plan for owner-only permissions and `lock_down`, which applies it when `doctor
--fix-permissions` asks and to a vault `keepfold init` has just created."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

from keepfold._proc import NO_WINDOW

__all__ = (
    "ACL_NAME",
    "ACL_FIX",
    "_SYSTEM",
    "_ADMINS",
    "_ACE",
    "_system32",
    "_my_sid",
    "_sddl",
    "_volume",
    "_as_me",
    "_others",
    "_owner_only",
    "_acl_plan",
    "lock_down",
    "check_vault_acl",
    "check_home_acl",
    "check_secret_files",
)


# ---- a vault folder only its owner opens -----------------------------------------------------

ACL_NAME = "Vault folder permissions"
ACL_FIX = "Run `keepfold doctor --fix-permissions`"
_SYSTEM, _ADMINS = "S-1-5-18", "S-1-5-32-544"
_ACE = re.compile(r"\((\w*);[^;]*;[^;]*;[^;]*;[^;]*;([^;)]+)")  # SDDL: (type;flags;...;sid)


def _system32(exe: str) -> str:
    """A Windows tool by its full path, never one a folder on PATH shadows."""
    return str(Path(os.environ.get("SystemRoot") or r"C:\Windows", "System32", exe))


def _my_sid() -> str | None:
    """This Windows account's SID (a local, Microsoft or Entra account), or None."""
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


def _volume(path: Path) -> tuple[str, int, str] | None:
    """(the volume's root, its drive type, its file system) for `path` on Windows, else None."""
    import ctypes

    k32 = ctypes.WinDLL("kernel32")
    root, fs = ctypes.create_unicode_buffer(1024), ctypes.create_unicode_buffer(64)
    if not k32.GetVolumePathNameW(str(path), root, 1024):
        return None
    kind = k32.GetDriveTypeW(root.value)
    if not k32.GetVolumeInformationW(root.value, None, 0, None, None, None, fs, 64):
        fs.value = ""
    return root.value, kind, fs.value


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


def _windows_refusal(root: Path, me: str | None) -> str | None:
    """Why a Windows folder's permissions stay as they are (a network drive, another drive than
    the home folder's, no NTFS, a folder this account does not own), else None."""
    vol, home = _volume(root), _volume(Path.home())
    if str(root).startswith("\\\\") or vol is None or vol[1] == 4:  # DRIVE_REMOTE
        return "it is on a network drive"
    if home is None or vol[0].casefold() != home[0].casefold():
        return "it is on another drive than your home folder"
    if vol[2] != "NTFS":
        return f"its drive uses {vol[2] or 'a file system'} without NTFS permissions"
    owner = re.match(r"O:([A-Z]{2}|S-[\d-]+)", _sddl(root))
    if not me or not owner or owner.group(1) not in (*_as_me(me), "BA", _ADMINS):
        return "your Windows account does not own it"
    return None


def _acl_plan(root: Path) -> tuple[str | None, str | None]:
    """(why the folder's permissions stay as they are, else None; this account's Windows SID).
    Owner-only permissions could lock the owner out of a synced folder, a network drive, a
    drive other than the home folder's (a reinstalled Windows makes a new account, and an
    external drive moves to other PCs), a drive without NTFS permissions (FAT, exFAT) or a
    folder another account owns (or an owner no account here matches)."""
    from keepfold import sync_copies

    if svc := sync_copies.sync_service(root):
        return f"it is inside {svc}", None
    if sys.platform != "win32":
        return (None if root.stat().st_uid == os.getuid() else "another account owns it"), None
    me = _my_sid()
    return _windows_refusal(root, me), me


def lock_down(root: Path) -> str | None:
    """Owner-only permissions for the vault folder `root`: on Windows only you,
    SYSTEM and Administrators (icacls, inheritance off), elsewhere mode 0o700. None when done,
    else a warning saying why the permissions stayed as they were (`_acl_plan`)."""
    root = Path(root).resolve()
    why, me = _acl_plan(root)
    if why:
        return f"Left the permissions of {root} as they are: {why}."
    try:
        if sys.platform != "win32":
            os.chmod(root, 0o700)
            return None
        icacls = _system32("icacls.exe")
        # your own entry first, inheritance off second: never a moment without your access
        for args in (
            ["/grant:r", *(f"*{s}:(OI)(CI)F" for s in (me, _SYSTEM, _ADMINS))],
            ["/inheritance:r"],
        ):
            r = subprocess.run(
                [icacls, str(root), *args, "/Q"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=600,
                stdin=subprocess.DEVNULL,
                creationflags=NO_WINDOW,
            )
            if r.returncode:
                return (
                    f"Could not change the permissions of {root}: {(r.stdout + r.stderr).strip()}"
                )
    except (OSError, subprocess.SubprocessError) as e:
        return f"Could not change the permissions of {root}: {e}"
    if not _owner_only(sddl := _sddl(root), me):
        who = f" ({', '.join(o)})" if (o := _others(sddl, me)) else ""
        return (
            f"Other accounts still have their own entries on {root}{who}; remove them in "
            "the folder's Properties > Security."
        )
    return None


def check_vault_acl(root: Path) -> tuple[str, str, str, str]:
    """PASS when only the owner (Windows: and SYSTEM and Administrators) can open the vault
    folder; else WARN offering `keepfold doctor --fix-permissions`, or saying why Keepfold
    leaves it (`_acl_plan`). Doctor never changes it by itself."""
    root = Path(root).resolve()
    why, me = _acl_plan(root)
    if sys.platform == "win32":
        ok, who = bool(me) and _owner_only(_sddl(root), me), "only you, SYSTEM and Administrators"
    else:
        ok, who = not root.stat().st_mode & 0o077, "only you"
    if ok:
        return "PASS", ACL_NAME, f"{root}: {who} can open it", ""
    detail = f"{root}: other accounts on this computer can open it"
    if why:
        return "WARN", ACL_NAME, f"{detail}; Keepfold leaves it as it is: {why}", ""
    return "WARN", ACL_NAME, detail, f"{ACL_FIX}; then {who} can open it."


def check_home_acl() -> tuple[str, str, str, str]:
    """WARN when `~/.keepfold` (config, logs, chat copies, backups) is open to other accounts.
    On Windows it reads the folder's ACL like `check_vault_acl`; an unreadable one is a WARN."""
    name, home = "Keepfold home folder permissions", Path.home() / ".keepfold"
    if not home.exists():
        return "PASS", name, f"{home}: not made yet", ""
    if sys.platform == "win32":
        if not (me := _my_sid()):
            return "WARN", name, f"{home}: could not read who can open it", ""
        if _owner_only(_sddl(home), me):
            return "PASS", name, f"{home}: only you, SYSTEM and Administrators can open it", ""
        return (  # `--fix-permissions` locks the vault only, so the fix is icacls itself
            "WARN",
            name,
            f"{home}: other accounts on this computer can open it",
            # SIDs, quoted: names are translated on non-English Windows, and PowerShell reads
            # a bare (OI) as an expression; grant first, as lock_down does
            f'Run `icacls "{home}" /grant:r "*{me}:(OI)(CI)F" "*{_SYSTEM}:(OI)(CI)F" '
            f'"*{_ADMINS}:(OI)(CI)F"`, then `icacls "{home}" /inheritance:r`',
        )
    if home.stat().st_mode & 0o077:
        return (
            "WARN",
            name,
            f"{home}: other accounts on this computer can open it",
            "Run `chmod 700 ~/.keepfold`",
        )
    return "PASS", name, f"{home}: only you can open it", ""


def check_secret_files() -> tuple[str, str, str, str]:
    """WARN when another account can open app.json (the wake token) or a brain key file
    (`ownerfile.secret_files`): their real DACL on Windows, their mode elsewhere. Each is made
    owner-only when written (`ownerfile.secure`), so a WARN is an older file or a failed write."""
    from keepfold import ownerfile

    name, files = "Secret file permissions", ownerfile.secret_files()
    if not files:
        return "PASS", name, "no app.json or brain key files yet", ""
    if sys.platform != "win32":
        bad = [p for p in files if p.stat().st_mode & 0o077]
        fix = "`chmod 600 " + " ".join(f'"{p}"' for p in bad) + "`"
    elif not (me := _my_sid()):
        return "WARN", name, "could not read who can open them", ""
    else:
        bad = [p for p in files if not _owner_only(_sddl(p), me)]
        # SIDs, quoted, as `check_home_acl` does; grant first, then inheritance off
        fix = "; ".join(
            f'`icacls "{p}" /grant:r "*{me}:F" "*{_SYSTEM}:F" "*{_ADMINS}:F"`, then '
            f'`icacls "{p}" /inheritance:r`'
            for p in bad
        )
    if not bad:
        return "PASS", name, f"{len(files)} files: only you can open them", ""
    detail = f"other accounts on this computer can open: {', '.join(p.name for p in bad)}"
    return "WARN", name, detail, f"Run {fix}"
