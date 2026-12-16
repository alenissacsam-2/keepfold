"""What starts the browse receiver at login: a Run value on Windows, a LaunchAgent on macOS,
a systemd user unit or an XDG autostart entry on Linux. Builds the entry and the command that
shows it; `keepfold.app.actions` writes it. `run_get`, `run_set` and `run_delete` are the one
place the Windows registry is touched."""

from __future__ import annotations

import os
import plistlib
import re
import shlex
import sys
from pathlib import Path

__all__ = [
    "LOGIN_TASK",
    "LOGIN_ID",
    "login_task",
    "RUN_KEY",
    "test_copy",
    "_no_test_copy",
    "run_get",
    "run_set",
    "run_delete",
    "receiver_exe",
    "login_is_for",
    "login_command",
    "_systemd",
    "login_file",
    "login_text",
    "render_login",
    "login_commands",
    "login_shown",
]


LOGIN_TASK = "Keepfold browse receiver"
LOGIN_ID = "keepfold-browse-receiver"  # LaunchAgent label, unit and .desktop name


def login_task() -> dict:
    """The entry that starts the receiver at login: a value under HKCU's Run key on Windows,
    else the file `login_file()` names."""
    if (f := login_file()) is not None:
        return {"supported": True, "exists": f.is_file()}
    return {"supported": True, "exists": run_get() is not None}


# Windows: HKCU ...\Run starts the no-console `keepfold-receiver` at login. It replaced a Task
# Scheduler entry (LOGIN_TASK) that opened a console and stopped on battery; `actions.login`
# and the uninstaller delete that old task. The desktop app's Start with Windows is another value
# under the same key (desktop.AUTOSTART).
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def test_copy() -> bool:
    """Whether this Keepfold runs with a home folder that is not the signed-in user's profile (a
    test, screenshot or demo copy with USERPROFILE moved to a temp folder): such a copy never
    changes the Windows settings the real install owns (the Run values, Task Scheduler)."""
    if sys.platform != "win32":
        return False
    try:  # set by Windows at sign-in, whatever this process's environment says
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Volatile Environment") as k:
            real = winreg.QueryValueEx(k, "USERPROFILE")[0]
    except ImportError, OSError:
        return False
    return os.path.normcase(os.path.realpath(real)) != os.path.normcase(
        os.path.realpath(Path.home())
    )


def _no_test_copy() -> None:
    """Raise OSError in a test copy: it never changes the real install's start-up settings."""
    if test_copy():
        raise OSError(
            "this copy of Keepfold runs with a test home folder, so it leaves Windows' "
            "start-up settings alone"
        )


def run_get(name: str = LOGIN_TASK) -> str | None:  # tests replace run_get/set/delete (conftest)
    """The Windows Run value `name`, or None. Tests replace run_get, run_set and run_delete."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def run_set(value: str, name: str = LOGIN_TASK) -> None:
    """Set the Windows Run value `name` (not in a test copy)."""
    _no_test_copy()
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)


def run_delete(name: str = LOGIN_TASK) -> None:
    """Delete the Windows Run value `name` (not in a test copy); fine when it is not there."""
    _no_test_copy()
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
    except FileNotFoundError:
        pass


def receiver_exe() -> str:
    """`keepfold-receiver.exe` (no console) beside `keepfold.exe`; the console `keepfold` when it is
    missing (shortcut: a dev venv without the gui script; reinstall the tool to get it)."""
    from keepfold import clients

    keepfold = Path(clients.keepfold_command())
    gui = keepfold.with_name("keepfold-receiver" + keepfold.suffix)
    return str(gui) if gui.is_file() else str(keepfold)


def login_is_for(root: Path) -> bool:
    """Whether the entry that starts the receiver at login is the one this Keepfold made for
    `root` (the same receiver and vault): only then may a vault move re-point it. Another
    install's entry, or one a test copy of Keepfold did not make, is left alone."""
    if (f := login_file()) is not None:
        try:
            return f.read_text(encoding="utf-8") == login_text(root)
        except OSError:
            return False
    return run_get() == login_command(root)


def login_command(root: Path) -> str:
    """The Run value: the receiver for `root`, as `keepfold browse serve --vault <root>` runs."""
    exe = receiver_exe()
    serve = "" if Path(exe).stem == "keepfold-receiver" else " browse serve"
    return f'"{exe}"{serve} --vault "{root}"'


def _systemd() -> bool:  # tests replace this; sd_booted()'s own test
    """Whether systemd runs this computer (tests replace it)."""
    return Path("/run/systemd/system").is_dir()


def login_file() -> Path | None:
    """Start at login outside Windows (None there): a macOS LaunchAgent, a systemd user unit,
    or an XDG autostart entry when there is no systemd. Untested on a real Mac."""
    if sys.platform == "win32":
        return None
    if sys.platform == "darwin":
        return Path.home() / "Library" / "LaunchAgents" / f"{LOGIN_ID}.plist"
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return (
        xdg / "systemd" / "user" / f"{LOGIN_ID}.service"
        if _systemd()
        else xdg / "autostart" / f"{LOGIN_ID}.desktop"
    )


def login_text(root: Path) -> str:
    """`login_file()`'s content: it runs `keepfold browse serve --vault <root>` at login."""
    from keepfold import clients

    args = [clients.keepfold_command(), "browse", "serve", "--vault", str(root)]
    if any(re.search(r"[\x00-\x1f\x7f]", a) for a in args):  # a newline would add a directive
        raise ValueError(
            "Start at login is not offered for a notes folder path holding a line "
            "break or another control character; move the notes folder to a "
            "plainer location."
        )
    kind = login_file().suffix
    return render_login(kind, LOGIN_ID if kind == ".plist" else LOGIN_TASK, args)


def render_login(kind: str, label: str, args: list[str]) -> str:
    """A login entry that runs `args`: a LaunchAgent (kind `.plist`, `label` its Label), a
    systemd user unit (`.service`) or an XDG autostart entry (`.desktop`), `label` their name.
    The desktop app's Start at login (desktop.set_autostart) writes these too."""
    if any(re.search(r"[\x00-\x1f\x7f]", a) for a in args):  # a newline would add a directive
        raise ValueError(
            "Start at login is not offered for a path holding a line break or "
            "another control character; move it to a plainer folder."
        )
    if kind == ".plist":  # plistlib escapes &, < and > as XML
        return plistlib.dumps({"Label": label, "ProgramArguments": args, "RunAtLoad": True}).decode(
            "utf-8"
        )
    if kind == ".service":  # systemd quoting: \ and " escaped, % and $ doubled (expansions)
        cmd = " ".join(
            '"'
            + a.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
            + '"'
            for a in args
        )
        return (
            f"[Unit]\nDescription={label}\n\n[Service]\nExecStart={cmd}\n\n"
            "[Install]\nWantedBy=default.target\n"
        )
    # Desktop Entry spec: \ " ` $ escaped inside quotes, then every \ doubled, % doubled
    cmd = " ".join(
        '"' + re.sub(r'([\\"`$])', r"\\\1", a).replace("\\", "\\\\").replace("%", "%%") + '"'
        for a in args
    )
    return f"[Desktop Entry]\nType=Application\nName={label}\nExec={cmd}\nNoDisplay=true\n"


def login_commands(on: bool) -> list[list[str]]:
    """What runs after `login_file()` is written (on) or before it is deleted (off)."""
    f = login_file()
    if f.suffix == ".plist":
        return [["launchctl", "load" if on else "unload", "-w", str(f)]]
    if f.suffix == ".service":
        return ([["systemctl", "--user", "daemon-reload"]] if on else []) + [
            ["systemctl", "--user", "enable" if on else "disable", f.name]
        ]
    return []


def login_shown(root: Path) -> str:
    """The exact command, or the file and its commands, the page shows before the click."""
    if (f := login_file()) is None:
        return f'Adds "{LOGIN_TASK}" under HKCU\\{RUN_KEY}:\n{login_command(root)}'
    try:
        text = login_text(root)
    except ValueError as e:
        return str(e)
    return "\n".join(
        [
            f"Writes {f}:",
            text.rstrip(),
            *("Then runs: " + shlex.join(c) for c in login_commands(True)),
        ]
    )
