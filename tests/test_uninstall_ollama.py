"""`uninstall_steps` removes the Linux Ollama systemd user unit Setup wrote, never Ollama itself."""

import types

import pytest

from keepfold import cli
from keepfold.app import actions, desktop, wizard
from keepfold.cli import install

OLLAMA_LINE = (
    "Ollama and its models stay; remove them from your apps list if you no longer want them."
)


@pytest.fixture
def steps(home, monkeypatch):
    """Every non-Ollama step faked, and subprocess.run recorded (no real systemctl)."""
    monkeypatch.setattr(install, "disconnect", lambda: None)
    monkeypatch.setattr(actions, "login", lambda job, root, on: None)
    monkeypatch.setattr(desktop, "autostart_file", lambda: None)
    monkeypatch.setattr(desktop, "set_autostart", lambda on: None)
    ran = []

    def fake_run(args, **kw):
        ran.append(args)
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(install.subprocess, "run", fake_run)
    return ran


def test_unit_is_stopped_removed_and_reloaded(home, steps):
    unit = wizard._ollama_unit()
    unit.parent.mkdir(parents=True)
    unit.write_text("[Unit]\n", encoding="utf-8")
    out = []
    assert cli.uninstall_steps(out.append) is False
    assert not unit.exists()
    assert steps == [
        ["systemctl", "--user", "disable", "--now", "keepfold-ollama.service"],
        ["systemctl", "--user", "daemon-reload"],
    ]
    assert any(line.startswith("removed ") and str(unit) in line for line in out)
    assert OLLAMA_LINE in out


def test_missing_systemctl_still_removes_the_unit_and_says_so(home, steps, monkeypatch):
    unit = wizard._ollama_unit()
    unit.parent.mkdir(parents=True)
    unit.write_text("[Unit]\n", encoding="utf-8")

    def no_systemctl(args, **kw):
        raise FileNotFoundError("systemctl")

    monkeypatch.setattr(install.subprocess, "run", no_systemctl)
    out = []
    assert cli.uninstall_steps(out.append) is False  # the reload is best effort too
    assert not unit.exists()
    assert any("systemctl is not available" in line for line in out)


def test_absent_unit_is_no_error_and_no_systemctl(home, steps):
    out = []
    assert cli.uninstall_steps(out.append) is False
    assert steps == []
    assert not any("keepfold-ollama" in line for line in out)
    assert OLLAMA_LINE in out
