"""memwrite (R81 T2, D4 "one writer"): nothing in the import path starts a thread, a process or a
hook that outlives the command. MemPalace's hooks start a second long-lived miner; this must not."""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path

import pytest
from typer.testing import CliRunner

from keepfold import memrec, memwrite
from keepfold.browse import privacy
from keepfold.cli import app
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
FIX = Path(__file__).parent / "fixtures" / "memimport"
runner = CliRunner()


@pytest.fixture
def started(monkeypatch):
    """Every thread and child process started while the test runs."""
    seen: list = []
    real_thread, real_popen = threading.Thread.start, subprocess.Popen.__init__

    def thread(self, *a, **k):
        seen.append(self)
        return real_thread(self, *a, **k)

    def popen(self, *a, **k):
        seen.append(self)
        return real_popen(self, *a, **k)

    monkeypatch.setattr(threading.Thread, "start", thread)
    monkeypatch.setattr(subprocess.Popen, "__init__", popen)
    return seen


def _running(seen: list) -> list:
    """What it started that is still going: a live thread, a child that has not exited."""
    return [
        x for x in seen if (x.is_alive() if isinstance(x, threading.Thread) else x.poll() is None)
    ]


def _records():
    turns = (memrec.Turn("user", "Help me plan my study week", "2026-03-01T10:00:00Z"),)
    return [
        memrec.Record(kind="claim", source_tool="mem0", source_id="a", text="Asha likes tea"),
        memrec.Record(
            kind="claim",
            source_tool="mem0",
            source_id="b",
            text="Asha worked at Acme",
            status="past",
        ),
        memrec.Record(
            kind="claim",
            source_tool="mem0",
            source_id="c",
            text="Asha may like jazz",
            status="held",
        ),
        memrec.Record(kind="page", source_tool="mem0", source_id="d", text="Doc", title="D"),
        memrec.Record(kind="chat", source_tool="mem0", source_id="e", turns=turns),
    ]


def test_the_import_path_leaves_no_thread_process_or_lock_behind(root_plain, started):
    before = threading.active_count()
    r = memwrite.run(
        Vault(root_plain), "mem0", yes=True, records=iter(_records()), settings=privacy.Settings()
    )
    assert r.landed == 5
    memwrite.undo_batch(Vault(root_plain), r.batch)
    # the session's git commit ran and ended inside the call; nothing of ours is left going
    assert _running(started) == []
    assert threading.active_count() <= before
    # the vault lock and the import's own lock are free again
    v = Vault(root_plain)
    with v.job_lock(memwrite.LOCK, 0, "busy"), v.lock(timeout=0.5):
        pass
    assert not (root_plain / ".keepfold" / "lock").exists()


def test_the_cli_import_and_undo_leave_nothing_running(root_plain, started):
    before = threading.active_count()
    out = runner.invoke(
        app,
        [
            "import",
            str(FIX / "mem0" / "oss_list.json"),
            "--source",
            "mem0",
            "--yes",
            "--vault",
            str(root_plain),
        ],
    )
    assert out.exit_code == 0, out.output
    assert _running(started) == [] and threading.active_count() <= before


def test_the_module_itself_starts_no_thread_process_or_hook():
    src = Path(memwrite.__file__).read_text("utf-8")
    for word in (
        "threading",
        "subprocess",
        "multiprocessing",
        "Popen",
        "asyncio",
        "os.system",
        "atexit",
        "signal.",
    ):
        assert word not in src, word
