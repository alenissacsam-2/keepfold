"""The vault's git runs never share the caller's stdin. On Windows a git started with an inherited
stdin pipe waits on that handle while another thread of the caller is blocked reading it (an MCP
server, the LAN peer's command loop), until the 60 s timeout; a vault commit then took a minute."""

import queue
import subprocess
import sys
import textwrap
import threading

import pytest

from keepfold.session import git_run

CHILD = textwrap.dedent(
    """
    import sys, threading
    from pathlib import Path
    from keepfold.session import git_run

    def run():
        r = git_run._git(Path(sys.argv[1]), "rev-parse", "--show-toplevel")
        print(r.returncode, flush=True)

    threading.Thread(target=run, daemon=True).start()
    sys.stdin.readline()  # this thread is the one blocked reading the pipe
    """
)


def test_git_does_not_wait_on_a_stdin_pipe_another_thread_is_reading(tmp_path):
    git = git_run.git_exe()
    if git is None:
        pytest.skip("needs git")
    subprocess.run([git, "init", "-q", str(tmp_path)], check=True, stdin=subprocess.DEVNULL)
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    lines: queue.Queue = queue.Queue()
    threading.Thread(target=lambda: lines.put(child.stdout.readline()), daemon=True).start()
    try:
        assert lines.get(timeout=30).strip() == "0", "git waited on the pipe (its timeout is 60 s)"
    finally:
        child.kill()
        child.wait()
        child.stdin.close()
        child.stdout.close()
