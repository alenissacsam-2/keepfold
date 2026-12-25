"""The night pass run by the operating system's scheduler: the entry per platform, what `on`
writes and runs, `off` leaving nothing behind. Scheduler commands are recorded, never run."""

import plistlib
import shlex
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from keepfold.cli import app
from keepfold.night import schedule

pytestmark = pytest.mark.usefixtures("home")

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    return root


class Calls(list):
    """The recorded commands, with the fake crontab on `.cron`."""


@pytest.fixture
def ran(monkeypatch):
    """Every scheduler command, recorded; a fake crontab for `crontab -l` / `crontab FILE`."""
    calls, cron = Calls(), {"text": None}

    def fake(args, timeout=30):
        calls.append(args)
        if args[:2] == ["crontab", "-l"]:
            if cron["text"] is None:
                return False, "no crontab for me"
            return True, cron["text"]
        if args[0] == "crontab":
            cron["text"] = Path(args[1]).read_text(encoding="utf-8")
        return True, ""

    monkeypatch.setattr(schedule, "_run", fake)
    monkeypatch.setattr(
        schedule, "command", lambda root: ["/bin/keepfold", "night", "run", "--vault", str(root)]
    )
    calls.cron = cron
    return calls


def platform(monkeypatch, name):
    monkeypatch.setattr(schedule, "kind", lambda: name)
    monkeypatch.setattr(schedule, "_config_dir", lambda: Path.home() / ".config")


@pytest.mark.parametrize("text", ["3:00", "03:00", "23:59", "00:00"])
def test_parse_time_accepts(text):
    assert schedule.parse_time(text) == tuple(int(x) for x in text.split(":"))


@pytest.mark.parametrize("text", ["24:00", "03:60", "3", "noon", "03:00:00", ""])
def test_parse_time_refuses(text):
    with pytest.raises(ValueError, match="HH:MM"):
        schedule.parse_time(text)


def test_command_refuses_a_control_character(tmp_path):
    with pytest.raises(ValueError, match="control"):
        schedule.command(tmp_path / "a\nb")


def test_windows_task(monkeypatch, ran, vault):
    platform(monkeypatch, "schtasks")
    schedule.enable(vault, "04:30")
    create = ran[0]
    assert create[:6] == ["schtasks", "/Create", "/F", "/SC", "DAILY", "/ST"]
    assert create[6] == "04:30" and create[8] == schedule.TASK
    assert "night run" in create[-1] and str(vault) in create[-1]
    schedule.disable()
    assert ran[-1] == ["schtasks", "/Delete", "/F", "/TN", schedule.TASK]


def test_windows_task_command_too_long(monkeypatch, ran, tmp_path):
    platform(monkeypatch, "schtasks")
    with pytest.raises(ValueError, match="261"):
        schedule.enable(tmp_path / ("x" * 300))
    assert ran == []


def test_windows_status_follows_query(monkeypatch, ran):
    platform(monkeypatch, "schtasks")
    assert schedule.status() == {"on": True, "kind": "schtasks"}
    monkeypatch.setattr(schedule, "_run", lambda a, timeout=30: (False, "not found"))
    assert schedule.status()["on"] is False


def test_launchd_plist_and_off(monkeypatch, ran, vault):
    platform(monkeypatch, "launchd")
    schedule.enable(vault, "02:15")
    (plist,) = schedule._files()
    data = plistlib.loads(plist.read_bytes())
    assert data["Label"] == schedule.UNIT
    assert data["StartCalendarInterval"] == {"Hour": 2, "Minute": 15}
    assert data["ProgramArguments"][-1] == str(vault)
    assert ran == [["launchctl", "load", "-w", str(plist)]]
    assert schedule.status()["on"]
    schedule.disable()
    assert not plist.exists() and not schedule.status()["on"]
    assert ran[-1] == ["launchctl", "unload", "-w", str(plist)]


def test_systemd_units_and_off_leave_nothing(monkeypatch, ran, vault):
    platform(monkeypatch, "systemd")
    schedule.enable(vault)
    service, timer = schedule._files()
    assert "ExecStart=" in service.read_text(encoding="utf-8")
    assert "OnCalendar=*-*-* 03:00:00" in timer.read_text(encoding="utf-8")
    assert ["systemctl", "--user", "enable", "--now", "keepfold-night.timer"] in ran
    assert schedule.status()["on"]
    schedule.disable()
    assert list(service.parent.iterdir()) == []  # no unit, no backup marker, no temp file
    assert ran[-1] == ["systemctl", "--user", "daemon-reload"]


def test_systemd_quotes_expansions():
    assert schedule._sd_quote('a"b%c$d\\') == '"a\\"b%%c$$d\\\\"'


def test_cron_add_replace_and_remove_keeps_other_lines(monkeypatch, ran, vault):
    platform(monkeypatch, "cron")
    ran.cron["text"] = "0 1 * * * my-backup\n"
    schedule.enable(vault, "05:10")
    schedule.enable(vault, "06:20")  # replaces, never duplicates
    lines = ran.cron["text"].splitlines()
    assert lines[0] == "0 1 * * * my-backup"
    assert [ln for ln in lines if ln.endswith("# keepfold-night")] == [
        f"20 6 * * * /bin/keepfold night run --vault {shlex.quote(str(vault))} # keepfold-night"
    ]
    assert schedule.status()["on"]
    schedule.disable()
    assert ran.cron["text"] == "0 1 * * * my-backup\n"
    assert not schedule.status()["on"]


def test_cron_off_with_no_crontab_changes_nothing(monkeypatch, ran):
    platform(monkeypatch, "cron")
    schedule.disable()
    assert ran == [["crontab", "-l"]]


def test_cron_unreadable_crontab_is_left_alone(monkeypatch, vault):
    monkeypatch.setattr(schedule, "kind", lambda: "cron")
    monkeypatch.setattr(schedule, "_run", lambda a, timeout=30: (False, "crontab: boom"))
    with pytest.raises(OSError, match="left it alone|cannot be read"):
        schedule.enable(vault)


def test_scheduler_failure_raises(monkeypatch, vault):
    monkeypatch.setattr(schedule, "kind", lambda: "schtasks")
    monkeypatch.setattr(schedule, "_run", lambda a, timeout=30: (False, "Access is denied"))
    with pytest.raises(OSError, match="denied"):
        schedule.enable(vault)


def test_kind_by_platform(monkeypatch):
    for plat, want in (("win32", "schtasks"), ("darwin", "launchd")):
        monkeypatch.setattr(schedule.sys, "platform", plat)
        assert schedule.kind() == want
    monkeypatch.setattr(schedule.sys, "platform", "linux")
    monkeypatch.setattr(schedule.Path, "is_dir", lambda self: True)
    assert schedule.kind() == "systemd"
    monkeypatch.setattr(schedule.Path, "is_dir", lambda self: False)
    assert schedule.kind() == "cron"


def test_shown_lists_files_and_commands(monkeypatch, ran, vault):
    platform(monkeypatch, "systemd")
    text = schedule.shown(vault, "01:00")
    assert "keepfold-night.timer" in text and "Then runs: systemctl --user" in text
    platform(monkeypatch, "cron")
    assert "crontab" in schedule.shown(vault) and "0 3 * * *" in schedule.shown(vault)
    assert ran == []  # a dry run runs nothing


def test_cli_on_off_status(monkeypatch, ran, vault):
    platform(monkeypatch, "launchd")
    r = CliRunner()
    out = r.invoke(app, ["night", "schedule", "status", "--json"])
    assert out.exit_code == 0 and '"on": false' in out.output
    out = r.invoke(app, ["night", "schedule", "on", "--at", "01:30", "--vault", str(vault)])
    assert out.exit_code == 0 and "01:30" in out.output
    assert "on (launchd)" in r.invoke(app, ["night", "schedule", "status"]).output
    out = r.invoke(app, ["night", "schedule", "off"])
    assert out.exit_code == 0 and not schedule.status()["on"]


def test_cli_dry_run_writes_nothing_and_bad_time_fails(monkeypatch, ran, vault):
    platform(monkeypatch, "launchd")
    r = CliRunner()
    out = r.invoke(app, ["night", "schedule", "on", "--dry-run", "--vault", str(vault)])
    assert out.exit_code == 0 and "StartCalendarInterval" in out.output
    assert ran == [] and not schedule.status()["on"]
    bad = r.invoke(app, ["night", "schedule", "on", "--at", "25:00", "--vault", str(vault)])
    assert bad.exit_code == 1
