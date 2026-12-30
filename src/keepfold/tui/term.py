"""The terminal itself: alternate screen, hidden cursor, raw input, and putting all of it back.

`Term` is a context manager. Inside it the keyboard is raw (Ctrl+C arrives as the key "C-C"),
the shell owns the whole screen, and nothing is echoed. Leaving it, by return, exception,
SIGTERM, SIGHUP or interpreter exit, runs one idempotent `restore()`, so the user's shell is
never left in a broken mode. `FakeTerm` is the same thing over a string buffer, for tests.
"""

import atexit
import contextlib
import io
import os
import sys
from collections.abc import Callable

ESC = "\x1b["
ALT_ON, ALT_OFF = f"{ESC}?1049h", f"{ESC}?1049l"
CURSOR_ON, CURSOR_OFF = f"{ESC}?25h", f"{ESC}?25l"
PASTE_ON, PASTE_OFF = f"{ESC}?2004h", f"{ESC}?2004l"
RESET = f"{ESC}0m"
CLEAR = f"{ESC}2J"
_WIN_VT_OUTPUT = 0x0004  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
_WIN_COOKED_INPUT = 0x0007  # ENABLE_PROCESSED_INPUT | LINE_INPUT | ECHO_INPUT
_STDIN, _STDOUT = -10, -11  # GetStdHandle ids


class TermError(RuntimeError):
    """The console cannot show escape sequences, so the shell must not start."""


def enable_vt() -> bool:
    """Turn on escape-sequence output on a Windows console; True when it is (always, elsewhere)."""
    if sys.platform != "win32":
        return True
    mode = _console_mode(_STDOUT)
    return mode is not None and _set_console_mode(_STDOUT, mode | _WIN_VT_OUTPUT)


def _console_mode(std_handle: int) -> int | None:
    """The mode of a standard console handle, or None when it is not a console (or not Windows)."""
    if sys.platform != "win32":
        return None
    import ctypes

    kernel = ctypes.windll.kernel32
    mode = ctypes.c_uint32()
    if not kernel.GetConsoleMode(kernel.GetStdHandle(std_handle), ctypes.byref(mode)):
        return None
    return mode.value


def _set_console_mode(std_handle: int, mode: int) -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    kernel = ctypes.windll.kernel32
    return bool(kernel.SetConsoleMode(kernel.GetStdHandle(std_handle), mode))


class Term:
    """Writes escape strings and owns the terminal modes from `__enter__` until `restore`."""

    def __init__(self, out=None, fd: int | None = 0):
        """`out` None is the real stdout (and the real console modes); otherwise a text stream."""
        self.real = out is None
        self.out = sys.stdout if out is None else out
        self.fd = fd
        self._active = False
        self._undo_input: Callable[[], object] | None = None  # puts the input mode back
        self._old_handlers: dict = {}

    def size(self) -> tuple[int, int]:
        """(columns, rows) of the terminal now."""
        try:
            cols, rows = os.get_terminal_size(self.out.fileno())
        except OSError, ValueError, AttributeError:
            return 80, 24
        # a pty nobody sized reports 0 x 0: "unknown" (as shutil.get_terminal_size reads it), and a
        # canvas with no rows breaks the fold
        return (cols, rows) if cols > 0 and rows > 0 else (80, 24)

    def write(self, data: str) -> None:
        self.out.write(data)
        self.out.flush()

    def __enter__(self) -> Term:
        if self.real:
            if not enable_vt():
                raise TermError("this console does not support escape sequences")
            self._utf8_output()
            self._raw_input_on()
        self._active = True
        try:
            self._install_signals()
            atexit.register(self.restore)
            self.write(f"{ALT_ON}{CURSOR_OFF}{CLEAR}" + (PASTE_ON if self._paste() else ""))
        except BaseException:
            self.restore()  # __exit__ will not run for an __enter__ that raised
            raise
        return self

    def __exit__(self, *exc) -> None:
        self.restore()

    def restore(self) -> None:
        """Put the terminal back as it was; safe to call twice, and from any exit path."""
        if not self._active:
            return
        self._active = False
        try:
            with contextlib.suppress(OSError, ValueError):  # the terminal is gone (SIGHUP, closed ssh)
                self.write(f"{RESET}{PASTE_OFF if self._paste() else ''}{CURSOR_ON}{ALT_OFF}")
        finally:
            self._remove_signals()
            self._raw_input_off()
            atexit.unregister(self.restore)

    # ----- signals -----

    def _install_signals(self) -> None:
        import signal
        import threading

        if threading.current_thread() is not threading.main_thread():
            return  # signal handlers can only be set from the main thread
        for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):
            sig = getattr(signal, name, None)
            if sig is not None:
                self._old_handlers[sig] = signal.signal(sig, _exit_on_signal)

    def _remove_signals(self) -> None:
        import signal

        for sig, old in self._old_handlers.items():
            signal.signal(sig, old)
        self._old_handlers.clear()

    # ----- real console modes -----

    def _paste(self) -> bool:
        """Bracketed paste is asked for only on a real POSIX terminal."""
        return self.real and sys.platform != "win32"

    def _utf8_output(self) -> None:
        if isinstance(self.out, io.TextIOWrapper):
            self.out.reconfigure(encoding="utf-8", errors="replace")

    def _raw_input_on(self) -> None:
        if self.fd is None or not os.isatty(self.fd):
            return
        if sys.platform == "win32":
            mode = _console_mode(_STDIN)
            if mode is not None:
                _set_console_mode(_STDIN, mode & ~_WIN_COOKED_INPUT)
                self._undo_input = lambda: _set_console_mode(_STDIN, mode)
        else:
            self._undo_input = _posix_raw(self.fd)

    def _raw_input_off(self) -> None:
        undo, self._undo_input = self._undo_input, None
        if undo:
            undo()


def _exit_on_signal(signum: int, frame) -> None:
    """Leave through SystemExit so the `with Term()` block restores the terminal on the way out."""
    raise SystemExit(128 + signum)


def _posix_raw(fd: int) -> Callable[[], None]:
    """Switch stdin to raw (no echo, no line editing, Ctrl+C is a key); returns the undo."""
    import termios

    saved = termios.tcgetattr(fd)
    raw = list(saved)
    raw[6] = list(saved[6])  # the control-character list is shared with `saved` otherwise
    raw[0] &= ~(termios.IXON | termios.ICRNL)  # Ctrl+S / Ctrl+Q and Enter arrive as keys
    raw[3] &= ~(termios.ECHO | termios.ICANON | termios.ISIG | termios.IEXTEN)
    raw[6][termios.VMIN], raw[6][termios.VTIME] = 1, 0
    termios.tcsetattr(fd, termios.TCSADRAIN, raw)
    return lambda: termios.tcsetattr(fd, termios.TCSADRAIN, saved)


class FakeTerm(Term):
    """A terminal for tests: a fixed size, every write recorded, no operating-system calls."""

    def __init__(self, cols: int = 80, rows: int = 24):
        import io

        super().__init__(out=io.StringIO(), fd=None)
        self.cols, self.rows = cols, rows
        self.writes: list[str] = []

    def size(self) -> tuple[int, int]:
        return self.cols, self.rows

    def write(self, data: str) -> None:
        self.writes.append(data)
        super().write(data)

    @property
    def output(self) -> str:
        return "".join(self.writes)
