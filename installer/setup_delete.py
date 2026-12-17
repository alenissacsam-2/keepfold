"""Deleting what the setup made: a file or a folder with its read-only files, and the setup's own
exe, which cannot delete itself while it runs (a detached cmd does it after the exit).
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

from setup_names import DETACHED, EXE, NO_WINDOW, OLD_EXE


def force_writable(func, path, _exc):  # uv's Python ships read-only files
    os.chmod(path, stat.S_IWRITE)
    func(path)


def delete(path: Path) -> None:
    """Delete a file, or a folder with everything in it (uv's Python ships read-only files)."""
    if path.is_dir():
        shutil.rmtree(path, onexc=force_writable)
    else:
        path.unlink()


def remove_later(d: Path) -> None:
    """A running exe cannot delete itself: cmd retries for 30 s after we exit, deleting only
    the setup (either name) and then the folder if it is empty (never anything else in it)."""
    new, old = d / EXE, d / OLD_EXE
    subprocess.Popen(
        f"cmd /c for /l %i in (1,1,30) do @(ping -n 2 127.0.0.1 >nul & "
        f'del /f /q "{new}" 2>nul & del /f /q "{old}" 2>nul & '
        f'if not exist "{new}" if not exist "{old}" (rmdir "{d}" 2>nul & exit))',
        creationflags=DETACHED | NO_WINDOW,
    )
