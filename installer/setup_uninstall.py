"""Uninstall: takes Keepfold out of the AI apps, ends the programs that hold the folder, deletes
only what install made (never the vault or ~/.keepfold), then the entries that pointed at it.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from setup_appdata import appdata
from setup_delete import _delete
from setup_names import EXE, KEPT, MARKER, OLD_EXE, OLD_LNK, SetupError
from setup_processes import child_env, end_brains, in_use, in_use_text, run
from setup_registry import (
    drop_login,
    drop_path,
    get_user_path,
    set_user_path,
    shortcut_paths,
    unregister,
)

INSTALLED = ("bin", "tools", "python", "cache", "uv.exe", "constraints.txt", EXE, OLD_EXE)


def installed_items(d: Path) -> list[Path]:
    """What install() put in `d` (uninstall deletes these and nothing else), marker aside."""
    return [
        p
        for p in d.iterdir()
        if p.name in INSTALLED or (p.name.startswith("keepfold-") and p.suffix == ".whl")
    ]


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
