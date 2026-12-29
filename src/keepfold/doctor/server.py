"""Checks for Keepfold on a Linux server reached over SSH: linger (a user systemd timer dies at
logout without it) and whether `keepfold` is on the PATH a non-interactive ssh command gets.
Both return [] off Linux. Each probe is one short subprocess through `_run` (tests replace it)."""

from __future__ import annotations

import getpass
import shutil
import subprocess
import sys
from pathlib import Path

from keepfold._proc import NO_WINDOW

__all__ = ("check_server",)

Row = tuple[str, str, str, str]
UNITS = ["systemctl", "--user", "list-unit-files", "keepfold*", "--state=enabled", "--no-legend"]


def _run(args: list[str]) -> tuple[bool, str]:  # tests replace this
    """(exit code 0, stdout) of a short probe; a missing tool or a timeout reads as failed."""
    try:
        r = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=5,
            stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )
    except OSError, subprocess.SubprocessError:
        return False, ""
    return r.returncode == 0, r.stdout


def check_linger() -> list[Row]:
    """WARN when a Keepfold systemd user unit is enabled but linger is off for this user."""
    name = "Linger (timers after logout)"
    ok, units = _run(UNITS)
    if not ok or not units.strip():
        return []
    user = getpass.getuser()
    ok, out = _run(["loginctl", "show-user", user, "-p", "Linger"])
    if not ok or "Linger=" not in out:
        return []
    if out.strip() == "Linger=yes":
        return [("PASS", name, "on: Keepfold's timers keep running after you log out", "")]
    return [
        (
            "WARN",
            name,
            "off: Keepfold has a systemd user timer or service, which stops when you log out, "
            "so the night pass and the brain do not run on a server",
            f"Run `loginctl enable-linger {user}`.",
        )
    ]


def check_ssh_path() -> list[Row]:
    """WARN when `keepfold` is found here but not by a non-interactive shell (what ssh runs)."""
    name = "keepfold on a non-interactive PATH"
    if not shutil.which("keepfold"):
        return []
    missed = [
        label
        for label, args in (
            ("bash -lc", ["bash", "-lc", "command -v keepfold"]),
            ("sh -c", ["sh", "-c", "command -v keepfold"]),
        )
        if shutil.which(args[0]) and not _run(args)[1].strip()
    ]
    if not missed:
        return [("PASS", name, "found by `bash -lc` and `sh -c`", "")]
    return [
        (
            "WARN",
            name,
            f"not found by {' and '.join(f'`{m}`' for m in missed)}: a command run over ssh "
            "(an AI app's MCP entry) would not start Keepfold",
            "Use the full path to keepfold in the ssh command, or add its folder to PATH in "
            "~/.profile (or ~/.bashrc, above the interactive-shell guard).",
        )
    ]


def check_server() -> list[Row]:
    """The rows for a headless Linux server; none on Windows or macOS."""
    if not sys.platform.startswith("linux"):
        return []
    rows = check_ssh_path()
    if Path("/run/systemd/system").is_dir():
        rows = check_linger() + rows
    return rows
