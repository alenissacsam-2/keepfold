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
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import shutil
import stat
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from pathlib import Path

import app_exe
import setup_progress as sp
from setup_appdata import appdata
from setup_locations import (
    _local,
    installed_dir,
    old_default_dir,
    old_install,
    payload_dir,
    suggested_dir,
    test_copy,
)
from setup_names import (
    ABOUT,
    AUTOSTART_NAME,
    DETACHED,
    EXE,
    KEPT,
    LOG,
    LOGIN_NAME,
    MARKER,
    NO_WINDOW,
    OLD_AUTOSTART,
    OLD_EXE,
    OLD_IN_PLACE,
    OLD_INSTALLED,
    OLD_LNK,
    OLD_LOGIN,
    OLD_MARKER,
    OLD_UNINSTALL_KEY,
    OLD_WHEELS,
    PYTHON,
    SetupError,
)
from setup_processes import (
    child_env,
    end_brains,
    folders,
    in_use,
    in_use_all,
    in_use_text,
    parents,
    run,
    start_app,
    terminate,
    wait_pid,
)
from setup_registry import (
    _old_shortcut_here,
    drop_login,
    drop_path,
    get_user_path,
    make_shortcuts,
    merge_path,
    register,
    run_delete,
    run_get,
    run_set,
    set_user_path,
    shortcut_paths,
    unregister,
)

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
"""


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


def wheel_in(folder: Path) -> Path:
    wheels = sorted(folder.glob("keepfold-*.whl"))
    if not wheels:
        raise SetupError(f"This setup file is incomplete (no Keepfold package in {folder}).")
    return wheels[-1]


def version_of(wheel: Path) -> str:
    return wheel.name.split("-")[1]


def uv_env(d: Path, base: dict | None = None) -> dict:
    """Everything uv writes stays inside the install folder; only uv's own Python is used."""
    env = dict(os.environ if base is None else base)
    env.update(
        UV_TOOL_DIR=str(d / "tools"),
        UV_TOOL_BIN_DIR=str(d / "bin"),
        UV_PYTHON_INSTALL_DIR=str(d / "python"),
        UV_CACHE_DIR=str(d / "cache"),
        UV_PYTHON_PREFERENCE="only-managed",
        # the Windows certificate store: school networks that inspect TLS still work
        UV_NATIVE_TLS="1",
        # compiled at install, so the first start (and Claude's first `keepfold mcp`) is fast
        UV_COMPILE_BYTECODE="1",
    )
    # a school or work proxy set in Windows settings: uv reads only the environment
    if not any(k.upper() in ("HTTPS_PROXY", "HTTP_PROXY") for k in env):
        proxies = urllib.request.getproxies()
        for scheme in ("https", "http"):
            if proxies.get(scheme):
                env[f"{scheme.upper()}_PROXY"] = proxies[scheme]
    return env


# ---- Windows: registry, PATH broadcast, shortcuts -------------------------------------------


# ---- Windows: the programs that hold files in the install folder ----------------------------


# ---- install and uninstall ------------------------------------------------------------------


def check_dir(d: Path) -> None:
    if (d / ".keepfold").is_dir():
        raise SetupError(
            f"{d} is a Keepfold vault (your notes). Pick another folder for the program."
        )
    # a folder holding only the setup (either name) is what an uninstall left while its window
    # was open
    others = [p for p in d.iterdir() if p.name not in (EXE, OLD_EXE)] if d.is_dir() else []
    if others and not ((d / MARKER).is_file() or (d / OLD_MARKER).is_file()):
        raise SetupError(
            f"{d} already holds other files. Pick an empty folder, or the "
            "folder Keepfold was installed in before."
        )


def _no_lock_reason(d: Path) -> str | None:
    """Why the permissions of `d` are left as they are (a network drive, another drive than
    LOCALAPPDATA's, no NTFS permissions), or None when they can be locked down."""
    import ctypes

    drive = os.path.splitdrive(str(d))[0]
    if drive.startswith("\\\\"):
        return "it is on a network drive"
    if drive.casefold() != os.path.splitdrive(os.path.realpath(_local()))[0].casefold():
        return "it is on another drive than your user folder"
    fs = ctypes.create_unicode_buffer(64)
    has_volume = ctypes.windll.kernel32.GetVolumeInformationW(
        drive + "\\", None, 0, None, None, None, fs, 64
    )
    if not has_volume or fs.value != "NTFS":
        return "its drive has no NTFS permissions"
    return None


def _account_sid(sysdir: Path) -> str | None:
    """This account's SID from whoami, or None when it names no user or domain account."""
    me = None
    try:
        out = subprocess.run(
            [str(sysdir / "whoami.exe"), "/user", "/fo", "csv", "/nh"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
            stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        ).stdout
        me = out.strip().rpartition(",")[2].strip('"')
    except OSError, subprocess.SubprocessError:
        pass
    if not me or not me.startswith(("S-1-5-21-", "S-1-12-1-")):
        return None
    return me


# twin: src/keepfold/doctor/acl.py lock_down; its skip rules belong in both
def lock_down(d: Path) -> str:
    """Owner-only permissions for a new install folder `d`: only this account, SYSTEM and
    Administrators can change it, so no other account on the PC swaps a program Keepfold runs.
    Left as it is (and the line says why) on a network drive, a drive other than
    LOCALAPPDATA's (a reinstalled Windows makes a new account), a drive without NTFS
    permissions, or when whoami names no account. Returns a line for the log."""
    sysdir = Path(os.environ.get("SystemRoot") or r"C:\Windows", "System32")
    d = Path(os.path.realpath(d))
    why = _no_lock_reason(d)
    me = None if why else _account_sid(sysdir)
    if not why and me is None:
        why = "whoami named no account"
    if why:
        return f"warning: the permissions of {d} were left as they are: {why}"
    # this account's entry first, inheritance off second: never a moment without access
    for args in (
        ["/grant:r", *(f"*{s}:(OI)(CI)F" for s in (me, "S-1-5-18", "S-1-5-32-544"))],
        ["/inheritance:r"],
    ):
        try:
            r = subprocess.run(
                [str(sysdir / "icacls.exe"), str(d), *args, "/Q"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=120,
                stdin=subprocess.DEVNULL,
                creationflags=NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError) as e:
            return f"warning: could not change the permissions of {d}: {e}"
        if r.returncode:
            return (
                f"warning: could not change the permissions of {d}: {(r.stdout + r.stderr).strip()}"
            )
    return f"only you, SYSTEM and Administrators can change {d}"


INSTALLED = ("bin", "tools", "python", "cache", "uv.exe", "constraints.txt", EXE, OLD_EXE)


def installed_items(d: Path) -> list[Path]:
    """What install() put in `d` (uninstall deletes these and nothing else), marker aside."""
    return [
        p
        for p in d.iterdir()
        if p.name in INSTALLED or (p.name.startswith("keepfold-") and p.suffix == ".whl")
    ]


def _stop_programs_in_use(d: Path) -> None:
    """uv cannot replace a running bin\\keepfold.exe (os error 32); an old Cortex is closed too.
    Raises SetupError naming what is still running."""
    if busy := end_brains(in_use_all(d), lambda: in_use_all(d), *folders(d)):
        raise SetupError(
            in_use_text(busy)
            + " Close them, then run setup again: "
            + "; ".join(f"{path} (process {pid})" for pid, path in busy)
        )


def _copy_payload(src: Path, d: Path, wheel: Path) -> list[str]:
    """Copy uv, the wheel and (when bundled) the pins into `d`; return the uv arguments that use
    the pins. uv.lock's versions (installer/build.py): the same exe installs the same packages
    every day."""
    for old_wheel in d.glob("keepfold-*.whl"):
        if old_wheel.name != wheel.name:
            old_wheel.unlink()
    shutil.copy2(src / "uv.exe", d / "uv.exe")
    shutil.copy2(wheel, d / wheel.name)
    if not (src / "constraints.txt").is_file():
        return []
    shutil.copy2(src / "constraints.txt", d / "constraints.txt")
    # relative, run in `d`: uv 0.9.15 splits a -c path on spaces (uv#22290, fixed in 0.13)
    return ["-c", "constraints.txt"]


def _uv_tool_install(d: Path, wheel: Path, pins: list[str], say) -> None:
    """`uv tool install` of the wheel into `d`; a failure gets network advice."""
    try:
        # x64 Python on every PC: Windows on ARM runs it emulated, and some pinned packages
        # (cryptography, py-rust-stemmers) have no win_arm64 wheels
        run(
            [
                d / "uv.exe",
                "tool",
                "install",
                "--force",
                "--reinstall-package",
                "keepfold",
                "--python",
                PYTHON,
                *pins,
                d / wheel.name,
            ],
            uv_env(d),
            say,
            cwd=d,
        )
    except SetupError as e:
        raise SetupError(
            f"{e} Check your internet connection; a school or work network may "
            "block the download, so another Wi-Fi can help. If Keepfold is open, "
            "close it (Quit on its page) and run setup again."
        ) from None


def _register_install(d: Path, opts: argparse.Namespace, wheel: Path, say) -> Path:
    """The PATH entry, shortcuts and Apps & Features entry that `opts` asks for; returns this
    setup's own exe path."""
    me = Path(sys.executable).resolve()
    if getattr(sys, "frozen", False) and me != (d / EXE).resolve():
        shutil.copy2(me, d / EXE)  # Apps & Features runs this copy to uninstall
    if not opts.no_path:
        set_user_path(merge_path(get_user_path(), str(d / "bin")))
        say(f"added to your PATH: {d / 'bin'} (new terminals know `keepfold`)")
    if not opts.no_shortcuts:
        try:  # a managed PC can block the shortcut object: Keepfold is installed anyway
            make_shortcuts(d, say, existing_only=opts.update)
        except OSError as e:
            say(
                f"warning: no Start menu shortcut ({e}). Open Keepfold with "
                f"{d / 'bin' / 'keepfold-app.exe'}."
            )
    if not opts.no_registry:
        register(d, version_of(wheel))
        say("added to Apps & Features (uninstall from there)")
    return me


def install(
    d: Path, opts: argparse.Namespace, say, src: Path | None = None
) -> tuple[int, str] | None:
    """Install into `d`; over a Cortex install (0.6.1 and older) also move its data and retire
    it, returning `migrate`'s (exit code, message), else None."""
    src = src or payload_dir()
    wheel = wheel_in(src)
    check_dir(d)
    if opts.update and not (d / MARKER).is_file():
        raise SetupError(f"Keepfold is not installed in {d}; run {EXE} without --update.")
    old = old_install()
    _stop_programs_in_use(d)
    fresh = not d.exists() or not any(d.iterdir())  # an install or update over one: left as is
    d.mkdir(parents=True, exist_ok=True)
    if fresh:
        say(lock_down(d))
    (d / MARKER).write_text(f"Keepfold is installed in this folder ({EXE}).\n", encoding="utf-8")
    pins = _copy_payload(src, d, wheel)
    say(f"Installing Keepfold {version_of(wheel)} into {d} (downloads Python and packages)...")
    _uv_tool_install(d, wheel, pins, say)
    shutil.rmtree(d / "cache", ignore_errors=True)
    drop_old_pythons(d, say)
    try:
        app_exe.make(d, version_of(wheel), say)
    except OSError as e:
        raise SetupError(f"Could not make {app_exe.NAME} ({e}).") from None
    me = _register_install(d, opts, wheel, say)
    drop_old_files(d, me, say, setup=not opts.no_registry)
    moved = None
    if old is not None:
        moved, answered = migrate(d, say)
        if answered:  # the new install runs: only now does the old one go
            retire_old(old, d, opts, say)
        else:
            say(f"warning: the old Cortex program in {old} was kept; run {EXE} again to finish.")
    say(
        "Keepfold is updated. AI apps connected to Keepfold reconnect when you restart them."
        if opts.update
        else "Keepfold is installed."
    )
    return moved


def drop_old_files(d: Path, me: Path, say, setup: bool) -> None:
    """What 0.6.1 and older named otherwise: app\\Cortex.exe (the shortcuts now run
    Keepfold.exe) and, with `setup` (the uninstall entry now names EXE), CortexSetup.exe. A
    locked one stays (uninstall deletes it later), and never the running setup."""
    old = [app_exe.path(d).with_name(app_exe.OLD_NAME)] + [d / OLD_EXE] * setup
    for p in old:
        if p.resolve() == me:
            continue
        try:
            p.unlink(missing_ok=True)
        except OSError as e:
            say(f"warning: {p} is in use, so it stays ({e}); it is no longer used.")


def drop_old_pythons(d: Path, say) -> None:
    """After `uv tool install` moved Keepfold onto PYTHON: remove the other uv-managed Pythons
    in `d`\\python (UV_PYTHON_INSTALL_DIR, uv_env), e.g. 0.7's cpython-3.12-*. A locked file (an
    MCP server an AI app started on the old Python) keeps that folder; every update tries again.
    uv's minor-version links are junctions: removed as links, never followed."""
    keep = PYTHON.split("-")[1]  # "3.14"
    for p in sorted((d / "python").glob("cpython-*")):
        if p.name.split("-")[1].startswith(keep):  # 3.14 and 3.14.x
            continue
        try:
            if p.is_junction():
                os.rmdir(p)
            elif p.is_symlink() or not p.is_dir():
                p.unlink()
            else:
                shutil.rmtree(p, onexc=_force)
            say(f"removed the old Python {p.name}")
        except OSError as e:
            say(
                f"warning: the old Python {p.name} is in use, so it stays until the next "
                f"update ({e})."
            )


def _force(func, path, _exc):  # uv's Python ships read-only files
    os.chmod(path, stat.S_IWRITE)
    func(path)


# ---- an upgrade over Cortex (0.6.1 and older) -----------------------------------------------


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
    Keepfold; the old Run values and task go. A test copy changes neither (FX5)."""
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


def _delete(path: Path) -> None:
    """Delete a file, or a folder with everything in it (uv's Python ships read-only files)."""
    if path.is_dir():
        shutil.rmtree(path, onexc=_force)
    else:
        path.unlink()


def _remove_old_program(old: Path, d: Path, say) -> bool:
    """Delete the old Cortex program files (never the new install); False, with a warning, when
    one is in use so the old program stays."""
    me = Path(sys.executable).resolve()
    items = [old / n for n in (OLD_IN_PLACE if old == d else OLD_INSTALLED)]
    try:
        for p in [*items, *old.glob(OLD_WHEELS)]:
            if p == me or not p.exists() or d.is_relative_to(p):  # never the new install
                continue
            _delete(p)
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
            if _old_shortcut_here(lnk, old):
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
        unregister(OLD_UNINSTALL_KEY)
        say("removed Cortex from Apps & Features")


def disconnect_apps(d: Path, say) -> None:
    """`keepfold disconnect`: the installed program takes Keepfold out of every AI app it was added
    to (as Connect AI apps does), so they do not fail on Keepfold at each start. A failure is a
    warning: the files still go."""
    exe = d / "bin" / "keepfold.exe"
    if not exe.is_file():
        return
    say("removing Keepfold from your AI apps (Claude and others)")
    try:
        run([exe, "disconnect"], child_env(), say)
    except (SetupError, OSError) as e:
        say(f"warning: some AI apps still list Keepfold ({e}); remove it there by hand.")


def _remove_installed_files(d: Path, me: Path, retry: str) -> None:
    """Delete only the names install() creates (never a vault or other files kept here)."""
    try:
        for p in installed_items(d):
            if p != me:
                _delete(p)
    except OSError as e:
        raise SetupError(
            f"Could not remove {e.filename}: a program still uses it. Close it, " + retry
        ) from None


def _remove_entries(d: Path, opts: argparse.Namespace) -> None:
    """The shortcuts, PATH entry, Start at login and registry key that point at the files."""
    if not opts.no_shortcuts:
        for lnk in shortcut_paths():
            lnk.unlink(missing_ok=True)
            lnk.with_name(OLD_LNK).unlink(missing_ok=True)
    if not opts.no_path:
        set_user_path(drop_path(get_user_path(), str(d / "bin")))
    if not opts.no_registry:
        drop_login()
        unregister()


def uninstall(d: Path, opts: argparse.Namespace, say) -> bool:
    """Remove what install() made, files first; True when this exe runs from `d` and the
    caller must `remove_later(d)` once it has said goodbye."""
    marker = d / MARKER
    if not marker.is_file():
        raise SetupError(
            f"{d} is not a Keepfold install folder (no {MARKER}); nothing was removed."
        )
    if not opts.keep_ai_apps:
        disconnect_apps(d, say)
    retry = (
        f"then uninstall again from Installed apps (or run {EXE} --uninstall in {d}). "
        "Nothing else was removed."
    )
    if busy := end_brains(in_use(d), lambda: in_use(d), d):
        raise SetupError(
            in_use_text(busy)
            + " Close them, "
            + retry
            + " Still running: "
            + "; ".join(f"{path} (process {pid})" for pid, path in busy)
        )
    me = Path(sys.executable).resolve()
    _remove_installed_files(d, me, retry)
    # the files are gone: now the entries that point at them (kept until here, for a retry)
    _remove_entries(d, opts)
    marker.unlink()
    if opts.remove_app_data:  # last: an install that failed above keeps its data for the retry
        home = Path.home() / ".keepfold"
        appdata.remove(home, appdata.config_vault(home), say, backups=opts.remove_backups)
    later = me.parent == d
    if not later:
        try:
            d.rmdir()
        except OSError:  # files Keepfold did not make stay where they are
            say(f"{d} still holds files Keepfold did not make; they were kept.")
    say(f"Keepfold was removed from {d}. {KEPT}")
    return later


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


# ---- the window -----------------------------------------------------------------------------


def ask_close(root, title: str, busy: list, verb: str, d: Path) -> bool:
    """Ask before ending the programs that hold the folder; OK ends exactly those."""
    import tkinter as tk
    from tkinter import ttk

    dlg, ok = tk.Toplevel(root), []
    dlg.title(title)
    dlg.transient(root)
    f = ttk.Frame(dlg, padding=16)
    f.pack(fill="both", expand=True)
    ttk.Label(
        f, text=in_use_text(busy) + f" Close them and {verb}?", wraplength=420, justify="left"
    ).pack(anchor="w")
    row = ttk.Frame(f)
    row.pack(anchor="e", pady=(12, 0))
    ttk.Button(
        row, text=f"Close them and {verb}", command=lambda: (ok.append(1), dlg.destroy())
    ).pack(side="left")
    ttk.Button(row, text="Cancel", command=dlg.destroy).pack(side="left", padx=(8, 0))
    dlg.grab_set()
    root.wait_window(dlg)
    if ok:
        terminate([pid for pid, _ in busy], d)  # install() and uninstall() check again
    return bool(ok)


def ask_app_data(root, title: str, opts: argparse.Namespace) -> None:
    """Two unticked boxes (data, backups) with the sizes; OK sets opts.remove_app_data /
    remove_backups. Closing the window leaves both off."""
    import tkinter as tk
    from tkinter import ttk

    home = Path.home() / ".keepfold"
    rows = [(p, n) for p, n, v in appdata.folders(home, appdata.config_vault(home)) if not v]
    data = sum(n for p, n in rows if p.name != appdata.BACKUPS)
    bak = sum(n for p, n in rows if p.name == appdata.BACKUPS)
    if not rows:
        return
    dlg = tk.Toplevel(root)
    dlg.title(title)
    dlg.transient(root)
    f = ttk.Frame(dlg, padding=16)
    f.pack(fill="both", expand=True)
    a, b = tk.BooleanVar(), tk.BooleanVar()
    ttk.Checkbutton(
        f,
        variable=a,
        text="Also remove Keepfold's data (models, logs, chat copies): " + appdata.human(data),
    ).pack(anchor="w")
    if bak:
        ttk.Checkbutton(
            f,
            variable=b,
            text="Also remove my backups: " + appdata.human(bak) + " (they cannot be recovered)",
        ).pack(anchor="w", pady=(6, 0))
    ttk.Label(f, text="Your vault is never removed.").pack(anchor="w", pady=(6, 0))

    def ok():
        opts.remove_app_data = a.get() or b.get()
        opts.remove_backups = b.get()
        dlg.destroy()

    ttk.Button(f, text="OK", command=ok).pack(anchor="e", pady=(12, 0))
    dlg.grab_set()
    root.wait_window(dlg)


def press_enter(focused, lit) -> None:
    """Enter runs the button that has keyboard focus (ttk buttons answer only Space), else the
    lit one (`lit`, or None)."""
    if focused is not None and focused.winfo_class() == "TButton":
        focused.invoke()
    elif lit:
        lit()


# the redesign's dark tokens (world/tokens.css): frame, field, card, text, rule. "lit" is paper on
# dark (the primary button, the bar, the title); vermilion is the mascot's alone. ok and refresh are
# the green and rose index-tab hues; every state also has a glyph or a word, never colour alone.
NIGHT = {
    "ground": "#0C0C0B",
    "panel": "#1B1917",
    "band": "#2A2723",
    "ink": "#F1ECE2",
    "ink2": "#CFC7B8",
    "ink3": "#A39B8D",
    "lit": "#F1ECE2",
    "rule": "#3D3833",
    "refresh": "#D88FB0",
    "ok": "#8DBF8A",
}
LIT_HOVER, BAND_HOVER, PAPER_INK = "#FAF7F0", "#35312C", "#141414"  # lighter; button text
# the window (install has the About lines too) and the open log, in 96-dpi pixels
SIZE, DETAILS = {"update": (560, 380), "install": (560, 420)}, 190


def icon_path() -> Path | None:
    """Keepfold's .ico: beside the bundled payload (build.py), else the package's own."""
    here = Path(__file__).resolve().parent
    for p in (
        Path(getattr(sys, "_MEIPASS", here)) / "keepfold.ico",
        here.parent / "src" / "keepfold" / "assets" / "keepfold.ico",
    ):
        if p.is_file():
            return p
    return None


def _dpi_aware() -> None:
    """Per-monitor DPI awareness before the Tk root, so text is sharp; older Windows falls
    back to system awareness, anything else to none."""
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except AttributeError, OSError:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except AttributeError, OSError:
            pass


def _dark_title(root) -> None:
    """A dark title bar (DWMWA_USE_IMMERSIVE_DARK_MODE: 20, 19 on early Windows 10)."""
    import ctypes

    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        on = ctypes.c_int(1)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), 4) == 0:
                return
    except AttributeError, OSError:
        pass


def _place(root, w: int, h: int) -> None:
    """Centred, a little above the middle."""
    x, y = (root.winfo_screenwidth() - w) // 2, (root.winfo_screenheight() - h) // 3
    root.geometry(f"{w}x{h}+{x}+{y}")


def _chrome(root, title: str) -> None:
    root.title(title)
    if ico := icon_path():
        try:
            root.iconbitmap(default=str(ico))  # never Tk's feather; dialogs get it too
        except Exception:  # noqa: BLE001 - a broken icon must not stop setup
            pass


def _style(root, c: dict, ui: tuple, px):
    from tkinter import ttk

    st = ttk.Style(root)
    st.theme_use("clam")  # the one built-in theme whose colours can all be set
    st.configure(
        ".",
        background=c["ground"],
        foreground=c["ink"],
        font=ui,
        bordercolor=c["rule"],
        focuscolor=c["ink"],
    )
    # the focus ring: a white border outside, the button's own text colour in the dotted inner box
    for name, bg, fg, hover, inner in (
        ("Lit", c["lit"], PAPER_INK, LIT_HOVER, PAPER_INK),
        ("Quiet", c["band"], c["ink"], BAND_HOVER, c["ink"]),
    ):
        st.configure(
            f"{name}.TButton",
            background=bg,
            foreground=fg,
            padding=(px(16), px(6)),
            bordercolor=bg,
            lightcolor=bg,
            darkcolor=bg,
            focuscolor=inner,
            focusthickness=2,
            relief="flat",
        )
        st.map(
            f"{name}.TButton",
            background=[("pressed", bg), ("active", hover)],
            lightcolor=[("active", hover)],
            darkcolor=[("active", hover)],
            bordercolor=[("focus", "#FFFFFF")],
        )
    st.configure(
        "Link.TButton",
        background=c["ground"],
        foreground=c["ink2"],
        padding=(px(2), px(4)),
        bordercolor=c["ground"],
        lightcolor=c["ground"],
        darkcolor=c["ground"],
        focuscolor=c["ink2"],
        relief="flat",
    )
    st.map("Link.TButton", foreground=[("active", c["lit"])], background=[("active", c["ground"])])
    st.configure(
        "Lit.Horizontal.TProgressbar",
        background=c["lit"],
        troughcolor=c["panel"],
        bordercolor=c["panel"],
        lightcolor=c["lit"],
        darkcolor=c["lit"],
        arrowsize=px(6),
    )  # clam's bar thickness
    st.configure(
        "Failed.Horizontal.TProgressbar",
        background=c["refresh"],
        troughcolor=c["panel"],
        bordercolor=c["panel"],
        lightcolor=c["refresh"],
        darkcolor=c["refresh"],
        arrowsize=px(6),
    )
    st.configure(
        "TEntry",
        fieldbackground=c["panel"],
        foreground=c["ink"],
        insertcolor=c["ink"],
        bordercolor=c["rule"],
        lightcolor=c["panel"],
        darkcolor=c["panel"],
        padding=(px(8), px(5)),
        selectbackground=c["lit"],
        selectforeground=PAPER_INK,
    )
    st.map(
        "TEntry",
        bordercolor=[("disabled", c["rule"]), ("focus", c["lit"])],
        fieldbackground=[("disabled", c["ground"])],
        foreground=[("disabled", c["ink3"])],
    )
    st.configure(
        "Vertical.TScrollbar",
        background=c["band"],
        troughcolor=c["panel"],
        bordercolor=c["panel"],
        arrowcolor=c["ink3"],
        lightcolor=c["band"],
        darkcolor=c["band"],
    )
    # clam greys a disabled scrollbar (a short log) light: keep it dark
    st.map(
        "Vertical.TScrollbar",
        background=[("disabled", c["band"]), ("active", BAND_HOVER)],
        arrowcolor=[("disabled", c["ink3"])],
    )
    return st


def window(opts: argparse.Namespace, say_file) -> int:
    """Install and update in one dark window: the steps, a progress bar with the time, plain
    status words, the log under Show details, and the in-use question and errors inside it."""
    import tkinter as tk
    from tkinter import ttk

    _dpi_aware()
    root = tk.Tk()
    if opts.uninstall:
        return uninstall_window(root, opts, say_file)
    c, mode = NIGHT, "update" if opts.update else "install"
    verb = "updated" if opts.update else "installed"
    try:
        version = version_of(wheel_in(payload_dir()))
    except SetupError:
        version = ""  # install() says what is missing
    _chrome(root, "Updating Keepfold" if opts.update else "Keepfold setup")
    scale = root.winfo_fpixels("1i") / 96

    def px(n: float) -> int:
        return round(n * scale)

    w, h = px(SIZE[mode][0]), px(SIZE[mode][1])
    wrap = px(SIZE[mode][0] - 48)
    root.configure(bg=c["ground"])
    root.resizable(False, False)
    _place(root, w, h)
    ui, small = ("Segoe UI", 10), ("Segoe UI", 9)
    _style(root, c, ui, px)

    def label(parent, text="", fg="ink", font=ui, **kw):
        kw.setdefault("anchor", "w")
        return tk.Label(
            parent,
            text=text,
            bg=kw.pop("bg", c["ground"]),
            fg=c[fg],
            font=font,
            justify="left",
            **kw,
        )

    main_ = tk.Frame(root, bg=c["ground"], width=w, height=h)
    main_.pack(fill="x")
    main_.pack_propagate(False)
    head = tk.Frame(main_, bg=c["ground"])
    head.pack(fill="x", padx=px(24), pady=(px(18), 0))
    label(head, "Keepfold", "lit", ("Segoe UI Semibold", 13)).pack(anchor="w")
    label(
        head,
        ("Updating to " + version if version else "Updating Keepfold")
        if opts.update
        else f"Installing {sp.keepfold(version)}",
        "ink2",
    ).pack(anchor="w")

    foot = tk.Frame(main_, bg=c["ground"])
    foot.pack(side="bottom", fill="x", padx=px(24), pady=(0, px(18)))
    body = tk.Frame(main_, bg=c["ground"])
    body.pack(fill="both", expand=True, padx=px(24), pady=(px(14), px(10)))

    bar_row = tk.Frame(foot, bg=c["ground"])
    bar_row.pack(fill="x")
    bar = ttk.Progressbar(bar_row, style="Lit.Horizontal.TProgressbar", maximum=1000)
    bar.pack(side="left", fill="x", expand=True)
    clock = label(bar_row, "", "ink3", small, width=10, anchor="e")
    clock.pack(side="right", padx=(px(12), 0))
    status = label(foot, "", wraplength=wrap)
    status.pack(fill="x", pady=(px(6), px(10)))
    row = tk.Frame(foot, bg=c["ground"])
    row.pack(fill="x")
    toggle = ttk.Button(row, text="Show details", style="Link.TButton", takefocus=True)
    toggle.pack(side="left")
    actions = tk.Frame(row, bg=c["ground"])
    actions.pack(side="right")

    details = tk.Frame(root, bg=c["ground"])
    log = tk.Text(
        details,
        height=1,
        bg=c["panel"],
        fg=c["ink2"],
        font=("Consolas", 9),
        bd=0,
        highlightthickness=0,
        wrap="word",
        padx=px(8),
        pady=px(6),
        state="disabled",
        insertbackground=c["ink"],
        selectbackground=c["lit"],
        selectforeground=PAPER_INK,
    )
    scroll = ttk.Scrollbar(details, orient="vertical", command=log.yview)
    log.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    log.pack(side="left", fill="both", expand=True)

    def show_details(open_: bool | None = None) -> None:
        open_ = not details.winfo_ismapped() if open_ is None else open_
        if open_:
            details.pack(fill="both", expand=True, padx=px(24), pady=(0, px(18)))
        else:
            details.pack_forget()
        root.geometry(f"{w}x{h + px(DETAILS) * open_}")
        toggle.configure(text="Hide details" if open_ else "Show details")

    toggle.configure(command=show_details)

    # ---- the body: steps, or the in-use question, or the error -----------------------------
    rows: dict = {}
    steps_panel = tk.Frame(body, bg=c["ground"])
    folder = tk.StringVar(value=str(opts.dir))
    entry = ttk.Entry(steps_panel, textvariable=folder)
    if not opts.update:
        label(steps_panel, ABOUT, "ink2", small, wraplength=wrap).pack(fill="x", pady=(0, px(10)))
    for key, text in sp.steps(mode, version):
        r = tk.Frame(steps_panel, bg=c["ground"])
        mark = label(r, "○", "ink3", ("Segoe UI Symbol", 10), width=2)
        mark.pack(side="left")
        name = label(r, text, "ink3")
        name.pack(side="left", fill="x")
        rows[key] = (r, mark, name)
        r.pack(fill="x", pady=px(2))
        if key == "folder":
            entry.pack(fill="x", padx=(px(26), 0), pady=(px(2), px(6)))
    if opts.update:
        rows["close"][0].pack_forget()  # shown only when programs must close
    shown = {"panel": None}

    def swap(panel, expand: bool = True) -> None:
        old = shown["panel"]
        if old is panel:
            return
        if old is steps_panel:
            old.pack_forget()  # kept: it comes back
        elif old is not None:
            old.destroy()
        panel.pack(fill="both" if expand else "x", expand=expand, anchor="n")
        shown["panel"] = panel

    st = {"s": sp.start(mode, version), "failed": False, "t0": None, "t1": None}
    result = {"code": 1}
    lines: queue.Queue = queue.Queue()

    def paint() -> None:
        s, order = st["s"], list(sp.SPANS[mode])
        finished = s.fraction >= 1
        for key, (_, mark, name) in rows.items():
            i, cur = order.index(key), order.index(s.step)
            if i < cur or (i == cur and finished):
                mark.configure(text="✓", fg=c["ok"])
                name.configure(fg=c["ink2"])
            elif i == cur:
                mark.configure(
                    text="✕" if st["failed"] else "◐", fg=c["refresh"] if st["failed"] else c["lit"]
                )
                name.configure(fg=c["ink"])
            else:
                mark.configure(text="○", fg=c["ink3"])
                name.configure(fg=c["ink3"])
        bar["value"] = s.fraction * 1000
        if not st["failed"]:
            status.configure(text=s.status)

    def tick() -> None:
        if st["t0"] is not None:
            clock.configure(text=sp.elapsed((st["t1"] or time.monotonic()) - st["t0"]))
        root.after(500, tick)

    def say(line: str) -> None:
        say_file(line)
        lines.put(line)

    def drain() -> None:
        while not lines.empty():
            line = lines.get()
            log.configure(state="normal")
            log.insert("end", line + "\n")
            log.see("end")
            log.configure(state="disabled")
            st["s"] = sp.progress(st["s"], line)
        paint()

    def pump() -> None:
        drain()
        root.after(100, pump)

    keys = {"enter": None, "esc": None}

    def buttons(items: list, esc=None) -> dict:
        """(text, command, lit) in order; Enter: the focused button, else the lit one."""
        for b in actions.winfo_children():
            b.destroy()
        keys.update(enter=None, esc=esc)
        made = {}
        for text, cmd, lit in items:
            b = made[text] = ttk.Button(
                actions, text=text, command=cmd, style="Lit.TButton" if lit else "Quiet.TButton"
            )
            b.pack(side="left", padx=(px(8), 0))
            if lit:
                keys["enter"] = cmd
                b.focus_set()
        return made

    root.bind("<Return>", lambda _e: press_enter(root.focus_get(), keys["enter"]))
    root.bind("<Escape>", lambda _e: keys["esc"] and keys["esc"]())

    def run_in_thread(fn, then) -> None:
        def go():
            try:
                out = fn()
            except Exception as e:  # noqa: BLE001 - a failed wait or close: the error panel
                say_file(traceback.format_exc())
                root.after(0, finished, f"Something went wrong: {e}")
                return
            root.after(0, then, out)

        threading.Thread(target=go, daemon=True).start()

    # ---- the flow -------------------------------------------------------------------------
    def begin() -> None:
        if not opts.update:
            opts.dir = Path(folder.get()).expanduser().resolve()
            entry.configure(state="disabled")
            root.focus_set()  # off the field, so its amber focus ring goes
        st.update(failed=False, t0=st["t0"] or time.monotonic(), t1=None)
        swap(steps_panel)
        buttons([])
        if opts.update and opts.wait_pid and not st.get("waited"):
            st["waited"] = True
            say(f"waiting for process {opts.wait_pid} (the Keepfold app) to exit")
            run_in_thread(wait_app, lambda _: check_busy())
        else:
            check_busy()

    def wait_app() -> None:
        wait_pid(opts.wait_pid)
        for _ in range(10):  # its launcher, bin\keepfold-app.exe, exits a moment later
            if not in_use(opts.dir):
                break
            time.sleep(0.3)

    def check_busy() -> None:
        if busy := end_brains(
            in_use_all(opts.dir), lambda: in_use_all(opts.dir), *folders(opts.dir)
        ):
            ask_busy(busy)
        else:
            go()

    def ask_busy(busy: list) -> None:
        panel = tk.Frame(body, bg=c["ground"])
        label(panel, "Keepfold is in use. These programs must close first:").pack(fill="x")
        for group in sp.group_in_use(busy, parents()):
            label(panel, group, "ink2").pack(fill="x", padx=(px(16), 0), pady=(px(4), 0))
        swap(panel)
        st["t1"] = time.monotonic()
        st["s"] = st["s"]._replace(status="Nothing is closed until you choose.")

        def close_them() -> None:
            st["t1"] = None
            swap(steps_panel)
            if "close" in rows:
                rows["close"][0].pack(fill="x", pady=px(2), before=rows["install"][0])
            buttons([])
            n = len(busy)
            say(
                f"closing {n} program{'s' * (n != 1)} that use Keepfold: "
                + "; ".join(f"{path} (process {pid})" for pid, path in busy)
            )
            # only those still running from the folder; install() checks again
            run_in_thread(
                lambda: terminate([pid for pid, _ in busy], *folders(opts.dir)), lambda _: go()
            )

        def cancel() -> None:
            swap(steps_panel)
            st["s"] = st["s"]._replace(status=f"Keepfold was not {verb}.")
            paint()
            if not opts.update:
                entry.configure(state="normal")
            buttons(
                [
                    ("Update" if opts.update else "Install", begin, True),
                    ("Close", root.destroy, False),
                ],
                esc=root.destroy,
            )

        buttons(
            [("Close them and continue", close_them, True), ("Cancel", cancel, False)], esc=cancel
        )

    def go() -> None:
        def work():
            try:
                st["moved"] = install(opts.dir, opts, say)
            except SetupError as e:
                return str(e)
            except Exception as e:  # noqa: BLE001
                say_file(traceback.format_exc())
                return f"Something went wrong: {e}"
            return None

        run_in_thread(work, finished)

    def finished(err: str | None) -> None:
        drain()  # the lines install() said before it returned
        st["t1"] = time.monotonic()
        if err:
            return failed(err)
        result["code"] = 0
        if (moved := st.get("moved")) and moved[0]:
            return moved_note(moved)
        if opts.update:
            start_app(opts.dir)
            say("opened the Keepfold app")
            buttons([("Close", root.destroy, True)], esc=root.destroy)
            root.after(3000, root.destroy)
        else:
            buttons(
                [("Open Keepfold", open_app, True), ("Close", root.destroy, False)],
                esc=root.destroy,
            )

    def moved_note(moved: tuple) -> None:
        """Installed, but the Cortex data did not move: 2 (an old Cortex holds files) can be
        retried here, 1 points at keepfold doctor."""
        st["s"] = st["s"]._replace(status=moved_text(*moved))
        paint()
        if moved[0] == 2:
            buttons([("Retry", retry, True), ("Close", root.destroy, False)], esc=root.destroy)
        else:
            buttons(
                [("Open Keepfold", open_app, True), ("Close", root.destroy, False)],
                esc=root.destroy,
            )

    def retry() -> None:
        buttons([])

        def after(moved: tuple) -> None:
            drain()
            if moved[0]:
                return moved_note(moved)
            st["s"] = st["s"]._replace(status=f"Keepfold is {verb}.")
            paint()
            buttons(
                [("Open Keepfold", open_app, True), ("Close", root.destroy, False)],
                esc=root.destroy,
            )

        run_in_thread(lambda: migrate(opts.dir, say)[0], after)

    def failed(err: str) -> None:
        st["failed"] = True
        paint()
        status.configure(text="")
        panel = tk.Frame(body, bg=c["panel"])
        tk.Frame(panel, bg=c["refresh"], width=px(3)).pack(side="left", fill="y")
        inner = tk.Frame(panel, bg=c["panel"])
        inner.pack(side="left", fill="both", expand=True, padx=px(14), pady=px(12))
        label(
            inner, f"Keepfold was not {verb}.", "refresh", ("Segoe UI Semibold", 10), bg=c["panel"]
        ).pack(fill="x")
        label(inner, err, "ink", bg=c["panel"], wraplength=wrap - px(34)).pack(
            fill="x", pady=(px(4), 0)
        )
        label(
            inner,
            f"The full log is at {LOG}",
            "ink3",
            small,
            bg=c["panel"],
            wraplength=wrap - px(34),
        ).pack(fill="x", pady=(px(6), 0))
        swap(panel, expand=False)
        bar.configure(style="Failed.Horizontal.TProgressbar")
        made: dict = {}

        def copy_log() -> None:
            try:
                text = LOG.read_text(encoding="utf-8")
            except OSError:
                text = log.get("1.0", "end")
            root.clipboard_clear()
            root.clipboard_append(text)
            made["Copy log"].configure(text="Copied")

        def again() -> None:  # a folder that cannot hold Keepfold: pick another one
            entry.configure(state="normal")
            st["s"] = sp.start(mode, version)
            st.update(failed=False, t0=None, t1=None)
            clock.configure(text="")
            bar.configure(style="Lit.Horizontal.TProgressbar")
            swap(steps_panel)
            paint()
            buttons([("Install", begin, True), ("Cancel", root.destroy, False)], esc=root.destroy)
            entry.focus_set()

        items = [("Try again", again, True)] if not opts.update else []
        items += [("Copy log", copy_log, False), ("Close", root.destroy, opts.update)]
        made.update(buttons(items, esc=root.destroy))

    def open_app() -> None:
        start_app(opts.dir)
        root.destroy()

    swap(steps_panel)
    paint()
    if opts.update:
        root.after(200, begin)
    else:
        buttons([("Install", begin, True), ("Cancel", root.destroy, False)], esc=root.destroy)
        entry.focus_set()
        entry.icursor("end")
    _dark_title(root)
    pump()
    tick()
    root.mainloop()
    return result["code"]


def uninstall_window(root, opts: argparse.Namespace, say_file) -> int:
    """Uninstall keeps Windows' own questions (message boxes), with Keepfold's icon."""
    from tkinter import messagebox

    root.withdraw()
    _chrome(root, "Uninstall Keepfold")
    t = "Uninstall Keepfold"
    if not messagebox.askyesno(
        t,
        f"Remove Keepfold from {opts.dir}?\n\n"
        "Your vault (your notes) and your settings in ~/.keepfold "
        "are kept.",
    ):
        return 1
    if not opts.keep_ai_apps:
        opts.keep_ai_apps = not messagebox.askyesno(
            t,
            "Also remove Keepfold from Claude and other AI apps?\n\nYes is best: without "
            "Keepfold installed, they would show a Keepfold error each time they start.",
        )
    if not opts.remove_app_data:
        ask_app_data(root, t, opts)
    try:
        busy = end_brains(in_use(opts.dir), lambda: in_use(opts.dir), opts.dir)
        if busy and not ask_close(root, t, busy, "uninstall", opts.dir):
            return 1
        later = uninstall(opts.dir, opts, say_file)
    except Exception as e:  # noqa: BLE001
        say_file(traceback.format_exc())
        messagebox.showerror(t, f"{e}\n\nThe full log is at {LOG}")
        return 1
    messagebox.showinfo(t, f"Keepfold was removed.\n\n{KEPT}")
    if later:  # after the message: this exe exits right away, so cmd can delete it
        remove_later(opts.dir)
    return 0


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
