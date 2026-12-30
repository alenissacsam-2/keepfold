"""Finding and running git for the vault: the `git:` choice in config.yaml, where git is installed
(PATH, the Windows registry, the macOS Command Line Tools check), the options that switch hooks
and fsmonitor off, and `_run_git`, the one place git is started, with a timeout and UTF-8 I/O."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

from keepfold import kfhome
from keepfold._proc import NO_WINDOW

__all__ = (
    "log",
    "git_choice",
    "GIT_TIMEOUT_S",
    "_registry_path",
    "extra_path",
    "_clt_found",
    "_clt_ok",
    "git_exe",
    "no_hooks",
    "_run_git",
    "_git",
    "_gitz",
)


log = logging.getLogger("keepfold.session")  # one name for the whole package, as before the split


def git_choice(config: dict | None = None) -> tuple[bool, bool]:
    """`git:` in ~/.keepfold/config.yaml as (enabled, private_browsing). enabled (default true):
    Keepfold keeps the vault's history in git. private_browsing (default false): browse/private/
    is committed too, and only counts while enabled. Anything but a real true/false is its
    default."""
    from keepfold import taint

    g = (taint.config() if config is None else config).get("git")
    g = g if isinstance(g, dict) else {}
    on = g.get("enabled") is not False
    return on, on and g.get("private_browsing") is True


GIT_TIMEOUT_S = 60  # a hung git (pinentry, a hook, antivirus) must not hold the vault lock


def _registry_path() -> str:
    """PATH as the registry holds it now (user, then machine): an install after this process
    started (winget's Git) is on it, though not on os.environ's copy. Empty off Windows."""
    if sys.platform != "win32":
        return ""
    import winreg

    out = []
    for hive, key in (
        (winreg.HKEY_CURRENT_USER, "Environment"),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
        ),
    ):
        try:
            with winreg.OpenKey(hive, key) as k:
                out.append(os.path.expandvars(str(winreg.QueryValueEx(k, "Path")[0])))
        except OSError:
            continue
    return os.pathsep.join(out)


def extra_path() -> str:
    """Folders to append to PATH: on Windows the registry's PATH now; on macOS and Linux the
    folders a Dock- or app-menu-launched app's bare PATH misses (Homebrew, ~/.local/bin, ...)."""
    if sys.platform == "win32":
        return _registry_path()
    home = Path.home()
    if sys.platform == "darwin":
        dirs = [
            "/opt/homebrew/bin",
            "/usr/local/bin",
            str(home / ".local/bin"),
            str(home / ".npm-global/bin"),
            "/Library/Developer/CommandLineTools/usr/bin",
        ]
    else:
        dirs = [str(home / ".local/bin")]
    return os.pathsep.join(dirs)


_clt_found = False  # only True is kept: a missing install is checked again, so one is noticed


def _clt_ok() -> bool:  # tests replace this: never the real xcode-select
    """macOS: the Command Line Tools are installed (else /usr/bin/git is only Apple's stub)."""
    global _clt_found
    if not _clt_found:
        from keepfold import ai_apps

        _clt_found = ai_apps._run(["xcode-select", "-p"], timeout=5)[0]
    return _clt_found


def git_exe() -> str | None:
    """git on PATH, else where Git for Windows installs it (machine or user scope), else on
    PATH as the registry has it now: a git installed while Keepfold runs is found at once.
    Off Windows, else in `extra_path`; macOS's /usr/bin/git stub without the Command Line
    Tools is no git."""
    if sys.platform != "win32":
        found = shutil.which("git")
        if sys.platform == "darwin" and found == "/usr/bin/git" and not _clt_ok():
            found = None  # the stub comes first on a Dock-launched app's PATH
        return found or shutil.which("git", path=extra_path())
    if found := shutil.which("git"):
        return found
    dirs = [
        str(Path(base, *sub, "Git", "cmd"))
        for base, sub in (
            (os.environ.get("ProgramFiles"), ()),
            (os.environ.get("LOCALAPPDATA"), ("Programs",)),
        )
        if base
    ]
    dirs += extra_path().split(os.pathsep)
    return shutil.which("git", path=os.pathsep.join(d for d in dirs if d.strip()))


def no_hooks() -> list[str]:
    """git options that run no hook and no fsmonitor a vault or a scanned repo plants: hooks are
    looked for in a folder Keepfold never makes, in ~/.keepfold, which only the owner can write
    (an empty core.hooksPath would mean the drive's root folder)."""
    return [
        "-c",
        f"core.hooksPath={kfhome.home() / 'no-hooks'}",
        "-c",
        "core.fsmonitor=false",
    ]


def _run_git(cmd: list[str], input: str | None = None) -> subprocess.CompletedProcess:
    """git with UTF-8 I/O, no hooks and no fsmonitor (`no_hooks`); a timeout comes back as a
    failed run (returncode 1), with a warning. `cmd[0]` "git" becomes the git `git_exe` finds."""
    cmd = [git_exe() or cmd[0], *no_hooks(), *cmd[1:]]
    try:
        return subprocess.run(
            cmd,
            input=input,
            # An inherited stdin is the caller's pipe (an MCP or peer process blocked reading
            # it): on Windows git then waits on that handle until the 60 s timeout.
            **({"stdin": subprocess.DEVNULL} if input is None else {}),
            capture_output=True,
            encoding="utf-8",
            timeout=GIT_TIMEOUT_S,
            creationflags=NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        log.warning("vault git timed out after %d s: %s", GIT_TIMEOUT_S, " ".join(cmd[1:]))
        return subprocess.CompletedProcess(cmd, 1, "", f"git timed out after {GIT_TIMEOUT_S} s")


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return _run_git(["git", "-C", str(root), *args])


def _gitz(root, *args: str, input: str | None = None) -> subprocess.CompletedProcess:
    """git with UTF-8 I/O and literal pathspecs: file names are data, never globs."""
    return _run_git(["git", "--literal-pathspecs", "-C", str(root), *args], input=input)
