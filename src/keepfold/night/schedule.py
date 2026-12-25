"""The night pass run by the operating system's own scheduler, so it runs with the app closed:
`keepfold night run --all` once a day, headless, as the signed-in user (no admin rights).

One entry per platform: a Task Scheduler task (Windows), a LaunchAgent (macOS), a systemd user
timer (Linux with systemd) or a crontab line (Linux without). `enable` writes it, `disable`
takes out all of it (files, task or line), so nothing stays behind. Only `schtasks`, `launchctl`,
`systemctl` and `crontab` run, through `_run` (tests replace it: nothing is ever registered)."""

from __future__ import annotations

import os
import plistlib
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from keepfold import atomic

__all__ = ["TASK", "UNIT", "kind", "parse_time", "command", "shown", "enable", "disable", "status"]

TASK = "Keepfold night pass"  # the Task Scheduler name
UNIT = "keepfold-night"  # the LaunchAgent label, the systemd unit names and the cron marker
DEFAULT_AT = "03:00"
_TR_MAX = 261  # schtasks /TR takes at most this many characters
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_TIME = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)")


def _run(args: list[str], timeout: float = 30) -> tuple[bool, str]:  # tests replace this
    """Run a scheduler command; (ok, its output)."""
    from keepfold._proc import NO_WINDOW

    try:
        r = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    return r.returncode == 0, (r.stdout + r.stderr).strip()[-1000:]


def kind() -> str:
    """Which scheduler this computer uses."""
    if sys.platform == "win32":
        return "schtasks"
    if sys.platform == "darwin":
        return "launchd"
    return "systemd" if Path("/run/systemd/system").is_dir() else "cron"


def parse_time(text: str) -> tuple[int, int]:
    """(hour, minute) of a 24-hour `HH:MM`; ValueError otherwise."""
    m = _TIME.fullmatch(text.strip())
    if not m:
        raise ValueError(f"The time {text!r} is not HH:MM in 24 hours, for example 03:00.")
    return int(m[1]), int(m[2])


def command(root: Path) -> list[str]:
    """What the scheduler runs: every night pass once, headless, for the vault `root`."""
    from keepfold import clients

    args = [clients.mcp_command(), "night", "run", "--all", "--vault", str(root)]
    if any(_CONTROL.search(a) for a in args):  # a line break would add a directive
        raise ValueError("The notes folder path holds a control character; move it elsewhere.")
    return args


def _config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def _files() -> list[Path]:
    """The files `enable` writes (none for schtasks and cron)."""
    k = kind()
    if k == "launchd":
        return [Path.home() / "Library" / "LaunchAgents" / f"{UNIT}.plist"]
    if k == "systemd":
        d = _config_dir() / "systemd" / "user"
        return [d / f"{UNIT}.service", d / f"{UNIT}.timer"]
    return []


def _sd_quote(arg: str) -> str:
    """One systemd ExecStart word: \\ and " escaped, % and $ doubled (they are expansions)."""
    esc = arg.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    return f'"{esc}"'


def _texts(args: list[str], at: tuple[int, int]) -> list[str]:
    """The content of each of `_files()`, in that order."""
    if kind() not in ("launchd", "systemd"):
        return []
    hour, minute = at
    if kind() == "launchd":
        cal = {"Hour": hour, "Minute": minute}
        return [
            plistlib.dumps(
                {"Label": UNIT, "ProgramArguments": args, "StartCalendarInterval": cal}
            ).decode("utf-8")
        ]
    exec_start = " ".join(_sd_quote(a) for a in args)
    return [
        f"[Unit]\nDescription={TASK}\n\n[Service]\nType=oneshot\nExecStart={exec_start}\n",
        f"[Unit]\nDescription={TASK}, daily\n\n[Timer]\n"
        f"OnCalendar=*-*-* {hour:02d}:{minute:02d}:00\n"
        "Persistent=true\n\n[Install]\nWantedBy=timers.target\n",
    ]


def _schtasks_create(args: list[str], at: tuple[int, int]) -> list[str]:
    line = subprocess.list2cmdline(args)
    if len(line) > _TR_MAX:
        raise ValueError(
            f"The command is {len(line)} characters; Task Scheduler takes {_TR_MAX}. "
            "Use a shorter notes folder path."
        )
    return [
        "schtasks",
        "/Create",
        "/F",
        "/SC",
        "DAILY",
        "/ST",
        f"{at[0]:02d}:{at[1]:02d}",
        "/TN",
        TASK,
        "/TR",
        line,
    ]


def _cron_line(args: list[str], at: tuple[int, int]) -> str:
    return f"{at[1]} {at[0]} * * * {shlex.join(args)} # {UNIT}"


def _commands(on: bool, args: list[str], at: tuple[int, int]) -> list[list[str]]:
    """The scheduler commands that run after the files are written (on) or before they go."""
    k, plist = kind(), (_files() or [None])[0]
    if k == "schtasks":
        return [_schtasks_create(args, at)] if on else [["schtasks", "/Delete", "/F", "/TN", TASK]]
    if k == "launchd":
        return [["launchctl", "load" if on else "unload", "-w", str(plist)]]
    if k == "systemd":
        timer = f"{UNIT}.timer"
        return [["systemctl", "--user", "daemon-reload"]] * on + [
            ["systemctl", "--user", "enable" if on else "disable", "--now", timer]
        ]
    return []


def shown(root: Path, at: str = DEFAULT_AT) -> str:
    """What `enable` would write and run, for a dry run."""
    args, when = command(root), parse_time(at)
    out = [f"Writes {f}:\n{t.rstrip()}" for f, t in zip(_files(), _texts(args, when), strict=True)]
    if kind() == "cron":
        out.append("Adds this line to your crontab:\n" + _cron_line(args, when))
    return "\n".join([*out, *("Then runs: " + shlex.join(c) for c in _commands(True, args, when))])


def _crontab() -> list[str] | None:
    """The user's crontab lines; None when `crontab` cannot be read (no crontab yet reads as [])."""
    ok, out = _run(["crontab", "-l"])
    if ok:
        return out.splitlines()
    return [] if "no crontab" in out.lower() else None


def _crontab_set(lines: list[str]) -> None:
    """Install `lines` as the crontab (from a temp file: `crontab FILE`); OSError when it fails."""
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "crontab"
        f.write_bytes(("\n".join(lines) + "\n").encode())
        ok, out = _run(["crontab", str(f)])
    if not ok:
        raise OSError(f"crontab failed: {out}")


def _cron_edit(add: str | None) -> None:
    """Take Keepfold's line out of the crontab and put `add` in its place (None: only take out)."""
    lines = _crontab()
    if lines is None:
        raise OSError("The crontab cannot be read, so Keepfold left it alone.")
    kept = [ln for ln in lines if not ln.endswith(f"# {UNIT}")]
    if kept != lines or add:
        _crontab_set(kept + ([add] if add else []))


def _must(cmds: list[list[str]]) -> None:
    for c in cmds:
        ok, out = _run(c)
        if not ok:
            raise OSError(f"{c[0]} failed: {out}")


def enable(root: Path, at: str = DEFAULT_AT) -> None:
    """Register the daily run at `at` (`HH:MM`, local time); replaces an earlier entry.
    ValueError for a bad time or path, OSError when the scheduler refuses."""
    args, when = command(root), parse_time(at)
    if kind() == "cron":
        _cron_edit(_cron_line(args, when))
        return
    for f, t in zip(_files(), _texts(args, when), strict=True):
        f.parent.mkdir(parents=True, exist_ok=True)
        atomic.replace(f, t)  # no backup marker beside it: `disable` leaves nothing
    _must(_commands(True, args, when))


def disable() -> None:
    """Take the daily run out: the entry first, then its files. Fine when none exists."""
    if kind() == "cron":
        _cron_edit(None)
        return
    for c in _commands(False, [], (0, 0)):
        _run(c)  # best effort: the entry may already be gone
    for f in _files():
        f.unlink(missing_ok=True)
    if kind() == "systemd":
        _run(["systemctl", "--user", "daemon-reload"])


def status() -> dict:
    """{"on": whether the entry exists, "kind": the scheduler}."""
    k = kind()
    if k == "schtasks":
        on = _run(["schtasks", "/Query", "/TN", TASK])[0]
    elif k == "cron":
        on = any(ln.endswith(f"# {UNIT}") for ln in _crontab() or [])
    else:
        on = all(f.is_file() for f in _files())
    return {"on": on, "kind": k}
