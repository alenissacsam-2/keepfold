"""What the setup changes in the user's Windows: the user PATH, the Apps & Features entry, the
Run values (Start at login, Start with Windows) and the Start menu and Desktop shortcuts. Each
function here is one registry or shell call; tests replace them, so no test touches the real ones.
"""

from __future__ import annotations

import os
import subprocess
from contextlib import suppress
from pathlib import Path

import app_exe
from setup_names import (
    AUTOSTART_NAME,
    EXE,
    LNK,
    LOGIN_NAME,
    NO_WINDOW,
    OLD_LNK,
    RUN_KEY,
    UNINSTALL_KEY,
)


def _same(a: str, b: str) -> bool:
    def norm(s):
        return os.path.normcase(os.path.expandvars(s.strip().strip('"')).rstrip("\\/"))

    return norm(a) == norm(b)


def merge_path(current: str, entry: str) -> str:
    """The user PATH with `entry` appended, unchanged when it is already there."""
    if any(_same(p, entry) for p in current.split(";") if p.strip()):
        return current
    return f"{current.rstrip(';')};{entry}" if current.strip(";") else entry


def drop_path(current: str, entry: str) -> str:
    return ";".join(p for p in current.split(";") if p.strip() and not _same(p, entry))


def uninstall_values(d: Path, version: str) -> dict:
    exe = d / EXE
    return {
        "DisplayName": "Keepfold",
        "DisplayVersion": version,
        "Publisher": "Keepfold",
        "InstallLocation": str(d),
        "DisplayIcon": str(app_exe.path(d)),
        "UninstallString": f'"{exe}" --uninstall --dir "{d}"',
        "QuietUninstallString": f'"{exe}" --uninstall --quiet --dir "{d}"',
    }


# twin: src/keepfold/app/winpath.py (the app's Fix puts Keepfold first); a fix belongs in both
def get_user_path() -> str:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return winreg.QueryValueEx(k, "Path")[0]
    except FileNotFoundError:
        return ""


def set_user_path(value: str) -> None:
    import ctypes
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        if value:
            winreg.SetValueEx(k, "Path", 0, winreg.REG_EXPAND_SZ, value)
        else:
            winreg.DeleteValue(k, "Path")
    # WM_SETTINGCHANGE to every window, so new terminals see the new PATH
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 5000, None)


def register(d: Path, version: str) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
        for name, value in uninstall_values(d, version).items():
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        for name in ("NoModify", "NoRepair"):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, 1)


def unregister(*, key: str = UNINSTALL_KEY) -> None:
    import winreg

    with suppress(FileNotFoundError):
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)


def shortcut_paths() -> list[Path]:
    """Start menu Programs\\Keepfold.lnk and Desktop\\Keepfold.lnk (wherever those folders
    are)."""
    import ctypes

    out = []
    for csidl in (0x02, 0x10):  # CSIDL_PROGRAMS, CSIDL_DESKTOPDIRECTORY
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0:
            out.append(Path(buf.value) / LNK)
    return out


def old_shortcut_here(lnk: Path, d: Path) -> bool:
    """An OLD_LNK beside `lnk` that runs a program from inside `d` (never another copy's)."""
    old = lnk.with_name(OLD_LNK)
    if not old.is_file():
        return False
    try:
        target = app_exe.shortcut_target(old)
    except OSError:  # unreadable: left alone
        return False
    root = os.path.join(os.path.normcase(str(d.resolve())), "")
    return os.path.normcase(target).startswith(root)


def make_shortcuts(d: Path, say, *, existing_only: bool = False) -> None:
    """The shortcuts run Keepfold.exe; `existing_only` (an update) rewrites only those still
    there, so older ones that ran keepfold-app.exe pin as Keepfold too. An OLD_LNK of this
    install counts as one still there and gives way to the new name."""
    exe = app_exe.path(d)
    for lnk in shortcut_paths():
        old = old_shortcut_here(lnk, d)
        if existing_only and not (lnk.is_file() or old):
            continue
        lnk.parent.mkdir(parents=True, exist_ok=True)
        app_exe.shortcut(lnk, exe, subprocess.list2cmdline(app_exe.ENTRY), exe)
        say(f"shortcut: {lnk}")
        if old:  # only once the new one is made
            lnk.with_name(OLD_LNK).unlink(missing_ok=True)


def drop_login() -> None:
    """Remove Start at login and Start with Windows: the app's HKCU Run values and the
    scheduled task older versions made (they would fail at every login once the files are
    gone)."""
    import winreg

    for name in (LOGIN_NAME, AUTOSTART_NAME):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, name)
        except FileNotFoundError:
            pass
    subprocess.run(
        ["schtasks", "/Delete", "/F", "/TN", LOGIN_NAME],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )


def run_get(name: str) -> str | None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def run_set(name: str, value: str) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)


def run_delete(name: str) -> None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
    except FileNotFoundError:
        pass
