"""Install and update: copy the payload (uv, the wheel, the pins) into the install folder, run
`uv tool install` there, make Keepfold.exe, then the PATH entry, shortcuts and Apps & Features
entry; over a Cortex install also migrate it and retire it.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import urllib.request
from pathlib import Path

import app_exe
import setup_errors
from setup_acl import lock_down
from setup_cortex import migrate, retire_old
from setup_delete import force_writable
from setup_locations import old_install, payload_dir
from setup_names import EXE, MARKER, OLD_EXE, OLD_MARKER, PYTHON, SetupError
from setup_processes import end_brains, folders, in_use_all, in_use_text, run
from setup_registry import get_user_path, make_shortcuts, merge_path, register, set_user_path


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
        if setup_errors.has_cause(str(e)):  # the plain cause is already in it
            raise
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


def drop_old_files(d: Path, me: Path, say, *, setup: bool) -> None:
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
                shutil.rmtree(p, onexc=force_writable)
            say(f"removed the old Python {p.name}")
        except OSError as e:
            say(
                f"warning: the old Python {p.name} is in use, so it stays until the next "
                f"update ({e})."
            )
