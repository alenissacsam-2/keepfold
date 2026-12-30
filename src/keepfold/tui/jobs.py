"""Work the shell hands off the draw loop: child `keepfold` runs, the detached app, quick capture.

A command that prints runs as `python -m keepfold ...` in a child process (stdin closed, no
colour, the page's width): the raw-mode terminal stays ours, the command's own globals and its
commit stay in its own process, and a command that wants an answer exits 2 with its hint instead
of hanging. Its output is untrusted text: escape sequences are removed here and `Canvas.put`
strips whatever is left. Stdlib at import; the core is loaded inside the function that needs it.

Every child started here is remembered until it ends; `end_children` (the shell calls it on the
way out, a SIGTERM included) terminates the ones still running and kills the stubborn ones, so a
closed shell leaves no `keepfold` running. Windows also puts each child in a Job Object that dies
with the shell, which is all that survives a closed console (`keepfold._proc.Tree`).
"""

from __future__ import annotations

import contextlib
import os
import queue
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import Any, NamedTuple

from keepfold.tui import cells

CHILD_TIMEOUT_S = 120
GRACE_S = 2.0  # seconds a child gets to end after terminate before it is killed
MAX_LINES = 300  # output lines kept per command
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")

_LIVE: dict[subprocess.Popen, Any] = {}  # child -> its `_proc.Tree`, until it has ended


class Result(NamedTuple):
    """What a child run gave back: its exit code, its output lines, and `problem` when it could
    not run at all (`timeout` or `start`)."""

    code: int
    lines: list[str]
    problem: str = ""


def clean_output(text: str, columns: int) -> list[str]:
    """Child output as display lines: escape sequences gone, trailing space gone, each line cut
    to `columns`, at most MAX_LINES kept (the end of the output)."""
    lines = [cells.truncate(_ANSI.sub("", line).rstrip(), columns) for line in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return lines[-MAX_LINES:]


def child_argv(argv: list[str]) -> list[str]:
    """The command line that runs `keepfold <argv>` with the interpreter that runs the shell."""
    return [sys.executable, "-m", "keepfold", *argv]


def run_child(argv: list[str], columns: int) -> Result:
    """Run `keepfold <argv>`, capture stdout then stderr, and clean them for the transcript."""
    from keepfold._proc import NO_WINDOW

    env = {**os.environ, "NO_COLOR": "1", "COLUMNS": str(columns), "PYTHONIOENCODING": "utf-8"}
    try:
        proc = subprocess.Popen(
            child_argv(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            creationflags=NO_WINDOW,
        )
    except OSError as e:
        return Result(-1, [], f"start: {type(e).__name__}")
    _track(proc)
    try:
        out, err = proc.communicate(timeout=CHILD_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        _end(proc, hard=True)  # the whole tree: a grandchild holding the pipe would block this
        proc.communicate()
        return Result(-1, [], "timeout")
    finally:
        _forget(proc)
    return Result(
        proc.returncode, clean_output((out + err).decode("utf-8", errors="replace"), columns)
    )


def run_attached(argv: list[str]) -> int:
    """Run `keepfold <argv>` on the real terminal (the shell has given it back); its exit code."""
    try:
        proc = subprocess.Popen(child_argv(argv))
    except OSError:
        return -1
    _track(proc)
    try:
        return proc.wait()
    finally:
        _forget(proc)  # a child still running here (we were interrupted) stays for `end_children`


def _track(proc: subprocess.Popen) -> None:
    from keepfold._proc import Tree

    _LIVE[proc] = Tree(proc)


def _forget(proc: subprocess.Popen) -> None:
    """Stop tracking `proc` once it has ended; the Windows job lets go of it, so what the
    finished command started on its own (the app server) lives on."""
    if proc.poll() is not None and (tree := _LIVE.pop(proc, None)):
        tree.close()


def _end(proc: subprocess.Popen, hard: bool = False) -> None:
    """End `proc`; on Windows its whole job too (what it started), so nothing keeps its pipe."""
    tree = _LIVE.get(proc)
    with contextlib.suppress(OSError):
        if os.name == "nt" and tree:
            tree.terminate()
        elif hard:
            proc.kill()
        else:
            proc.terminate()


def end_children() -> None:
    """Terminate every child still running, then kill those that are still there after GRACE_S."""
    live = list(_LIVE)
    for proc in live:
        _end(proc)
    end = time.monotonic() + GRACE_S
    for proc in live:
        try:
            proc.wait(max(0.0, end - time.monotonic()))
        except subprocess.TimeoutExpired:
            _end(proc, hard=True)
        _forget(proc)


def detach(argv: list[str]) -> bool:
    """Start `keepfold <argv>` with no window and no streams, and do not wait for it."""
    from keepfold._proc import NO_WINDOW

    try:
        subprocess.Popen(
            child_argv(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
            start_new_session=os.name != "nt",
        )
    except OSError:
        return False
    return True


class OwnerCore:
    """`keepfold.capture`'s runner: `fn(core)` on an `app_clicks` core, under one lock, in a
    session closed at once (committed, `keepfold undo` takes it back), as the app's boxes do."""

    def __init__(self, root) -> None:
        self.root = root
        self._core: Any = None
        self._lock = threading.Lock()

    def __call__(self, fn: Callable[[Any], Any], summary: str) -> Any:
        from keepfold.tools.keepfold import Keepfold
        from keepfold.vault import Vault

        with self._lock:
            if self._core is None:
                self._core = Keepfold(Vault(self.root))
                self._core.app_clicks = True  # every write here is the user's own
            core = self._core
            try:
                return fn(core)
            finally:
                if core.sessions.current is not None:
                    core.sessions.close(summary=summary)


class Spawner:
    """Runs work on a daemon thread and hands each result back to the draw loop through `pump`
    (so shell state is only ever touched by one thread). `threaded=False` runs the work at once,
    for tests."""

    def __init__(self, *, threaded: bool = True) -> None:
        self.threaded = threaded
        self.running = 0
        self._done: queue.SimpleQueue = queue.SimpleQueue()
        self._kept: list[threading.Thread] = []

    def spawn(
        self, work: Callable[[], Any], done: Callable[[Any], None], *, keep: bool = False
    ) -> None:
        """Call `work()`; later `pump` calls `done(result)` with its value, or with the
        exception it raised. `keep`: a write the learner asked for, which `finish` waits for."""
        self.running += 1
        if self.threaded:
            thread = threading.Thread(target=self._run, args=(work, done), daemon=True)
            thread.start()
            if keep:
                self._kept.append(thread)
        else:
            self._run(work, done)

    def finish(self, timeout: float) -> None:
        """Wait, at most `timeout` seconds in all, for the `keep` writes still running: quitting
        must not drop a saved thought or a grade the learner has just given."""
        end = time.monotonic() + timeout
        for thread in self._kept:
            thread.join(max(0.0, end - time.monotonic()))

    def _run(self, work: Callable[[], Any], done: Callable[[Any], None]) -> None:
        try:
            result: Any = work()
        except Exception as e:  # noqa: BLE001  handed to `done`, which reports it in the transcript
            result = e
        self._done.put((done, result))

    def pump(self) -> bool:
        """Run the `done` callbacks that are ready; True when there was one."""
        any_done = False
        while not self._done.empty():
            done, result = self._done.get_nowait()
            self.running -= 1
            done(result)
            any_done = True
        return any_done
