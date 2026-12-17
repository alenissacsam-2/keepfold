"""Where things are: the install folder (from Apps & Features, else the default), an old Cortex
install (0.6.1 and older), the bundled payload, and whether this runs as a test copy. It reads
the registry and the file system, and changes nothing.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from setup_names import MARKER, OLD_MARKER, OLD_UNINSTALL_KEY, UNINSTALL_KEY


def local_appdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local"))


def default_dir() -> Path:
    return local_appdata() / "Programs" / "Keepfold"


def old_default_dir() -> Path:
    return local_appdata() / "Programs" / "Cortex"


def _location(key: str) -> Path | None:
    """The InstallLocation of an Apps & Features entry (tests replace this)."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return Path(winreg.QueryValueEx(k, "InstallLocation")[0])
    except ImportError, OSError:
        return None


def installed_dir() -> Path:
    """Where Keepfold is installed: the Apps & Features entry, else the default folder."""
    p = _location(UNINSTALL_KEY)
    return p if p is not None and (p / MARKER).is_file() else default_dir()


def old_install() -> Path | None:
    """A Cortex install (0.6.1 and older): its Apps & Features entry, else its default folder;
    only a folder that holds its marker. A test copy skips the entry: it is the signed-in
    user's real install, never to be closed or removed by a test (its default folder is under
    the test home)."""
    entry = None if test_copy() else _location(OLD_UNINSTALL_KEY)
    for p in (entry, old_default_dir()):
        if p is not None and (p / OLD_MARKER).is_file():
            return p.resolve()
    return None


def suggested_dir() -> Path:
    """A new install's folder: an old Cortex install's own folder when the user chose it (never
    renamed), else where Keepfold is (a rerun after a crash), else the default."""
    old = old_install()
    if old is not None and old != old_default_dir().resolve():
        return old
    return installed_dir()


def payload_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "payload"


# twin: src/keepfold/app/status.py test_copy; a fix belongs in both
def test_copy() -> bool:
    """Whether this runs with a home folder that is not the signed-in user's profile (a test
    copy): such a copy never changes the Run values or Task Scheduler."""
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Volatile Environment") as k:
            real = winreg.QueryValueEx(k, "USERPROFILE")[0]
    except ImportError, OSError:
        return False
    return os.path.normcase(os.path.realpath(real)) != os.path.normcase(
        os.path.realpath(Path.home())
    )
