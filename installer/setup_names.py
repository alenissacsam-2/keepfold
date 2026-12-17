"""The names the setup uses: the setup's own file names, the marker, registry keys, shortcut and
Run value names, the texts the window and the uninstall show, and `SetupError`, the failure the
window shows in plain words. What Cortex (0.6.1 and older) made is named here too. Nothing in
this module reads or changes the system.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

EXE = "KeepfoldSetup.exe"
OLD_EXE = "CortexSetup.exe"  # 0.6.1 and older; install() replaces it with EXE
MARKER = "keepfold-install.txt"  # uninstall deletes only a folder that holds this file
PYTHON = "cpython-3.14-windows-x86_64-none"  # the uv-managed Python install() asks for
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Keepfold"
LOG = Path(tempfile.gettempdir()) / "keepfold-setup.log"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)
KEPT = (
    "Your vault (your notes) and your settings in ~/.keepfold were kept. Delete them "
    "yourself only if you want them gone."
)
ABOUT = (
    "Keepfold is your local second brain: notes, learning and a "
    "memory your AI apps can use, all on this computer. This installs it for you only, "
    "without admin rights. It needs an internet connection once, to download Python and "
    "Keepfold's parts."
)


class SetupError(Exception):
    """A failure the window shows in plain words."""


# What Cortex (0.6.1 and older) made; an upgrade over it carries it over or removes it
# (docs/INSTALL.md "Coming from Cortex")
OLD_MARKER = "cortex-install.txt"
OLD_UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Cortex"
OLD_AUTOSTART, OLD_LOGIN = "Cortex", "Cortex browse receiver"  # Run values (and the old task)
OLD_WHEELS = "cortex_learner-*.whl"
# an old install in another folder: everything its setup made (as its uninstall deletes);
# in the same folder: only what has an old name (bin, python... are Keepfold's now)
OLD_INSTALLED = ("bin", "tools", "python", "cache", "uv.exe", "constraints.txt", OLD_EXE)
OLD_IN_PLACE = (
    "tools/cortex-learner",
    "bin/cortex.exe",
    "bin/cortex-app.exe",
    "bin/cortex-receiver.exe",
    OLD_EXE,
)

LNK, OLD_LNK = "Keepfold.lnk", "Cortex.lnk"  # OLD_LNK: what 0.6.1 and older made

LOGIN_NAME = "Keepfold browse receiver"  # the Run value (and the older scheduled task) the app adds
AUTOSTART_NAME = "Keepfold"  # the desktop app's Start with Windows (keepfold.app.desktop.AUTOSTART)
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
