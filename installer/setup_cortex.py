"""The upgrade over Cortex (0.6.1 and older): `keepfold migrate` of the new install, the old Run
values and task carried over to Keepfold's, and the old program, shortcuts and Apps & Features
entry retired once the new install answered. Anything left (a locked file) keeps the old marker
and entry, so running setup again finishes the job.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import app_exe
from setup_delete import delete
from setup_locations import old_default_dir, test_copy
from setup_names import (
    AUTOSTART_NAME,
    EXE,
    LOGIN_NAME,
    NO_WINDOW,
    OLD_AUTOSTART,
    OLD_IN_PLACE,
    OLD_INSTALLED,
    OLD_LNK,
    OLD_LOGIN,
    OLD_MARKER,
    OLD_UNINSTALL_KEY,
    OLD_WHEELS,
)
from setup_processes import child_env
from setup_registry import (
    drop_path,
    get_user_path,
    old_shortcut_here,
    run_delete,
    run_get,
    run_set,
    set_user_path,
    shortcut_paths,
    unregister,
)


def _capture(args: list, timeout: float) -> tuple[int, str]:
    """(exit code, stdout as UTF-8) of a program with no window (tests replace this)."""
    p = subprocess.run(
        [str(a) for a in args],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        env=child_env(),
        creationflags=NO_WINDOW,
        timeout=timeout,
    )
    return p.returncode, p.stdout.decode("utf-8", errors="replace")


def migrate(d: Path, say) -> tuple[tuple[int, str], bool]:
    """`keepfold migrate --json` of the new install: ((exit code, its plain message), whether
    it answered). 0 moved, 2 an old Cortex still holds files (a retry can finish), 1 failed;
    no answer counts as 1."""
    say("moving your Cortex settings and vault to Keepfold")
    try:
        code, out = _capture([d / "bin" / "keepfold.exe", "migrate", "--json"], timeout=600)
    except (OSError, subprocess.SubprocessError) as e:
        return (1, f"keepfold.exe could not run ({e})."), False
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    for line in reversed(lines):
        try:
            answer = json.loads(line)
        except ValueError:
            continue
        if isinstance(answer, dict):
            text = str(answer.get("message") or f"keepfold migrate stopped with exit code {code}.")
            say(f"migrate: exit {code}: {text}")
            return (code if code in (0, 2) else 1, text), True
    say(f"migrate: exit {code}, no answer")
    return (
        1,
        f"keepfold.exe stopped without an answer ({lines[-1] if lines else 'no output'}).",
    ), False


def moved_text(code: int, text: str) -> str:
    """What the window and the log say about `migrate`'s result (the install is done)."""
    if code == 1:
        return (
            f"Keepfold is installed, but moving your Cortex data stopped: {text} Run "
            "keepfold doctor in a terminal to see what is left."
        )
    return text


def old_task() -> str | None:
    """The arguments of the old Task Scheduler entry OLD_LOGIN (versions before the Run
    value), None when there is none."""
    ps = (
        "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
        f"(Get-ScheduledTask -TaskName '{OLD_LOGIN}' -ErrorAction Stop).Actions[0].Arguments"
    )
    try:
        code, out = _capture(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=60
        )
    except OSError, subprocess.SubprocessError:
        return None
    return out.strip() if code == 0 else None


def drop_task(name: str) -> None:
    _capture(["schtasks", "/Delete", "/F", "/TN", name], timeout=60)


def receiver_command(d: Path, old: str) -> str:
    """The receiver's Run value (keepfold.app.status.login_command) with the old entry's
    `--vault "<root>"`, whichever program the old one ran."""
    i = old.find("--vault")
    exe = f'"{d / "bin" / "keepfold-receiver.exe"}"'
    return f"{exe} {old[i:].strip()}" if i >= 0 else exe


def carry_over(d: Path, say) -> None:
    """Start with Windows and Start at login, if the user had them on in Cortex, now start
    Keepfold; the old Run values and task go. A test copy changes neither: a test must never
    change the real ones."""
    if test_copy():
        say("a test copy: Start with Windows and Start at login were left alone")
        return
    if run_get(OLD_AUTOSTART) is not None:  # keepfold.app.desktop.autostart_command
        exe = app_exe.path(d)
        run_set(AUTOSTART_NAME, f'"{exe}" {subprocess.list2cmdline(app_exe.ENTRY)} --hidden')
        run_delete(OLD_AUTOSTART)
        say("Start with Windows now starts Keepfold")
    if (value := run_get(OLD_LOGIN)) is not None:
        run_set(LOGIN_NAME, receiver_command(d, value))
        run_delete(OLD_LOGIN)
        say("Start at login now starts Keepfold's browse receiver")
    if (args := old_task()) is not None:
        if run_get(LOGIN_NAME) is None:
            run_set(LOGIN_NAME, receiver_command(d, args))
            say("Start at login now starts Keepfold's browse receiver")
        drop_task(OLD_LOGIN)
        say("removed the old Task Scheduler entry")


def _remove_old_program(old: Path, d: Path, say) -> bool:
    """Delete the old Cortex program files (never the new install); False, with a warning, when
    one is in use so the old program stays."""
    me = Path(sys.executable).resolve()
    items = [old / n for n in (OLD_IN_PLACE if old == d else OLD_INSTALLED)]
    try:
        for p in [*items, *old.glob(OLD_WHEELS)]:
            if p == me or not p.exists() or d.is_relative_to(p):  # never the new install
                continue
            delete(p)
    except OSError as e:
        say(
            f"warning: the old Cortex file {e.filename} is in use, so the old program stays; "
            f"run {EXE} again once it is closed."
        )
        return False
    return True


def retire_old(old: Path, d: Path, opts: argparse.Namespace, say) -> None:
    """Once the new install answered: Cortex's Windows entries become Keepfold's, then its
    program files go (only the names its setup made), its marker, its folder when it is the
    default one and empty, and last its Apps & Features entry. Anything left (a locked file)
    keeps the marker and the entry, so running setup again finishes."""
    if not opts.no_registry:
        carry_over(d, say)
    if not opts.no_shortcuts:
        for lnk in shortcut_paths():
            if old_shortcut_here(lnk, old):
                lnk.with_name(OLD_LNK).unlink(missing_ok=True)
                say(f"removed the old shortcut {lnk.with_name(OLD_LNK)}")
    if not _remove_old_program(old, d, say):
        return
    if old != d and not opts.no_path:
        set_user_path(drop_path(get_user_path(), str(old / "bin")))
    (old / OLD_MARKER).unlink(missing_ok=True)
    if old != d and old == old_default_dir().resolve():
        try:
            old.rmdir()
            say(f"removed the old Cortex folder {old}")
        except OSError:  # files Cortex did not make stay where they are
            say(f"{old} still holds files Cortex did not make; they were kept.")
    if not opts.no_registry:
        unregister(key=OLD_UNINSTALL_KEY)
        say("removed Cortex from Apps & Features")
