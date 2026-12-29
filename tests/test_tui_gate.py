"""The shell gate (keepfold.tui.gate), the bare-`keepfold` entry branch, and `keepfold shell`.

Nothing here opens a real terminal: the tty is patched, and the home is a temp folder (`home`).
"""

from __future__ import annotations

import ctypes
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from keepfold import entry, localstate_move, migrate, taint
from keepfold.cli import app as cli_app
from keepfold.cli import common
from keepfold.tui import app as tui_app
from keepfold.tui import gate


@pytest.fixture
def tty(monkeypatch, home):
    """A real terminal with no config: only the test's own environment decides."""
    monkeypatch.setattr(gate, "is_terminal", lambda: True)
    monkeypatch.setattr(gate, "_screen_reader", lambda: False)
    monkeypatch.setattr(taint, "config", dict)
    return monkeypatch


@pytest.fixture
def bare(monkeypatch, home):
    """`keepfold` with no arguments, with the start-up steps that touch the home stubbed."""
    monkeypatch.setattr(sys, "argv", ["keepfold"])
    monkeypatch.setattr(migrate, "at_start", lambda argv: None)
    monkeypatch.setattr(taint, "cap_blas", lambda: None)
    monkeypatch.setattr(localstate_move, "announce", lambda background=False: None)
    return monkeypatch


def test_a_real_terminal_opens_the_shell(tty):
    assert gate.wanted({}) is True


@pytest.mark.parametrize(
    "env", [{"TERM": "dumb"}, {"CI": "1"}, {"CI": ""}, {"KEEPFOLD_NO_SHELL": "1"}]
)
def test_environment_fallbacks_print_the_help(tty, env):
    assert gate.wanted(env) is False


def test_environment_values_that_are_not_switches_keep_the_shell(tty):
    assert gate.wanted({"TERM": "xterm-256color", "KEEPFOLD_NO_SHELL": "0"}) is True


def test_a_pipe_or_runner_prints_the_help(tty):
    tty.setattr(gate, "is_terminal", lambda: False)
    assert gate.wanted({}) is False


def test_the_terminal_check_comes_before_the_config_read(tty):
    tty.setattr(gate, "is_terminal", lambda: False)

    def read_config():
        raise AssertionError("the config was read before the cheap checks")

    tty.setattr(taint, "config", read_config)
    assert gate.wanted({"TERM": "dumb"}) is False


def test_shell_open_help_in_the_config_prints_the_help(tty):
    tty.setattr(taint, "config", lambda: {"shell": {"open": "help"}})
    assert gate.wanted({}) is False


@pytest.mark.parametrize("cfg", [{"shell": {"open": "shell"}}, {"shell": "help"}, {}])
def test_other_shell_config_keeps_the_shell(tty, cfg):
    tty.setattr(taint, "config", lambda: cfg)
    assert gate.wanted({}) is True


def test_a_screen_reader_prints_the_help(tty):
    tty.setattr(gate, "_screen_reader", lambda: True)
    assert gate.wanted({}) is False


def test_screen_reader_probe_reads_the_spi_flag(monkeypatch):
    calls = []

    class User32:
        def SystemParametersInfoW(self, action, _param, ptr, _flags):  # noqa: N802 (Win32 name)
            calls.append(action)
            ptr._obj.value = 1  # the flag the screen reader sets
            return 1

    class Windll:
        user32 = User32()

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", Windll(), raising=False)
    assert gate._screen_reader() is True
    assert calls == [gate.SPI_GETSCREENREADER]


def test_the_screen_reader_probe_is_windows_only(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert gate._screen_reader() is False


def test_the_gate_imports_only_the_stdlib_and_taint():
    code = (
        "import sys, keepfold.tui.gate as g; "
        "print(sorted(m for m in sys.modules if m.split('.')[0] in "
        "{'typer', 'rich', 'click', 'keepfold'} and m not in "
        "{'keepfold', 'keepfold.taint', 'keepfold.tui', 'keepfold.tui.gate', "
        "'keepfold.file_guard'}))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    assert out.strip() == "[]"


def test_bare_keepfold_opens_the_shell_when_wanted(bare):
    bare.setattr(entry, "_shell_wanted", lambda: True)
    opened = []
    bare.setattr(tui_app, "main", lambda: opened.append(1) or 0)
    with pytest.raises(SystemExit) as stop:
        entry.main()
    assert stop.value.code == 0
    assert opened == [1]


def test_bare_keepfold_prints_the_help_when_not_wanted(bare):
    bare.setattr(entry, "_shell_wanted", lambda: False)
    bare.setattr(tui_app, "main", lambda: pytest.fail("the shell must not start"))
    helped = []
    bare.setattr(
        cli_app.__class__, "__call__", lambda self, *a, **k: helped.append(1), raising=False
    )
    entry.main()
    assert helped == [1]


def test_bare_keepfold_asks_the_gate_with_the_process_environment(bare, monkeypatch):
    seen = []
    monkeypatch.setattr(gate, "wanted", lambda env: seen.append(env) or False)
    bare.setattr(cli_app.__class__, "__call__", lambda self, *a, **k: None, raising=False)
    entry.main()
    assert seen and seen[0] is entry.os.environ


@pytest.mark.parametrize(
    "argv", [["keepfold", "--help"], ["keepfold", "today"], ["keepfold", "shell"]]
)
def test_other_argv_never_reaches_the_gate(bare, monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", argv)
    asked, opened, helped = [], [], []
    monkeypatch.setattr(gate, "wanted", lambda env: asked.append(env) or True)
    monkeypatch.setattr(tui_app, "main", lambda: opened.append(1) or 0)
    monkeypatch.setattr(
        cli_app.__class__, "__call__", lambda self, *a, **k: helped.append(1), raising=False
    )
    entry.main()
    assert asked == []
    assert opened == []
    assert helped == [1]


def test_keepfold_shell_refuses_without_a_terminal(home, monkeypatch):
    monkeypatch.setattr(common, "is_terminal", lambda: False)  # the autouse fixture says yes
    monkeypatch.setattr(tui_app, "main", lambda **k: pytest.fail("the shell must not start"))
    result = CliRunner().invoke(cli_app, ["shell"])
    assert result.exit_code == 2
    assert "ssh -t" in result.output


def test_keepfold_shell_starts_forced_with_no_motion(home, monkeypatch):
    seen = {}
    monkeypatch.setattr(common, "is_terminal", lambda: True)
    monkeypatch.setattr(
        tui_app,
        "main",
        lambda force=False, no_motion=False: seen.update(force=force, no_motion=no_motion) or 0,
    )
    result = CliRunner().invoke(cli_app, ["shell", "--no-motion"])
    assert seen == {"force": True, "no_motion": True}
    assert result.exit_code == 0


def test_the_placeholder_prints_the_help_and_exits_zero(home, capsys):
    with pytest.raises(SystemExit) as stop:
        tui_app.main()
    assert stop.value.code == 0
    assert "Usage" in capsys.readouterr().out
