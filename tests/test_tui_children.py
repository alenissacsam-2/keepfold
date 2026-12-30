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


def _spawner_script(pidfile: str, seconds: int = 60) -> list[str]:
    """A child that starts a grandchild (its pid goes to `pidfile`), then sleeps itself."""
    code = (
        "import subprocess, sys, time;"
        f"g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep({seconds})']);"
        f"open({pidfile!r}, 'w').write(str(g.pid));"
        f"time.sleep({seconds})"
    )
    return [sys.executable, "-c", code]


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        h = ctypes.windll.kernel32.OpenProcess(0x1000, 0, pid)  # QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259  # STILL_ACTIVE
    import os

    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


@pytest.mark.skipif(sys.platform != "win32", reason="the grandchild is reached by the Job Object")
def test_end_children_ends_what_the_child_started(children, monkeypatch, tmp_path):
    pidfile = tmp_path / "grandchild.pid"
    monkeypatch.setattr(jobs, "child_argv", lambda argv: _spawner_script(str(pidfile)))
    thread = start_run_child()
    assert wait_for(lambda: pidfile.exists() and pidfile.read_text())
    grandchild = int(pidfile.read_text())
    try:
        jobs.end_children()
        assert wait_for(lambda: not _alive(grandchild), 5)  # no child outlives the shell
        thread.join(10)
    finally:
        if _alive(grandchild):
            import os

            os.kill(grandchild, 9)


@pytest.mark.skipif(sys.platform != "win32", reason="the grandchild is reached by the Job Object")
def test_a_timed_out_child_does_not_hang_on_what_it_started(children, monkeypatch, tmp_path):
    """The grandchild holds the output pipe: killing only the child left `communicate` waiting
    for it (here 30 s), so the run never came back."""
    pidfile = tmp_path / "grandchild.pid"
    monkeypatch.setattr(jobs, "child_argv", lambda argv: _spawner_script(str(pidfile), 30))
    monkeypatch.setattr(jobs, "CHILD_TIMEOUT_S", 1)
    out: list = []
    thread = threading.Thread(target=lambda: out.append(jobs.run_child(["x"], 80)), daemon=True)
    thread.start()
    thread.join(10)
    grandchild = int(pidfile.read_text()) if pidfile.exists() else 0
    try:
        assert not thread.is_alive(), "run_child hangs on the grandchild's pipe"
        assert out[0].problem == "timeout"
    finally:
        if grandchild and _alive(grandchild):
            import os

            os.kill(grandchild, 9)
