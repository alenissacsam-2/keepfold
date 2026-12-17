"""KeepfoldSetup.exe: installs Keepfold for the current user, no admin rights (docs/INSTALL.md).

Stdlib only. The exe bundles `payload/uv.exe` and `payload/keepfold-*.whl`
(installer/build.py); `uv tool install` then fetches Python 3.14 and the dependencies into the
install folder (pinned to uv.lock by `payload/constraints.txt`). `--uninstall` first takes
Keepfold out of the AI apps (`keepfold disconnect`, unless --keep-ai-apps), then deletes only what
install made, then the shortcuts, PATH entry, Start at login and registry key; never the vault
or ~/.keepfold. `--update` (the app's Update now) updates the existing
install without questions, after `--wait-pid` (the app) exits, then reopens the app. Over a
Cortex install (0.6.1 and older) it also runs `keepfold migrate` and retires the old install
(`retire_old`).

This file is the command line and the entry point build.py packs. The work is in the modules
beside it, one job each (`setup_names`, `setup_locations`, `setup_registry`, `setup_processes`,
`setup_acl`, `setup_delete`, `setup_install`, `setup_cortex`, `setup_uninstall`, and for the
window `setup_theme`, `setup_dialogs`, `setup_window`, `setup_progress`, `app_exe`). PyInstaller
bundles each module by its import, so build.py lists none of them.
"""

from __future__ import annotations

import argparse
import sys
import time
import traceback
from pathlib import Path

from setup_cortex import moved_text
from setup_delete import remove_later
from setup_install import install
from setup_locations import installed_dir, suggested_dir
from setup_names import EXE, LOG, SetupError
from setup_processes import in_use, start_app, wait_pid
from setup_uninstall import uninstall
from setup_window import window


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog=EXE, description="Install or uninstall Keepfold.")
    p.add_argument("--quiet", action="store_true", help="No window; the log says what happened.")
    p.add_argument("--dir", type=Path, default=None, help="Install folder.")
    p.add_argument("--no-shortcuts", action="store_true")
    p.add_argument("--no-path", action="store_true")
    p.add_argument("--no-registry", action="store_true")
    p.add_argument("--uninstall", action="store_true")
    p.add_argument(
        "--keep-ai-apps",
        action="store_true",
        help="Uninstall without removing Keepfold from Claude and other AI apps.",
    )
    p.add_argument(
        "--remove-app-data",
        action="store_true",
        help="Uninstall also deletes Keepfold's data folders in ~/.keepfold "
        "(never the vault, never backups unless --remove-backups).",
    )
    p.add_argument(
        "--remove-backups",
        action="store_true",
        help="With --remove-app-data: also delete ~/.keepfold/backups.",
    )
    p.add_argument(
        "--update",
        action="store_true",
        help="Update the existing install without questions, then open the app.",
    )
    p.add_argument(
        "--wait-pid",
        type=int,
        default=None,
        help="First wait (up to 60 s) for this process to exit.",
    )
    a = p.parse_args(argv)
    a.dir = (a.dir or (installed_dir() if a.update else suggested_dir())).expanduser().resolve()
    if a.update:  # the PATH entry already points at the same files; shortcuts: make_shortcuts
        a.no_path = True
    return a


def _wait_for_app(opts: argparse.Namespace, say_file) -> None:
    """Wait for `--wait-pid` (the Keepfold app) to exit, then for its launcher to let go of
    the install folder."""
    say_file(f"waiting for process {opts.wait_pid} (the Keepfold app) to exit")
    wait_pid(opts.wait_pid)
    for _ in range(10):  # its launcher, bin\keepfold-app.exe, exits a moment later
        if not in_use(opts.dir):
            break
        time.sleep(0.3)


def _run_quiet(opts: argparse.Namespace, say_file) -> int:
    """Install, update or uninstall without a window; the exit code."""
    try:
        if opts.uninstall:
            if uninstall(opts.dir, opts, say_file):
                remove_later(opts.dir)
            return 0
        if (moved := install(opts.dir, opts, say_file)) and moved[0]:
            say_file(moved_text(*moved))  # the install is done all the same
        if opts.update:
            start_app(opts.dir)
        return 0
    except Exception as e:  # noqa: BLE001
        say_file(traceback.format_exc() if not isinstance(e, SetupError) else f"error: {e}")
        return 1


def main(argv: list[str] | None = None) -> int:
    opts = parse_args(argv)
    logf = open(LOG, "w", encoding="utf-8", buffering=1)  # noqa: SIM115

    def say_file(line: str) -> None:
        logf.write(line + "\n")
        if sys.stdout is not None:
            print(line)

    if opts.wait_pid and (opts.quiet or not opts.update):  # the update window waits itself
        _wait_for_app(opts, say_file)
    if not opts.quiet:
        return window(opts, say_file)
    return _run_quiet(opts, say_file)


if __name__ == "__main__":
    sys.exit(main())
