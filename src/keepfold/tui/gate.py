"""Whether bare `keepfold` opens the shell or prints the help as it always has.

Stdlib and `keepfold.taint` only: the entry imports this on every bare call, so it must cost
nothing beyond what the entry already loads. `keepfold.cli.common` re-exports `is_terminal`
from here (it imports typer, which this module must not).
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping

from keepfold import taint

SPI_GETSCREENREADER = 0x0046  # SystemParametersInfoW action: NVDA, JAWS and Narrator set it


def is_terminal() -> bool:
    """stdin and stdout are both a real terminal (E3: a pipe or an AI app's runner is not; nor
    is NUL, which Windows calls a tty, so stdin must also be a console)."""
    try:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            return False
        if os.name != "nt":
            return True
        import ctypes
        import msvcrt

        return bool(
            ctypes.windll.kernel32.GetConsoleMode(
                msvcrt.get_osfhandle(sys.stdin.fileno()), ctypes.byref(ctypes.c_ulong())
            )
        )
    except AttributeError, ValueError, OSError:  # no stream, or a closed one
        return False


def _screen_reader() -> bool:
    """Windows only: a screen reader is running. No reliable probe exists elsewhere, so POSIX
    users switch the shell off with `shell.open: help` or KEEPFOLD_NO_SHELL (GUIDE.md)."""
    if sys.platform != "win32":
        return False
    import ctypes

    flag = ctypes.c_int(0)
    ok = ctypes.windll.user32.SystemParametersInfoW(SPI_GETSCREENREADER, 0, ctypes.byref(flag), 0)
    return bool(ok and flag.value)


def wanted(env: Mapping[str, str]) -> bool:
    """Whether bare `keepfold` should open the shell. Each fallback is checked cheapest first;
    any False prints today's help instead."""
    if not is_terminal():  # a pipe, an AI app's runner, or a closed stdin
        return False
    if env.get("TERM") == "dumb" or "CI" in env or env.get("KEEPFOLD_NO_SHELL") == "1":
        return False
    shell = taint.config().get("shell")
    if isinstance(shell, dict) and shell.get("open") == "help":
        return False
    return not _screen_reader()
