"""Child `keepfold` processes the shell started (a slash command, an attached /setup) end when the
shell does: a SIGTERM (or a closed console) must not leave them running."""

from __future__ import annotations

import subprocess
import sys
import threading
import time

import pytest
from test_tui_app import (  # noqa: F401  the fixtures and the driver of the app's own tests
    built,
    run_shell,
    short_boot,
    shown,
)

from keepfold.tui import jobs

SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]
STUBBORN = [  # ignores SIGTERM, as a child busy in a handler might
    sys.executable,
    "-c",
    "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('up', flush=True);"
    " time.sleep(60)",
]


@pytest.fixture
def children(monkeypatch):
    """Every process `jobs` starts, with `child_argv` pointed at a sleeper; killed at the end."""
    procs: list[subprocess.Popen] = []

    class Spy(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            procs.append(self)

    monkeypatch.setattr(jobs.subprocess, "Popen", Spy)
    monkeypatch.setattr(jobs, "child_argv", lambda argv: SLEEPER)
    yield procs
    for proc in procs:
        proc.kill()
        proc.wait()


def start_run_child() -> threading.Thread:
    thread = threading.Thread(target=jobs.run_child, args=(["x"], 80), daemon=True)
    thread.start()
    return thread


def wait_for(condition, seconds: float = 10.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.02)
    return False


def test_end_children_ends_a_running_child_and_the_run_returns(children):
    thread = start_run_child()
    assert wait_for(lambda: children)
    jobs.end_children()
    assert children[0].wait(10) is not None  # poll() is None while the run thread waits
    thread.join(10)
    assert not thread.is_alive()


@pytest.mark.skipif(sys.platform == "win32", reason="terminate is a kill on Windows")
def test_end_children_kills_a_child_that_ignores_terminate(children, monkeypatch):
    monkeypatch.setattr(jobs, "child_argv", lambda argv: STUBBORN)
    monkeypatch.setattr(jobs, "GRACE_S", 0.5)
    thread = start_run_child()
    assert wait_for(lambda: children)
    time.sleep(0.5)  # let it install its handler
    jobs.end_children()
    assert children[0].wait(10) is not None  # poll() is None while the run thread waits
    thread.join(10)


def test_a_signal_in_the_loop_ends_the_child_the_shell_started(shown, built, children):  # noqa: F811
    def leave() -> None:
        start_run_child()
        assert wait_for(lambda: children)
        raise SystemExit(143)  # what Term's SIGTERM handler raises in the main thread

    with pytest.raises(SystemExit):
        run_shell(shown, built, [[leave]])
    assert children[0].wait(10) is not None  # poll() is None while the run thread waits
