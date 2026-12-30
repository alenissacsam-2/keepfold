"""Terminal modes: every way out of the shell puts the terminal back."""

import io
import os
import signal
import sys
import types

import pytest

from keepfold.tui import term as term_mod
from keepfold.tui.canvas import SYNC_OFF, SYNC_ON, Canvas, Screen
from keepfold.tui.term import (
    ALT_OFF,
    ALT_ON,
    CURSOR_OFF,
    CURSOR_ON,
    RESET,
    FakeTerm,
    Term,
)


def test_entering_takes_the_alternate_screen_and_hides_the_cursor():
    term = FakeTerm()
    with term:
        assert term.output.startswith(f"{ALT_ON}{CURSOR_OFF}")
    assert term.output.endswith(f"{RESET}{CURSOR_ON}{ALT_OFF}")


def test_an_exception_inside_the_block_still_restores_the_terminal():
    term = FakeTerm()
    with pytest.raises(RuntimeError), term:
        raise RuntimeError("the shell crashed")
    assert term.output.endswith(f"{RESET}{CURSOR_ON}{ALT_OFF}")


def test_ctrl_c_as_keyboard_interrupt_restores_the_terminal_too():
    term = FakeTerm()
    with pytest.raises(KeyboardInterrupt), term:
        raise KeyboardInterrupt
    assert term.output.endswith(ALT_OFF)


def test_restore_is_idempotent_so_atexit_after_the_block_writes_nothing_more():
    term = FakeTerm()
    with term:
        pass
    count = len(term.writes)
    term.restore()
    term.restore()
    assert len(term.writes) == count


def test_restore_without_entering_writes_nothing():
    term = FakeTerm()
    term.restore()
    assert term.writes == []


def test_a_term_can_be_entered_again_after_it_was_restored():
    term = FakeTerm()
    with term:
        pass
    with term:
        pass
    assert term.output.count(ALT_ON) == term.output.count(ALT_OFF) == 2


def test_a_failing_write_while_entering_leaves_nothing_active():
    class Broken(FakeTerm):
        def write(self, data):
            raise OSError("terminal went away")

    term = Broken()
    with pytest.raises(OSError, match="went away"), term:
        pass
    assert term._active is False
    assert term._old_handlers == {}


@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_a_termination_signal_leaves_through_the_block_and_restores(name):
    sig = getattr(signal, name, None)
    if sig is None:
        pytest.skip(f"{name} does not exist on this platform")
    term, before = FakeTerm(), signal.getsignal(sig)
    with pytest.raises(SystemExit) as stop, term:
        handler = signal.getsignal(sig)
        assert handler is not before
        handler(sig, None)  # what the operating system would do
    assert stop.value.code == 128 + sig
    assert term.output.endswith(ALT_OFF)
    assert signal.getsignal(sig) == before  # the old handler is back


def test_sigint_keeps_python_default_so_it_raises_keyboard_interrupt():
    before = signal.getsignal(signal.SIGINT)
    with FakeTerm():
        assert signal.getsignal(signal.SIGINT) == before


def test_the_atexit_hook_is_removed_when_the_block_ends(monkeypatch):
    registered, removed = [], []
    monkeypatch.setattr(term_mod.atexit, "register", registered.append)
    monkeypatch.setattr(term_mod.atexit, "unregister", removed.append)
    term = FakeTerm()
    with term:
        assert registered == [term.restore]
    assert removed == [term.restore]


def test_size_falls_back_when_output_is_not_a_terminal():
    assert Term(out=io.StringIO()).size() == (80, 24)
    assert FakeTerm(100, 30).size() == (100, 30)


def test_a_frame_goes_to_the_terminal_in_one_synchronized_write():
    term = FakeTerm()
    canvas = Canvas(10, 3)
    canvas.put(0, 0, "hello")
    with term:
        Screen(term).show(canvas)
    frame = [w for w in term.writes if w.startswith(SYNC_ON)]
    assert len(frame) == 1
    assert frame[0].endswith(SYNC_OFF)
    assert "hello" in frame[0]


def test_term_does_not_touch_the_console_when_given_a_stream(monkeypatch):
    def boom(*_):
        raise AssertionError("a test terminal must not change console modes")

    monkeypatch.setattr(term_mod, "enable_vt", boom)
    monkeypatch.setattr(term_mod, "_posix_raw", boom)
    with Term(out=io.StringIO(), fd=0):
        pass


def test_vt_output_is_assumed_on_non_windows_consoles(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert term_mod.enable_vt() is True


def test_a_console_without_escape_support_refuses_to_start(monkeypatch):
    monkeypatch.setattr(term_mod, "enable_vt", lambda: False)
    term = Term()
    with pytest.raises(term_mod.TermError), term:
        pass
    assert term._active is False


# ---------- POSIX raw mode, through a fake termios (the real one needs a pty) ----------


def fake_termios(monkeypatch):
    calls = []
    mod = types.ModuleType("termios")
    mod.IXON, mod.ICRNL, mod.ECHO, mod.ICANON, mod.ISIG, mod.IEXTEN = 1, 2, 4, 8, 16, 32
    mod.VMIN, mod.VTIME, mod.TCSADRAIN = 0, 1, 1
    state = [3, 0, 0, 60, 0, 0, [5, 5]]  # iflag IXON|ICRNL, lflag ECHO..IEXTEN
    mod.tcgetattr = lambda fd: state
    mod.tcsetattr = lambda fd, when, attrs: calls.append((fd, when, attrs))
    monkeypatch.setitem(sys.modules, "termios", mod)
    return state, calls


def test_posix_raw_mode_clears_echo_line_editing_and_signals_and_can_be_undone(monkeypatch):
    state, calls = fake_termios(monkeypatch)
    undo = term_mod._posix_raw(7)
    assert len(calls) == 1
    fd, _, raw = calls[0]
    assert fd == 7
    assert raw[0] == 0  # IXON and ICRNL off: Ctrl+S and Enter arrive as keys
    assert raw[3] & (4 | 8 | 16 | 32) == 0  # no echo, line editing, Ctrl+C signal or IEXTEN
    assert raw[6] == [1, 0]  # one byte at a time, no timeout
    assert state[6] == [5, 5]  # the saved settings are untouched by that
    undo()
    assert calls[-1] == (7, 1, state)


def test_a_terminal_that_is_gone_does_not_hide_the_exit_or_skip_the_cleanup():
    """SIGHUP on a closed window: the restore write fails, yet the signal's SystemExit is what
    leaves the block and the input mode and signal handlers are still put back."""

    class Gone(FakeTerm):
        gone = False

        def write(self, data):
            if self.gone:
                raise BrokenPipeError("terminal went away")
            super().write(data)

    undone = []
    term = Gone()
    with pytest.raises(SystemExit), term:
        term._undo_input = lambda: undone.append(True)
        term.gone = True
        raise SystemExit(129)
    assert term._active is False and term._old_handlers == {}
    assert undone == [True]


@pytest.mark.parametrize("reported", [(0, 0), (0, 24), (80, 0)])
def test_a_terminal_nobody_sized_reads_as_the_default_size_not_as_an_empty_screen(
    monkeypatch, reported
):
    class Out:
        def fileno(self):
            return 1

    monkeypatch.setattr(term_mod.os, "get_terminal_size", lambda fd: os.terminal_size(reported))
    assert Term(out=Out()).size() == (80, 24)  # ty: ignore[invalid-argument-type]
