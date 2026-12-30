"""The shell on a real pseudo-terminal: it starts, draws, answers a key and quits cleanly.

Everything else in tests/test_tui_*.py runs against a fake terminal. POSIX only (stdlib `pty`).
The process runs with the autouse test home (HOME is a temp folder) and a copy of vault_mini.
"""

from __future__ import annotations

import os
import re
import select
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
ANSI = re.compile(r"\x1b(\[[0-?]*[ -/]*[@-~]|[PX^_\]][^\x1b\x07]*(\x07|\x1b\\)|[@-Z\\-_])")


def test_without_a_terminal_the_help_prints_and_no_screen_opens(tmp_path):
    """Stdout is a pipe: bare `keepfold` is the help, never the alternate screen."""
    vault = tmp_path / "vault"
    shutil.copytree(FIXTURE, vault)
    env = {**os.environ, "KEEPFOLD_VAULT": str(vault), "PYTHONIOENCODING": "utf-8"}
    run = subprocess.run(
        [sys.executable, "-m", "keepfold"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        env=env,
        timeout=60,
        check=False,
    )
    assert "\x1b[?1049h" not in run.stdout + run.stderr
    assert "Usage" in run.stdout + run.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX pseudo-terminal (stdlib pty)")
def test_the_shell_starts_draws_and_quits_on_a_real_tty(tmp_path):
    import fcntl
    import pty
    import struct
    import termios

    vault = tmp_path / "vault"
    shutil.copytree(FIXTURE, vault)
    env = {
        **os.environ,
        "KEEPFOLD_VAULT": str(vault),
        "KEEPFOLD_NO_BRAIN": "1",
        "TERM": "xterm-256color",
    }
    for var in (
        "CI",
        "KEEPFOLD_NO_SHELL",
    ):  # the gate sends CI runs to the help; this is a real tty
        env.pop(var, None)
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 34, 120, 0, 0))  # rows, cols
    proc = subprocess.Popen(
        [sys.executable, "-m", "keepfold", "shell", "--no-motion"],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env=env,
        close_fds=True,
        start_new_session=True,
    )
    os.close(slave)
    seen = ""

    def read_until(pattern: str, seconds: float, start: int = 0) -> bool:
        """Collect output until `pattern` matches the escape-stripped text after `start`."""
        nonlocal seen
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if re.search(pattern, ANSI.sub("", seen[start:])):
                return True
            if select.select([master], [], [], 0.2)[0]:
                try:
                    chunk = os.read(master, 65536)
                except OSError:  # EIO: the child closed its side
                    return bool(re.search(pattern, ANSI.sub("", seen[start:])))
                seen += chunk.decode("utf-8", "replace")
        return False

    try:
        assert read_until(r"Your second brain is awake", 30), seen[-2000:]
        assert "\x1b[?1049h" in seen  # alternate screen entered
        mark = len(seen)
        os.write(master, b"\x1bOQ")  # F2 (SS3 Q, xterm)
        assert read_until(r"to review|what is due today|Nothing planned for today", 10, mark), (
            ANSI.sub("", seen[mark:])[-1000:]
        )
        os.write(master, b"/quit\r")
        # Keep reading until the child exits. On macOS a pty holds only a few KB, so a child whose
        # frame (or restore) write finds the buffer full blocks until the parent reads: waiting
        # with proc.wait() alone deadlocks there. Linux's 64 KB buffer hides it.
        deadline = time.monotonic() + 20
        while proc.poll() is None and time.monotonic() < deadline:
            if select.select([master], [], [], 0.2)[0]:
                try:
                    chunk = os.read(master, 65536)
                except OSError:  # EIO: the child closed its side
                    break
                if not chunk:
                    break
                seen += chunk.decode("utf-8", "replace")
        code = proc.wait(timeout=10)
        while select.select([master], [], [], 0.2)[0]:  # drain what the restore wrote
            try:
                chunk = os.read(master, 65536)
            except OSError:
                break
            if not chunk:
                break
            seen += chunk.decode("utf-8", "replace")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        os.close(master)
    assert code == 0, seen[-1000:]
    assert seen.rfind("\x1b[?1049l") > seen.find("\x1b[?1049h")  # screen left again
    assert seen.rfind("\x1b[?25h") > seen.rfind("\x1b[?25l")  # cursor shown last
